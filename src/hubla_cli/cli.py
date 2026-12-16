"""Command-line entry point for Hubla CLI."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import typer
from rich.console import Console

from hubla_cli.auth import FirebaseConfigResolver, HublaAuth, format_gate_time
from hubla_cli.catalog import build_catalog, invoke_resource
from hubla_cli.client import BACKENDS, HublaClient, resolve_backend
from hubla_cli.credentials import ApiTokenStore, CredentialStore, SignInGateStore
from hubla_cli.errors import (
    CommandError,
    HublaError,
    HublaHttpError,
    MfaRequiredError,
    PortalSessionExpiredError,
    SignInGateError,
    VerificationCodeError,
)
from hubla_cli.prompts import (
    prompt_api_token,
    prompt_email,
    prompt_password,
    prompt_verification_code,
)
from hubla_cli.public_transport import PublicApiTransport
from hubla_cli.resources.finance import DEFAULT_FINANCE_TIMEZONE
from hubla_cli.skills import install_skill, skill_status
from hubla_cli.transport import BASE_URLS
from hubla_cli.tui import render_data, run_tui
from hubla_cli.version import __version__

app = typer.Typer(
    name="hubla-cli",
    help="Use sua conta Hubla no terminal ou em agentes de IA.",
    no_args_is_help=False,
    invoke_without_command=True,
    add_completion=False,
    rich_markup_mode="rich",
)

sales_app = typer.Typer(help="Vendas, faturas e reembolsos de vendas.")
refunds_app = typer.Typer(help="Solicitações de reembolso.")
subscriptions_app = typer.Typer(help="Assinaturas da conta.")
products_app = typer.Typer(help="Produtos, ofertas e turmas.")
members_app = typer.Typer(help="Membros e acessos.")
analytics_app = typer.Typer(help="Indicadores da conta.")
finance_app = typer.Typer(help="Saldo e movimentações financeiras.")
account_app = typer.Typer(help="Dados da conta.")
agents_app = typer.Typer(help="Hubla Agents: fluxos, conversas e conhecimento.")
skill_app = typer.Typer(help="Instala e verifica a skill para agentes de IA.")

app.add_typer(sales_app, name="sales")
app.add_typer(refunds_app, name="refunds")
app.add_typer(subscriptions_app, name="subscriptions")
app.add_typer(products_app, name="products")
app.add_typer(members_app, name="members")
app.add_typer(analytics_app, name="analytics")
app.add_typer(finance_app, name="finance")
app.add_typer(account_app, name="account")
app.add_typer(agents_app, name="agents")
app.add_typer(skill_app, name="skill")


@dataclass
class RuntimeContext:
    """Global CLI settings inherited by every command."""

    profile: str
    json_output: bool
    console: Console
    account: str | None = None
    backend: str | None = None
    allow_password_login: bool = False


MAX_CODE_ATTEMPTS = 3


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"hubla-cli {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    profile: str = typer.Option(
        "default",
        "--profile",
        "-p",
        help="Perfil local para usar mais de uma conta.",
    ),
    account: str | None = typer.Option(
        None,
        "--account",
        help="userId de uma conta acessível ao colaborador; vale só para este comando.",
    ),
    backend: str | None = typer.Option(
        None,
        "--backend",
        help=(
            "portal (sessão do portal), public (só API pública com token) ou auto "
            "(API pública quando houver equivalente). Padrão: HUBLA_BACKEND ou portal."
        ),
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Retorna um envelope JSON estável para automações e agentes.",
    ),
    allow_password_login: bool = typer.Option(
        False,
        "--allow-password-login",
        help=(
            "Permite, só neste comando, entrar por senha (HUBLA_EMAIL/HUBLA_PASSWORD) "
            "quando não houver sessão salva válida. Pode gerar um e-mail de código."
        ),
    ),
    no_color: bool = typer.Option(
        False,
        "--no-color",
        help="Desativa cores na saída humana.",
    ),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Mostra a versão instalada.",
    ),
) -> None:
    """Use sua conta Hubla no terminal ou em agentes de IA."""
    del version
    runtime = RuntimeContext(
        profile=profile,
        json_output=json_output,
        console=Console(no_color=no_color),
        account=account,
        backend=backend,
        allow_password_login=allow_password_login,
    )
    if backend is not None and backend.strip().lower() not in BACKENDS:
        raise typer.BadParameter("use portal, public ou auto", param_hint="--backend")
    ctx.obj = runtime
    if ctx.invoked_subcommand is None:
        if not sys.stdin.isatty():
            typer.echo(ctx.get_help())
            return
        _execute(ctx, lambda: run_tui(_client(ctx), console=runtime.console))


def _runtime(ctx: typer.Context) -> RuntimeContext:
    if isinstance(ctx.obj, RuntimeContext):
        return ctx.obj
    return RuntimeContext("default", False, Console())


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return {
            "encoding": "base64",
            "content": base64.b64encode(value).decode("ascii"),
            "bytes": len(value),
        }
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Iterator):
        return [_json_safe(item) for item in value]
    return value


def _emit_success(ctx: typer.Context, data: Any, *, title: str = "Resultado") -> None:
    runtime = _runtime(ctx)
    if runtime.json_output:
        typer.echo(
            json.dumps({"ok": True, "data": _json_safe(data)}, ensure_ascii=False)
        )
    elif data is not None:
        render_data(runtime.console, data, title=title)


def _emit_error(ctx: typer.Context, exc: Exception) -> None:
    runtime = _runtime(ctx)
    error: dict[str, Any] = {
        "type": exc.__class__.__name__,
        "message": str(exc),
    }
    if isinstance(exc, HublaHttpError):
        error["status_code"] = exc.status_code
        if exc.data is not None:
            error["details"] = exc.data
    if runtime.json_output:
        typer.echo(json.dumps({"ok": False, "error": error}, ensure_ascii=False))
    else:
        runtime.console.print(f"[bold red]Erro:[/bold red] {exc}")


def _execute(ctx: typer.Context, operation: Callable[[], Any]) -> Any:
    try:
        return operation()
    except (HublaError, ValueError, TypeError, OSError) as exc:
        _emit_error(ctx, exc)
        raise typer.Exit(code=2) from exc


def _parse_object(value: str, option_name: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise CommandError(f"{option_name} não contém JSON válido") from exc
    if not isinstance(parsed, dict):
        raise CommandError(f"{option_name} deve conter um objeto JSON")
    return parsed


def _write_binary(path: Path, content: bytes, *, force: bool) -> dict[str, Any]:
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    if force:
        file_descriptor, temporary_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(content)
            if os.name != "nt":
                temporary_path.chmod(0o600)
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)
    else:
        try:
            file_descriptor = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError as exc:
            raise CommandError(
                f"o arquivo já existe: {path}; use --force para substituir"
            ) from exc
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(content)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    if os.name != "nt":
        path.chmod(0o600)
    return {"path": str(path.resolve()), "bytes_written": len(content)}


def _preflight_binary_output(output: Path | None, *, force: bool) -> Path:
    if output is None:
        raise CommandError(
            "a resposta é binária; informe --output antes de executar a operação"
        )
    path = output.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_dir():
            raise CommandError(f"o destino é um diretório: {path}")
        if not force:
            raise CommandError(
                f"o arquivo já existe: {path}; use --force para substituir"
            )
    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.preflight.",
        suffix=".tmp",
    )
    os.close(file_descriptor)
    Path(temporary_name).unlink(missing_ok=True)
    return path


def _catalog_operation(resource: str, operation_name: str) -> dict[str, Any]:
    catalog = build_catalog()
    resource_data = catalog["resources"].get(resource)
    if resource_data is None:
        raise CommandError(f"recurso desconhecido: {resource}")
    operation = resource_data["operations"].get(operation_name)
    if operation is None:
        raise CommandError(f"operação desconhecida: {resource}.{operation_name}")
    return operation


def _prepare_result(
    result: Any,
    *,
    output: Path | None = None,
    force: bool = False,
) -> Any:
    if isinstance(result, bytes):
        if output is None:
            raise CommandError(
                "a resposta é binária; informe --output para evitar expor a exportação"
            )
        return _write_binary(output, result, force=force)
    return result


def get_client(
    profile: str,
    backend: str | None = None,
    allow_password_login: bool = False,
) -> HublaClient:
    """Build the selected authenticated client. Kept separate for testing."""
    options: dict[str, Any] = {"profile": profile}
    if backend is not None:
        options["backend"] = backend
    if allow_password_login:
        options["allow_password_login"] = True
    return HublaClient.from_profile(**options)


def _client(ctx: typer.Context) -> HublaClient:
    """Resolve a local login and an explicit, per-command collaborator account."""
    runtime = _runtime(ctx)
    arguments: list[Any] = [runtime.profile]
    if runtime.backend is not None or runtime.allow_password_login:
        arguments.append(runtime.backend)
    if runtime.allow_password_login:
        arguments.append(True)
    client = get_client(*arguments)
    if runtime.account is not None:
        if getattr(client, "backend", "portal") != "portal":
            raise CommandError(
                "--account usa a sessão do portal; a API pública usa o token da própria conta"
            )
        return client.assume_account(runtime.account)
    return client


def _environment_session_configured() -> bool:
    """True when the environment supplies a renewable session token."""
    return bool(os.getenv("HUBLA_REFRESH_TOKEN"))


def _environment_password_configured() -> bool:
    return bool(os.getenv("HUBLA_EMAIL") and os.getenv("HUBLA_PASSWORD"))


def interactive_terminal() -> bool:
    """True only when a person can type in this terminal (kept for tests)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _mask_email(email: str) -> str:
    at = email.rfind("@")
    return email if at < 1 else f"{email[0]}***{email[at:]}"


