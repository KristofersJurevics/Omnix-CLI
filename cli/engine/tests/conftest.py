"""Loopback-only HTTP fixture for the real Omnix integration client."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from omnix_cli.core.state_manager import StateManager
from omnix_cli.integrations.omnix_auth import API_PREFIX, OmnixApi


@dataclass
class OmnixHttpFixture:
    workspace: Path
    api_url: str
    requests: list[tuple[str, str]]
    authenticated: list[bool]
    client: Callable[[], OmnixApi]


@pytest.fixture
def omnix_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[OmnixHttpFixture]:
    """Use a free loopback port and memory-only credentials, never the OS keyring."""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")
    workspace = tmp_path / "workspace"
    manager = StateManager(workspace)
    manager.init_project(project_name="Fixture project")
    project_id = manager.ensure_project_id()
    access_token = "synthetic-fixture-access"
    requests: list[tuple[str, str]] = []
    authenticated: list[bool] = []
    clients: list[OmnixApi] = []

    class Store:
        def read(self, requested_project_id: str):
            if requested_project_id != project_id:
                return None
            return {
                "device_id": "fixture-device",
                "access_token": access_token,
                "refresh_token": "synthetic-fixture-refresh",
                "access_expires_at": time.time() + 3600,
            }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append((self.command, self.path))
            authorized = self.headers.get("Authorization") == f"Bearer {access_token}"
            authenticated.append(authorized)
            if not authorized:
                status, body = 401, {"detail": "unauthorized"}
            elif self.path != API_PREFIX + "/github/issues?state=all":
                status, body = 404, {"detail": "unknown fixture route"}
            else:
                status, body = 200, [{
                    "id": "11111111-1111-4111-8111-111111111111",
                    "state": "open",
                    "repository_full_name": "example/repo",
                    "issue_number": 14,
                    "title": "Fixture issue",
                    "html_url": "https://github.com/example/repo/issues/14",
                    "links": [],
                }]
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            # Keep request details and credentials out of pytest output.
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    api_url = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)

    def client() -> OmnixApi:
        api = OmnixApi(project_id, store=Store(), api_url=api_url)
        clients.append(api)
        return api

    thread.start()
    try:
        yield OmnixHttpFixture(workspace, api_url, requests, authenticated, client)
    finally:
        for api in clients:
            api.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive(), "Loopback fixture did not stop"
