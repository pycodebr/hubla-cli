"""Cross-platform storage for renewable Hubla sessions."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from platformdirs import user_config_path

from hubla_cli.errors import CredentialError

_PROFILE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SERVICE_PREFIX = "hubla-cli"


# Non-secret metadata kept next to a saved session (never tokens or codes).
SESSION_DETAIL_KEYS = ("method", "saved_at", "local_id")


@dataclass(frozen=True)
class StoredCredentials:
    """Credential material needed to renew a Hubla session."""

    email: str
    refresh_token: str
    storage: str | None = field(default=None, compare=False)
    method: str | None = field(default=None, compare=False)
    saved_at: str | None = field(default=None, compare=False)


def _ensure_private_file(path: Path) -> None:
    """Refuse a session file readable or writable by other users (POSIX)."""
    if os.name == "nt":
        return
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        raise CredentialError("não foi possível verificar o perfil local") from exc
    if mode & 0o077:
        raise CredentialError(
            f"permissões inseguras em {path} ({oct(mode)}); a sessão não foi usada. "
            "Rode chmod 600 no arquivo ou hubla logout e entre de novo"
        )


class CredentialStore:
    """Store refresh tokens in an OS keyring, with a private-file fallback."""

    def __init__(
        self,
        *,
        config_dir: str | Path | None = None,
        profile: str = "default",
        keyring_backend: Any = None,
    ) -> None:
        if not _PROFILE_PATTERN.fullmatch(profile) or profile in {".", ".."}:
            raise CredentialError(
                "perfil inválido; use letras, números, ponto, hífen ou sublinhado"
            )
        self._profile = profile
        self._config_dir = Path(config_dir or user_config_path("hubla-cli"))
        self._profile_path = self._config_dir / "profiles" / f"{profile}.json"
        self._service = f"{_SERVICE_PREFIX}:{profile}"
        self._keyring = self._resolve_keyring(keyring_backend)

    @property
    def profile_path(self) -> Path:
        """Return the profile metadata path without exposing any contents."""
        return self._profile_path

    def save(
        self,
        email: str,
        refresh_token: str,
        *,
        details: dict[str, str] | None = None,
    ) -> str:
        """Persist a refresh token and return the selected storage backend.

        ``details`` accepts only the non-secret keys in ``SESSION_DETAIL_KEYS``.
        """
        if not email or not refresh_token:
            raise CredentialError("e-mail e token de sessão são obrigatórios")
        extra = {
            key: str(value)
            for key, value in (details or {}).items()
            if key in SESSION_DETAIL_KEYS and value
        }

        previous_keyring_email = self._previous_keyring_email()
        previous_keyring_token = None
        previous_keyring_removed = False
        if previous_keyring_email:
            if self._keyring is None:
                raise CredentialError(
                    "o cofre do sistema não está disponível para substituir a sessão"
                )
            try:
                previous_keyring_token = self._keyring.get_password(
                    self._service,
                    previous_keyring_email,
                )
            except Exception as exc:
                raise CredentialError(
                    "não foi possível acessar a sessão anterior no cofre"
                ) from exc
            if previous_keyring_email != email and previous_keyring_token:
                try:
                    self._keyring.delete_password(
                        self._service,
                        previous_keyring_email,
                    )
                    previous_keyring_removed = True
                except Exception as exc:
                    raise CredentialError(
                        "não foi possível remover a sessão anterior do cofre"
                    ) from exc
        storage = "file"
        metadata: dict[str, str] = {
            "email": email,
            "storage": storage,
            **extra,
        }
        if self._keyring is not None:
            try:
                self._keyring.set_password(self._service, email, refresh_token)
            except Exception as exc:  # pragma: no cover - backend-specific failures
                if previous_keyring_email:
                    if previous_keyring_removed and previous_keyring_token:
                        try:
                            self._keyring.set_password(
                                self._service,
                                previous_keyring_email,
                                previous_keyring_token,
                            )
                        except Exception:
                            self._keyring = None
                    raise CredentialError(
                        "não foi possível atualizar a sessão no cofre"
                    ) from exc
                self._keyring = None
            else:
                storage = "keyring"
                metadata["storage"] = storage
        if storage == "file":
            metadata["refresh_token"] = refresh_token

        try:
            self._write_private_json(metadata)
        except CredentialError:
            if storage == "keyring" and self._keyring is not None:
                try:
                    if previous_keyring_email == email and previous_keyring_token:
                        self._keyring.set_password(
                            self._service,
                            email,
                            previous_keyring_token,
                        )
                    else:
                        self._keyring.delete_password(self._service, email)
                        if previous_keyring_removed and previous_keyring_token:
                            self._keyring.set_password(
                                self._service,
                                previous_keyring_email,
                                previous_keyring_token,
                            )
                except Exception:
                    self._keyring = None
            raise
        return storage

    def load(self) -> StoredCredentials | None:
        """Load the current profile or return None when no login exists."""
        if not self._profile_path.exists():
            return None
        try:
            metadata = json.loads(self._profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CredentialError(
                f"perfil local inválido em {self._profile_path}; execute hubla-cli login"
            ) from exc
        if not isinstance(metadata, dict):
            raise CredentialError("perfil local inválido; execute hubla-cli login")
        email = metadata.get("email")
        storage = metadata.get("storage")
        if not isinstance(email, str) or not email:
            raise CredentialError("perfil local sem e-mail; execute hubla-cli login")

        refresh_token = None
        if storage == "file":
            _ensure_private_file(self._profile_path)
        if storage == "keyring":
            if self._keyring is None:
                raise CredentialError(
                    "o cofre do sistema não está disponível; execute hubla-cli login"
                )
            try:
                refresh_token = self._keyring.get_password(self._service, email)
            except Exception as exc:  # pragma: no cover - backend-specific failures
                raise CredentialError(
                    "não foi possível acessar o cofre de credenciais do sistema"
                ) from exc
        elif storage == "file":
            refresh_token = metadata.get("refresh_token")
        else:
            raise CredentialError("perfil local com formato desconhecido")

        if not isinstance(refresh_token, str) or not refresh_token:
            raise CredentialError("sessão local ausente; execute hubla-cli login")
        details = {
            key: value
            for key, value in metadata.items()
            if key in ("method", "saved_at") and isinstance(value, str)
        }
        return StoredCredentials(
            email=email,
            refresh_token=refresh_token,
            storage=storage,
            **details,
        )

    def update_refresh_token(self, refresh_token: str) -> None:
        """Persist a rotated refresh token, keeping the saved metadata."""
        current = self.load()
        if current is None or not refresh_token:
            return
        if current.refresh_token == refresh_token:
            return
        details = {
            "method": current.method or "",
            "saved_at": current.saved_at or "",
        }
        self.save(current.email, refresh_token, details=details)

    def delete(self) -> None:
        """Remove profile metadata and any corresponding keyring secret."""
        email = None
        storage = None
        if self._profile_path.exists():
            try:
                metadata = json.loads(self._profile_path.read_text(encoding="utf-8"))
                if isinstance(metadata, dict):
                    email = metadata.get("email")
                    storage = metadata.get("storage")
            except (OSError, json.JSONDecodeError) as exc:
                raise CredentialError("não foi possível ler o perfil local") from exc
        if storage == "keyring":
            if not isinstance(email, str) or not email:
                raise CredentialError("perfil local sem identidade do cofre")
            if self._keyring is None:
                raise CredentialError(
                    "o cofre do sistema não está disponível; o perfil foi preservado"
                )
            try:
                self._keyring.delete_password(self._service, email)
            except Exception as exc:
                if exc.__class__.__name__ != "PasswordDeleteError":
                    raise CredentialError(
                        "não foi possível remover a sessão do cofre; o perfil foi preservado"
                    ) from exc
        try:
            self._profile_path.unlink(missing_ok=True)
        except OSError as exc:
            raise CredentialError("não foi possível remover o perfil local") from exc

    @staticmethod
    def _resolve_keyring(backend: Any) -> Any:
        if backend is False:
            return None
        if backend is not None:
            return backend
        try:
            import keyring

            selected = keyring.get_keyring()
            if getattr(selected, "priority", 0) <= 0:
                return None
            return keyring
        except Exception:
            return None

    def _previous_keyring_email(self) -> str | None:
        if not self._profile_path.is_file():
            return None
        try:
            metadata = json.loads(self._profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(metadata, dict) or metadata.get("storage") != "keyring":
            return None
        email = metadata.get("email")
        return email if isinstance(email, str) and email else None

    def _write_private_json(self, metadata: dict[str, str]) -> None:
        directory = self._profile_path.parent
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if os.name != "nt":
                directory.chmod(0o700)
            fd, temporary_name = tempfile.mkstemp(
                dir=directory,
                prefix=f".{self._profile}.",
                suffix=".tmp",
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(metadata, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                if os.name != "nt":
                    temporary_path.chmod(0o600)
                os.replace(temporary_path, self._profile_path)
                if os.name != "nt":
                    self._profile_path.chmod(0o600)
            finally:
                temporary_path.unlink(missing_ok=True)
        except OSError as exc:
            raise CredentialError("não foi possível salvar a sessão local") from exc


class ApiTokenStore:
    """Store a Public API integration token per profile (keyring or private file)."""

    _USERNAME = "public-api-token"

    def __init__(
        self,
        *,
        config_dir: str | Path | None = None,
        profile: str = "default",
        keyring_backend: Any = None,
    ) -> None:
        if not _PROFILE_PATTERN.fullmatch(profile) or profile in {".", ".."}:
            raise CredentialError(
                "perfil inválido; use letras, números, ponto, hífen ou sublinhado"
            )
        self._profile = profile
        self._config_dir = Path(config_dir or user_config_path("hubla-cli"))
        self._path = self._config_dir / "profiles" / f"{profile}.api.json"
        self._service = f"{_SERVICE_PREFIX}:{profile}:api"
        self._keyring = CredentialStore._resolve_keyring(keyring_backend)

    @property
    def path(self) -> Path:
        return self._path

    def save(self, token: str) -> str:
        """Persist the token and return the storage backend used."""
        if not isinstance(token, str) or not token:
            raise CredentialError("token da API pública vazio")
        metadata: dict[str, str] = {"storage": "file"}
        if self._keyring is not None:
            try:
                self._keyring.set_password(self._service, self._USERNAME, token)
                metadata["storage"] = "keyring"
            except Exception:  # pragma: no cover - backend-specific failures
                self._keyring = None
        if metadata["storage"] == "file":
            metadata["token"] = token
        self._write(metadata)
        return metadata["storage"]

    def load(self) -> str | None:
        """Return the saved token or None when the profile has no token."""
        if not self._path.exists():
            return None
        try:
            metadata = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CredentialError("token local da API pública ilegível") from exc
        if not isinstance(metadata, dict):
            raise CredentialError("token local da API pública inválido")
        if metadata.get("storage") == "keyring":
            if self._keyring is None:
                raise CredentialError("o cofre do sistema não está disponível")
            try:
                token = self._keyring.get_password(self._service, self._USERNAME)
            except Exception as exc:  # pragma: no cover - backend-specific failures
                raise CredentialError("não foi possível acessar o cofre") from exc
        else:
            token = metadata.get("token")
        return token if isinstance(token, str) and token else None

    def delete(self) -> None:
        """Remove the saved token from the keyring and the profile file."""
        if self._keyring is not None:
            with contextlib.suppress(Exception):  # absent secret is fine
                self._keyring.delete_password(self._service, self._USERNAME)
        try:
            self._path.unlink(missing_ok=True)
        except OSError as exc:
            raise CredentialError("não foi possível remover o token local") from exc

    def _write(self, metadata: dict[str, str]) -> None:
        directory = self._path.parent
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, temporary_name = tempfile.mkstemp(
                dir=directory, prefix=f".{self._profile}.api.", suffix=".tmp"
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(metadata, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                if os.name != "nt":
                    temporary_path.chmod(0o600)
                os.replace(temporary_path, self._path)
            finally:
                temporary_path.unlink(missing_ok=True)
        except OSError as exc:
            raise CredentialError("não foi possível salvar o token local") from exc


class SignInGateStore:
    """Remember, per profile, when Hubla allows the next verification e-mail.

    Only the gate result and dates are stored (file ``0600``); never the
    challenge identifier, the code, the password or a token. The interactive
    login reads it to avoid asking Hubla for another code too early.
    """

    def __init__(
        self,
        *,
        config_dir: str | Path | None = None,
        profile: str = "default",
    ) -> None:
        if not _PROFILE_PATTERN.fullmatch(profile) or profile in {".", ".."}:
            raise CredentialError(
                "perfil inválido; use letras, números, ponto, hífen ou sublinhado"
            )
        self._profile = profile
        self._config_dir = Path(config_dir or user_config_path("hubla-cli"))
        self._path = self._config_dir / "profiles" / f"{profile}.login-gate.json"

    @property
    def path(self) -> Path:
        return self._path

    def record(
        self,
        result: str,
        *,
        next_retry_at: datetime | None = None,
        blocked_until: datetime | None = None,
    ) -> None:
        """Save the latest gate answer (dates in UTC)."""
        metadata = {
            "result": result,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        if next_retry_at is not None:
            metadata["next_retry_at"] = next_retry_at.astimezone(
                timezone.utc
            ).isoformat()
        if blocked_until is not None:
            metadata["blocked_until"] = blocked_until.astimezone(
                timezone.utc
            ).isoformat()
        directory = self._path.parent
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, temporary_name = tempfile.mkstemp(
                dir=directory, prefix=f".{self._profile}.gate.", suffix=".tmp"
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(metadata, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                if os.name != "nt":
                    temporary_path.chmod(0o600)
                os.replace(temporary_path, self._path)
            finally:
                temporary_path.unlink(missing_ok=True)
        except OSError as exc:
            raise CredentialError("não foi possível salvar o estado do login") from exc

    def load(self) -> dict[str, str] | None:
        """Return the saved gate metadata or None."""
        if not self._path.exists():
            return None
        try:
            metadata = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(metadata, dict):
            return None
        return {str(key): str(value) for key, value in metadata.items()}

    def wait_until(self, now: datetime | None = None) -> datetime | None:
        """Return the moment before which a new password login must not run."""
        metadata = self.load()
        if not metadata:
            return None
        current = now or datetime.now(timezone.utc)
        moments = []
        for key in ("next_retry_at", "blocked_until"):
            value = metadata.get(key)
            if not value:
                continue
            try:
                moment = datetime.fromisoformat(value)
            except ValueError:
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            moments.append(moment)
        future = [moment for moment in moments if moment > current]
        return max(future) if future else None

    def clear(self) -> None:
        try:
            self._path.unlink(missing_ok=True)
        except OSError as exc:
            raise CredentialError("não foi possível limpar o estado do login") from exc