def _file_mode(path: Path) -> str | None:
    try:
        return oct(path.stat().st_mode & 0o777)
    except OSError:
        return None


def _read_verification_code(
    auth: HublaAuth, gate: MfaRequiredError, console: Console
) -> Any:
    """Ask for the e-mail code (hidden) and validate it for the same challenge."""
    for attempt in range(1, MAX_CODE_ATTEMPTS + 1):
        code = prompt_verification_code()
        try:
            return auth.verify_sign_in_code(gate.challenge_id, code)
        except VerificationCodeError as exc:
            if not exc.retryable or attempt == MAX_CODE_ATTEMPTS:
                raise
            console.print(f"[yellow]{exc}. Tente de novo.[/yellow]", highlight=False)
        finally:
            del code
    raise CommandError("código de verificação não confirmado")


def _portal_login(ctx: typer.Context, email: str | None, *, interactive: bool) -> None:
    """Password login plus the official e-mail code step, saving the session."""
    runtime = _runtime(ctx)
    has_terminal = interactive_terminal()
    if interactive and not has_terminal:
        raise CommandError(
            "hubla login --interactive precisa de um terminal interativo; o código "
            "nunca é aceito por argumento, variável de ambiente ou stdin"
        )
    gates = SignInGateStore(profile=runtime.profile)
    wait_until = gates.wait_until()
    if wait_until is not None:
        raise CommandError(
            "a Hubla só permite pedir um novo código a partir de "
            + format_gate_time(wait_until)
            + "; aguarde para não gerar outro e-mail"
        )
    selected_email = (email or prompt_email()).strip()
    if not selected_email:
        raise CommandError("informe o e-mail da conta Hubla")
    password = prompt_password()
    if not password:
        raise CommandError("informe a senha da conta Hubla")
    auth = HublaAuth(email=selected_email, password=password)
    method = "password"
    try:
        try:
            tokens = auth.login()
        except SignInGateError as gate:
            gates.record(
                gate.result,
                next_retry_at=gate.next_retry_at,
                blocked_until=gate.blocked_until,
            )
            if not isinstance(gate, MfaRequiredError) or not has_terminal:
                raise
            runtime.console.print(
                "A Hubla enviou um código de 6 dígitos para "
                f"{_mask_email(selected_email)}. Novo envio só a partir de "
                f"{format_gate_time(gate.next_retry_at)}.",
                highlight=False,
            )
            tokens = _read_verification_code(auth, gate, runtime.console)
            method = "password+email_code"
        account = verify_login(auth)
    finally:
        del password
    if not tokens.refresh_token:
        raise CommandError("a Hubla não retornou uma sessão renovável")
    store = CredentialStore(profile=runtime.profile)
    storage = store.save(
        selected_email,
        tokens.refresh_token,
        details={
            "method": method,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "local_id": tokens.local_id or "",
        },
    )
    gates.clear()
    _emit_success(
        ctx,
        {
            "authenticated": True,
            "email": selected_email,
            "profile": runtime.profile,
            "storage": storage,
            "method": method,
            "account_verified": bool(account is not None),
        },
        title="Login concluído",
    )


