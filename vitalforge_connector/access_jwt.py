"""Verify the Cloudflare Access assertion on every request.

Cloudflare Access is the sign-in, but the connector does not take its word for
it: a request that reaches this process some other way (a tunnel edited to skip
Access, another container on the network) carries no valid assertion and is
refused here.
"""

import asyncio
import logging
import time

import httpx2
import jwt

from vitalforge_connector.config import Settings

logger = logging.getLogger("vitalforge_connector.access")

HEADER = b"cf-access-jwt-assertion"
KEYS_MAX_AGE = 3600.0
# Refresh ahead of expiry, so one failed fetch doesn't leave us without keys.
KEYS_REFRESH_AFTER = 2700.0
FAILURE_RETRY_INTERVAL = 5.0
# An unknown key id triggers a refetch (Cloudflare rotates keys), but no more
# often than this, or forged tokens would make us hammer Cloudflare.
REFETCH_INTERVAL = 60.0
MAX_TOKEN_LENGTH = 8192


class AccessDenied(Exception):
    """The assertion is not acceptable. `reason` is a fixed word, safe to log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class KeysUnavailable(Exception):
    """Cloudflare's public keys could not be fetched, so nothing can be verified."""


class AccessVerifier:
    def __init__(self, settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at: float | None = None
        self._attempted_at: float | None = None
        self._failed = False
        self._lock = asyncio.Lock()

    async def _fetch(self) -> None:
        url = f"{self._settings.issuer}/cdn-cgi/access/certs"
        try:
            async with httpx2.AsyncClient(
                transport=self._transport, timeout=5.0, follow_redirects=False, trust_env=False
            ) as client:
                response = await client.get(url)
            if response.status_code != 200:
                raise KeysUnavailable
            keys = {}
            for item in response.json()["keys"]:
                if item.get("kty") == "RSA" and item.get("kid"):
                    keys[item["kid"]] = jwt.PyJWK(item, algorithm="RS256")
        except (httpx2.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError, AttributeError):
            raise KeysUnavailable from None
        if not keys:
            raise KeysUnavailable
        self._keys, self._fetched_at = keys, time.monotonic()

    async def _key(self, kid: str) -> jwt.PyJWK:
        def age() -> float:
            return float("inf") if self._fetched_at is None else time.monotonic() - self._fetched_at

        # While another request is refreshing, still-valid keys are used without waiting.
        if kid in self._keys and age() < (KEYS_MAX_AGE if self._lock.locked() else min(KEYS_REFRESH_AFTER, KEYS_MAX_AGE)):
            return self._keys[kid]
        async with self._lock:
            wanted = kid not in self._keys or age() >= min(KEYS_REFRESH_AFTER, KEYS_MAX_AGE)
            wait = FAILURE_RETRY_INTERVAL if self._failed else REFETCH_INTERVAL
            now = time.monotonic()
            if wanted and (self._attempted_at is None or now - self._attempted_at >= wait):
                self._attempted_at = now
                try:
                    await self._fetch()
                    self._failed = False
                except KeysUnavailable:
                    self._failed = True
            # Stale keys are never used: past KEYS_MAX_AGE without a good
            # refetch, requests are refused rather than checked against them.
            if age() >= KEYS_MAX_AGE:
                raise KeysUnavailable
            if kid not in self._keys:
                # After a failed fetch we can't tell a new key from a forged one.
                if self._failed:
                    raise KeysUnavailable
                raise AccessDenied("unknown_key")
            return self._keys[kid]

    async def verify(self, headers: list[tuple[bytes, bytes]]) -> None:
        """Return if the request carries one valid assertion for the allowed email; raise otherwise."""
        values = [value for name, value in headers if name.lower() == HEADER]
        if not values:
            raise AccessDenied("missing")
        if len(values) > 1 or len(values[0]) > MAX_TOKEN_LENGTH:
            raise AccessDenied("malformed")
        try:
            token = values[0].decode("ascii")
            header = jwt.get_unverified_header(token)
        except (UnicodeDecodeError, jwt.PyJWTError):
            raise AccessDenied("malformed") from None
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str):
            raise AccessDenied("malformed")
        key = await self._key(kid)
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["RS256"],
                audience=self._settings.audience,
                issuer=self._settings.issuer,
                leeway=30,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError:
            raise AccessDenied("expired") from None
        except jwt.InvalidAudienceError:
            raise AccessDenied("audience") from None
        except jwt.InvalidIssuerError:
            raise AccessDenied("issuer") from None
        except jwt.InvalidSignatureError:
            raise AccessDenied("signature") from None
        except jwt.PyJWTError:
            raise AccessDenied("invalid") from None
        # Access gives service tokens a common_name and an empty subject.
        if "common_name" in claims or not claims.get("sub"):
            raise AccessDenied("service_token")
        email = claims.get("email")
        if not isinstance(email, str) or email.strip().lower() != self._settings.email:
            raise AccessDenied("email")
