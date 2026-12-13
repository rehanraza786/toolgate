"""Browser sign-in against a fake OAuth server. Run: python tests/test_oauth.py (or pytest)."""
import json
import os
import stat
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import anyio

os.environ["TOOLGATE_HOME"] = tempfile.mkdtemp()
from mcp.shared._httpx_utils import create_mcp_http_client  # noqa: E402

from toolgate import oauth  # noqa: E402

TOKEN = "tok-1"


class FakeServer(BaseHTTPRequestHandler):
    """A protected MCP endpoint plus the OAuth endpoints it points to."""

    def _json(self, body, code=200):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _route(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        path = urlparse(self.path).path
        if path == "/mcp":
            if self.headers.get("Authorization") == f"Bearer {TOKEN}":
                return self._json({"ok": True})
            self.send_response(401)
            self.send_header("WWW-Authenticate",
                             f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"')
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if path.startswith("/.well-known/oauth-protected-resource"):
            return self._json({"resource": f"{base}/mcp", "authorization_servers": [base]})
        if path.startswith("/.well-known/oauth-authorization-server") or path.startswith("/.well-known/openid"):
            return self._json({"issuer": base, "authorization_endpoint": f"{base}/authorize",
                               "token_endpoint": f"{base}/token", "registration_endpoint": f"{base}/register",
                               "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
                               "grant_types_supported": ["authorization_code", "refresh_token"]})
        if path == "/register":
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            return self._json({**body, "client_id": "c1"}, 201)
        if path == "/authorize":
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            self.server.authorize_calls += 1
            answer = {"error": "access_denied"} if self.server.deny else {"code": "abc", "state": q["state"]}
            self.send_response(302)
            self.send_header("Location", q["redirect_uri"] + "?" + urlencode(answer))
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if path == "/token":
            self.rfile.read(int(self.headers["Content-Length"]))
            return self._json({"access_token": TOKEN, "token_type": "Bearer", "expires_in": 3600,
                               "refresh_token": "r1"})
        self._json({}, 404)

    do_GET = do_POST = _route

    def log_message(self, *args):
        pass


def fake_server(deny=False):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
    srv.authorize_calls, srv.deny = 0, deny
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # the "browser": follow the sign-in URL, which redirects to toolgate's callback
    oauth.webbrowser.open = lambda u: threading.Thread(target=urllib.request.urlopen, args=(u,), daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/mcp"


def test_sign_in_then_reuse_tokens():
    srv, url = fake_server()

    async def request():
        async with create_mcp_http_client(auth=oauth.provider("demo", url)) as client:
            return await client.post(url, json={})

    assert anyio.run(request).status_code == 200
    assert srv.authorize_calls == 1
    saved = oauth.home() / "oauth" / "demo.json"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert json.loads(saved.read_text())["tokens"]["access_token"] == TOKEN

    assert anyio.run(request).status_code == 200  # next start: stored token, no browser
    assert srv.authorize_calls == 1
    srv.shutdown()


def test_cancelled_sign_in_stops_instead_of_reopening_the_browser():
    from toolgate.gateway import Upstream

    srv, url = fake_server(deny=True)

    async def run():
        up = Upstream("denied", {"type": "http", "url": url}, os.getcwd(), lambda u: None)
        with anyio.move_on_after(30) as scope:
            await up.run()  # returns instead of retrying
        return up, scope.cancelled_caught

    up, timed_out = anyio.run(run)
    assert not timed_out
    assert "access_denied" in up.error and srv.authorize_calls == 1
    srv.shutdown()


def test_tokens_forgotten_when_url_changes():
    path = oauth.home() / "oauth" / "moved.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"url": "https://old.example/mcp", "tokens": {"access_token": "x", "token_type": "Bearer"}}))
    store = oauth.FileTokenStorage(path, "https://new.example/mcp")
    assert anyio.run(store.get_tokens) is None


if __name__ == "__main__":
    test_sign_in_then_reuse_tokens()
    test_cancelled_sign_in_stops_instead_of_reopening_the_browser()
    test_tokens_forgotten_when_url_changes()
    print("ok")