def _login_status(ctx: typer.Context) -> None:
    """Report whether a saved portal session works, never using the password."""
    runtime = _runtime(ctx)
    info: dict[str, Any] = {
        "profile": runtime.profile,
        "portal_session": "missing",
        "source": None,
        "password_login_attempted": False,  # nosec B105
    }
    gate = SignInGateStore(profile=runtime.profile).load()
    if gate:
        info["last_gate"] = {
            key: gate[key]
            for key in ("result", "next_retry_at", "blocked_until", "recorded_at")
            if key in gate
        }
    if runtime.profile == "default" and _environment_session_configured():
        info["source"] = "environment"
    else:
        store = CredentialStore(profile=runtime.profile)
        try:
            credentials = store.load()
        except HublaError as exc:
            info["portal_session"] = "unusable"
            info["error"] = str(exc)
            credentials = None
        if credentials is not None:
            info.update(
                {
                    "source": "saved_profile",
                    "email": credentials.email,
                    "storage": credentials.storage,
                    "method": credentials.method,
                    "saved_at": credentials.saved_at,
                    "path": str(store.profile_path),
                    "file_mode": _file_mode(store.profile_path),
                }
            )
    if info["source"] is not None:
        try:
            client = get_client(runtime.profile, "portal")
            client.account.identity()
            info["portal_session"] = "valid"
        except PortalSessionExpiredError as exc:
            info["portal_session"] = "expired"
            info["error"] = str(exc)
        except HublaError as exc:
            info["portal_session"] = "error"
            info["error"] = str(exc)
    if info["portal_session"] == "valid":
        _emit_success(ctx, info, title="Sessão do portal")
        return
    if runtime.json_output:
        typer.echo(
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "type": "PortalSessionStatus",
                        "message": "sessão do portal indisponível: rode hubla login "
                        "--interactive",
                        "status": info,
                    },
                },
                ensure_ascii=False,
            )
        )
    else:
        render_data(runtime.console, info, title="Sessão do portal")
        runtime.console.print(
            "[bold red]Sem sessão válida do portal: rode hubla login "
            "--interactive.[/bold red]"
        )
    raise typer.Exit(code=2)


def verify_login(auth: HublaAuth) -> Any:
    """Verify that a Firebase session can read the associated Hubla account."""
    return HublaClient(auth=auth).account.identity()


@app.command("login")
def login_command(
    ctx: typer.Context,
    email: str | None = typer.Option(
        None,
        "--email",
        help="E-mail da conta. A senha é sempre solicitada de modo interativo.",
    ),
    interactive: bool = typer.Option(
        False,
        "--interactive",
        help=(
            "Login do portal com o código de verificação por e-mail. Exige terminal "
            "interativo; o código é pedido com entrada oculta."
        ),
    ),
    status: bool = typer.Option(
        False,
        "--status",
        help="Diz se a sessão salva do portal funciona, sem login por senha.",
    ),
    api_token: bool = typer.Option(
        False,
        "--api-token",
        help="Salva o token de integração da API pública (pedido de modo oculto).",
    ),
) -> None:
    """Entra na Hubla e salva somente o token renovável, nunca a senha."""

    def operation() -> None:
        runtime = _runtime(ctx)
        if sum((interactive, status, api_token)) > 1:
            raise CommandError("use só uma de --interactive, --status ou --api-token")
        if status:
            _login_status(ctx)
            return
        if api_token:
            token = prompt_api_token()
            transport = PublicApiTransport(token)
            transport.request(
                "POST", "/v1/products/list", json={"page": 1, "pageSize": 1}
            )
            storage = ApiTokenStore(profile=runtime.profile).save(token)
            del token
            _emit_success(
                ctx,
                {
                    "authenticated": True,
                    "profile": runtime.profile,
                    "storage": storage,
                    "backend": "public",
                },
                title="Token da API pública salvo",
            )
            return
        _portal_login(ctx, email, interactive=interactive)

    _execute(ctx, operation)


