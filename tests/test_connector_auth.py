"""The connector's front door: who gets in, and what answers without a sign-in."""

import logging
import time

import httpx2
import pytest

from tests.connector_helpers import (
    AUD,
    EMAIL,
    HOST,
    OTHER_KEY,
    KeysEndpoint,
    assertion,
    call,
    connector,
    make_settings,
    rpc,
    tool_list,
)
from vitalforge_connector import access_jwt
from vitalforge_connector.config import ConfigError, load_settings

GOOD_ENV = {
    "CONNECTOR_HOST": HOST, "CONNECTOR_ACCESS_TEAM": "example-team", "CONNECTOR_ACCESS_AUD": AUD,
    "CONNECTOR_ALLOWED_EMAIL": EMAIL,
}


async def test_signed_in_request_reaches_the_test_tool():
    async with connector(make_settings()) as client:
        assert [tool["name"] for tool in await tool_list(client)] == ["connection_check"]
        error, text = await call(client, "connection_check")
    assert not error
    assert text == '{"status":"connected","version":"0.1.0"}'


BAD = {
    "missing": lambda: "",
    "expired": lambda: assertion(exp=int(time.time()) - 120),
    "audience": lambda: assertion(aud=["b" * 64]),
    "issuer": lambda: assertion(iss="https://someone-else.cloudflareaccess.com"),
    "email": lambda: assertion(email="other@example.com"),
    "signature": lambda: assertion(key=OTHER_KEY),
    "service_token": lambda: assertion(common_name="abc.access", sub="", email=None),
    "unknown_key": lambda: assertion(kid="key-2"),
    "malformed": lambda: "not-a-token",
}


@pytest.mark.parametrize("reason", BAD)
async def test_bad_sign_ins_are_refused(reason, caplog):
    caplog.set_level(logging.INFO)
    async with connector(make_settings()) as client:
        response = await rpc(client, "tools/list", token=BAD[reason]())
    assert response.status_code == 403
    assert response.json() == {"error": "forbidden"}
    assert f"reason={reason}" in caplog.text
    # The test's own HTTP client logs URLs; only the connector's lines matter.
    assert "example.com" not in "".join(r.getMessage() for r in caplog.records if r.name.startswith("vitalforge_connector"))


@pytest.mark.parametrize("changes", [
    {"email": None}, {"email": [EMAIL]}, {"exp": None}, {"sub": None}, {"common_name": "x"},
    {"nbf": int(time.time()) + 600},
])
async def test_incomplete_or_odd_claims_are_refused(changes):
    async with connector(make_settings()) as client:
        assert (await rpc(client, "tools/list", token=assertion(**changes))).status_code == 403


async def test_symmetric_and_unsigned_tokens_are_refused():
    import jwt

    from tests.connector_helpers import KID, claims

    forged = [
        jwt.encode(claims(), "x" * 32, algorithm="HS256", headers={"kid": KID}),
        jwt.encode(claims(), None, algorithm="none", headers={"kid": KID}),
    ]
    async with connector(make_settings()) as client:
        for token in forged:
            assert (await rpc(client, "tools/list", token=token)).status_code == 403


async def test_the_access_cookie_is_not_a_sign_in():
    async with connector(make_settings()) as client:
        response = await rpc(client, "tools/list", token="", headers={"Cookie": f"CF_Authorization={assertion()}"})
    assert response.status_code == 403


async def test_two_assertions_are_refused():
    token = assertion().encode()
    async with connector(make_settings()) as client:
        response = await client.post("/mcp", json={}, headers=[
            (b"cf-access-jwt-assertion", token), (b"cf-access-jwt-assertion", token),
        ])
    assert response.status_code == 403


async def test_only_mcp_and_health_answer():
    async with connector(make_settings()) as client:
        headers = {"Cf-Access-Jwt-Assertion": assertion()}
        assert (await client.get("/health")).json() == {"status": "ok", "service": "vitalforge-connector"}
        for path in ("/", "/mcp/", "/docs", "/health/", "/.well-known/oauth-protected-resource", "/p/primary/"):
            assert (await client.get(path, headers=headers)).status_code == 404, path
        for method in ("GET", "DELETE", "PUT"):
            assert (await client.request(method, "/mcp", headers=headers)).status_code == 405, method
            assert (await client.request(method, "/mcp")).status_code == 403, method


async def test_wrong_host_and_foreign_origin_are_refused():
    async with connector(make_settings()) as client:
        assert (await rpc(client, "tools/list", headers={"Host": "evil.example.com"})).status_code == 421
        assert (await rpc(client, "tools/list", headers={"Origin": "https://evil.example.com"})).status_code == 403
        assert (await rpc(client, "tools/list", headers={"Origin": "https://claude.ai"})).status_code == 200


async def test_large_request_is_refused():
    async with connector(make_settings()) as client:
        assert (await rpc(client, "tools/list", {"pad": "x" * 70_000})).status_code == 413


async def test_keys_are_cached_and_unknown_ids_do_not_hammer_cloudflare():
    keys = KeysEndpoint()
    async with connector(make_settings(), keys=keys) as client:
        for _ in range(3):
            assert (await rpc(client, "tools/list")).status_code == 200
        for _ in range(5):
            assert (await rpc(client, "tools/list", token=assertion(kid="nope"))).status_code == 403
    assert keys.calls == 1
    assert keys.urls == ["https://example-team.cloudflareaccess.com/cdn-cgi/access/certs"]


