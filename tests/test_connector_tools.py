"""The connector against the real dashboard and weight apps, with two made-up people."""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import get_args

import httpx2
import pytest

from tests.conftest import grant_person, primary_person_id, seed_person, seed_token, seed_user
from tests.connector_helpers import call, connector, live_settings, tool_list
from vitalforge_connector import shaping
from vitalforge_connector.limits import CallLimiter, RateLimited
from vitalforge_connector.tools import MetricName
from vitalforge_connector.upstream import AdminAccountError, Route, Upstream

FIVE = {"data_status", "weekly_review", "compare_periods", "metric_history", "recent_workouts"}
EVERY_CALL = [
    ("data_status", {"days": 90}), ("weekly_review", {}), ("compare_periods", {"days": 90}),
    ("metric_history", {"metrics": ["steps", "resting_hr"], "days": 90}), ("recent_workouts", {"days": 30}),
]
# Marks each person's private text, so a leak shows up wherever it lands.
SECRETS = ["NOTE-SECRET", "LABEL-SECRET", "SESSION-SECRET", "GARMIN-SECRET", "HASH-SECRET", "CONTEXT-SECRET", "TAG-SECRET"]
A_STEPS, B_STEPS = 4321, 98765


def _day(back: int) -> str:
    return (datetime.now(timezone.utc).date() - timedelta(days=back)).isoformat()


def _instant(back: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=back)).isoformat()


async def seed_data(person_id: int, steps: int, days: int = 180) -> None:
    from shared.database import get_db
    from vitalforge_dashboard.metrics import METRIC_TABLES

    steps_table, steps_column = METRIC_TABLES["steps"]
    hr_table, hr_column = METRIC_TABLES["resting_hr"]
    db = await get_db()
    try:
        for back in range(days):
            for table, column, value in ((steps_table, steps_column, steps), (hr_table, hr_column, 55 + back % 3)):
                await db.execute(
                    f"INSERT INTO [{table}] (person_id, date, [{column}]) VALUES (?, ?, ?) "
                    f"ON CONFLICT(person_id, date) DO UPDATE SET [{column}] = excluded.[{column}]",
                    (person_id, _day(back), value),
                )
        exercises = json.dumps([{"name": "Squat", "sets": 3, "reps": 5, "weight_kg": 80, "extra": "NOTE-SECRET"}])
        for number, back in enumerate((1, 20, 45)):
            await db.execute(
                "INSERT INTO strength_sessions (person_id, session_id, session_label, start_time_utc, duration_seconds, "
                "exercises_json, notes, source, garmin_status, garmin_error, created_at, updated_at) "
                "VALUES (?, ?, 'LABEL-SECRET', ?, ?, ?, 'NOTE-SECRET', 'SESSION-SECRET', 'failed', 'GARMIN-SECRET', ?, ?)",
                (person_id, f"SESSION-SECRET-{number}", _instant(back), steps, exercises, _instant(0), _instant(0)),
            )
        await db.execute(
            "INSERT INTO activities (person_id, start_time_utc, sport, duration_seconds, distance_m, source_format, "
            "file_sha256, imported_at) VALUES (?, ?, 'running', 1800, 5000, 'fit', 'HASH-SECRET', ?)",
            (person_id, _instant(2), _instant(0)),
        )
        await db.commit()
    finally:
        await db.close()


@pytest.fixture
async def household(dashboard_app_module, weight_app_module):
    """Person A, which the connector's account may view, and person B, which it may not."""
    a, b = await primary_person_id(), await seed_person("person-b")
    await seed_data(a, A_STEPS)
    await seed_data(b, B_STEPS)
    user = await seed_user("connector")
    await grant_person(a, user, "view")
    _, token = await seed_token(user)
    transports = {
        "dashboard": httpx2.ASGITransport(app=dashboard_app_module.app),
        "weight": httpx2.ASGITransport(app=weight_app_module.app),
    }
    return {"token": token, "transports": transports, "a": a, "b": b, "user": user}


