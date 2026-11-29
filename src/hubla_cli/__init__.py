"""Python client and terminal interface for Hubla accounts."""

from hubla_cli.auth import AuthTokens, FirebaseConfigResolver, HublaAuth
from hubla_cli.client import HublaClient
from hubla_cli.errors import (
    AmbiguousMemberError,
    AuthNetworkError,
    CohortReadbackError,
    CommandError,
    ConfirmationRequired,
    CredentialError,
    HublaAuthError,
    HublaContractError,
    HublaError,
    HublaHttpError,
    HublaNetworkError,
    MemberFilterIgnoredError,
    MemberLookupError,
    MemberNotFoundError,
    MfaRequiredError,
    PaginationError,
    PortalSessionExpiredError,
    SignInGateError,
    VerificationCodeError,
)
from hubla_cli.pagination import PaginatedResult, PaginationResult, collect_paginated
from hubla_cli.version import __version__

__all__ = [
    "AuthTokens",
    "AuthNetworkError",
    "AmbiguousMemberError",
    "CohortReadbackError",
    "CommandError",
    "ConfirmationRequired",
    "CredentialError",
    "FirebaseConfigResolver",
    "HublaAuth",
    "HublaAuthError",
    "HublaClient",
    "HublaContractError",
    "HublaError",
    "HublaHttpError",
    "HublaNetworkError",
    "MemberFilterIgnoredError",
    "MemberLookupError",
    "MemberNotFoundError",
    "MfaRequiredError",
    "PaginationError",
    "PortalSessionExpiredError",
    "SignInGateError",
    "VerificationCodeError",
    "PaginatedResult",
    "PaginationResult",
    "collect_paginated",
    "__version__",
]
