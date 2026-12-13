"""Browser sign-in for remote MCP servers that use OAuth. Tokens are kept per server in ~/.toolgate/oauth."""
from __future__ import annotations

import json
import logging
import os
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import anyio
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from .config import Unresolved, home

log = logging.getLogger("toolgate")

# A fixed port, because servers keep the redirect URI they registered for toolgate.
CALLBACK_PORT = 33418
SIGN_IN_TIMEOUT = 300


class FileTokenStorage:
    """One JSON file per server, readable only by you. Forgotten when the server's URL changes."""

    def __init__(self, path: Path, url: str):
        self.path, self.url = path, url

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}
        return data if data.get("url") == self.url else {}

    def _save(self, key: str, value) -> None:
        data = self._load() or {"url": self.url}
        data[key] = value.model_dump(mode="json", exclude_none=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)

    async def get_tokens(self) -> OAuthToken | None:
        d = self._load().get("tokens")
        return OAuthToken.model_validate(d) if d else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._save("tokens", tokens)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        d = self._load().get("client")
        return OAuthClientInformationFull.model_validate(d) if d else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._save("client", client_info)


class _Callback(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if urlparse(self.path).path != "/callback" or not ({"code", "error"} & q.keys()):
            self.send_response(404)
            self.end_headers()
            return
        self.server.got.update(q)
        ok = "code" in q
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Signed in. You can close this tab." if ok else b"Sign-in failed. You can close this tab.")

    def log_message(self, *args):  # keep the browser's request out of the MCP log
        pass


def listen(port: int = CALLBACK_PORT) -> HTTPServer:
    """Start listening for the redirect. Done before the browser opens, so it can't arrive first."""
    try:
        httpd = HTTPServer(("127.0.0.1", port), _Callback)
    except OSError as e:
        raise Unresolved(f"sign-in needs port {port} on this computer, which is in use ({e})") from e
    httpd.got, httpd.timeout = {}, 1
    return httpd


def wait_for_redirect(httpd: HTTPServer, timeout: float = SIGN_IN_TIMEOUT) -> AuthorizationCodeResult:
    """Wait for the browser to come back to /callback and return the code and state it carries."""
    got, end = httpd.got, time.monotonic() + timeout
    with httpd:
        while not got and time.monotonic() < end:
            httpd.handle_request()
    if "code" not in got:
        reason = got.get("error_description") or got.get("error") or "timed out"
        raise Unresolved(f"sign-in did not finish ({reason}); restart toolgate to try again")
    return AuthorizationCodeResult(code=got["code"], state=got.get("state"))


def provider(name: str, url: str) -> OAuthClientProvider:
    """OAuth for one remote server. It only starts a sign-in when the server answers 401."""

    pending: list[HTTPServer] = []

    async def open_browser(auth_url: str) -> None:
        pending.append(listen())
        log.info("%s: sign in at %s", name, auth_url)
        webbrowser.open(auth_url)

    async def callback() -> AuthorizationCodeResult:
        return await anyio.to_thread.run_sync(wait_for_redirect, pending.pop())

    return OAuthClientProvider(
        server_url=url,
        client_metadata=OAuthClientMetadata(
            client_name="toolgate",
            redirect_uris=[f"http://127.0.0.1:{CALLBACK_PORT}/callback"],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=FileTokenStorage(home() / "oauth" / f"{name}.json", url),
        redirect_handler=open_browser,
        callback_handler=callback,
    )
