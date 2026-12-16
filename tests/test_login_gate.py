"""Portal sign-in gate (MFA by e-mail code) and the persisted portal session.

Every Hubla/Firebase answer here is simulated; ``conftest.py`` blocks real
network and hides the operator's HUBLA_* variables and profile directory.
"""

from __future__ import annotations

import base64
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from hubla_cli import cli
from hubla_cli.auth import (
    CUSTOM_TOKEN_URL,
    IDENTITY_TOOLKIT_URL,
    SECURE_TOKEN_URL,
    SIGN_IN_VERIFY_CODE_URL,
    HublaAuth,
    parse_sign_in_gate,
)
from hubla_cli.client import HublaClient
from hubla_cli.credentials import CredentialStore, SignInGateStore
from hubla_cli.errors import (
    CredentialError,
    HublaAuthError,
    MfaRequiredError,
    PortalSessionExpiredError,
    SignInGateError,
    VerificationCodeError,
)
from hubla_cli.transport import HublaTransport

CHALLENGE = "Ch4llengeIdentifier_0123456789-abcdefghijkl"
NEXT_RETRY = "2026-11-29T18:11:42.000Z"
runner = CliRunner()


def gate_marker(answer: dict[str, Any]) -> str:
    raw = json.dumps(answer).encode()
    return "SIGN_IN_GATE." + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def blocking_error(answer: dict[str, Any]) -> dict[str, Any]:
    """Firebase answer when Hubla's beforeSignIn blocking function refuses."""
    inner = json.dumps({"error": {"message": gate_marker(answer)}})
    return {
        "error": {
            "code": 400,
            "message": "BLOCKING_FUNCTION_ERROR_RESPONSE : HTTP Cloud Function "
            "returned an error: " + inner,
        }
    }


MFA_REQUIRED = {
    "result": "MFA_REQUIRED",
    "challengeId": CHALLENGE,
    "nextRetryDate": NEXT_RETRY,
}


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code
        self.content = b"payload"

    def json(self) -> Any:
        return self.payload


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": "GET", "url": url, **kwargs})
        return self.responses.pop(0)

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": "POST", "url": url, **kwargs})
        return self.responses.pop(0)

    def urls(self) -> list[str]:
        return [call["url"] for call in self.calls]


def password_auth(session: FakeSession, **kwargs: Any) -> HublaAuth:
    return HublaAuth(
        sign_key="public-key",
        email="owner@example.com",
        password="typed-password",
        session=session,
        clock=lambda: 1_000,
        **kwargs,
    )


def session_tokens(prefix: str = "") -> dict[str, Any]:
    return {
        "idToken": f"{prefix}id",
        "refreshToken": f"{prefix}refresh",
        "expiresIn": "3600",
        "localId": "user-1",
    }


# --- gate detection ------------------------------------------------------------


def test_gate_is_reported_as_mfa_not_as_invalid_credentials() -> None:
    session = FakeSession([FakeResponse(blocking_error(MFA_REQUIRED), 400)])
    auth = password_auth(session)

    with pytest.raises(MfaRequiredError) as caught:
        auth.login()

    message = str(caught.value)
    assert "credenciais" not in message
    assert "MFA_REQUIRED" in message
    assert "hubla login --interactive" in message
    assert "2026-11-29T18:11:42Z" in message
    assert CHALLENGE not in message and CHALLENGE not in repr(caught.value)
    assert "typed-password" not in message
    assert caught.value.challenge_id == CHALLENGE
    assert caught.value.next_retry_at == datetime(
        2026, 11, 29, 18, 11, 42, tzinfo=timezone.utc
    )


def test_gate_is_never_retried_by_the_same_client() -> None:
    session = FakeSession([FakeResponse(blocking_error(MFA_REQUIRED), 400)])
    auth = password_auth(session)

    with pytest.raises(MfaRequiredError):
        auth.get_token()
    with pytest.raises(MfaRequiredError):
        auth.get_token(force_refresh=True)
    with pytest.raises(MfaRequiredError):
        auth.login()

    assert session.urls() == [IDENTITY_TOOLKIT_URL]


