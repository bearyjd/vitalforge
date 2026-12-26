"""Regression guard for the 2026-08-22 garminconnect 0.2.38 -> 0.3.11 upgrade.

That bump (commit 49fa674, for add_body_composition) silently broke
`shared.garmin_client.authenticate()`: the new garminconnect dropped its
`garth` dependency entirely (no `.garth` attribute, different token file
format), but `authenticate()` still called `.garth.dump(...)`. Every other
test in this suite monkeypatches `authenticate`/`garmin_client._client` to a
`FakeGarminClient` (see conftest.py) that never touches the real
`garminconnect` package, so nothing here would have caught an API mismatch
like that. These tests import the REAL `garminconnect.Garmin` class (no
network I/O -- `Garmin()` construction and `inspect.signature` are both
local) specifically to catch a future version bump that changes this shape
again.
"""

import inspect
from importlib.metadata import version

import pytest
from garminconnect import Garmin
from garminconnect.client import token_file_path

# These deliberately contain no Garmin-issued values.  The native client only
# requires non-empty values to exercise dump/load; using fixed synthetic data
# lets this module prove the token-store contract without credentials, network
# I/O, or reading the deployment's .garth directory.
_SYNTHETIC_DI_TOKEN = "test-access-token"
_SYNTHETIC_DI_REFRESH_TOKEN = "test-refresh-token"


def test_installed_garminconnect_version_matches_tokenstore_contract():
    """The token-store assertions below are deliberately pinned to 0.3.23.

    A dependency upgrade must explicitly re-validate this contract instead of
    silently inheriting assertions written for an older client. Re-validated
    for 0.3.16 -> 0.3.17 by comparing the upstream release sources: dump/load and
    token_file_path are unchanged, and native token-store resume is preserved.
    The login path adds a diagnostic hint when only legacy garth token files
    exist; it does not adopt those files or change the native token format.
    Re-validated for 0.3.17 -> 0.3.20: the token-store tests below (dump/load
    round trip, directory -> garmin_tokens.json, resume without credentials)
    pass unchanged on the installed 0.3.20. 0.3.19 split ``garminconnect.client``
    into a package, but ``token_file_path`` and ``Client`` stay importable from it.
    Re-validated for 0.3.20 -> 0.3.23 by comparing the installed sources: the
    file name, format and 0600 mode are unchanged. dump() now sets the directory
    to 0700 only if it created it or it holds nothing but token files, which a
    generation directory does (and _ensure_token_dir sets 0700 itself). After a
    401, a refused token refresh now raises an authentication error instead of
    being swallowed; see test_refused_refresh_after_401_is_an_auth_failure.
    """
    assert version("garminconnect") == "0.3.23"


def test_garmin_constructor_accepts_email_and_password():
    """authenticate() calls Garmin(email=..., password=...)."""
    sig = inspect.signature(Garmin.__init__)
    assert "email" in sig.parameters
    assert "password" in sig.parameters


def test_garmin_login_accepts_tokenstore_kwarg():
    """authenticate() calls client.login(tokenstore=path)."""
    sig = inspect.signature(Garmin.login)
    assert "tokenstore" in sig.parameters


def test_garmin_client_has_no_garth_attribute():
    """authenticate() must not depend on `.garth` -- that's the garth-era API
    this version of garminconnect no longer has. If this starts failing
    because garminconnect brought `.garth` back, that's fine; it means
    verify the rest of authenticate() still matches before relying on it
    again."""
    client = Garmin(email="test@example.com", password="x")
    assert not hasattr(client, "garth")


def test_directory_tokenstore_uses_garmin_tokens_json(tmp_path):
    """garminconnect (0.3.11 through 0.3.23) maps a directory to one fixed token filename.

    Phase 3 must give each linked person a distinct directory, rather than
    inventing a filename or sharing the deployment-wide legacy directory.
    """
    assert token_file_path(str(tmp_path)) == tmp_path / "garmin_tokens.json"


def test_json_tokenstore_path_is_used_as_is(tmp_path):
    """An explicit JSON path does not gain a second filename suffix."""
    explicit_path = tmp_path / "person-token.json"
    assert token_file_path(str(explicit_path)) == explicit_path