@app.command("logout")
def logout_command(
    ctx: typer.Context,
    api_token: bool = typer.Option(
        False, "--api-token", help="Remove o token salvo da API pública."
    ),
) -> None:
    """Apaga a sessão renovável salva do perfil (não revoga na Hubla)."""

    def operation() -> None:
        runtime = _runtime(ctx)
        if api_token:
            ApiTokenStore(profile=runtime.profile).delete()
            _emit_success(
                ctx,
                {"publicApiToken": False, "profile": runtime.profile},
                title="Token removido",
            )
            return
        if runtime.profile == "default" and _environment_session_configured():
            raise CommandError(
                "a sessão vem do ambiente; remova HUBLA_REFRESH_TOKEN do processo "
                "que executa o CLI"
            )
        CredentialStore(profile=runtime.profile).delete()
        SignInGateStore(profile=runtime.profile).clear()
        _emit_success(
            ctx,
            {
                "authenticated": False,
                "profile": runtime.profile,
                "server_side_revoked": False,
            },
            title="Logout concluído",
        )

    _execute(ctx, operation)


@app.command("status")
def status_command(ctx: typer.Context) -> None:
    """Confirma o perfil local e testa uma leitura da conta Hubla."""

    def operation() -> None:
        runtime = _runtime(ctx)
        if resolve_backend(runtime.backend) == "public":
            client = _client(ctx)
            probe = client.public_request(
                "POST", "/v1/products/list", json={"page": 1, "pageSize": 1}
            )
            _emit_success(
                ctx,
                {
                    "authenticated": True,
                    "profile": runtime.profile,
                    "backend": "public",
                    "products": (probe or {}).get("total"),
                },
                title="Status da API pública",
            )
            return
        source = "saved_profile"
        email = None
        if runtime.profile == "default" and _environment_session_configured():
            source = "environment"
            email = os.getenv("HUBLA_EMAIL")
        else:
            credentials = CredentialStore(profile=runtime.profile).load()
            email = credentials.email if credentials else None
            if (
                credentials is None
                and runtime.profile == "default"
                and runtime.allow_password_login
                and _environment_password_configured()
            ):
                source = "environment_password"
                email = os.getenv("HUBLA_EMAIL")
        client = _client(ctx)
        account = client.account.identity()
        _emit_success(
            ctx,
            {
                "authenticated": True,
                "profile": runtime.profile,
                "email": email,
                "source": source,
                "selectedAccountUserId": runtime.account,
                "account": account,
            },
            title="Status da conta",
        )

    _execute(ctx, operation)


@app.command("doctor")
def doctor_command(ctx: typer.Context) -> None:
    """Verifica Python, configuração pública, login e acesso à conta."""

    def operation() -> None:
        runtime = _runtime(ctx)
        checks: dict[str, Any] = {
            "python": {
                "ok": sys.version_info >= (3, 10),
                "version": ".".join(map(str, sys.version_info[:3])),
            },
            "firebase_public_config": {"ok": False},
            "credentials": {"ok": False, "profile": runtime.profile},
            "account": {"ok": False},
        }
        try:
            FirebaseConfigResolver().get_api_key()
            checks["firebase_public_config"]["ok"] = True
        except HublaError as exc:
            checks["firebase_public_config"]["error"] = str(exc)
        if runtime.profile == "default" and _environment_session_configured():
            checks["credentials"] = {
                "ok": True,
                "profile": runtime.profile,
                "source": "environment",
            }
            if os.getenv("HUBLA_EMAIL"):
                checks["credentials"]["email"] = os.getenv("HUBLA_EMAIL")
        else:
            try:
                credentials = CredentialStore(profile=runtime.profile).load()
                checks["credentials"]["ok"] = credentials is not None
                checks["credentials"]["source"] = "saved_profile"
                if credentials:
                    checks["credentials"]["email"] = credentials.email
                elif (
                    runtime.profile == "default"
                    and runtime.allow_password_login
                    and _environment_password_configured()
                ):
                    checks["credentials"].update(
                        {"ok": True, "source": "environment_password"}
                    )
                else:
                    checks["credentials"]["hint"] = "rode hubla login --interactive"
            except HublaError as exc:
                checks["credentials"]["error"] = str(exc)

        if checks["credentials"]["ok"]:
            try:
                _client(ctx).account.identity()
                checks["account"] = {"ok": True}
            except (HublaError, ValueError, OSError) as exc:
                checks["account"]["error"] = str(exc)

        checks["ok"] = all(
            item.get("ok", False) for key, item in checks.items() if key != "ok"
        )
        if checks["ok"]:
            _emit_success(ctx, checks, title="Diagnóstico")
            return

        runtime = _runtime(ctx)
        if runtime.json_output:
            typer.echo(
                json.dumps(
                    {
                        "ok": False,
                        "error": {
                            "type": "DoctorError",
                            "message": "uma ou mais verificações falharam",
                            "checks": checks,
                        },
                    },
                    ensure_ascii=False,
                )
            )
        else:
            render_data(runtime.console, checks, title="Diagnóstico")
            runtime.console.print(
                "[bold red]Uma ou mais verificações falharam.[/bold red]"
            )
        raise typer.Exit(code=2)

    _execute(ctx, operation)