def test_transport_401_retry_does_not_send_a_second_password_login() -> None:
    session = FakeSession(
        [
            FakeResponse({"id_token": "id-1", "refresh_token": "saved-refresh"}),
            FakeResponse({"error": {"message": "TOKEN_EXPIRED"}}, 400),
            FakeResponse(blocking_error(MFA_REQUIRED), 400),
        ]
    )

    class Api:
        def __init__(self) -> None:
            self.calls = 0

        def request(self, **kwargs: Any) -> FakeResponse:
            self.calls += 1
            return FakeResponse({"message": "unauthorized"}, 401)

    api = Api()
    auth = password_auth(session, refresh_token="saved-refresh")
    transport = HublaTransport(auth, session=api)

    with pytest.raises(MfaRequiredError):
        transport.request("web", "GET", "/business")
    with pytest.raises(MfaRequiredError):
        transport.request("web", "GET", "/business")

    assert session.urls() == [SECURE_TOKEN_URL, SECURE_TOKEN_URL, IDENTITY_TOOLKIT_URL]
    assert api.calls == 1


@pytest.mark.parametrize(
    ("answer", "result", "fragment"),
    [
        (
            {"result": "MFA_BLOCKED", "blockedUntil": "2026-11-29T19:00:00Z"},
            "MFA_BLOCKED",
            "bloqueado",
        ),
        (
            {"result": "PASSWORD_CHANGE_REQUIRED", "nextRetryDate": NEXT_RETRY},
            "PASSWORD_CHANGE_REQUIRED",
            "troca de senha",
        ),
        ({"result": "USER_DISABLED"}, "USER_DISABLED", "suporte"),
        ({"result": "MFA_REQUIRED", "challengeId": "short"}, "SIGN_IN_UNAVAILABLE", ""),
        ({"result": "SOMETHING_NEW"}, "SIGN_IN_UNAVAILABLE", ""),
    ],
)
def test_other_gate_answers_have_specific_messages(
    answer: dict[str, Any], result: str, fragment: str
) -> None:
    session = FakeSession([FakeResponse(blocking_error(answer), 400)])
    with pytest.raises(SignInGateError) as caught:
        password_auth(session).login()

    assert caught.value.result == result
    assert fragment in str(caught.value)
    assert not isinstance(caught.value, MfaRequiredError)


def test_parser_matches_portal_rules() -> None:
    assert parse_sign_in_gate("no marker here") is None
    assert parse_sign_in_gate("SIGN_IN_GATE.@@@") is not None
    empty = parse_sign_in_gate("SIGN_IN_GATE.")
    assert empty is not None and empty.result == "SIGN_IN_UNAVAILABLE"
    gate = parse_sign_in_gate("prefix " + gate_marker(MFA_REQUIRED) + " suffix")
    assert gate is not None and gate.challenge_id == CHALLENGE
    assert CHALLENGE not in repr(gate)


# --- verification code ---------------------------------------------------------


def test_correct_code_finishes_login_through_the_official_route() -> None:
    session = FakeSession(
        [
            FakeResponse(blocking_error(MFA_REQUIRED), 400),
            FakeResponse({"token": "custom-token"}, 201),
            FakeResponse(session_tokens("verified-")),
        ]
    )
    published: list[str] = []
    auth = password_auth(
        session, on_session_update=lambda tokens: published.append("saved")
    )
    with pytest.raises(MfaRequiredError) as caught:
        auth.login()

    tokens = auth.verify_sign_in_code(caught.value.challenge_id, "123456")

    assert tokens.refresh_token == "verified-refresh"
    assert auth.get_token() == "verified-id"
    verify = session.calls[1]
    assert verify["url"] == SIGN_IN_VERIFY_CODE_URL
    assert verify["json"] == {"challengeId": CHALLENGE, "code": 123456}
    assert "Authorization" not in verify["headers"]
    assert "authorization" not in verify["headers"]
    assert session.calls[2]["url"] == CUSTOM_TOKEN_URL
    assert session.calls[2]["json"] == {
        "token": "custom-token",
        "returnSecureToken": True,
    }
    assert published == ["saved"]


@pytest.mark.parametrize(
    ("code", "reason", "retryable"),
    [
        ("verify-code-invalid", "invalid", True),
        ("code-expired", "expired", False),
        ("blocked-user-auth-attempt", "blocked", False),
        ("user-disabled", "disabled", False),
        ("anything-else", "unknown", False),
    ],
)
def test_wrong_code_is_reported_without_new_login(
    code: str, reason: str, retryable: bool
) -> None:
    session = FakeSession([FakeResponse({"code": code}, 400)])
    auth = password_auth(session)

    with pytest.raises(VerificationCodeError) as caught:
        auth.verify_sign_in_code(CHALLENGE, "654321")

    assert caught.value.reason == reason
    assert caught.value.retryable is retryable
    assert "654321" not in str(caught.value)
    assert session.urls() == [SIGN_IN_VERIFY_CODE_URL]


