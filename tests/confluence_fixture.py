"""Synthetic Confluence REST fixture for isolated container release verification."""
import copy
import http.server
import json
import threading
import urllib.parse

BODY = '<h1>Main</h1><p>Keep</p><h2>Target</h2><p>Old</p><h2>Next</h2><ac:structured-macro ac:name="toc"/>'
STATE = {}
LOCK = threading.Lock()


def reset(conflict=False):
    STATE.clear()
    STATE.update(page={"id": "42", "title": "Fixture", "type": "page", "space": {"key": "TEST"},
                       "version": {"number": 1}, "body": {"storage": {"value": BODY}}},
                 calls=[], writes=0, trap=0, conflict=conflict)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def do_PUT(self):
        self.respond()

    def do_DELETE(self):
        self.respond()

    def respond(self):
        path = urllib.parse.urlsplit(self.path).path
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        with LOCK:
            if path == "/_reset":
                reset(json.loads(raw or b"{}").get("conflict", False))
                return self.reply(200, {"ok": True})
            if path == "/_state":
                return self.reply(200, copy.deepcopy(STATE))
            STATE["calls"].append({"method": self.command, "path": path,
                                    "authorization": self.headers.get("Authorization"), "cookie": self.headers.get("Cookie")})
            if path.startswith("/redirect/"):
                return self.reply(302, {}, {"Location": "http://fixture:8080/trap"})
            if path == "/trap":
                STATE["trap"] += 1
                return self.reply(200, {"unexpected": True})
            if path.endswith("/rest/api/user/current"):
                return self.reply(200, {"username": "fixture-user"}, {"Set-Cookie": "server-session=must-not-be-retained"})
            if path.endswith("/rest/api/content/search"):
                return self.reply(200, {"results": [STATE["page"]], "size": 1})
            if path.endswith("/rest/api/space"):
                return self.reply(200, {"results": [{"key": "TEST", "name": "Fixture"}]})
            if path.endswith("/rest/api/content/42"):
                if self.command == "GET":
                    return self.reply(200, STATE["page"])
                if self.command == "PUT":
                    STATE["writes"] += 1
                    if STATE["conflict"]:
                        STATE["conflict"] = False
                        STATE["page"]["version"]["number"] += 1
                        return self.reply(409, {"message": "Synthetic concurrent edit"})
                    page = json.loads(raw)
                    if page["version"]["number"] != STATE["page"]["version"]["number"] + 1:
                        return self.reply(409, {"message": "Wrong version"})
                    STATE["page"].update(page)
                    return self.reply(200, STATE["page"])
            if path.endswith("/rest/api/content") and self.command == "POST":
                STATE["writes"] += 1
                return self.reply(200, {"id": "99"})
            self.reply(404, {"message": "Unknown fixture route"})

    def reply(self, code, value, headers=None):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for key, val in (headers or {}).items():
            self.send_header(key, val)
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    reset()
    http.server.ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
