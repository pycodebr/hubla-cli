"""Firebase authentication used by Hubla's public web application."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import requests

from hubla_cli.errors import (
    AuthNetworkError,
    HublaAuthError,
    MfaRequiredError,
    PortalSessionExpiredError,
    SignInGateError,
    VerificationCodeError,
)

FIREBASE_INIT_URL = "https://app.hub.la/__/firebase/init.json"
IDENTITY_TOOLKIT_URL = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
)
# Public Firebase endpoint, not an embedded credential.
CUSTOM_TOKEN_URL = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken"  # nosec B105
)
SECURE_TOKEN_URL = "https://securetoken.googleapis.com/v1/token"  # nosec B105
# Official second step of the portal login (bundle class PostSignInByPasswordVerifyCode).
SIGN_IN_VERIFY_CODE_URL = (
    "https://backend-bff-web.platform.hub.la/api/v1/auth/signin/password/verify-code"
)
TOKEN_SAFETY_MARGIN_SECONDS = 60
SESSION_EXPIRED_MESSAGE = (
    "sessão do portal expirada: rode hubla login --interactive no terminal de quem "
    "recebe o código da conta"
)
SESSION_MISSING_MESSAGE = (
    "sessão do portal ausente: rode hubla login --interactive no terminal de quem "
    "recebe o código da conta"
)
# Same rules as the portal: marker in the Firebase message, 43-char challenge id
# and a 6-digit code that never starts with zero.
GATE_MARKER = re.compile(r"SIGN_IN_GATE\.([A-Za-z0-9_-]*)")
CHALLENGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")
VERIFICATION_CODE_PATTERN = re.compile(r"^[1-9]\d{5}$")
GATE_RESULTS = frozenset(
    {
        "MFA_REQUIRED",
        "MFA_BLOCKED",
        "PASSWORD_CHANGE_REQUIRED",
        "USER_DISABLED",
        "PROVIDER_NOT_ALLOWED",
        "SIGN_IN_UNAVAILABLE",
    }
)
VERIFY_CODE_ERRORS = {
    "verify-code-invalid": ("invalid", "código de verificação incorreto"),
    "code-expired": (
        "expired",
        "código de verificação expirado; rode hubla login --interactive de novo "
        "depois do horário de reenvio",
    ),
    "blocked-user-auth-attempt": (
        "blocked",
        "tentativas de código esgotadas; a Hubla bloqueia novas tentativas por "
        "cerca de 15 minutos",
    ),
    "user-disabled": ("disabled", "conta bloqueada pela Hubla; fale com o suporte"),
}


@dataclass(frozen=True)
class SignInGate:
    """Decoded ``SIGN_IN_GATE`` answer; ``challenge_id`` never appears in repr."""

    result: str
    challenge_id: str | None = field(default=None, repr=False)
    next_retry_at: datetime | None = None
    blocked_until: datetime | None = None


def _parse_gate_date(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_sign_in_gate(message: str) -> SignInGate | None:
    """Decode the ``SIGN_IN_GATE.<base64url>`` marker exactly like the portal.

    Returns ``None`` when the message has no marker and a
    ``SIGN_IN_UNAVAILABLE`` gate when the marker is present but malformed,
    which is what the portal's ``ParseSignInGateAnswer`` does.
    """
    match = GATE_MARKER.search(message or "")
    if not match:
        return None
    unavailable = SignInGate(result="SIGN_IN_UNAVAILABLE")
    encoded = match.group(1).replace("-", "+").replace("_", "/")
    encoded += "=" * ((4 - len(encoded) % 4) % 4)
    try:
        decoded = json.loads(base64.b64decode(encoded, validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return unavailable
    if not isinstance(decoded, dict) or decoded.get("result") not in GATE_RESULTS:
        return unavailable
    result = decoded["result"]
    if result == "MFA_REQUIRED":
        challenge_id = decoded.get("challengeId")
        next_retry_at = _parse_gate_date(decoded.get("nextRetryDate"))
        if (
            not isinstance(challenge_id, str)
            or not CHALLENGE_ID_PATTERN.fullmatch(challenge_id)
            or next_retry_at is None
        ):
            return unavailable
        return SignInGate(
            result=result,
            challenge_id=challenge_id,
            next_retry_at=next_retry_at,
        )
    if result == "MFA_BLOCKED":
        blocked_until = _parse_gate_date(decoded.get("blockedUntil"))
        if blocked_until is None:
            return unavailable
        return SignInGate(result=result, blocked_until=blocked_until)
    if result == "PASSWORD_CHANGE_REQUIRED":
        next_retry_at = _parse_gate_date(decoded.get("nextRetryDate"))
        if next_retry_at is None:
            return unavailable
        return SignInGate(result=result, next_retry_at=next_retry_at)
    return SignInGate(result=result)


def format_gate_time(value: datetime | None) -> str:
    """Render a gate date in UTC ISO-8601 for messages and status output."""
    if value is None:
        return "horário não informado"
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def gate_error(gate: SignInGate) -> SignInGateError:
    """Translate a decoded gate into the public exception with a safe message."""
    if gate.result == "MFA_REQUIRED" and gate.challenge_id:
        return MfaRequiredError(
            "a Hubla exige um código de verificação para este login "
            "(SIGN_IN_GATE MFA_REQUIRED) e já o enviou ao e-mail da conta; não "
            "repita o login: quem recebe o código deve rodar hubla login "
            "--interactive no próprio terminal. Novo envio só a partir de "
            + format_gate_time(gate.next_retry_at),
            challenge_id=gate.challenge_id,
            next_retry_at=gate.next_retry_at,
        )
    if gate.result == "MFA_BLOCKED":
        return SignInGateError(
            "login bloqueado pela Hubla por excesso de tentativas até "
            + format_gate_time(gate.blocked_until),
            result=gate.result,
            blocked_until=gate.blocked_until,
        )
    if gate.result == "PASSWORD_CHANGE_REQUIRED":
        return SignInGateError(
            "a Hubla exige a troca de senha desta conta e enviou o link ao e-mail; "
            "novo envio só a partir de " + format_gate_time(gate.next_retry_at),
            result=gate.result,
            next_retry_at=gate.next_retry_at,
        )
    messages = {
        "USER_DISABLED": "conta bloqueada pela Hubla; fale com o suporte",
        "PROVIDER_NOT_ALLOWED": (
            "a Hubla não permite login com e-mail e senha nesta conta"
        ),
    }
    return SignInGateError(
        messages.get(
            gate.result, "a Hubla recusou o login agora (SIGN_IN_UNAVAILABLE)"
        ),
        result=gate.result,
    )


@dataclass(frozen=True)
class AuthTokens:
    """Short-lived ID token and its renewable session token."""

    id_token: str
    refresh_token: str | None
    expires_at: float
    local_id: str | None = None


class FirebaseConfigResolver:
    """Resolve the public Firebase API key exposed by Hubla's web app."""

    def __init__(
        self,
        *,
        session: requests.Session | Any | None = None,
        init_url: str = FIREBASE_INIT_URL,
        timeout: float = 30,
    ) -> None:
        self._session = session or requests.Session()
        self._init_url = init_url
        self._timeout = timeout
        self._api_key: str | None = None

    def get_api_key(self) -> str:
        """Return and cache Hubla's public browser configuration key."""
        if self._api_key:
            return self._api_key
        try:
            response = self._session.get(self._init_url, timeout=self._timeout)
        except requests.RequestException as exc:
            raise HublaAuthError(
                "não foi possível consultar a configuração pública da Hubla"
            ) from exc
        if response.status_code >= 400:
            raise HublaAuthError(
                "não foi possível consultar a configuração pública da Hubla"
            )
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise HublaAuthError(
                "a configuração pública de autenticação da Hubla é inválida"
            ) from exc
        api_key = payload.get("apiKey") if isinstance(payload, dict) else None
        if not isinstance(api_key, str) or not api_key.strip():
            raise HublaAuthError(
                "a configuração pública da Hubla não informou a chave de autenticação"
            )
        self._api_key = api_key.strip()
        return self._api_key


