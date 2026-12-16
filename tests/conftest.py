"""Shared test safety: tests never reach Hubla/Firebase nor touch real profiles."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import requests


class NetworkBlockedError(AssertionError):
    """Raised when a test tries to open a real HTTP connection."""


@pytest.fixture(autouse=True)
def block_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any real HTTP request so a test can never log in or write for real."""

    def refuse(self: Any, method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        raise NetworkBlockedError(f"rede real bloqueada nos testes: {method} {url}")

    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture(autouse=True)
def isolate_hubla_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Hide the operator's HUBLA_* variables and real profile directory."""
    for name in list(os.environ):
        if name.startswith("HUBLA_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    # platformdirs ignores XDG_* on Windows and macOS: point the CLI's config and
    # cache directories at the test's own folder so state never leaks between tests.
    monkeypatch.setattr(
        "hubla_cli.credentials.user_config_path",
        lambda appname=None, *args, **kwargs: tmp_path / "xdg-config" / str(appname),
    )
    monkeypatch.setattr(
        "hubla_cli.resources.public.user_cache_path",
        lambda appname=None, *args, **kwargs: tmp_path / "xdg-cache" / str(appname),
    )
    # Linux CI has no system keyring; macOS and Windows do. Use the same file
    # backend everywhere unless a test injects its own keyring explicitly.
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:  # pragma: no cover - keyring is an optional extra
        return
    monkeypatch.setattr(keyring, "get_keyring", lambda: fail.Keyring())