async def test_a_rotated_key_is_picked_up(monkeypatch):
    keys = KeysEndpoint()
    async with connector(make_settings(), keys=keys) as client:
        assert (await rpc(client, "tools/list")).status_code == 200
        keys.kid = "key-2"
        monkeypatch.setattr(access_jwt, "REFETCH_INTERVAL", 0.0)
        assert (await rpc(client, "tools/list", token=assertion(kid="key-2"))).status_code == 200


@pytest.mark.parametrize("age", [None, 0.0])
async def test_no_keys_means_nobody_gets_in(monkeypatch, age):
    """Both with no keys ever fetched and with a cached set that has aged out."""
    keys = KeysEndpoint()
    async with connector(make_settings(), keys=keys) as client:
        if age is not None:
            assert (await rpc(client, "tools/list")).status_code == 200
            monkeypatch.setattr(access_jwt, "KEYS_MAX_AGE", age)
            monkeypatch.setattr(access_jwt, "REFETCH_INTERVAL", 0.0)
        keys.status = 500
        assert (await rpc(client, "tools/list")).status_code == 503


@pytest.mark.parametrize("name", sorted(GOOD_ENV))
@pytest.mark.parametrize("value", ["", "  ", "<placeholder>", "https://bad value/*"])
def test_missing_or_malformed_settings_stop_startup(name, value):
    with pytest.raises(ConfigError, match=name) as caught:
        load_settings({**GOOD_ENV, name: value})
    if value.strip():
        assert value not in str(caught.value)


def test_test_mode_is_the_default_and_ignores_live_settings():
    settings = load_settings({**GOOD_ENV, "CONNECTOR_PROFILE_SLUG": "primary", "CONNECTOR_TOKEN_FILE": "/nonexistent"})
    assert (settings.mode, settings.slug, settings.token) == ("test", "", "")


def test_live_mode_needs_a_profile_and_a_token(tmp_path):
    token = tmp_path / "token"
    env = {**GOOD_ENV, "CONNECTOR_MODE": "live", "CONNECTOR_PROFILE_SLUG": "primary", "CONNECTOR_TOKEN_FILE": str(token)}
    with pytest.raises(ConfigError, match="CONNECTOR_TOKEN_FILE"):
        load_settings(env)
    token.write_text("")
    with pytest.raises(ConfigError, match="CONNECTOR_TOKEN_FILE"):
        load_settings(env)
    token.write_text("t" * 43 + "\n")
    settings = load_settings(env)
    assert settings.token == "t" * 43
    assert "t" * 43 not in repr(settings) and EMAIL not in repr(settings) and "primary" not in repr(settings)
    for slug in ("", "../x", "a/b", "A"):
        with pytest.raises(ConfigError, match="CONNECTOR_PROFILE_SLUG"):
            load_settings({**env, "CONNECTOR_PROFILE_SLUG": slug})


@pytest.mark.parametrize("name,value", [
    ("CONNECTOR_MODE", "open"), ("CONNECTOR_CALLS_PER_DAY", "0"), ("CONNECTOR_CALLS_PER_MINUTE", "lots"),
    ("CONNECTOR_DASHBOARD_URL", "https://example.com/path"),
])
def test_bad_optional_settings_stop_startup(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**GOOD_ENV, name: value})


async def test_test_mode_builds_no_vitalforge_client(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("test mode must not create a VitalForge client")

    monkeypatch.setattr("vitalforge_connector.app.Upstream", fail)
    trap = httpx2.MockTransport(fail)
    async with connector(make_settings(), {"dashboard": trap, "weight": trap}) as client:
        assert not (await call(client, "connection_check"))[0]


async def test_the_official_mcp_client_can_connect():
    """The SDK's own client, over its own handshake, not our hand-written requests."""
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    from tests.connector_helpers import KeysEndpoint as Keys
    from vitalforge_connector.app import build_app

    app = build_app(make_settings(), None, Keys().transport())
    async with app._app.router.lifespan_context(app._app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), headers={"Cf-Access-Jwt-Assertion": assertion()}
        ) as http:
            async with Client(streamable_http_client(f"https://{HOST}/mcp", http_client=http)) as client:
                result = await client.call_tool("connection_check", {})
    assert "connected" in result.content[0].text


async def test_a_failed_key_fetch_is_retried_after_seconds_not_a_minute(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(access_jwt.time, "monotonic", lambda: clock[0])
    keys = KeysEndpoint()
    keys.status = 500
    async with connector(make_settings(), keys=keys) as client:
        assert (await rpc(client, "tools/list")).status_code == 503
        keys.status = 200
        assert (await rpc(client, "tools/list")).status_code == 503  # still backing off
        assert keys.calls == 1
        clock[0] += access_jwt.FAILURE_RETRY_INTERVAL
        assert (await rpc(client, "tools/list")).status_code == 200


async def test_keys_refresh_early_and_old_ones_serve_until_they_expire(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(access_jwt.time, "monotonic", lambda: clock[0])
    keys = KeysEndpoint()
    async with connector(make_settings(), keys=keys) as client:
        assert (await rpc(client, "tools/list")).status_code == 200
        keys.status = 500
        clock[0] += access_jwt.KEYS_REFRESH_AFTER
        assert (await rpc(client, "tools/list")).status_code == 200  # refresh failed, old keys still good
        assert keys.calls == 2
        clock[0] += access_jwt.KEYS_MAX_AGE - access_jwt.KEYS_REFRESH_AFTER
        assert (await rpc(client, "tools/list")).status_code == 503
        keys.status = 200
        clock[0] += access_jwt.FAILURE_RETRY_INTERVAL
        assert (await rpc(client, "tools/list")).status_code == 200