def test_native_client_restores_synthetic_tokens_from_directory(tmp_path):
    """The installed client can round-trip its token store locally.

    This exercises garminconnect's real dump/load implementation, including
    its directory-to-``garmin_tokens.json`` mapping.  The temporary file has
    only inert test strings and is never read from the real ``.garth`` cache.
    """
    writer = Garmin()
    writer.client.di_token = _SYNTHETIC_DI_TOKEN
    writer.client.di_refresh_token = _SYNTHETIC_DI_REFRESH_TOKEN
    writer.client.dump(str(tmp_path))

    assert list(tmp_path.iterdir()) == [tmp_path / "garmin_tokens.json"]

    restored = Garmin()
    restored.client.load(str(tmp_path))

    assert restored.client.di_token == _SYNTHETIC_DI_TOKEN
    assert restored.client.di_refresh_token == _SYNTHETIC_DI_REFRESH_TOKEN


def test_login_resumes_saved_tokenstore_without_credentials(tmp_path, monkeypatch):
    """``Garmin.login(tokenstore=...)`` resumes before credential login.

    A Garmin-issued token represents the account that previously linked this
    store.  Supplying no email/password and making the native credential-login
    method fail proves the saved store is sufficient to resume that account's
    authenticated session.  Profile loading is stubbed because it is the one
    following step that would otherwise make a network request.
    """
    writer = Garmin()
    writer.client.di_token = _SYNTHETIC_DI_TOKEN
    writer.client.di_refresh_token = _SYNTHETIC_DI_REFRESH_TOKEN
    writer.client.dump(str(tmp_path))

    resumed = Garmin()

    def credential_login_must_not_run(*args, **kwargs):
        pytest.fail("token-store resume fell back to credential login")

    monkeypatch.setattr(resumed.client, "login", credential_login_must_not_run)
    monkeypatch.setattr(Garmin, "_load_profile_and_settings", lambda self: None)

    assert resumed.login(tokenstore=str(tmp_path)) == (None, None)
    assert resumed.client.di_token == _SYNTHETIC_DI_TOKEN
    assert resumed.client.di_refresh_token == _SYNTHETIC_DI_REFRESH_TOKEN


def test_create_manual_activity_signature():
    """push_activity() calls create_manual_activity with these six names as
    keywords. Every other test in this suite fakes that call, so a version
    bump that renamed or reordered a parameter would be invisible until a
    real push failed in production."""
    sig = inspect.signature(Garmin.create_manual_activity)
    for name in ("start_datetime", "time_zone", "type_key", "distance_km", "duration_min", "activity_name"):
        assert name in sig.parameters, f"create_manual_activity lost {name!r}"


def test_set_activity_exercise_sets_signature():
    """push_activity_sets() calls this positionally as (activity_id, payload)."""
    sig = inspect.signature(Garmin.set_activity_exercise_sets)
    assert list(sig.parameters) == ["self", "activity_id", "payload"]


def test_get_activity_exercise_sets_exists():
    """JD's probe 1 -- the one live call that settles the exerciseSets
    payload's field names -- goes through this method. If a version bump
    removes it, the enhancement path behind VITALFORGE_GARMIN_EXERCISE_SETS
    has no way left to be verified before it ships."""
    sig = inspect.signature(Garmin.get_activity_exercise_sets)
    assert "activity_id" in sig.parameters


def test_exercise_categories_are_available_for_model_validation():
    """ActivityExerciseIn validates garmin_category against this list at the
    model layer, so an unknown category is a local 422 rather than a Garmin
    400 discovered after the activity has already been created."""
    from garminconnect.exercises import CATEGORIES

    assert isinstance(CATEGORIES, list)
    # A representative spread of the categories Cadence actually emits.
    for category in ("BENCH_PRESS", "SQUAT", "DEADLIFT", "PLANK", "CARRY", "PULL_UP"):
        assert category in CATEGORIES
    # The library lists UNKNOWN from 0.3.23. We still refuse it: the correct
    # "I don't know the variant" encoding is a known category with name=None.
    from vitalforge_weight.models import GARMIN_EXERCISE_CATEGORIES

    assert GARMIN_EXERCISE_CATEGORIES == set(CATEGORIES) - {"UNKNOWN"}


def test_ensure_token_dir_leaves_an_existing_parent_mode_alone(tmp_path):
    from shared.garmin_client import _ensure_token_dir

    data_root = tmp_path / "data"
    data_root.mkdir(mode=0o755)
    token_root = data_root / ".garth"

    _ensure_token_dir(token_root)

    assert oct(data_root.stat().st_mode & 0o777) == oct(0o755), "the volume root must not be tightened"
    assert oct(token_root.stat().st_mode & 0o777) == oct(0o700)


