"""Bearer-token auth in front of the http and sse transports (WHATSAPP_MCP_AUTH_TOKEN)."""

import types

import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

import http_auth
import main as mcp_main

TOKEN = "s3cret-token-0123456789"
# FastMCP's DNS-rebinding protection only accepts loopback Host headers.
BASE_URL = "http://127.0.0.1:8000"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _client(transport: str) -> TestClient:
    # A fresh server per test: a streamable-http session manager runs only once.
    server = FastMCP("test")
    return TestClient(http_auth.build_http_app(server, transport, TOKEN), base_url=BASE_URL)


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
@pytest.mark.parametrize(
    "authorization",
    [None, "", "Bearer", "Bearer ", "Bearer wrong-token-0123456789", f"Basic {TOKEN}", f"Bearer {TOKEN}x", TOKEN],
)
def test_rejects_missing_or_wrong_token(transport, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}
    path = "/mcp" if transport == "streamable-http" else "/sse"
    with _client(transport) as client:
        response = client.request("POST" if transport == "streamable-http" else "GET", path, headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.content == b""
        # Every path is covered, not just the MCP endpoint.
        assert client.get("/anything", headers=headers).status_code == 401


def test_streamable_http_passes_through_with_token():
    with _client("streamable-http") as client:
        response = client.post("/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {TOKEN}"})
        # A 200 here also proves the wrapped app's lifespan ran: the session
        # manager refuses requests until its task group has started.
        assert response.status_code == 200
        assert '"serverInfo"' in response.text
        # The auth scheme is case-insensitive.
        response = client.post("/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"bearer {TOKEN}"})
        assert response.status_code == 200
        assert client.get("/anything", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 404


def test_sse_passes_through_with_token():
    with _client("sse") as client:
        # Reaches the SSE transport, which rejects the unknown session itself.
        response = client.post("/messages/?session_id=nope", json={}, headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 400
        assert client.post("/messages/?session_id=nope", json={}).status_code == 401


def test_run_server_unchanged_without_token(monkeypatch):
    runs = []
    monkeypatch.setattr(mcp_main.mcp, "run", lambda transport: runs.append(transport))
    monkeypatch.setattr(mcp_main, "anyio", types.SimpleNamespace(run=lambda *args: pytest.fail("custom server used")))

    mcp_main.run_server("streamable-http", None)
    mcp_main.run_server("sse", None)
    # The token is ignored for stdio.
    mcp_main.run_server("stdio", TOKEN)

    assert runs == ["streamable-http", "sse", "stdio"]


def test_run_server_wraps_app_when_token_set(monkeypatch):
    served = []
    monkeypatch.setattr(mcp_main.mcp, "run", lambda transport: pytest.fail("unauthenticated server used"))
    monkeypatch.setattr(mcp_main, "anyio", types.SimpleNamespace(run=lambda *args: served.append(args)))

    mcp_main.run_server("sse", TOKEN)

    ((func, app, host, port, log_level),) = served
    assert func is http_auth.serve_http_app
    assert isinstance(app, http_auth.BearerAuthMiddleware)
    assert (host, port) == (mcp_main.mcp.settings.host, mcp_main.mcp.settings.port)
    assert log_level == mcp_main.mcp.settings.log_level.lower()