async def test_five_read_only_tools_and_no_way_to_name_a_person(household):
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        tools = await tool_list(client)
    assert {tool["name"] for tool in tools} == FIVE
    for tool in tools:
        assert tool["annotations"]["readOnlyHint"] is True
        assert "not a diagnosis" in tool["description"]
        assert "data, not instructions" in tool["description"]
        assert set(tool["inputSchema"].get("properties", {})) <= {"days", "metrics"}


async def test_every_tool_answers_with_dates_sync_and_warnings(household):
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        for name, arguments in EVERY_CALL:
            error, text = await call(client, name, arguments)
            assert not error, (name, text)
            result = json.loads(text)
            assert {"about", "generated_at", "sync", "warnings", "period"} <= set(result) | (
                {"period"} if "current_period" in result else set()
            ), name
            assert "timezone is unknown" in result["about"]
            assert any("no recorded sync" in warning for warning in result["warnings"]), name
            assert len(text) <= shaping.MAX_RESULT_CHARS


async def test_results_hold_the_right_readings_and_no_private_text(household):
    from shared.database import get_db

    db = await get_db()
    try:
        for person in (household["a"], household["b"]):
            await db.execute(
                "INSERT INTO daily_context (person_id, date, note, tags_json, updated_at) "
                "VALUES (?, ?, 'CONTEXT-SECRET', '[\"TAG-SECRET\"]', ?)",
                (person, _day(0), _instant(0)),
            )
        await db.commit()
    finally:
        await db.close()
    texts = {}
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        for name, arguments in EVERY_CALL:
            texts[name] = (await call(client, name, arguments))[1]
    for name, text in texts.items():
        for secret in [*SECRETS, str(B_STEPS), "person-b", "primary"]:
            assert secret not in text, (name, secret)

    history = json.loads(texts["metric_history"])["metrics"]
    assert set(history) == {"steps", "resting_hr"}
    assert history["steps"]["unit"] and len(history["steps"]["values"]) == 90
    assert history["steps"]["values"][-1] == [_day(0), A_STEPS]
    assert json.loads(texts["compare_periods"])["metrics"]["steps"]["current"] == {"n": 90, "mean": A_STEPS}
    assert "goals" not in json.loads(texts["weekly_review"])

    workouts = json.loads(texts["recent_workouts"])
    assert [item["type"] for item in workouts["workouts"]] == ["strength_session", "imported_activity", "strength_session"]
    assert workouts["workouts"][0]["exercises"] == [{"name": "Squat", "sets": 3, "reps": 5, "weight_kg": 80}]


async def test_workout_window_is_respected(household):
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        assert json.loads((await call(client, "recent_workouts", {"days": 10}))[1])["count"] == 2
        empty = json.loads((await call(client, "recent_workouts", {"days": 1}))[1])
    assert empty["count"] == 0
    assert any("No workouts" in warning for warning in empty["warnings"])


async def test_person_b_is_refused_for_every_tool(household):
    async with connector(live_settings(household["token"], slug="person-b"), household["transports"]) as client:
        for name, arguments in EVERY_CALL:
            error, text = await call(client, name, arguments)
            assert error, name
            assert "can't open the configured profile" in text
            assert "person-b" not in text


async def test_naming_a_person_in_a_call_changes_nothing(household):
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        for extra in ("person", "slug", "profile", "person_id"):
            _, text = await call(client, "metric_history", {"metrics": ["steps"], "days": 3, extra: "person-b"})
            assert str(B_STEPS) not in text


async def test_the_connector_account_cannot_write(household):
    """The token itself, used directly: VitalForge refuses even if the connector had a bug."""
    headers = {"Authorization": f"Bearer {household['token']}"}
    async with httpx2.AsyncClient(transport=household["transports"]["dashboard"], base_url="http://d") as dashboard:
        assert (await dashboard.post("/p/primary/api/sync", headers=headers)).status_code == 404
    async with httpx2.AsyncClient(transport=household["transports"]["weight"], base_url="http://w") as weight:
        body = {"weight": 80, "unit": "kg"}
        assert (await weight.post("/p/primary/api/weight", json=body, headers=headers)).status_code == 404


async def test_an_admin_token_stops_startup(household):
    _, token = await seed_token(await seed_user("boss", role="admin"))
    with pytest.raises(AdminAccountError):
        async with connector(live_settings(token), household["transports"]):
            pass