@app.command("schema")
def schema_command(
    ctx: typer.Context,
    resource: str | None = typer.Argument(
        None,
        help="Recurso opcional, por exemplo: sales.",
    ),
    operation_name: str | None = typer.Argument(
        None,
        help="Operação opcional, por exemplo: list.",
    ),
) -> None:
    """Lista recursos, operações, parâmetros e risco em formato legível ou JSON."""

    def operation() -> None:
        catalog = build_catalog()
        data: Any = catalog
        if resource is not None:
            resource_data = catalog["resources"].get(resource)
            if resource_data is None:
                raise CommandError(f"recurso desconhecido: {resource}")
            data = resource_data
            if operation_name is not None:
                operation_data = resource_data["operations"].get(operation_name)
                if operation_data is None:
                    raise CommandError(
                        f"operação desconhecida: {resource}.{operation_name}"
                    )
                data = operation_data
        elif operation_name is not None:
            raise CommandError("informe o recurso antes da operação")
        _emit_success(ctx, data, title="Catálogo de comandos")

    _execute(ctx, operation)


@app.command("call")
def call_command(
    ctx: typer.Context,
    resource: str = typer.Argument(help="Grupo de recurso, como sales ou products."),
    operation_name: str = typer.Argument(help="Método público do recurso."),
    params: str = typer.Option(
        "{}",
        "--params",
        help="Parâmetros como um objeto JSON com nomes em snake_case.",
    ),
    confirm: bool = typer.Option(
        False,
        "--confirm",
        help="Autoriza a operação mutável exata depois de revisar alvo e payload.",
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        help="Arquivo para respostas binárias, como exportações.",
    ),
    force: bool = typer.Option(False, "--force", help="Substitui --output existente."),
) -> None:
    """Executa qualquer operação do catálogo público de recursos."""

    def operation() -> None:
        parsed = _parse_object(params, "--params")
        operation_metadata = _catalog_operation(resource, operation_name)
        selected_output = output
        if operation_metadata["binary"]:
            selected_output = _preflight_binary_output(output, force=force)
        result = invoke_resource(
            _client(ctx),
            resource,
            operation_name,
            parsed,
            confirm=confirm,
        )
        result = _prepare_result(result, output=selected_output, force=force)
        _emit_success(ctx, result, title=f"{resource}.{operation_name}")

    _execute(ctx, operation)


@app.command("api")
def api_command(
    ctx: typer.Context,
    service: str = typer.Argument(help="Serviço oficial. Consulte `schema`."),
    method: str = typer.Argument(help="GET, POST, PUT, PATCH ou DELETE."),
    path: str = typer.Argument(help="Caminho relativo dentro do serviço Hubla."),
    params: str = typer.Option("{}", "--params", help="Query string em objeto JSON."),
    body: str = typer.Option("null", "--body", help="Corpo JSON da requisição."),
    bytes_output: bool = typer.Option(
        False,
        "--bytes",
        help="Trata a resposta como dados binários.",
    ),
    confirm: bool = typer.Option(
        False,
        "--confirm",
        help="Obrigatório em toda chamada raw diferente de GET.",
    ),
    output: Path | None = typer.Option(None, "--output"),
    force: bool = typer.Option(False, "--force"),
) -> None:
    """Faz uma chamada avançada a um BFF oficial, com hosts bloqueados."""

    def operation() -> None:
        if service == "public":
            selected = method.upper()
            parsed_query = _parse_object(params, "--params")
            try:
                parsed_json = json.loads(body)
            except json.JSONDecodeError as exc:
                raise CommandError("--body não contém JSON válido") from exc
            client = _client(ctx)
            if getattr(client, "backend", "portal") == "portal":
                client = get_client(_runtime(ctx).profile, "public")
            result = client.public_request(
                selected,
                path,
                params=parsed_query or None,
                json=parsed_json,
                confirm=confirm,
            )
            _emit_success(ctx, result, title=f"{selected} {path}")
            return
        if service not in BASE_URLS:
            raise CommandError(f"serviço desconhecido: {service}")
        selected_method = method.upper()
        if selected_method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise CommandError(f"método HTTP inválido: {method}")
        parsed_params = _parse_object(params, "--params")
        try:
            parsed_body = json.loads(body)
        except json.JSONDecodeError as exc:
            raise CommandError("--body não contém JSON válido") from exc
        selected_output = output
        if bytes_output:
            selected_output = _preflight_binary_output(output, force=force)
        client = _client(ctx)
        response_type = "bytes" if bytes_output else "json"
        if selected_method == "GET":
            result = client.request(
                service,
                selected_method,
                path,
                params=parsed_params,
                json=parsed_body,
                response_type=response_type,
            )
        else:
            result = client.write(
                service,
                selected_method,
                path,
                params=parsed_params,
                json=parsed_body,
                response_type=response_type,
                confirm=confirm,
            )
        result = _prepare_result(result, output=selected_output, force=force)
        _emit_success(ctx, result, title=f"{selected_method} {path}")

    _execute(ctx, operation)


