"""ASGI entry point: `uvicorn --factory vitalforge_connector.app:create_app`.

One public path, /mcp, behind the Access check. /health is for the container's
own health check; the tunnel config never forwards it.
"""

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import httpx2
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from vitalforge_connector.access_jwt import AccessDenied, AccessVerifier, KeysUnavailable
from vitalforge_connector.config import Settings, load_settings
from vitalforge_connector.tools import build_server
from vitalforge_connector.upstream import AdminAccountError, Upstream, UpstreamError

logger = logging.getLogger("vitalforge_connector")

MCP_PATH = "/mcp"
MAX_REQUEST_BYTES = 64 * 1024


class AccessGate:
    """Refuse everything that isn't a signed-in POST to /mcp before the MCP code sees it."""

    def __init__(self, app: ASGIApp, verifier: AccessVerifier) -> None:
        self._app = app
        self._verifier = verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":
            return
        if scope["path"] == "/health" and scope["method"] == "GET":
            response = JSONResponse({"status": "ok", "service": "vitalforge-connector"})
        elif scope["path"] != MCP_PATH:
            response = JSONResponse({"error": "not found"}, status_code=404)
        else:
            response = await self._refusal(scope)
            if response is None:
                await self._app(scope, receive, send)
                return
        await response(scope, receive, send)

    async def _refusal(self, scope: Scope) -> JSONResponse | None:
        try:
            await self._verifier.verify(scope["headers"])
        except AccessDenied as error:
            logger.warning("access refused reason=%s", error.reason)
            return JSONResponse({"error": "forbidden"}, status_code=403)
        except KeysUnavailable:
            logger.error("access refused reason=keys_unavailable")
            return JSONResponse({"error": "sign-in can't be checked right now"}, status_code=503)
        if scope["method"] != "POST":
            # Stateless: there is no session to stream from or delete.
            return JSONResponse({"error": "method not allowed"}, status_code=405, headers={"Allow": "POST"})
        return None


def configure_logging() -> None:
    """Our own lines only. The libraries log request URLs, which contain the profile."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logger.setLevel(logging.INFO)
    # The SDK logs crashes with a trace; it never logs successful results.
    for name in ("httpx2", "httpcore2", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)


def build_app(
    settings: Settings,
    upstream_transports: dict[str, httpx2.AsyncBaseTransport] | None = None,
    keys_transport: httpx2.AsyncBaseTransport | None = None,
) -> ASGIApp:
    upstream = Upstream(settings, upstream_transports) if settings.mode == "live" else None
    server = build_server(settings, upstream)
    app: Starlette = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,
        max_request_body_size=MAX_REQUEST_BYTES,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[settings.host],
            allowed_origins=["https://claude.ai", "https://claude.com"],
        ),
    )
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(started: Starlette) -> AsyncIterator[Mapping[str, object] | None]:
        logger.info("starting mode=%s", settings.mode)
        try:
            if upstream is not None:
                try:
                    await upstream.ensure_not_admin()
                except AdminAccountError:
                    raise
                except UpstreamError as error:
                    # VitalForge may still be starting. Every call repeats the check.
                    logger.warning("VitalForge check postponed: %s", error)
            async with inner(started) as state:
                yield state
        finally:
            if upstream is not None:
                await upstream.aclose()

    app.router.lifespan_context = lifespan
    return AccessGate(app, AccessVerifier(settings, keys_transport))


def create_app() -> ASGIApp:
    configure_logging()
    return build_app(load_settings())