class HublaAuth:
    """Authenticate with the same Firebase flows used by Hubla's portal.

    A saved refresh token is the normal way to obtain ID tokens. A password
    login happens only through :meth:`login` or, when ``allow_password_login``
    is true, as a fallback inside :meth:`get_token`. After a ``SIGN_IN_GATE``
    answer the instance never tries the password again: every later call
    raises the same gate error without touching the network.
    """

    def __init__(
        self,
        *,
        sign_key: str | None = None,
        email: str | None = None,
        password: str | None = None,
        refresh_token: str | None = None,
        session: requests.Session | Any | None = None,
        timeout: float = 30,
        clock: Callable[[], float] = time.time,
        config_resolver: FirebaseConfigResolver | None = None,
        allow_password_login: bool = True,
        on_session_update: Callable[[AuthTokens], None] | None = None,
        verify_code_url: str = SIGN_IN_VERIFY_CODE_URL,
    ) -> None:
        self._sign_key = sign_key
        self._email = email
        self._password = password
        self._refresh_token = refresh_token
        self._session = session or requests.Session()
        self._timeout = timeout
        self._clock = clock
        self._tokens: AuthTokens | None = None
        self._config_resolver = config_resolver or FirebaseConfigResolver(
            session=self._session,
            timeout=timeout,
        )
        self._allow_password_login = allow_password_login
        self._on_session_update = on_session_update
        self._verify_code_url = verify_code_url
        self._gate_error: SignInGateError | None = None

    @classmethod
    def from_environment(
        cls,
        *,
        email: str | None = None,
        refresh_token: str | None = None,
        allow_password_login: bool = False,
        **kwargs: Any,
    ) -> HublaAuth:
        """Build authentication using explicit values, then environment values.

        ``HUBLA_PASSWORD`` is read only when ``allow_password_login`` is true,
        so a process with a password in its environment does not log in by
        password (and trigger a verification e-mail) by accident.
        """
        return cls(
            sign_key=os.getenv("HUBLA_SIGN_KEY"),
            email=email or os.getenv("HUBLA_EMAIL"),
            password=os.getenv("HUBLA_PASSWORD") if allow_password_login else None,
            refresh_token=refresh_token or os.getenv("HUBLA_REFRESH_TOKEN"),
            allow_password_login=allow_password_login,
            **kwargs,
        )

    @property
    def gate_error(self) -> SignInGateError | None:
        """Return the sign-in gate answer that stopped this instance, if any."""
        return self._gate_error

    def login(self) -> AuthTokens:
        """Validate email/password credentials once and return a session.

        Raises :class:`MfaRequiredError` when Hubla asks for the e-mail code;
        finish with :meth:`verify_sign_in_code`. Never retried.
        """
        if self._gate_error is not None:
            raise self._gate_error
        self._validate_password_credentials()
        self._tokens = self._sign_in()
        self._publish(self._tokens)
        return self._tokens

    def verify_sign_in_code(self, challenge_id: str, code: str) -> AuthTokens:
        """Finish a gated login with the code typed by the account owner.

        Mirrors the portal: ``POST /auth/signin/password/verify-code`` with
        ``{"challengeId", "code": <int>}`` and no Authorization header, then
        exchanges the returned custom token through Firebase.
        """
        if not isinstance(challenge_id, str) or not CHALLENGE_ID_PATTERN.fullmatch(
            challenge_id
        ):
            raise VerificationCodeError(
                "desafio de verificação inválido; rode o login de novo",
                reason="unknown",
            )
        typed = (code or "").strip()
        if not VERIFICATION_CODE_PATTERN.fullmatch(typed):
            raise VerificationCodeError(
                "o código tem 6 dígitos e não começa com zero", reason="format"
            )
        try:
            response = self._session.post(
                self._verify_code_url,
                json={"challengeId": challenge_id, "code": int(typed)},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise AuthNetworkError(
                "não foi possível validar o código na Hubla"
            ) from exc
        del typed
        try:
            payload = response.json()
        except (TypeError, ValueError):
            payload = None
        if response.status_code in (200, 201):
            token = payload.get("token") if isinstance(payload, dict) else None
            if not isinstance(token, str) or not token:
                raise VerificationCodeError(
                    "a Hubla não devolveu a sessão depois do código",
                    reason="unknown",
                )
            tokens = self.login_with_custom_token(token)
            self._gate_error = None
            self._publish(tokens)
            return tokens
        error_code = payload.get("code") if isinstance(payload, dict) else None
        reason, message = VERIFY_CODE_ERRORS.get(
            str(error_code),
            ("unknown", "a Hubla recusou o código de verificação"),
        )
        raise VerificationCodeError(message, reason=reason)

    def login_with_custom_token(self, custom_token: str) -> AuthTokens:
        """Exchange a Hubla custom token for an in-memory Firebase session."""
        if not isinstance(custom_token, str) or not custom_token:
            raise HublaAuthError("a Hubla não retornou token para a conta colaboradora")
        try:
            response = self._session.post(
                CUSTOM_TOKEN_URL,
                params={"key": self._api_key()},
                json={"token": custom_token, "returnSecureToken": True},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise AuthNetworkError(
                "não foi possível trocar a sessão colaboradora"
            ) from exc
        self._tokens = self._parse_tokens(response, "idToken", "refreshToken")
        return self._tokens

    def get_token(self, force_refresh: bool = False) -> str:
        """Return a valid ID token from the session, never looping on errors."""
        if self._gate_error is not None:
            raise self._gate_error
        if not force_refresh and self._tokens and self._is_valid(self._tokens):
            return self._tokens.id_token

        refresh_token = None
        if self._tokens and self._tokens.refresh_token:
            refresh_token = self._tokens.refresh_token
        elif self._refresh_token:
            refresh_token = self._refresh_token

        if refresh_token:
            try:
                self._tokens = self._refresh(refresh_token)
            except (AuthNetworkError, SignInGateError):
                raise
            except HublaAuthError as exc:
                self._tokens = None
                if not self._allow_password_login:
                    raise PortalSessionExpiredError(SESSION_EXPIRED_MESSAGE) from exc
            else:
                self._publish(self._tokens)
                return self._tokens.id_token

        if not self._allow_password_login:
            raise PortalSessionExpiredError(SESSION_MISSING_MESSAGE)
        self._validate_password_credentials()
        self._tokens = self._sign_in()
        self._publish(self._tokens)
        return self._tokens.id_token

    def invalidate(self) -> None:
        """Invalidate only the short-lived token while preserving refresh ability."""
        if self._tokens and self._tokens.refresh_token:
            self._refresh_token = self._tokens.refresh_token
        self._tokens = None

    def _publish(self, tokens: AuthTokens) -> None:
        if self._on_session_update is not None and tokens.refresh_token:
            self._on_session_update(tokens)

    def _api_key(self) -> str:
        return self._sign_key or self._config_resolver.get_api_key()

    def _is_valid(self, tokens: AuthTokens) -> bool:
        return self._clock() < tokens.expires_at - TOKEN_SAFETY_MARGIN_SECONDS

    def _validate_password_credentials(self) -> None:
        missing = [
            name
            for name, value in (
                ("HUBLA_EMAIL", self._email),
                ("HUBLA_PASSWORD", self._password),
            )
            if not value
        ]
        if missing:
            raise HublaAuthError("credenciais ausentes: " + ", ".join(missing))

    def _sign_in(self) -> AuthTokens:
        try:
            response = self._session.post(
                IDENTITY_TOOLKIT_URL,
                params={"key": self._api_key()},
                json={
                    "returnSecureToken": True,
                    "email": self._email,
                    "password": self._password,
                    "clientType": "CLIENT_TYPE_WEB",
                },
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "X-Client-Version": "Chrome/JsCore/11.4.0/FirebaseCore-web",
                },
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise AuthNetworkError(
                "não foi possível conectar à autenticação da Hubla"
            ) from exc
        try:
            return self._parse_tokens(response, "idToken", "refreshToken")
        except SignInGateError as exc:
            self._gate_error = exc
            raise

    def _refresh(self, refresh_token: str) -> AuthTokens:
        try:
            response = self._session.post(
                SECURE_TOKEN_URL,
                params={"key": self._api_key()},
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise AuthNetworkError(
                "não foi possível renovar a sessão da Hubla"
            ) from exc
        return self._parse_tokens(response, "id_token", "refresh_token")

    def _parse_tokens(
        self,
        response: requests.Response | Any,
        id_key: str,
        refresh_key: str,
    ) -> AuthTokens:
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise HublaAuthError(
                "a autenticação da Hubla retornou resposta inválida"
            ) from exc
        if response.status_code >= 400:
            self._raise_safe_auth_error(payload)
        if not isinstance(payload, dict):
            raise HublaAuthError("a autenticação da Hubla retornou resposta inválida")

        id_token = payload.get(id_key)
        if not isinstance(id_token, str) or not id_token:
            if payload.get("mfaPendingCredential"):
                raise HublaAuthError(
                    "esta conta exige verificação adicional no portal da Hubla"
                )
            raise HublaAuthError("a Hubla não retornou uma sessão válida")
        try:
            expires_in = int(
                payload.get("expiresIn") or payload.get("expires_in") or 3600
            )
        except (TypeError, ValueError) as exc:
            raise HublaAuthError("a Hubla retornou uma sessão inválida") from exc
        refresh_token = payload.get(refresh_key) or self._refresh_token
        if refresh_token is not None and not isinstance(refresh_token, str):
            raise HublaAuthError("a Hubla retornou uma sessão inválida")
        if refresh_token:
            self._refresh_token = refresh_token
        local_id = payload.get("localId") or payload.get("user_id")
        return AuthTokens(
            id_token=id_token,
            refresh_token=refresh_token,
            expires_at=self._clock() + expires_in,
            local_id=str(local_id) if local_id is not None else None,
        )

    @staticmethod
    def _raise_safe_auth_error(payload: Any) -> None:
        code = ""
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                code = str(error.get("message", ""))
        gate = parse_sign_in_gate(code)
        if gate is None and isinstance(payload, dict):
            gate = parse_sign_in_gate(json.dumps(payload))
        if gate is not None:
            raise gate_error(gate)
        upper = code.upper()
        if "TOO_MANY_ATTEMPTS" in upper or "BLOCKED" in upper:
            message = "muitas tentativas de login; aguarde e tente novamente"
        elif "MFA" in upper:
            message = "esta conta exige verificação adicional no portal da Hubla"
        elif any(
            marker in upper
            for marker in (
                "INVALID_LOGIN_CREDENTIALS",
                "INVALID_PASSWORD",
                "EMAIL_NOT_FOUND",
                "INVALID_EMAIL",
            )
        ):
            message = "credenciais inválidas para a conta Hubla"
        elif any(
            marker in upper
            for marker in (
                "TOKEN_EXPIRED",
                "INVALID_REFRESH_TOKEN",
                "USER_NOT_FOUND",
                "USER_DISABLED",
                "INVALID_GRANT_TYPE",
                "MISSING_REFRESH_TOKEN",
            )
        ):
            message = "a sessão salva foi recusada pela Hubla (expirada ou revogada)"
        else:
            message = "a autenticação da Hubla recusou a operação"
        raise HublaAuthError(message)