def test_ensure_token_dir_creates_missing_ancestors_privately(tmp_path):
    from shared.garmin_client import _ensure_token_dir

    generation = tmp_path / "garth" / "person-7" / "generation-2"

    _ensure_token_dir(generation)

    assert oct((tmp_path / "garth" / "person-7").stat().st_mode & 0o777) == oct(0o700)
    assert oct(generation.stat().st_mode & 0o777) == oct(0o700)


class _StubResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.text = '{"message": "stub"}'

    def json(self) -> dict:
        return {"message": "stub"}


class _StubSession:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.calls = 0

    def request(self, method, url, **kwargs):
        self.calls += 1
        return _StubResponse(self.status_code)


@pytest.mark.parametrize(
    "status, code",
    ((401, "auth_failed"), (403, "network"), (429, "rate_limited")),
)
def test_real_write_path_error_text_classifies(status, code, monkeypatch):
    """Issue #65: the write path's error MESSAGE is what classification reads.

    ``add_body_composition`` and ``create_manual_activity`` go through the
    undecorated ``Client.post -> Client._run_request``, whose failure is a
    ``GarminConnectConnectionError("API Error NNN ...")``. On 0.3.17 it had no
    ``.response`` so ``_error_code`` had only the text to go on; from 0.3.19 the
    response is attached too and either signal classifies it. The parametrized cases in
    test_garmin_registry.py hand-build that string; this drives the REAL
    library code through a stubbed session, so a bump that rewords it fails
    here instead of silently turning write-path 401s into ``network`` (no
    eviction, no relink prompt). No network I/O: the session is a stub and
    the refresh/header helpers are no-ops.
    """
    from garminconnect import GarminConnectConnectionError
    from garminconnect.client import Client

    from shared.garmin_registry_runtime import _error_code

    client = Client()
    session = _StubSession(status)
    monkeypatch.setattr(client, "_api_session", session, raising=False)
    monkeypatch.setattr(Client, "get_api_headers", lambda self: {})
    monkeypatch.setattr(Client, "_refresh_session", lambda self, **kwargs: None)

    with pytest.raises(GarminConnectConnectionError) as caught:
        client.post("connectapi", "/weight-service/user-weight", json={}, api=True)

    # Through 0.3.17 the text was all _error_code had. Since 0.3.19 ("HTTP
    # errors keep their response") the exception also carries the response;
    # _error_code reads its status_code first (_http_status) and falls back to
    # the message text. Either way the classification below must hold, and a
    # response, when attached, must agree with the status the stub returned.
    response = getattr(caught.value, "response", None)
    assert response is None or response.status_code == status
    # A 401 takes the refresh-and-retry path: exactly one retry.
    assert session.calls == (2 if status == 401 else 1)
    assert _error_code(caught.value) == code, repr(caught.value)


@pytest.mark.parametrize("refresh_status, code", ((400, "auth_failed"), (503, "auth_failed")))
def test_refused_refresh_after_401_is_an_auth_failure(refresh_status, code, monkeypatch):
    """The API answers 401 and the token refresh fails too.

    From 0.3.23 a refusal (400/401/403) raises GarminConnectAuthenticationError
    straight from the refresh, before any retry; a 5xx keeps the token and
    retries, ending in the API's own 401. Both must reach ``auth_failed``, the
    code that evicts the client and asks for a re-link. This runs the library's
    real refresh code, which the test above replaces. No network I/O.
    """
    from garminconnect import GarminConnectAuthenticationError, GarminConnectConnectionError
    from garminconnect.client import Client

    from shared.garmin_registry_runtime import _error_code

    client = Client()
    client.di_token = _SYNTHETIC_DI_TOKEN
    client.di_refresh_token = _SYNTHETIC_DI_REFRESH_TOKEN
    client.di_client_id = "test-client"
    session = _StubSession(401)
    refresh = _StubResponse(refresh_status)
    refresh.ok = False
    monkeypatch.setattr(client, "_api_session", session, raising=False)
    monkeypatch.setattr(client, "_token_expires_soon", lambda: False)
    monkeypatch.setattr(client, "_di_token_post", lambda *args, **kwargs: refresh)

    refused = refresh_status == 400
    expected = GarminConnectAuthenticationError if refused else GarminConnectConnectionError
    with pytest.raises(expected) as caught:
        client.post("connectapi", "/weight-service/user-weight", json={}, api=True)

    assert session.calls == (1 if refused else 2)
    assert _error_code(caught.value) == code, repr(caught.value)
