"""Exercise the built gateway and real GitLab MCP transport against local fixtures.

Run with: python -m unittest discover -s tests -p test_remote_mcp_gateway.py -v
Only loopback HTTP servers are started; no cluster or external GitLab is changed.
"""
import concurrent.futures
import http.client
import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
KEY = "gateway-integration-test-" + "x" * 32


def free_port():
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


class Backend(http.server.BaseHTTPRequestHandler):
    calls = []
    lock = threading.Lock()
    entered = threading.Event()
    release = threading.Event()

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def respond(self):
        length = int(self.headers.get("Content-Length", "0"))
        request_body = self.rfile.read(length)
        with self.lock:
            self.calls.append((self.path, dict(self.headers)))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if query.get("mode") == ["block"]:
            self.entered.set()
            self.release.wait(10)
        if query.get("mode") == ["redirect"]:
            self.send_response(302)
            self.send_header("Location", "/trap")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/api/v4/projects"):
            payload = [{"id": 1, "name": self.headers.get("PRIVATE-TOKEN")}]
        else:
            payload = {"headers": {k.lower(): v for k, v in self.headers.items()}, "body": request_body.decode()}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", "fixture-cookie=must-not-be-shared")
        self.send_header("Connection", "close, X-Response-Hop")
        self.send_header("X-Response-Hop", "must-not-be-forwarded")
        self.end_headers()
        self.wfile.write(data)


class RemoteMcpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resources = []
        cls.processes = []
        cls.backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        cls.thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.thread.start()
        cls.backend_url = f"http://127.0.0.1:{cls.backend.server_port}"
        cls.addClassCleanup(cls.stop)
        for project in ["mcp-access-gateway/src/McpAccessGateway.csproj", "mcp-gitlab/src/McpGitLab.csproj",
                        "tests/Http2GatewayProbe/Http2GatewayProbe.csproj"]:
            result = subprocess.run(
                ["dotnet", "build", str(ROOT / project), "-c", "Release", "--verbosity", "quiet"],
                capture_output=True, timeout=180)
            if result.returncode:
                raise RuntimeError(result.stdout.decode(errors="replace") + result.stderr.decode(errors="replace"))
        cls.gitlab_url = cls.start("mcp-gitlab", "McpGitLab", {
            "GITLAB_BASE_URL": cls.backend_url, "GITLAB_TOKEN": "", "MCP_ENABLE_GITLAB_WRITES": "false", "MCP_GITLAB_STATELESS": "true"})
        cls.shared_gitlab_url = cls.start("mcp-gitlab", "McpGitLab", {
            "GITLAB_BASE_URL": cls.backend_url, "GITLAB_TOKEN": "shared-fixture-token",
            "MCP_ENABLE_GITLAB_WRITES": "false", "MCP_GITLAB_STATELESS": "false"})
        cls.gateway_url = cls.start("mcp-access-gateway", "McpAccessGateway", {
            "MCP_GATEWAY_API_KEY": KEY,
            "MCP_MAX_REQUEST_BODY_BYTES": "1024",
            "MCP_MAX_CONCURRENT_REQUESTS_PER_BACKEND": "1",
            "MCP_QUEUE_TIMEOUT_SECONDS": "1",
            **{name + "_MCP_URL": cls.backend_url for name in ["CONFLUENCE", "HARBOR", "KUBERNETES", "XWIKI"]},
            "GITLAB_MCP_URL": cls.gitlab_url,
        })
        cls.http2_url = cls.start("mcp-access-gateway", "McpAccessGateway", {
            "MCP_GATEWAY_API_KEY": KEY, "CONFLUENCE_MCP_URL": cls.backend_url,
            "ASPNETCORE_Kestrel__EndpointDefaults__Protocols": "Http2"})
        cls.confluence_only_url = cls.start("mcp-access-gateway", "McpAccessGateway", {
            "MCP_GATEWAY_API_KEY": KEY, "CONFLUENCE_MCP_URL": cls.backend_url,
            "MCP_ENABLED_BACKENDS": "confluence"})

    @classmethod
    def start(cls, folder, assembly, variables):
        url = f"http://127.0.0.1:{free_port()}"
        log = tempfile.TemporaryFile()
        cls.resources.append(log)
        process = subprocess.Popen(
            ["dotnet", str(ROOT / folder / "src/bin/Release/net10.0" / (assembly + ".dll"))],
            cwd=ROOT, env={**os.environ, **variables, "ASPNETCORE_URLS": url},
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        cls.processes.append(process)
        endpoint = "/livez" if folder == "mcp-access-gateway" else "/healthz"
        for _ in range(100):
            try:
                if variables.get("ASPNETCORE_Kestrel__EndpointDefaults__Protocols") == "Http2":
                    with socket.create_connection(("127.0.0.1", urllib.parse.urlsplit(url).port), timeout=1):
                        return url
                with urllib.request.urlopen(url + endpoint, timeout=1) as response:
                    if response.status == 200:
                        return url
            except (OSError, urllib.error.URLError):
                pass
            if process.poll() is not None:
                break
            time.sleep(0.1)
        log.seek(0)
        raise RuntimeError(log.read().decode(errors="replace"))

    @classmethod
    def stop(cls):
        Backend.release.set()
        for process in reversed(cls.processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(5)
        cls.backend.shutdown()
        cls.backend.server_close()
        for resource in cls.resources:
            resource.close()

    def setUp(self):
        with Backend.lock:
            Backend.calls.clear()
        Backend.entered.clear()
        Backend.release.clear()

    def request(self, path, body=None, headers=None, authenticated=True):
        actual = {"Authorization": "Bearer " + KEY} if authenticated else {}
        actual.update(headers or {})
        if body is not None:
            actual.setdefault("Content-Type", "application/json")
        connection = http.client.HTTPConnection(urllib.parse.urlsplit(self.gateway_url).netloc, timeout=10)
        try:
            connection.request("POST" if body is not None else "GET", path, body=body, headers=actual)
            response = connection.getresponse()
            return response.status, dict(response.headers), response.read()
        finally:
            connection.close()

    def test_probe_remains_available_without_credentials(self):
        self.assertEqual(self.request("/livez", authenticated=False)[0], 200)

    def test_confluence_only_deployment_does_not_expose_other_backends(self):
        with urllib.request.urlopen(self.confluence_only_url + "/readyz") as response:
            self.assertEqual(json.load(response)["backends"], {"confluence": True})
        request = urllib.request.Request(self.confluence_only_url + "/gitlab/mcp",
                                         headers={"Authorization": "Bearer " + KEY})
        with self.assertRaises(urllib.error.HTTPError) as failure:
            urllib.request.urlopen(request)
        self.assertEqual(failure.exception.code, 404)

    def test_requests_require_valid_gateway_credentials(self):
        self.assertEqual(self.request("/confluence/mcp", authenticated=False)[0], 401)
        self.assertEqual(self.request("/confluence/mcp", headers={"Authorization": "Bearer incorrect"})[0], 401)
        self.assertEqual(Backend.calls, [])

    def test_gateway_credentials_cookies_and_hop_headers_are_not_forwarded(self):
        for _ in range(2):
            status, response_headers, body = self.request("/confluence/mcp", headers={
                "X-GitLab-Token": "other-service-token", "Cookie": "private=value",
                "Connection": "X-Hop", "X-Hop": "private", "X-Mcp-User": "spoofed"})
            self.assertEqual(status, 200)
            headers = json.loads(body)["headers"]
            for name in ["authorization", "cookie", "x-gitlab-token", "x-hop"]:
                self.assertNotIn(name, headers)
            self.assertEqual(headers["x-mcp-user"], "shared")
            response_headers = {k.lower(): v for k, v in response_headers.items()}
            self.assertNotIn("set-cookie", response_headers)
            self.assertNotIn("x-response-hop", response_headers)

    def test_redirects_and_non_mcp_backend_paths_are_rejected(self):
        self.assertEqual(self.request("/confluence/mcp?mode=redirect")[0], 502)
        self.assertFalse(any(path == "/trap" for path, _ in Backend.calls))
        self.assertEqual(self.request("/confluence/admin")[0], 404)

    def test_oversized_bodies_release_the_backend_slot(self):
        self.assertEqual(self.request("/confluence/mcp", b"x" * 2048)[0], 413)
        self.assertEqual(self.request("/confluence/mcp", b"{}")[0], 200)

    def test_chunked_bodies_obey_the_same_size_limit(self):
        connection = http.client.HTTPConnection(urllib.parse.urlsplit(self.gateway_url).netloc, timeout=10)
        self.addCleanup(connection.close)
        connection.request("POST", "/confluence/mcp", body=iter([b"x" * 700, b"x" * 700]),
                           headers={"Authorization": "Bearer " + KEY}, encode_chunked=True)
        response = connection.getresponse()
        self.assertEqual(response.status, 413)
        response.read()

    def test_http2_bodies_without_content_length_are_preserved(self):
        result = subprocess.run(["dotnet", str(ROOT / "tests/Http2GatewayProbe/bin/Release/net10.0/Http2GatewayProbe.dll"),
                                 self.http2_url, KEY], capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_non_object_and_non_string_metadata_does_not_break_proxying(self):
        for body in [b"[]", b"null", b'{"method":7}', b'{"method":"tools/call","params":42}',
                     b'{"method":"tools/call","params":{"name":7}}']:
            with self.subTest(body=body):
                self.assertEqual(self.request("/confluence/mcp", body)[0], 200)

    def test_backend_queue_has_a_bounded_wait(self):
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.request, "/confluence/mcp?mode=block")
            try:
                self.assertTrue(Backend.entered.wait(5))
                self.assertEqual(self.request("/confluence/mcp")[0], 503)
            finally:
                Backend.release.set()
            self.assertEqual(first.result(5)[0], 200)

    def test_real_gitlab_mcp_requests_use_each_callers_token(self):
        for token in ["personal-user-a", "personal-user-b"]:
            call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "list_projects", "arguments": {}}}
            status, headers, body = self.request("/gitlab/mcp", json.dumps(call).encode(), headers={
                "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-03-26",
                "X-GitLab-Token": token})
            self.assertEqual(status, 200, body.decode(errors="replace"))
            with Backend.lock:
                api_calls = [entry for entry in Backend.calls if entry[0].startswith("/api/v4/projects")]
            self.assertTrue(api_calls, body.decode(errors="replace"))
            self.assertEqual(api_calls[-1][1].get("PRIVATE-TOKEN"), token)
        self.assertEqual(self.request("/gitlab/mcp", b"{}")[0], 401)

    def test_shared_mode_keeps_sessions_and_rejects_personal_token_overrides(self):
        connection = http.client.HTTPConnection(urllib.parse.urlsplit(self.shared_gitlab_url).netloc, timeout=10)
        self.addCleanup(connection.close)
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "regression-test", "version": "1"}}}).encode()
        connection.request("POST", "/mcp", body=payload,
                           headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Mcp-Session-Id"))
        response.read()
        connection.request("POST", "/mcp", body=b"{}", headers={"X-GitLab-Token": "personal-token"})
        response = connection.getresponse()
        self.assertEqual(response.status, 400)
        response.read()
        connection.request("GET", "/sse", headers={"Accept": "text/event-stream"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("text/event-stream", response.getheader("Content-Type"))
        response.close()


if __name__ == "__main__":
    unittest.main()
