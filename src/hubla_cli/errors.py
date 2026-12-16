"""Public exceptions raised by Hubla CLI."""

from __future__ import annotations

from typing import Any


class HublaError(Exception):
    """Base exception for Hubla CLI."""


class HublaAuthError(HublaError):
    """Raised when authentication cannot provide a valid token."""


class HublaNetworkError(HublaError):
    """Raised when a Hubla or Firebase endpoint cannot be reached."""


class AuthNetworkError(HublaAuthError, HublaNetworkError):
    """Raised when the authentication endpoint cannot be reached at all."""


class CredentialError(HublaError):
    """Raised when local credential metadata is invalid or unavailable."""


class SignInGateError(HublaAuthError):
    """Raised when Hubla's sign-in gate stops a password login.

    The message never contains the challenge identifier, the password or any
    provider payload. ``result`` is the gate result reported by Hubla, for
    example ``MFA_REQUIRED`` or ``MFA_BLOCKED``.
    """

    def __init__(
        self,
        message: str,
        *,
        result: str,
        next_retry_at: Any = None,
        blocked_until: Any = None,
    ) -> None:
        super().__init__(message)
        self.result = result
        self.next_retry_at = next_retry_at
        self.blocked_until = blocked_until


class MfaRequiredError(SignInGateError):
    """Raised when Hubla sent a verification code and waits for it.

    ``challenge_id`` is kept only in memory to finish the official
    verification step; it is excluded from ``str()`` and ``repr()``.
    """

    def __init__(
        self,
        message: str,
        *,
        challenge_id: str,
        next_retry_at: Any = None,
    ) -> None:
        super().__init__(
            message,
            result="MFA_REQUIRED",
            next_retry_at=next_retry_at,
        )
        self.challenge_id = challenge_id

    def __repr__(self) -> str:
        return f"MfaRequiredError({str(self)!r})"


class VerificationCodeError(HublaAuthError):
    """Raised when Hubla rejects a sign-in verification code.

    ``reason`` is one of ``invalid``, ``expired``, ``blocked``, ``disabled``,
    ``format`` or ``unknown``; only ``invalid`` and ``format`` allow typing
    the code again for the same challenge.
    """

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def retryable(self) -> bool:
        return self.reason in {"invalid", "format"}


class PortalSessionExpiredError(HublaAuthError, CredentialError):
    """Raised when no usable saved portal session exists and password is off."""


class HublaHttpError(HublaError):
    """Raised when a Hubla endpoint returns an unsuccessful response."""

    def __init__(
        self,
        status_code: int,
        method: str,
        url: str,
        data: Any = None,
    ) -> None:
        self.status_code = status_code
        self.method = method
        self.url = url
        self.data = data
        super().__init__(f"Hubla HTTP {status_code} para {method} {url}")


class HublaContractError(HublaError):
    """Raised when live Hubla data cannot be reconciled safely."""


class ConfirmationRequired(HublaError):
    """Raised before an operation that needs explicit confirmation."""


class CommandError(HublaError):
    """Raised when CLI command input is invalid."""


class PaginationError(HublaError):
    """Raised when a paginated response cannot be reconciled safely."""


class CohortReadbackError(HublaError):
    """Raised when a cohort readback cannot be verified safely."""


class MemberLookupError(CohortReadbackError):
    """Raised when a member cannot be identified unambiguously."""


class MemberNotFoundError(MemberLookupError):
    """Raised when no member matches the requested product and e-mail."""


class MemberFilterIgnoredError(MemberLookupError):
    """Raised when the API returns data outside the requested member filter."""


class AmbiguousMemberError(MemberLookupError):
    """Raised when more than one member matches the requested identity."""


class PublicApiUnsupported(HublaError):
    """Raised when an operation has no equivalent in Hubla's Public API."""