@app.command("tui")
def tui_command(ctx: typer.Context) -> None:
    """Abre a interface interativa e segura de consultas."""
    runtime = _runtime(ctx)
    _execute(ctx, lambda: run_tui(_client(ctx), console=runtime.console))


@skill_app.command("install")
def skill_install_command(
    ctx: typer.Context,
    agent: str = typer.Option(
        "auto",
        "--agent",
        help=(
            "auto, generic, claude, codex, hermes, openclaw, antigravity/agy, "
            "opencode, pi ou all."
        ),
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Substitui uma skill homônima não gerenciada pelo hubla-cli.",
    ),
) -> None:
    """Instala ou atualiza a skill Agent Skills no escopo do usuário."""

    def operation() -> None:
        result = install_skill(agent, force=force)
        conflicts = [item for item in result if item.get("status") == "conflict"]
        if conflicts:
            paths = ", ".join(str(item["path"]) for item in conflicts)
            raise CommandError(
                "skill existente não gerenciada; nada foi sobrescrito em: " + paths
            )
        _emit_success(ctx, result, title="Skill para agentes")

    _execute(ctx, operation)


@skill_app.command("status")
def skill_status_command(
    ctx: typer.Context,
    agent: str = typer.Option("auto", "--agent"),
) -> None:
    """Mostra onde a skill está instalada e se está atualizada."""

    def operation() -> None:
        _emit_success(
            ctx,
            skill_status(agent),
            title="Status da skill",
        )

    _execute(ctx, operation)


@sales_app.command("list")
def sales_list_command(
    ctx: typer.Context,
    start_date: str | None = typer.Option(None, "--start-date"),
    end_date: str | None = typer.Option(None, "--end-date"),
    status: list[str] | None = typer.Option(None, "--status"),
    sale_type: list[str] | None = typer.Option(None, "--type"),
    payment_method: list[str] | None = typer.Option(None, "--method"),
    search: str = typer.Option("", "--search"),
    offer_id: list[str] | None = typer.Option(None, "--offer-id"),
    wallet: str | None = typer.Option(None, "--wallet"),
    all_offers: bool = typer.Option(False, "--all-offers"),
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(25, "--page-size", min=1, max=500),
) -> None:
    """Lista e filtra vendas."""

    def operation() -> None:
        client = _client(ctx)
        result = client.sales.list(
            start_date=start_date,
            end_date=end_date,
            statuses=status,
            types=sale_type,
            methods=payment_method,
            search=search,
            offer_ids=offer_id,
            wallet=wallet,
            has_selected_all=True if all_offers else None,
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Vendas")

    _execute(ctx, operation)


@sales_app.command("get")
def sales_get_command(ctx: typer.Context, invoice_id: str) -> None:
    """Mostra uma venda por ID."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).sales.get(invoice_id),
            title="Venda",
        ),
    )


@sales_app.command("summaries")
def sales_summaries_command(
    ctx: typer.Context,
    start_date: str | None = typer.Option(None, "--start-date"),
    end_date: str | None = typer.Option(None, "--end-date"),
    offer_id: list[str] | None = typer.Option(None, "--offer-id"),
    wallet: str | None = typer.Option(None, "--wallet"),
) -> None:
    """Mostra os totais de vendas para o filtro informado."""

    def operation() -> None:
        result = _client(ctx).sales.summaries(
            start_date=start_date,
            end_date=end_date,
            offer_ids=offer_id,
            wallet=wallet,
        )
        _emit_success(ctx, result, title="Resumo de vendas")

    _execute(ctx, operation)


@sales_app.command("refund")
def sales_refund_command(
    ctx: typer.Context,
    invoice_id: str,
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    """Reembolsa uma venda somente com confirmação explícita."""

    def operation() -> None:
        result = _client(ctx).sales.refund(
            invoice_id,
            confirm=confirm,
        )
        _emit_success(ctx, result, title="Reembolso")

    _execute(ctx, operation)


@refunds_app.command("list")
def refunds_list_command(
    ctx: typer.Context,
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(25, "--page-size", min=1, max=500),
) -> None:
    """Lista solicitações de reembolso do vendedor."""

    def operation() -> None:
        result = _client(ctx).refunds.list(
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Solicitações de reembolso")

    _execute(ctx, operation)


@refunds_app.command("get")
def refunds_get_command(ctx: typer.Context, refund_id: str) -> None:
    """Mostra uma solicitação de reembolso."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).refunds.get(refund_id),
            title="Solicitação de reembolso",
        ),
    )


def _refund_decision(
    ctx: typer.Context,
    refund_id: str,
    action: str,
    confirm: bool,
) -> None:
    def operation() -> None:
        resource = _client(ctx).refunds
        result = getattr(resource, action)(refund_id, confirm=confirm)
        _emit_success(ctx, result, title="Reembolso atualizado")

    _execute(ctx, operation)