@pytest.mark.parametrize("typed", ["", "12345", "1234567", "012345", "12a456"])
def test_malformed_code_is_rejected_without_network(typed: str) -> None:
    session = FakeSession([])
    with pytest.raises(VerificationCodeError) as caught:
        password_auth(session).verify_sign_in_code(CHALLENGE, typed)

    assert caught.value.reason == "format"
    assert session.calls == []


# --- persisted session ---------------------------------------------------------


def saved_store(tmp_path: Path, token: str = "saved-refresh") -> CredentialStore:
    store = CredentialStore(config_dir=tmp_path, keyring_backend=False)
    store.save(
        "owner@example.com",
        token,
        details={"method": "password+email_code", "saved_at": "2026-11-29T20:00Z"},
    )
    return store


def client_session(client: HublaClient) -> HublaAuth:
    auth = client._auth
    assert isinstance(auth, HublaAuth)
    return auth


def test_saved_session_is_reused_without_password_even_with_env_password(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    monkeypatch.setenv("HUBLA_SIGN_KEY", "public-key")
    store = saved_store(tmp_path)

    client = HublaClient.from_profile(credential_store=store)
    auth = client_session(client)
    session = FakeSession(
        [FakeResponse({"id_token": "id-2", "refresh_token": "saved-refresh"})]
    )
    auth._session = session

    assert auth.get_token() == "id-2"
    assert session.urls() == [SECURE_TOKEN_URL]
    assert auth._password is None
    if os.name != "nt":
        assert stat.S_IMODE(store.profile_path.stat().st_mode) == 0o600


def test_rotated_refresh_token_is_persisted_in_the_private_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HUBLA_SIGN_KEY", "public-key")
    store = saved_store(tmp_path)
    auth = client_session(HublaClient.from_profile(credential_store=store))
    auth._session = FakeSession(
        [FakeResponse({"id_token": "id-3", "refresh_token": "rotated-refresh"})]
    )

    auth.get_token()

    loaded = store.load()
    assert loaded is not None
    assert loaded.refresh_token == "rotated-refresh"
    assert loaded.method == "password+email_code"
    metadata = json.loads(store.profile_path.read_text())
    assert "password" not in metadata and "code" not in metadata
    if os.name != "nt":
        assert stat.S_IMODE(store.profile_path.stat().st_mode) == 0o600


def test_refused_session_fails_clearly_and_never_tries_password(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    monkeypatch.setenv("HUBLA_SIGN_KEY", "public-key")
    auth = client_session(
        HublaClient.from_profile(credential_store=saved_store(tmp_path))
    )
    session = FakeSession([FakeResponse({"error": {"message": "TOKEN_EXPIRED"}}, 400)])
    auth._session = session

    with pytest.raises(PortalSessionExpiredError, match="login --interactive"):
        auth.get_token()

    assert session.urls() == [SECURE_TOKEN_URL]


def test_missing_session_with_env_password_fails_without_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    store = CredentialStore(config_dir=tmp_path, keyring_backend=False)

    with pytest.raises(PortalSessionExpiredError, match="login --interactive"):
        HublaClient.from_profile(credential_store=store)


def test_password_login_needs_the_explicit_option(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    store = CredentialStore(config_dir=tmp_path, keyring_backend=False)

    auth = client_session(
        HublaClient.from_profile(credential_store=store, allow_password_login=True)
    )

    assert auth._password == "environment-password"
    assert auth._allow_password_login is True


def test_refused_session_falls_back_to_password_only_when_allowed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    monkeypatch.setenv("HUBLA_SIGN_KEY", "public-key")
    auth = client_session(
        HublaClient.from_profile(
            credential_store=saved_store(tmp_path), allow_password_login=True
        )
    )
    session = FakeSession(
        [
            FakeResponse({"error": {"message": "TOKEN_EXPIRED"}}, 400),
            FakeResponse(blocking_error(MFA_REQUIRED), 400),
        ]
    )
    auth._session = session

    with pytest.raises(MfaRequiredError):
        auth.get_token()
    with pytest.raises(MfaRequiredError):
        auth.get_token()

    assert session.urls() == [SECURE_TOKEN_URL, IDENTITY_TOOLKIT_URL]


def test_default_client_ignores_env_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    auth = HublaAuth.from_environment(session=FakeSession([]))

    with pytest.raises(PortalSessionExpiredError):
        auth.get_token()
    assert auth._password is None


def test_session_file_with_open_permissions_is_refused(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX permissions")
    store = saved_store(tmp_path)
    store.profile_path.chmod(0o644)

    with pytest.raises(CredentialError, match="permissões inseguras"):
        store.load()


def test_network_failure_on_refresh_is_not_reported_as_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import requests

    class BrokenSession(FakeSession):
        def post(self, url: str, **kwargs: Any) -> FakeResponse:
            self.calls.append({"url": url})
            raise requests.ConnectionError("offline")

    monkeypatch.setenv("HUBLA_SIGN_KEY", "public-key")
    auth = client_session(
        HublaClient.from_profile(credential_store=saved_store(tmp_path))
    )
    auth._session = BrokenSession([])

    with pytest.raises(HublaAuthError) as caught:
        auth.get_token()

    assert not isinstance(caught.value, PortalSessionExpiredError)


# --- CLI ---------------------------------------------------------------------


class GatedAuth:
    """Fake HublaAuth: the password login is gated, then codes are checked."""

    instances: list[GatedAuth] = []
    accepted_code = "123456"

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.logins = 0
        self.codes: list[str] = []
        GatedAuth.instances.append(self)

    def login(self) -> Any:
        self.logins += 1
        raise MfaRequiredError(
            "gate",
            challenge_id=CHALLENGE,
            next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=1),
        )

    def verify_sign_in_code(self, challenge_id: str, code: str) -> Any:
        assert challenge_id == CHALLENGE
        self.codes.append(code)
        if code != self.accepted_code:
            raise VerificationCodeError("código incorreto", reason="invalid")

        class Tokens:
            refresh_token = "verified-refresh"
            local_id = "user-1"

        return Tokens()


@pytest.fixture
def gated_cli(monkeypatch: pytest.MonkeyPatch) -> list[GatedAuth]:
    GatedAuth.instances = []
    monkeypatch.setattr(cli, "HublaAuth", GatedAuth)
    monkeypatch.setattr(cli, "prompt_email", lambda: "owner@example.com")
    monkeypatch.setattr(cli, "prompt_password", lambda: "typed-password")
    monkeypatch.setattr(cli, "verify_login", lambda auth: {"name": "Conta"})
    return GatedAuth.instances


def test_interactive_login_refuses_without_tty_before_any_prompt(
    monkeypatch: pytest.MonkeyPatch, gated_cli: list[GatedAuth]
) -> None:
    monkeypatch.setattr(cli, "interactive_terminal", lambda: False)
    monkeypatch.setattr(
        cli,
        "prompt_password",
        lambda: (_ for _ in ()).throw(AssertionError("no prompt without TTY")),
    )

    result = runner.invoke(
        cli.app, ["--json", "login", "--interactive"], input="123456\n"
    )

    assert result.exit_code == 2
    assert "terminal interativo" in json.loads(result.stdout)["error"]["message"]
    assert gated_cli == []


def test_code_is_never_accepted_as_an_argument(gated_cli: list[GatedAuth]) -> None:
    result = runner.invoke(cli.app, ["login", "--interactive", "--code", "123456"])

    assert result.exit_code != 0
    assert gated_cli == []


def test_plain_login_without_tty_stops_at_the_gate_without_reading_stdin(
    monkeypatch: pytest.MonkeyPatch, gated_cli: list[GatedAuth]
) -> None:
    monkeypatch.setattr(cli, "interactive_terminal", lambda: False)
    monkeypatch.setattr(
        cli,
        "prompt_verification_code",
        lambda: (_ for _ in ()).throw(AssertionError("stdin must not be read")),
    )

    result = runner.invoke(cli.app, ["--json", "login"], input="123456\n")

    assert result.exit_code == 2
    assert json.loads(result.stdout)["error"]["type"] == "MfaRequiredError"
    assert gated_cli[0].logins == 1 and gated_cli[0].codes == []


def test_interactive_login_saves_session_after_wrong_then_right_code(
    monkeypatch: pytest.MonkeyPatch, gated_cli: list[GatedAuth]
) -> None:
    typed = iter(["999999", "123456"])
    monkeypatch.setattr(cli, "interactive_terminal", lambda: True)
    monkeypatch.setattr(cli, "prompt_verification_code", lambda: next(typed))

    result = runner.invoke(cli.app, ["--json", "login", "--interactive"])

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["data"]["method"] == "password+email_code"
    assert gated_cli[0].logins == 1
    assert gated_cli[0].codes == ["999999", "123456"]
    assert "123456" not in result.stdout and "typed-password" not in result.stdout
    saved = CredentialStore(keyring_backend=False).load()
    assert saved is not None and saved.refresh_token == "verified-refresh"
    assert saved.method == "password+email_code"
    assert SignInGateStore().load() is None


def test_interactive_login_gives_up_after_three_wrong_codes(
    monkeypatch: pytest.MonkeyPatch, gated_cli: list[GatedAuth]
) -> None:
    monkeypatch.setattr(cli, "interactive_terminal", lambda: True)
    monkeypatch.setattr(cli, "prompt_verification_code", lambda: "999999")

    result = runner.invoke(cli.app, ["--json", "login", "--interactive"])

    assert result.exit_code == 2
    assert gated_cli[0].logins == 1 and len(gated_cli[0].codes) == 3
    assert CredentialStore(keyring_backend=False).load() is None
    assert SignInGateStore().wait_until() is not None


def test_interactive_login_waits_for_next_retry_date(
    monkeypatch: pytest.MonkeyPatch, gated_cli: list[GatedAuth]
) -> None:
    monkeypatch.setattr(cli, "interactive_terminal", lambda: True)
    SignInGateStore().record(
        "MFA_REQUIRED",
        next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    result = runner.invoke(cli.app, ["--json", "login", "--interactive"])

    assert result.exit_code == 2
    assert "aguarde" in json.loads(result.stdout)["error"]["message"]
    assert gated_cli == []


class StatusClient:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

        class Account:
            def identity(inner: Any) -> dict[str, Any]:
                if self.error is not None:
                    raise self.error
                return {"id": "owner-1"}

        self.account = Account()


def test_login_status_reports_valid_saved_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    CredentialStore(keyring_backend=False).save(
        "owner@example.com", "saved-refresh", details={"method": "password"}
    )
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        cli, "get_client", lambda *args: calls.append(args) or StatusClient()
    )

    result = runner.invoke(cli.app, ["--json", "login", "--status"])

    assert result.exit_code == 0, result.stdout
    data = json.loads(result.stdout)["data"]
    assert data["portal_session"] == "valid"
    assert data["source"] == "saved_profile"
    assert data["password_login_attempted"] is False
    assert "saved-refresh" not in result.stdout
    if os.name != "nt":
        assert data["file_mode"] == "0o600"
    assert calls == [("default", "portal")]


def test_login_status_reports_expired_session(monkeypatch: pytest.MonkeyPatch) -> None:
    CredentialStore(keyring_backend=False).save("owner@example.com", "old-refresh")
    monkeypatch.setattr(
        cli,
        "get_client",
        lambda *args: StatusClient(PortalSessionExpiredError("sessão expirada")),
    )

    result = runner.invoke(cli.app, ["--json", "login", "--status"])

    assert result.exit_code == 2
    status = json.loads(result.stdout)["error"]["status"]
    assert status["portal_session"] == "expired"


def test_login_status_without_session_never_builds_a_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    monkeypatch.setattr(
        cli,
        "get_client",
        lambda *args: (_ for _ in ()).throw(AssertionError("no client")),
    )

    result = runner.invoke(
        cli.app, ["--allow-password-login", "--json", "login", "--status"]
    )

    assert result.exit_code == 2
    assert json.loads(result.stdout)["error"]["status"]["portal_session"] == "missing"


def test_logout_removes_saved_session_even_with_env_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HUBLA_EMAIL", "owner@example.com")
    monkeypatch.setenv("HUBLA_PASSWORD", "environment-password")
    store = CredentialStore(keyring_backend=False)
    store.save("owner@example.com", "saved-refresh")
    SignInGateStore().record("MFA_REQUIRED")

    result = runner.invoke(cli.app, ["--json", "logout"])

    assert result.exit_code == 0, result.stdout
    assert not store.profile_path.exists()
    assert SignInGateStore().load() is None
    assert json.loads(result.stdout)["data"]["server_side_revoked"] is False


def test_allow_password_login_flag_reaches_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        cli, "get_client", lambda *args: calls.append(args) or StatusClient()
    )

    runner.invoke(cli.app, ["--allow-password-login", "--json", "account", "show"])
    runner.invoke(cli.app, ["--json", "account", "show"])

    assert calls == [("default", None, True), ("default",)]