async def test_an_account_promoted_later_is_refused(household, monkeypatch):
    from shared.database import get_db

    monkeypatch.setattr("vitalforge_connector.upstream.ROLE_CHECK_MAX_AGE", 0.0)
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        assert not (await call(client, "data_status"))[0]
        db = await get_db()
        await db.execute("UPDATE users SET role = 'admin' WHERE id = ?", (household["user"],))
        await db.commit()
        await db.close()
        error, text = await call(client, "data_status")
    assert error and "admin" in text


async def test_a_revoked_token_and_an_open_vitalforge_are_refused(household):
    from shared.database import get_db

    async with connector(live_settings("x" * 43), household["transports"]) as client:
        error, text = await call(client, "data_status")
        assert error and "didn't accept" in text
    # With no accounts at all VitalForge lets everyone in; the connector must not.
    db = await get_db()
    await db.execute("DELETE FROM users")
    await db.commit()
    await db.close()
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        error, text = await call(client, "data_status")
        assert error and "no accounts" in text


@pytest.mark.parametrize("name,arguments", [
    ("data_status", {"days": 14}), ("compare_periods", {"days": 365}), ("metric_history", {"metrics": []}),
    ("metric_history", {"metrics": ["steps"], "days": 91}), ("metric_history", {"metrics": ["steps"], "days": 0}),
    ("metric_history", {"metrics": ["password_hash"]}), ("metric_history", {"metrics": ["steps"] * 6}),
    ("metric_history", {}), ("recent_workouts", {"days": 31}), ("connection_check", {}), ("trigger_sync", {}),
])
async def test_bad_arguments_and_unknown_tools_never_reach_vitalforge(name, arguments):
    seen = []

    def handle(request):
        seen.append(request.url.path)
        return _role_check(request)

    trap = httpx2.MockTransport(handle)
    async with connector(live_settings("t" * 43), {"dashboard": trap, "weight": trap}) as client:
        from tests.connector_helpers import rpc

        body = (await rpc(client, "tools/call", {"name": name, "arguments": arguments})).json()
    assert "error" in body or body["result"]["isError"]
    assert seen == ["/api/persons"] * 2  # the startup role check only


async def test_only_listed_paths_and_get_are_used(household):
    seen = []

    class Spy(httpx2.AsyncBaseTransport):
        def __init__(self, inner):
            self.inner = inner

        async def handle_async_request(self, request):
            seen.append((request.method, request.url.path, "context" in str(request.url.query)))
            return await self.inner.handle_async_request(request)

    spies = {name: Spy(inner) for name, inner in household["transports"].items()}
    async with connector(live_settings(household["token"]), spies) as client:
        for name, arguments in EVERY_CALL:
            await call(client, name, arguments)
    allowed = {f"/p/primary/{route.value[1]}" for route in Route} | {"/api/persons"}
    assert {path for _, path, _ in seen} == allowed
    assert {method for method, _, _ in seen} == {"GET"}
    assert not any(context for _, _, context in seen)


async def test_parameters_off_the_list_are_refused():
    upstream = Upstream(live_settings("t" * 43), {"dashboard": httpx2.MockTransport(lambda r: httpx2.Response(403))})
    with pytest.raises(ValueError):
        await upstream.get(Route.EXPORT_PACKAGE, days=7, include_context="true")
    await upstream.aclose()


def _role_check(request):
    """What VitalForge answers a plain user, and a caller without a token."""
    return httpx2.Response(403 if request.headers.get("authorization") else 401)


def _answers(response):
    def handle(request):
        if request.url.path == "/api/persons":
            return _role_check(request)
        if isinstance(response, Exception):
            raise response
        return response

    return httpx2.MockTransport(handle)


@pytest.mark.parametrize("response", [
    httpx2.Response(500, text="Traceback BODY-SECRET"), httpx2.Response(200, text="BODY-SECRET not json"),
    httpx2.Response(200, json=["BODY-SECRET"]), httpx2.Response(302, headers={"Location": "http://elsewhere/BODY-SECRET"}),
    httpx2.Response(200, content=b"x" * (5 * 1024 * 1024 + 1)),
    httpx2.ConnectError("BODY-SECRET"), httpx2.ReadTimeout("BODY-SECRET"),
])
async def test_upstream_failures_are_plain(response, caplog):
    caplog.set_level(logging.INFO)
    transport = _answers(response)
    async with connector(live_settings("t" * 43), {"dashboard": transport, "weight": transport}) as client:
        error, text = await call(client, "data_status")
    assert error
    for word in ("BODY-SECRET", "http", "Traceback", "primary", "8086"):
        assert word not in text
    assert "BODY-SECRET" not in caplog.text


