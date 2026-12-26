"""Shared pieces for the connector tests: made-up keys, sign-ins and JSON-RPC calls."""

import json
import time
from contextlib import asynccontextmanager

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from vitalforge_connector.app import build_app
from vitalforge_connector.config import Settings

HOST = "connector.example.com"
TEAM = "example-team"
AUD = "a" * 64
EMAIL = "person@example.com"
KID = "key-1"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_settings(**changes) -> Settings:
    values = dict(mode="test", host=HOST, team=TEAM, audience=AUD, email=EMAIL)
    return Settings(**{**values, **changes})


def live_settings(token: str, slug: str = "primary", **changes) -> Settings:
    return make_settings(mode="live", token=token, slug=slug, **changes)


def claims(**changes) -> dict:
    now = int(time.time())
    values = {
        "aud": [AUD], "iss": f"https://{TEAM}.cloudflareaccess.com", "sub": "user-1", "type": "app",
        "email": EMAIL, "iat": now, "nbf": now, "exp": now + 900,
    }
    values.update(changes)
    return {name: value for name, value in values.items() if value is not None}


def assertion(key=SIGNING_KEY, kid=KID, algorithm="RS256", **changes) -> str:
    return jwt.encode(claims(**changes), key, algorithm=algorithm, headers={"kid": kid})


class KeysEndpoint:
    """Cloudflare's public key address, counting how often it is asked."""

    def __init__(self, kid: str = KID) -> None:
        self.kid, self.calls, self.status = kid, 0, 200
        self.urls: list[str] = []

    def transport(self) -> httpx2.MockTransport:
        def handle(request: httpx2.Request) -> httpx2.Response:
            self.calls += 1
            self.urls.append(str(request.url))
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(SIGNING_KEY.public_key()))
            return httpx2.Response(self.status, json={"keys": [{**key, "kid": self.kid, "alg": "RS256"}]})

        return httpx2.MockTransport(handle)


@asynccontextmanager
async def connector(settings: Settings, upstream=None, keys: KeysEndpoint | None = None):
    """The whole connector, started, behind an HTTP client on its public hostname."""
    app = build_app(settings, upstream, (keys or KeysEndpoint()).transport())
    inner = app._app
    async with inner.router.lifespan_context(inner):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url=f"https://{HOST}") as client:
            yield client


async def rpc(client, method: str, params: dict | None = None, token: str | None = None, headers: dict | None = None):
    sent = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
    if token is None:
        token = assertion()
    if token:
        sent["Cf-Access-Jwt-Assertion"] = token
    sent.update(headers or {})
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return await client.post("/mcp", json=body, headers=sent)


async def call(client, name: str, arguments: dict | None = None) -> tuple[bool, str]:
    """(is_error, text) of one tool call."""
    response = await rpc(client, "tools/call", {"name": name, "arguments": arguments or {}})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert "structuredContent" not in result
    return bool(result.get("isError")), result["content"][0]["text"]


async def tool_list(client) -> list[dict]:
    return (await rpc(client, "tools/list")).json()["result"]["tools"]