@refunds_app.command("accept")
def refunds_accept_command(
    ctx: typer.Context,
    refund_id: str,
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    """Aceita uma solicitação somente com confirmação explícita."""
    _refund_decision(ctx, refund_id, "accept", confirm)


@refunds_app.command("reject")
def refunds_reject_command(
    ctx: typer.Context,
    refund_id: str,
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    """Rejeita uma solicitação somente com confirmação explícita."""
    _refund_decision(ctx, refund_id, "reject", confirm)


@subscriptions_app.command("list")
def subscriptions_list_command(
    ctx: typer.Context,
    start_date: str | None = typer.Option(None, "--start-date"),
    end_date: str | None = typer.Option(None, "--end-date"),
    status: list[str] | None = typer.Option(None, "--status"),
    search: str = typer.Option("", "--search"),
    offer_id: list[str] | None = typer.Option(None, "--offer-id"),
    all_offers: bool = typer.Option(False, "--all-offers"),
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(25, "--page-size", min=1, max=500),
) -> None:
    """Lista e filtra assinaturas."""

    def operation() -> None:
        result = _client(ctx).subscriptions.list(
            start_date=start_date,
            end_date=end_date,
            statuses=status,
            search=search,
            offer_ids=offer_id,
            has_selected_all=True if all_offers else None,
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Assinaturas")

    _execute(ctx, operation)


@subscriptions_app.command("get")
def subscriptions_get_command(ctx: typer.Context, subscription_id: str) -> None:
    """Mostra uma assinatura por ID."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).subscriptions.get(subscription_id),
            title="Assinatura",
        ),
    )


@products_app.command("list")
def products_list_command(
    ctx: typer.Context,
    product_type: list[str] | None = typer.Option(None, "--type"),
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(100, "--page-size", min=1, max=500),
) -> None:
    """Lista produtos."""

    def operation() -> None:
        result = _client(ctx).products.list(
            types=product_type,
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Produtos")

    _execute(ctx, operation)


@products_app.command("get")
def products_get_command(ctx: typer.Context, product_id: str) -> None:
    """Mostra um produto por ID."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).products.get(product_id),
            title="Produto",
        ),
    )


@products_app.command("offers")
def products_offers_command(
    ctx: typer.Context,
    product_id: str,
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(100, "--page-size", min=1, max=500),
    archived: bool = typer.Option(False, "--archived"),
) -> None:
    """Lista as ofertas de um produto."""

    def operation() -> None:
        result = _client(ctx).products.list_offers(
            product_id,
            page=page,
            page_size=page_size,
            archived=archived,
        )
        _emit_success(ctx, result, title="Ofertas")

    _execute(ctx, operation)


@products_app.command("cohorts")
def products_cohorts_command(
    ctx: typer.Context,
    product_id: str,
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(100, "--page-size", min=1, max=500),
) -> None:
    """Lista as turmas de um produto."""

    def operation() -> None:
        result = _client(ctx).products.list_cohorts(
            product_id,
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Turmas")

    _execute(ctx, operation)


@members_app.command("list")
def members_list_command(
    ctx: typer.Context,
    product_id: str | None = typer.Option(None, "--product-id"),
    search: str = typer.Option("", "--search"),
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(25, "--page-size", min=1, max=500),
) -> None:
    """Lista membros ativos."""

    def operation() -> None:
        result = _client(ctx).members.active(
            product_id=product_id,
            search=search,
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Membros ativos")

    _execute(ctx, operation)


@members_app.command("deactivated")
def members_deactivated_command(
    ctx: typer.Context,
    product_id: str | None = typer.Option(None, "--product-id"),
    search: str = typer.Option("", "--search"),
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(25, "--page-size", min=1, max=500),
) -> None:
    """Lista membros desativados."""

    def operation() -> None:
        result = _client(ctx).members.deactivated(
            product_id=product_id,
            search=search,
            page=page,
            page_size=page_size,
        )
        _emit_success(ctx, result, title="Membros desativados")

    _execute(ctx, operation)


@members_app.command("pending")
def members_pending_command(ctx: typer.Context) -> None:
    """Lista convites pendentes."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).members.pending_invites(),
            title="Convites pendentes",
        ),
    )


@analytics_app.command("get")
def analytics_get_command(
    ctx: typer.Context,
    metric: str = typer.Argument(
        help=(
            "net_revenue, sales, refunds, average_ticket, "
            "average_ticket_by_currency, conversion_rate ou abandoned_checkouts."
        )
    ),
    start_date: str = typer.Option(..., "--start-date"),
    end_date: str = typer.Option(..., "--end-date"),
    period: str | None = typer.Option(None, "--period"),
    offer_id: list[str] | None = typer.Option(None, "--offer-id"),
    wallet: str | None = typer.Option(None, "--wallet"),
) -> None:
    """Consulta um indicador por período."""

    def operation() -> None:
        allowed = {
            "net_revenue",
            "sales",
            "refunds",
            "average_ticket",
            "average_ticket_by_currency",
            "conversion_rate",
            "abandoned_checkouts",
        }
        if metric not in allowed:
            raise CommandError(f"métrica desconhecida: {metric}")
        kwargs: dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
            "offer_ids": offer_id,
        }
        if metric == "net_revenue":
            if not period:
                raise CommandError("net_revenue exige --period")
            kwargs["period"] = period
        if wallet is not None:
            if metric in {"average_ticket_by_currency", "abandoned_checkouts"}:
                raise CommandError(f"{metric} não aceita --wallet")
            kwargs["wallet"] = wallet
        resource = _client(ctx).analytics
        result = getattr(resource, metric)(**kwargs)
        _emit_success(ctx, result, title=f"Indicador: {metric}")

    _execute(ctx, operation)


@finance_app.command("forecast")
def finance_forecast_command(
    ctx: typer.Context,
    target_dates: list[str] | None = typer.Option(
        None,
        "--date",
        help=(
            "Data-alvo YYYY-MM-DD. Repita para comparar datas. Sem esta opção, "
            "usa o fim do mês atual e do próximo."
        ),
    ),
    currency: str = typer.Option("BRL", "--currency"),
    timezone: str = typer.Option(DEFAULT_FINANCE_TIMEZONE, "--timezone"),
) -> None:
    """Projeta o saldo sacável em datas futuras a partir do retrato atual."""

    def operation() -> None:
        result = _client(ctx).finance.availability_forecast(
            target_dates=target_dates,
            currency=currency,
            timezone=timezone,
        )
        _emit_success(ctx, result, title="Projeção de saldo para saque")

    _execute(ctx, operation)


@finance_app.command("balance")
def finance_balance_command(
    ctx: typer.Context,
    currency: str | None = typer.Option(None, "--currency"),
) -> None:
    """Mostra o saldo disponível."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).finance.balance(currency),
            title="Saldo",
        ),
    )


@finance_app.command("wallet-report")
def finance_wallet_report_command(
    ctx: typer.Context,
    start_date: str = typer.Option(..., "--start-date"),
    end_date: str = typer.Option(..., "--end-date"),
    currency: str = typer.Option("USD", "--currency"),
    page_size: int = typer.Option(100, "--page-size", min=1, max=100),
    exchange_rate: bool = typer.Option(False, "--exchange-rate"),
) -> None:
    """Extrato paginado e totais assinados da carteira em uma moeda."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).finance.wallet_report(
                start_date=start_date,
                end_date=end_date,
                currency=currency,
                page_size=page_size,
                include_exchange_rate=exchange_rate,
            ),
            title="Relatório da carteira",
        ),
    )


@finance_app.command("statement")
def finance_statement_command(
    ctx: typer.Context,
    params: str = typer.Option("{}", "--params"),
) -> None:
    """Mostra o extrato financeiro."""

    def operation() -> None:
        result = _client(ctx).finance.account_statement(
            params=_parse_object(params, "--params")
        )
        _emit_success(ctx, result, title="Extrato")

    _execute(ctx, operation)


@finance_app.command("movements")
def finance_movements_command(
    ctx: typer.Context,
    params: str = typer.Option("{}", "--params"),
) -> None:
    """Lista movimentações financeiras."""

    def operation() -> None:
        result = _client(ctx).finance.movements(
            params=_parse_object(params, "--params")
        )
        _emit_success(ctx, result, title="Movimentações")

    _execute(ctx, operation)


@account_app.command("show")
def account_show_command(ctx: typer.Context) -> None:
    """Mostra o negócio conectado ou as contas acessíveis ao colaborador."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).account.identity(),
            title="Conta Hubla",
        ),
    )