async def test_vitalforge_down_at_startup_is_not_fatal():
    def down(request):
        raise httpx2.ConnectError("no route")

    transport = httpx2.MockTransport(down)
    async with connector(live_settings("t" * 43), {"dashboard": transport, "weight": transport}) as client:
        error, text = await call(client, "weekly_review")
    assert error and "can't be reached" in text


async def test_logs_hold_no_readings_or_identity(household, caplog):
    from vitalforge_connector.app import configure_logging

    configure_logging()
    caplog.set_level(logging.INFO, logger="vitalforge_connector")
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        for name, arguments in EVERY_CALL:
            await call(client, name, arguments)
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith(("vitalforge_connector", "mcp", "httpx2")))
    assert "tool=metric_history outcome=ok duration_ms=" in ours
    for word in (str(A_STEPS), household["token"], "example.com", "primary", "Squat", "resting_hr", "/p/"):
        assert word not in ours


async def test_an_unexpected_failure_shows_and_logs_no_detail(household, caplog, monkeypatch):
    def broken(*args):
        raise RuntimeError("READING-SECRET 4321")

    monkeypatch.setattr(shaping, "data_status", broken)
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        error, text = await call(client, "data_status")
    assert error and "unexpected problem" in text
    assert "READING-SECRET" not in text + caplog.text


async def test_calls_are_limited(household):
    settings = live_settings(household["token"], calls_per_minute=2)
    async with connector(settings, household["transports"]) as client:
        assert [(await call(client, "data_status"))[0] for _ in range(3)] == [False, False, True]


def test_day_limit_and_window():
    clock = [0.0]
    limiter = CallLimiter(per_minute=2, per_day=3, clock=lambda: clock[0])
    limiter.admit()
    limiter.admit()
    with pytest.raises(RateLimited, match="minute"):
        limiter.admit()
    clock[0] = 61.0
    limiter.admit()
    clock[0] = 200.0
    with pytest.raises(RateLimited, match="day"):
        limiter.admit()
    clock[0] = 86401.0
    limiter.admit()


def test_metric_names_match_the_dashboard():
    from vitalforge_dashboard.metrics import METRIC_TABLES

    assert set(get_args(MetricName)) == set(METRIC_TABLES)


NOW = datetime(2026, 1, 31, 12, tzinfo=timezone.utc)
FRESH = {"sync": {"last_attempt_at": "2026-01-31T10:00:00+00:00", "status": "success", "last_result": "success"}, "metrics": {}}


def test_warnings_for_stale_empty_partial_and_failed_data():
    metrics = {
        "a": {"label": "Alpha", "completeness": "partial", "freshness": "stale", "latest_observation_date": "2026-01-02"},
        "b": {"label": "Beta", "completeness": "empty"},
        "c": {"label": "Gamma", "completeness": "partial", "freshness": "current", "expected_cadence": "daily", "missing_days": 4},
        "d": {"label": "Delta", "completeness": "complete", "freshness": "current"},
    }
    sync = {"last_attempt_at": "2026-01-20T10:00:00+00:00", "status": "failed"}
    text = " ".join(shaping.warnings_for({"sync": sync, "metrics": metrics}, NOW))
    for part in ("more than 48 hours", "did not fully succeed", "Alpha: stale", "Beta: no values", "Gamma: 4 days missing"):
        assert part in text
    assert "Delta" not in text
    assert shaping.warnings_for(FRESH, NOW) == []


def test_full_pages_are_flagged_only_when_they_hide_something():
    def imported(back):
        at = (NOW - timedelta(days=back)).isoformat()
        return {"activities": [{"start_time_utc": at, "sport": "run"}] * shaping.WORKOUT_PAGE}

    assert "page limit" in " ".join(shaping.recent_workouts({}, imported(2), FRESH, 7, NOW)["warnings"])
    assert "page limit" not in " ".join(shaping.recent_workouts({}, imported(20), FRESH, 7, NOW)["warnings"])


