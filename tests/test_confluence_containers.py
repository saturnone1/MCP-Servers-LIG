"""Verify built Confluence/gateway images against synthetic REST, never a live wiki.

Requires Docker Linux containers and python:3.13-alpine for the disposable fixture.
"""
import http.client
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid

GATEWAY = os.environ.get("CONFLUENCE_TEST_GATEWAY_IMAGE", "bundle.local/lig/confluence-gateway:20261129-1")
CONFLUENCE = os.environ.get("CONFLUENCE_TEST_IMAGE", "bundle.local/lig/confluence-mcp:20261129-1")
KEY = "synthetic-gateway-" + "x" * 40


def docker(*args, check=True):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180)
    if check and p.returncode:
        raise RuntimeError(p.stdout + p.stderr)
    return p


def request(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json", **(headers or {})}, method=method)
    try:
        response = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as failure:
        response = failure
    with response:
        return response.status, dict(response.headers), response.read()


def parse_rpc(raw):
    text = raw.decode()
    if text.startswith("event:") or text.startswith("data:"):
        text = next(line[5:].strip() for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


class Mcp:
    def __init__(self, base):
        self.url = base + "/confluence/mcp"
        self.headers = {"Authorization": "Bearer " + KEY, "Accept": "application/json, text/event-stream"}
        self.number = 0
        status, headers, raw = request(self.url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "airgap-validation", "version": "1"}}}, self.headers)
        if status != 200:
            raise RuntimeError(raw.decode())
        parse_rpc(raw)
        session = next((v for k, v in headers.items() if k.lower() == "mcp-session-id"), None)
        if session:
            self.headers["Mcp-Session-Id"] = session
        self.headers["MCP-Protocol-Version"] = "2025-03-26"
        request(self.url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.headers)

    def rpc(self, method, params=None):
        self.number += 1
        status, _, raw = request(self.url, {"jsonrpc": "2.0", "id": self.number + 1, "method": method, "params": params or {}}, self.headers)
        if status != 200:
            raise RuntimeError(str(status) + raw.decode())
        return parse_rpc(raw)["result"]

    def call(self, name, **arguments):
        return self.rpc("tools/call", {"name": name, "arguments": arguments})


def value(result):
    if "structuredContent" in result:
        data = result["structuredContent"]
    else:
        data = json.loads(result["content"][0]["text"])
    return {key.lower(): val for key, val in data.items()}


class ContainerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefix = "lig-confluence-check-" + uuid.uuid4().hex[:8]
        cls.network = cls.prefix + "-net"
        cls.containers = []
        cls.addClassCleanup(cls.stop)
        docker("network", "create", cls.network)
        docker("pull", "--platform", "linux/amd64", "python:3.13-alpine")
        fixture = cls.prefix + "-fixture"
        cls.containers.append(fixture)
        docker("run", "-d", "--name", fixture, "--network", cls.network, "--network-alias", "fixture",
               "-p", "127.0.0.1::8080", "--mount", "type=bind,src=" + str(Path(__file__).with_name("confluence_fixture.py")) + ",dst=/fixture.py,readonly",
               "python:3.13-alpine", "python", "/fixture.py")
        cls.fixture_url = "http://" + docker("port", fixture, "8080/tcp").stdout.strip()
        cls.urls = {}
        for role in ["read", "write", "redirect"]:
            name = cls.prefix + "-" + role
            cls.containers.append(name)
            env = ["-e", "CONFLUENCE_BASE_URL=http://fixture:8080" + ("/redirect" if role == "redirect" else "/wiki"),
                   "-e", "CONFLUENCE_BEARER_TOKEN=fixture-service-token"]
            if role == "write":
                env += ["-e", "MCP_ENABLE_CONFLUENCE_WRITES=true"]
            docker("run", "-d", "--name", name, "--network", cls.network, "--network-alias", role,
                   "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges=true", "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m", *env, CONFLUENCE)
            gateway = cls.prefix + "-gateway-" + role
            cls.containers.append(gateway)
            docker("run", "-d", "--name", gateway, "--network", cls.network, "-p", "127.0.0.1::8080",
                   "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges=true", "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",
                   "-e", "MCP_GATEWAY_API_KEY=" + KEY, "-e", "MCP_ENABLED_BACKENDS=confluence", "-e", "CONFLUENCE_MCP_URL=http://" + role + ":8080", GATEWAY)
            cls.urls[role] = "http://" + docker("port", gateway, "8080/tcp").stdout.strip()
            for _ in range(100):
                try:
                    if request(cls.urls[role] + "/readyz")[0] == 200:
                        break
                except OSError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError(docker("logs", gateway).stdout)

    @classmethod
    def stop(cls):
        for name in reversed(cls.containers):
            docker("rm", "-f", name, check=False)
        docker("network", "rm", cls.network, check=False)

    def setUp(self):
        request(self.fixture_url + "/_reset", {})

    def state(self):
        return json.loads(request(self.fixture_url + "/_state")[2])

    def test_images_run_without_root_and_with_readonly_filesystems(self):
        for name in self.containers[1:]:
            data = json.loads(docker("inspect", name).stdout)[0]
            self.assertEqual(data["Config"]["User"], "1654")
            self.assertTrue(data["HostConfig"]["ReadonlyRootfs"])
            self.assertIn("ALL", [x.upper() for x in data["HostConfig"]["CapDrop"]])

    def test_gateway_requires_bearer_and_hides_other_backends(self):
        url = self.urls["read"]
        self.assertEqual(request(url + "/confluence/mcp")[0], 401)
        self.assertEqual(request(url + "/confluence/mcp", headers={"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(request(url + "/gitlab/mcp", headers={"Authorization": "Bearer " + KEY})[0], 404)
        self.assertEqual(json.loads(request(url + "/readyz")[2])["backends"], {"confluence": True})

    def test_gateway_image_rejects_an_unconfigured_key(self):
        result = docker("run", "--rm", "--read-only", "--cap-drop", "ALL", "--ulimit", "core=0", GATEWAY, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MCP_GATEWAY_API_KEY", result.stderr + result.stdout)

    def test_gateway_image_enforces_request_body_limit(self):
        status, _, _ = request(self.urls["read"] + "/confluence/mcp", {"padding": "x" * (1024 * 1024)},
                                {"Authorization": "Bearer " + KEY})
        self.assertEqual(status, 413)

    def test_mcp_lists_tools_and_preserves_confluence_context_path(self):
        client = Mcp(self.urls["read"])
        names = {x["name"] for x in client.rpc("tools/list")["tools"]}
        self.assertTrue({"get_section", "replace_section", "preview_storage", "update_page_auto"}.issubset(names))
        data = value(client.call("current_user"))
        self.assertEqual(data["statuscode"], 200)
        self.assertEqual(self.state()["calls"][-1]["path"], "/wiki/rest/api/user/current")

    def test_service_credentials_are_separate_and_cookies_are_not_retained(self):
        client = Mcp(self.urls["read"])
        client.headers.update({"Cookie": "client-secret=must-not-forward", "X-GitLab-Token": "other-service-secret"})
        client.call("current_user")
        client.call("current_user")
        for call in self.state()["calls"]:
            self.assertEqual(call["authorization"], "Bearer fixture-service-token")
            self.assertIsNone(call["cookie"])

    def test_writes_are_disabled_by_default(self):
        result = Mcp(self.urls["read"]).call("create_page", spaceKey="TEST", title="Blocked", storageBody="<p>Blocked</p>")
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(self.state()["writes"], 0)

    def test_section_edit_preserves_other_content_and_macros(self):
        result = value(Mcp(self.urls["write"]).call("replace_section", id="42", headingText="Target", newStorageFragment="<p>New</p>"))
        self.assertEqual(result["statuscode"], 200)
        body = self.state()["page"]["body"]["storage"]["value"]
        self.assertIn("<p>Keep</p>", body)
        self.assertIn("<p>New</p>", body)
        self.assertIn('ac:name="toc"', body)
        self.assertNotIn("<p>Old</p>", body)

    def test_automatic_version_retry_does_not_duplicate_append(self):
        request(self.fixture_url + "/_reset", {"conflict": True})
        result = value(Mcp(self.urls["write"]).call("append_to_page", id="42", storageFragment="<p>Append once</p>"))
        self.assertEqual(result["statuscode"], 200)
        state = self.state()
        self.assertEqual(state["writes"], 2)
        self.assertEqual(state["page"]["body"]["storage"]["value"].count("Append once"), 1)
        self.assertEqual(state["page"]["version"]["number"], 3)

    def test_replacement_count_mismatch_prevents_write(self):
        result = Mcp(self.urls["write"]).call("find_replace_text", id="42", find="Old", replace="New", expectedOccurrences=2)
        self.assertFalse(value(result)["success"])
        self.assertIn("Expected 2 occurrence", value(result)["body"])
        self.assertEqual(self.state()["writes"], 0)

    def test_confluence_redirect_is_not_followed(self):
        result = value(Mcp(self.urls["redirect"]).call("current_user"))
        self.assertEqual(result["statuscode"], 302)
        self.assertFalse(result["success"])
        self.assertEqual(self.state()["trap"], 0)

    def test_storage_preview_accepts_macros_and_rejects_external_entities(self):
        client = Mcp(self.urls["write"])
        valid = value(client.call("preview_storage", storageFragment='<p>A&nbsp;B</p><ac:structured-macro ac:name="toc"/>'))
        self.assertTrue(valid["valid"])
        invalid = value(client.call("preview_storage", storageFragment='<!DOCTYPE x [<!ENTITY ext SYSTEM "file:///etc/passwd">]><p>&ext;</p>'))
        self.assertFalse(invalid["valid"])
        self.assertEqual(self.state()["writes"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
