"""Bearer-token authentication for the MCP server's http and sse transports.

The MCP server can read and send WhatsApp messages, so when it is served over
HTTP any process that can reach the port could drive it. With
WHATSAPP_MCP_AUTH_TOKEN set, every HTTP request must carry
``Authorization: Bearer <token>``.
"""

import hmac

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.types import ASGIApp, Receive, Scope, Send


class BearerAuthMiddleware:
    """Pure ASGI middleware that rejects requests without the bearer token.

    Pure ASGI (rather than Starlette's BaseHTTPMiddleware) leaves streamed MCP
    responses untouched. Lifespan events pass straight through so the wrapped
    FastMCP app still starts and stops its session manager.
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self._token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or self._authorized(scope):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # Closing before accept makes the server answer the upgrade with 403.
            await send({"type": "websocket.close", "code": 1008})
            return
        # No body: don't tell a caller which part of the credentials was wrong.
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [(b"www-authenticate", b"Bearer"), (b"content-length", b"0")],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    def _authorized(self, scope: Scope) -> bool:
        for name, value in scope.get("headers", ()):
            if name == b"authorization":
                scheme, _, credentials = value.partition(b" ")
                return scheme.lower() == b"bearer" and hmac.compare_digest(credentials.strip(), self._token)
        return False


def build_http_app(server: FastMCP, transport: str, token: str) -> ASGIApp:
    """Return the FastMCP app for transport ("streamable-http" or "sse") behind bearer auth.

    Paths are FastMCP's own: /mcp for streamable-http, /sse and /messages/ for sse.
    """
    app = server.streamable_http_app() if transport == "streamable-http" else server.sse_app()
    return BearerAuthMiddleware(app, token)


async def serve_http_app(app: ASGIApp, host: str, port: int, log_level: str) -> None:
    """Serve app with uvicorn, configured as FastMCP's own run_*_async methods do."""
    config = uvicorn.Config(app, host=host, port=port, log_level=log_level)
    await uvicorn.Server(config).serve()
