"""The only code that talks to VitalForge: fixed GET paths, one configured profile.

A route is named by an enum member, never by a string from a tool, so there is
no input that turns into a path. The bearer token carries its account's full
rights, which is why the account must be a plain user with "view" on one
profile -- see `ensure_not_admin`.
"""

import enum
import json
import time

import httpx2

from vitalforge_connector.config import Settings

MAX_RESPONSE_BYTES = 5 * 1024 * 1024
ROLE_CHECK_MAX_AGE = 3600.0


class Route(enum.Enum):
    """Service, path under the profile, and the query parameters it may carry."""

    DATA_QUALITY = ("dashboard", "api/data-quality", frozenset({"days"}))
    WEEKLY_REVIEW = ("dashboard", "api/weekly-review", frozenset())
    COMPARISONS = ("dashboard", "api/comparisons", frozenset({"days"}))
    EXPORT_PACKAGE = ("dashboard", "api/export/package", frozenset({"days"}))
    ACTIVITIES = ("dashboard", "api/activities", frozenset({"limit"}))
    STRENGTH_SESSIONS = ("weight", "api/strength-sessions", frozenset({"since", "limit"}))


# Admin-only on the dashboard. Only its status is looked at, never its body.
ROLE_CHECK_PATH = "/api/persons"


class UpstreamError(Exception):
    """A failure in words that are safe to show: no address, body or trace."""


class AdminAccountError(UpstreamError):
    """The connector was given an admin's token, which can read every profile."""


class Upstream:
    def __init__(self, settings: Settings, transports: dict[str, httpx2.AsyncBaseTransport] | None = None) -> None:
        transports = transports or {}
        self._slug = settings.slug
        self._role_checked_at: float | None = None
        self._clients = {
            name: httpx2.AsyncClient(
                base_url=url,
                headers={"Authorization": f"Bearer {settings.token}", "Accept": "application/json"},
                timeout=httpx2.Timeout(15.0, connect=3.0),
                follow_redirects=False,
                trust_env=False,
                transport=transports.get(name),
            )
            for name, url in (("dashboard", settings.dashboard_url), ("weight", settings.weight_url))
        }

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()

    async def ensure_not_admin(self) -> None:
        """Refuse to work with an admin token. Repeated hourly: a role can change later."""
        now = time.monotonic()
        if self._role_checked_at is not None and now - self._role_checked_at < ROLE_CHECK_MAX_AGE:
            return
        dashboard = self._clients["dashboard"]
        try:
            async with dashboard.stream("GET", ROLE_CHECK_PATH) as response:
                status = response.status_code
            # With no accounts at all VitalForge serves everyone, and answers 403
            # here even without a token. Then the 403 above proves nothing.
            async with dashboard.stream("GET", ROLE_CHECK_PATH, headers={"Authorization": ""}) as response:
                sign_in_required = response.status_code == 401
        except httpx2.HTTPError:
            raise UpstreamError("VitalForge can't be reached right now.") from None
        if status == 200:
            raise AdminAccountError("The connector's VitalForge account is an admin. It must be a plain user.")
        if status == 401:
            raise UpstreamError("VitalForge didn't accept the connector's token.")
        if status != 403:
            raise UpstreamError("VitalForge couldn't confirm the connector's account.")
        if not sign_in_required:
            raise UpstreamError("VitalForge has no accounts, so its sign-in is off. Create one first.")
        self._role_checked_at = now

    async def get(self, route: Route, **params: str | int) -> dict:
        service, path, allowed = route.value
        if not set(params) <= allowed:
            raise ValueError("parameter not allowed on this route")
        await self.ensure_not_admin()
        body = bytearray()
        try:
            async with self._clients[service].stream("GET", f"/p/{self._slug}/{path}", params=params) as response:
                status = response.status_code
                if status == 200:
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise UpstreamError("VitalForge returned more data than the connector accepts.")
        except httpx2.TimeoutException:
            raise UpstreamError("VitalForge took too long to answer.") from None
        except httpx2.HTTPError:
            raise UpstreamError("VitalForge can't be reached right now.") from None
        if status == 401:
            raise UpstreamError("VitalForge didn't accept the connector's token.")
        if status == 404:
            raise UpstreamError("The connector's account can't open the configured profile.")
        if status != 200:
            raise UpstreamError("VitalForge couldn't answer this request.")
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise UpstreamError("VitalForge sent an answer the connector can't read.")
        return data