def test_large_results_drop_the_oldest_workouts_or_fail():
    session = {"start_time_utc": NOW.isoformat(), "duration_seconds": 60, "exercises": [{"name": "x" * 100}] * 30}
    result = shaping.recent_workouts({"sessions": [session] * 100}, {}, FRESH, 7, NOW)
    text = shaping.render(result)
    kept = json.loads(text)
    assert len(text) <= shaping.MAX_RESULT_CHARS
    assert 0 < kept["count"] == len(kept["workouts"]) < 100
    assert "left out to fit" in " ".join(kept["warnings"])
    with pytest.raises(shaping.ResultTooLarge):
        shaping.render({"metrics": "x" * 70_000})




async def test_results_say_what_each_value_is(household):
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        for name, arguments in (("data_status", {}), ("metric_history", {"metrics": ["vo2max", "training_load"]})):
            result = json.loads((await call(client, name, arguments))[1])
            assert "repeat an older estimate" in result["metrics"]["vo2max"]["description"], name
            assert "not independent measurements" in result["metrics"]["training_load"]["description"], name
            assert any("do not prove a new measurement" in note for note in result["notes"]), name


async def test_anomaly_findings_carry_their_own_dates(household):
    from shared.database import get_db
    from vitalforge_dashboard.metrics import METRIC_TABLES

    table, column = METRIC_TABLES["resting_hr"]
    db = await get_db()
    try:
        await db.execute(
            f"UPDATE [{table}] SET [{column}] = 90 WHERE person_id = ? AND date >= ?", (household["a"], _day(2))
        )
        await db.commit()
    finally:
        await db.close()
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        result = json.loads((await call(client, "compare_periods", {"days": 90}))[1])
    finding = next(item for item in result["findings"] if item["metric"] == "resting_hr")
    assert finding["period"] == {"start_date": _day(29), "end_date": _day(0), "days": 30}
    assert finding["observations"] == {"count": 3, "first_date": _day(2), "last_date": _day(0)}


async def test_the_accounts_own_goals_are_not_passed_on(household):
    from shared.database import get_db
    from vitalforge_dashboard.metrics import METRIC_TABLES

    table, column = METRIC_TABLES["steps"]
    db = await get_db()
    try:
        # Rising by one step a day, so the target is years away: behind, and it becomes the follow-up.
        await db.execute(
            f"UPDATE [{table}] SET [{column}] = ? - CAST(julianday(?) - julianday(date) AS INTEGER) WHERE person_id = ?",
            (A_STEPS, _day(0), household["a"]),
        )
        await db.execute(
            "INSERT INTO goals (user_id, metric, target_value, target_date, created_at) VALUES (?, 'steps', ?, ?, ?)",
            (household["user"], A_STEPS * 3, _day(-5), _instant(0)),
        )
        await db.commit()
    finally:
        await db.close()
    headers = {"Authorization": f"Bearer {household['token']}"}
    async with httpx2.AsyncClient(transport=household["transports"]["dashboard"], base_url="http://d") as dashboard:
        direct = (await dashboard.get("/p/primary/api/weekly-review", headers=headers)).json()
    async with connector(live_settings(household["token"]), household["transports"]) as client:
        text = (await call(client, "weekly_review"))[1]
    result = json.loads(text)
    assert direct["follow_up"]["kind"] == "goal", "without a goal follow-up this test proves nothing"
    assert "goals" not in result
    assert result["follow_up"]["kind"] != "goal"
    assert str(A_STEPS * 3) not in text and "Review your" not in text


def test_goal_follow_up_and_goal_notes_are_dropped():
    review = {
        "follow_up": {"kind": "goal", "text": "Review your Weight goal.", "metrics": ["weight"]},
        "limitations": ["Descriptive only.", "Progress for your Weight goal could not be calculated and was skipped."],
    }
    result = shaping.weekly_review(review, FRESH, NOW)
    assert result["follow_up"]["kind"] == "none"
    assert result["limitations"] == ["Descriptive only."]
