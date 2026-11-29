"""Interactive prompts shared by login and the terminal interface."""

from __future__ import annotations

from prompt_toolkit import prompt
from prompt_toolkit.styles import Style

_PROMPT_STYLE = Style.from_dict(
    {
        "prompt": "bold #44d7ff",
    }
)


def prompt_email() -> str:
    """Prompt for a Hubla account email."""
    return prompt(
        [("class:prompt", "E-mail da conta Hubla: ")],
        style=_PROMPT_STYLE,
    ).strip()


def prompt_password() -> str:
    """Prompt for a password with one visible asterisk per character."""
    return prompt(
        "Senha: ",
        is_password=True,
        style=_PROMPT_STYLE,
    )


def prompt_api_token() -> str:
    """Prompt for a Public API integration token without echoing it."""
    return prompt(
        "Token da API pública: ",
        is_password=True,
        style=_PROMPT_STYLE,
    ).strip()


def prompt_verification_code() -> str:
    """Prompt for the 6-digit e-mail code without echoing it."""
    return prompt(
        "Código de verificação (6 dígitos, entrada oculta): ",
        is_password=True,
        style=_PROMPT_STYLE,
    ).strip()