@account_app.command("profile")
def account_profile_command(ctx: typer.Context) -> None:
    """Mostra o perfil do usuário conectado."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).account.profile(),
            title="Perfil",
        ),
    )


@account_app.command("accessible")
def account_accessible_command(ctx: typer.Context) -> None:
    """Lista as contas às quais o usuário colaborador tem acesso."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).account.my_access(),
            title="Contas acessíveis",
        ),
    )


@agents_app.command("list")
def agents_list_command(
    ctx: typer.Context,
    kind: str = typer.Argument(
        help="workflows, brains, personas, knowledge, channels ou conversations"
    ),
    page: int = typer.Option(1, "--page", min=1),
    page_size: int = typer.Option(25, "--page-size", min=1, max=500),
    search: str = typer.Option("", "--search"),
) -> None:
    """Lista um dos recursos principais do Hubla Agents."""

    def operation() -> None:
        selected = {
            "workflows": "agents_workflows",
            "brains": "agents_brains",
            "personas": "agents_personas",
            "knowledge": "agents_knowledge",
            "channels": "agents_channels",
            "conversations": "agents_conversations",
        }.get(kind)
        if selected is None:
            raise CommandError(
                "kind deve ser workflows, brains, personas, knowledge, "
                "channels ou conversations"
            )
        resource = getattr(_client(ctx), selected)
        if kind == "knowledge":
            result = resource.list(
                {"page": page, "pageSize": page_size, "search": search}
            )
        else:
            result = resource.list(page=page, page_size=page_size, search=search)
        _emit_success(
            ctx,
            result,
            title=f"Hubla Agents: {kind}",
        )

    _execute(ctx, operation)


@agents_app.command("opportunities")
def agents_opportunities_command(ctx: typer.Context) -> None:
    """Consulta oportunidades identificadas pelos agentes."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).agents_insights.opportunities(),
            title="Oportunidades dos agentes",
        ),
    )


@agents_app.command("home")
def agents_home_command(
    ctx: typer.Context,
    start_date: str = typer.Option(..., "--start-date", help="Data YYYY-MM-DD."),
    end_date: str = typer.Option(..., "--end-date", help="Data YYYY-MM-DD."),
) -> None:
    """Consulta os indicadores da página inicial do Hubla Agents."""
    _execute(
        ctx,
        lambda: _emit_success(
            ctx,
            _client(ctx).agents_insights.home(start_date=start_date, end_date=end_date),
            title="Início do Hubla Agents",
        ),
    )


def main() -> None:
    """Run the Typer application."""
    app()


if __name__ == "__main__":
    main()
