# Hubla CLI

[![CI](https://github.com/pycodebr/hubla-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/pycodebr/hubla-cli/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Use sua conta Hubla pelo terminal ou por qualquer agente de IA com acesso ao computador.

O Hubla CLI reúne autenticação, vendas, reembolsos, assinaturas, produtos, ofertas, turmas, membros, métricas, carteiras BRL/USD, acesso colaborador, Hubla Agents, afiliados, cupons, vitrines, integrações e dados da conta em um único comando. Ele também instala uma [Agent Skill](https://agentskills.io/) para que o agente descubra os recursos e aplique as proteções corretas antes de agir.

> [!IMPORTANT]
> Este é um projeto comunitário e **não oficial**, sem vínculo, suporte ou endosso da Hubla. Ele usa contratos observados no portal web, que podem mudar. Use apenas em uma conta que você tem autorização para acessar.

## O que você recebe

- Instalação com um comando em Linux, macOS ou Windows.
- `hubla-cli login` com a senha mascarada por asteriscos (`*`).
- Senha usada apenas durante o login e nunca salva pelo CLI.
- Token renovável no cofre do sistema quando disponível; fallback em arquivo privado do usuário.
- TUI interativa e somente leitura para quem não quer montar comandos.
- Saída humana com tabelas e saída `--json` estável para agentes e automações.
- Catálogo executável com todos os recursos, parâmetros e indicação de risco.
- Operações de escrita bloqueadas até receberem `--confirm` explicitamente.
- Projeção reconciliada do saldo sacável no fim do mês atual, no mês seguinte ou em datas informadas.
- Skill compatível com o padrão aberto Agent Skills e instalada junto com o CLI.

## Instalação em agentes de IA

Funciona com **Claude Code, Codex, Hermes, OpenClaw, Antigravity (comando `agy`), OpenCode, Pi e outros agentes compatíveis com Agent Skills**.

### Prompt para copiar

Cole o texto abaixo no seu agente:

```text
Instale o Hubla CLI seguindo o README deste repositório:
https://github.com/pycodebr/hubla-cli

Instale também a skill com:
hubla-cli --json skill install --agent auto

Não execute `hubla-cli login` pelo seu terminal interno, porque esse comando exige interação direta com o usuário.

Quando a instalação terminar:
1. Confirme o caminho em que o hubla-cli foi instalado.
2. Mostre o comando `hubla-cli login` para eu executar em um terminal separado.
3. Pare e aguarde eu responder “autenticado”.
4. Depois que eu responder, execute:
   hubla-cli --json status
5. Se o status estiver válido, use a skill hubla-cli para atender meus pedidos.

Nunca peça que eu envie e-mail, senha, token ou código de autenticação pelo chat.
```

O instalador sempre grava uma cópia em `~/.agents/skills/hubla-cli`, o caminho compartilhado pelo padrão Agent Skills. Quando detecta um agente com diretório próprio, também instala ali. Uma skill existente, modificada manualmente ou localizada em diretório simbólico não é sobrescrita automaticamente.

### Finalize o login no seu terminal

O agente deve parar depois da instalação. Abra outro terminal no mesmo computador e execute:

```bash
hubla-cli login
```

Depois responda ao agente:

```text
autenticado
```

O agente poderá confirmar a conexão com `hubla-cli --json status`. Isso funciona porque a credencial fica no cofre ou no perfil do usuário; o agente acessa somente o token renovável já armazenado e não precisa conhecer sua senha.

O terminal separado precisa usar o mesmo usuário do sistema e o mesmo ambiente em que o CLI foi instalado. Se o agente estiver em uma VPS, faça o login por SSH nessa VPS. Um terminal local não compartilha credenciais automaticamente com containers, sandboxes ou máquinas remotas.

## Instalação no terminal

### Pré-requisitos automáticos

- Linux e macOS precisam de `curl` ou `wget` para baixar os instaladores.
- Windows precisa de PowerShell 5.1 ou superior.
- Python não precisa estar instalado previamente. O script procura Python 3.10 ou superior e, se não encontrar uma versão compatível ou o módulo `venv`, instala automaticamente um Python 3.12 gerenciado com uma versão fixada do [uv](https://docs.astral.sh/uv/), sem `sudo` e sem acesso administrativo.
- O script também verifica o `pip`, instala-o com `ensurepip` quando necessário e só então instala o Hubla CLI e a skill.

Quem já possui Python compatível continua usando a instalação existente. Para escolher explicitamente um interpretador, defina `HUBLA_CLI_PYTHON`.

### Linux e macOS

```bash
curl -fsSL https://raw.githubusercontent.com/pycodebr/hubla-cli/main/install.sh | bash
```

### Windows PowerShell

```powershell
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; irm https://raw.githubusercontent.com/pycodebr/hubla-cli/main/install.ps1 | iex
```

O prefixo habilita TLS 1.2 no Windows PowerShell 5.1 sem remover protocolos já configurados.

Os scripts verificam os pré-requisitos, instalam o que estiver ausente no escopo do usuário, criam um ambiente Python isolado, instalam `hubla-cli` a partir deste repositório, adicionam o comando ao `PATH` e instalam a skill. Não precisam de acesso administrativo.

Se quiser revisar antes de executar, abra [install.sh](install.sh) ou [install.ps1](install.ps1).

### Instalação manual para desenvolvedores

```bash
git clone https://github.com/pycodebr/hubla-cli.git
cd hubla-cli
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
hubla-cli skill install --agent auto
```

No Windows, ative com `.venv\Scripts\Activate.ps1`.

## Login

Depois da instalação:

```bash
hubla-cli login
```

O terminal pede o e-mail e a senha. Cada caractere da senha aparece como `*`:

```text
E-mail da conta Hubla: voce@exemplo.com
Senha: ************
```

O CLI valida a sessão antes de salvá-la. A senha não vai para arquivo, cofre, log ou repositório. Apenas o token renovável é persistido:

- macOS e Windows: cofre nativo quando o backend do sistema está disponível;
- Linux com Secret Service: cofre do sistema;
- fallback: arquivo do perfil com permissão `0600` dentro do diretório de configuração do usuário.

Confira a conexão:

```bash
hubla-cli status
hubla-cli --json status
```

Saia e apague a sessão local:

```bash
hubla-cli logout
```

Se a sessão vier de `HUBLA_REFRESH_TOKEN` no ambiente, `logout` não declara sucesso: remova a variável no processo ou no gerenciador de segredos que iniciou o CLI. `logout` apaga só a cópia local; não revoga a sessão na Hubla.

### Código de verificação por e-mail (`SIGN_IN_GATE`)

A Hubla pode exigir, depois da senha, um código de 6 dígitos enviado ao e-mail da conta. O login por senha responde então com `SIGN_IN_GATE` (`MFA_REQUIRED`) e o CLI mostra essa causa, nunca “credenciais inválidas”. Cada login por senha pode gerar um novo e-mail, por isso o CLI não repete a tentativa.

Quem recebe o código entra uma vez, no próprio terminal (mesmo computador e usuário do sistema):

```bash
hubla-cli login --interactive
```

O comando só roda em terminal interativo, pede e-mail, senha e o código (entrada oculta) e valida pelo mesmo fluxo do portal. O código nunca é aceito por argumento, variável de ambiente ou stdin redirecionado. Até três códigos errados podem ser digitados para o mesmo desafio; depois disso, ou com código expirado, rode de novo depois do horário de reenvio informado (o CLI recusa um novo login antes disso para não gerar outro e-mail).

A sessão renovável fica salva no perfil e os comandos seguintes só a renovam, sem senha. Para conferir sem tentar login por senha:

```bash
hubla-cli --json login --status    # código 0 = sessão válida; 2 = ausente, expirada ou com erro
```

Sem sessão salva, ou com a sessão recusada pela Hubla, o CLI falha com `sessão do portal expirada: rode hubla login --interactive` e **não** usa `HUBLA_EMAIL`/`HUBLA_PASSWORD`. A tentativa por senha só acontece com a opção explícita `--allow-password-login` (biblioteca: `allow_password_login=True`), que pode gerar um e-mail de código.

CAPTCHA e outras verificações continuam no fluxo oficial. O CLI não tenta contornar essas proteções.

## API pública oficial (token de integração)

A Hubla vai desativar o acesso aos BFFs do portal feito com login de usuário. O CLI passa a usar a
[API pública oficial](https://backend-bff-public-api.platform.hub.la/swagger/v1#description/introduction)
com o token de integração criado no painel da Hubla.

```bash
hubla-cli login --api-token          # pede o token de modo oculto e testa uma leitura
hubla-cli --backend public status
hubla-cli --backend auto sales list  # API pública quando houver equivalente, portal no resto
```

Em automações, defina `HUBLA_API_TOKEN` e `HUBLA_BACKEND` no ambiente:

| Backend | O que faz |
|---|---|
| `portal` (padrão nesta versão) | Usa os BFFs do portal com a sessão do `hubla-cli login`. |
| `public` | Usa só a API pública; operações sem equivalente falham com `PublicApiUnsupported`. |
| `auto` | Usa a API pública em tudo que ela cobre e o portal no restante. |

Com `public` ou `auto`, os métodos cobertos devolvem o mesmo formato do portal (por exemplo `offers[].id`,
`memberRef`, `amount.paidCents`, `payerSession.utmSource`), além dos campos originais da API pública. Fatias
cobertas: vendas (listagem, detalhe e totais calculados), produtos e ofertas, membros (participantes),
convite gratuito sem oferta, assinaturas por comprador, desativação de assinatura, reembolsos e cupons.
Detalhes, campos que a API pública não oferece e diferenças de comportamento estão em
[docs/public-api.md](docs/public-api.md).

## TUI interativa

Rode sem argumentos em um terminal interativo ou use:

```bash
hubla-cli tui
```

A TUI oferece um menu visual para conta, vendas, produtos, assinaturas e saldo. Ela é **somente leitura**: nenhuma ação financeira, destrutiva ou de acesso aparece no menu.

## Uso rápido

```bash
# Conta conectada
hubla-cli account show

# Vendas recentes
hubla-cli sales list --page-size 25

# Buscar uma venda por e-mail
hubla-cli sales list --search cliente@example.com

# Produtos, ofertas e turmas
hubla-cli products list
hubla-cli products offers PRODUCT_ID
hubla-cli products cohorts PRODUCT_ID

# Assinaturas e membros
hubla-cli subscriptions list --page-size 25
hubla-cli members list --product-id PRODUCT_ID

# Saldo
hubla-cli finance balance

# Projeção para o fim do mês atual e do próximo
hubla-cli finance forecast

# Projeção para datas específicas
hubla-cli finance forecast --date 2026-09-30 --date 2026-10-31

# Carteira em dólar e extrato consolidado (até 90 dias por consulta)
hubla-cli finance balance --currency USD
hubla-cli finance wallet-report --currency USD \
  --start-date 2026-09-01T00:00:00-03:00 \
  --end-date 2026-09-27T23:59:59-03:00

# Vendas da carteira internacional
hubla-cli sales list --wallet international --page-size 25

# Hubla Agents
hubla-cli agents home --start-date 2026-09-01 --end-date 2026-09-27
hubla-cli agents list workflows
hubla-cli agents list knowledge --page-size 10
hubla-cli agents list conversations --page-size 10
hubla-cli agents opportunities
```

Uma pessoa que é apenas colaboradora pode receber 404 em `/business`, mas o login funciona se a Hubla confirmar acesso a outras contas. Use um perfil de login diferente do proprietário:

```bash
hubla-cli --profile equipe login
hubla-cli --profile equipe account accessible
hubla-cli --profile equipe --account USER_ID_DA_CONTA --json status
hubla-cli --profile equipe --account USER_ID_DA_CONTA --json agents list workflows
```

O `USER_ID_DA_CONTA` deve vir exatamente da lista `account accessible`. `--account` vale apenas para o comando atual e não salva a sessão da conta assumida. Sem ele, o CLI usa o perfil de login e não muda silenciosamente de negócio. Perfis nomeados não herdam credenciais do ambiente pertencentes ao perfil padrão.

Para Second Brain, personas, bases de conhecimento, canais, conversas, métricas e suas alterações, use `hubla-cli --json schema agents_brains` (ou `agents_workflows`, `agents_conversations`, `agents_insights`, `agents_personas`, `agents_knowledge`, `agents_channels`) e `hubla-cli --json call RECURSO OPERAÇÃO --params '{...}'`. Mudanças exigem `--confirm` após revisar o alvo. Os contratos são internos ao portal e os DTOs de escrita não foram testados com mutações em produção.

Para agentes e scripts, coloque `--json` antes do grupo:

```bash
hubla-cli --json sales list --page-size 25
```

Resposta de sucesso:

```json
{"ok": true, "data": {"items": []}}
```

Resposta de erro:

```json
{"ok": false, "error": {"type": "CredentialError", "message": "..."}}
```

## Todos os comandos

### Comandos principais

| Comando | Função |
| --- | --- |
| `login` | Autentica de modo interativo e salva somente o token renovável (`--interactive` com o código por e-mail, `--status` para conferir a sessão). |
| `logout` | Apaga a sessão salva do perfil atual (não revoga na Hubla). |
| `status` | Testa a sessão e lê a conta conectada. |
| `doctor` | Verifica Python, configuração pública, credenciais e acesso à conta. |
| `tui` | Abre a interface interativa somente leitura. |
| `schema` | Mostra recursos, operações, parâmetros e se há alteração de estado. |
| `call` | Executa qualquer método público do catálogo. |
| `api` | Acesso avançado a uma rota relativa em um host Hubla permitido. |
| `sales` | Atalhos para vendas e faturas. |
| `refunds` | Atalhos para solicitações de reembolso. |
| `subscriptions` | Atalhos para assinaturas. |
| `products` | Atalhos para produtos, ofertas e turmas. |
| `members` | Atalhos para membros e convites. |
| `analytics` | Atalhos para indicadores. |
| `finance` | Atalhos para saldo e movimentações. |
| `account` | Atalhos para negócio e perfil. |
| `agents` | Atalhos para Hubla Agents; gestão completa disponível no catálogo. |
| `skill` | Instala ou verifica a skill nos agentes. |

Opções globais:

```text
--profile, -p NOME   Seleciona uma conta local
--json               Ativa o envelope JSON estável
--no-color           Desativa cores
--version            Mostra a versão
--help               Mostra a ajuda
```

### Atalhos por grupo

| Grupo | Subcomandos documentados |
| --- | --- |
| `sales` | `sales list`, `sales get`, `sales summaries`, `sales refund` |
| `refunds` | `refunds list`, `refunds get`, `refunds accept`, `refunds reject` |
| `subscriptions` | `subscriptions list`, `subscriptions get` |
| `products` | `products list`, `products get`, `products offers`, `products cohorts` |
| `members` | `members list`, `members deactivated`, `members pending` |
| `analytics` | `analytics get` |
| `finance` | `finance balance`, `finance forecast`, `finance statement`, `finance movements` |
| `account` | `account show`, `account profile` |
| `skill` | `skill install`, `skill status` |

Cada nível tem ajuda própria:

```bash
hubla-cli --help
hubla-cli sales --help
hubla-cli sales list --help
```

## Catálogo completo para agentes

Os atalhos cobrem o uso diário. O comando `call` cobre toda a biblioteca: afiliados, cupons, vitrines, integrações, grupos, configurações de produtos, trial, parcelas, colaboradores e outras operações.

Descubra antes de executar:

```bash
hubla-cli --json schema
hubla-cli --json schema products
hubla-cli --json schema products list_offers
```

Execute com parâmetros em `snake_case`:

```bash
hubla-cli --json call products list_offers \
  --params '{"product_id":"PRODUCT_ID","page_size":100}'
```

A [referência completa de operações](docs/command-reference.md) enumera todos os métodos disponíveis. O [mapa de API](docs/api-map.md) documenta os contratos conhecidos do portal.

## Datas, ofertas e paginação

Use datas ISO 8601 com fuso explícito quando a pergunta depende do dia comercial:

```bash
hubla-cli --json sales list \
  --start-date 2026-01-01T00:00:00-03:00 \
  --end-date 2026-01-31T23:59:59-03:00 \
  --status paid
```

Sem `--offer-id`, o cliente descobre as ofertas visíveis da conta. Para um recorte exato, informe cada ID:

```bash
hubla-cli --json sales list --offer-id OFFER_ID
```

Os comandos de lista expõem `--page` e `--page-size`. Um agente que precisa de todos os registros deve paginar até reconciliar o total declarado pela resposta ou receber uma página vazia.

## Projeção de saldo para saque

O comando abaixo retorna duas projeções por padrão: o último dia do mês atual e o último dia do mês seguinte.

```bash
hubla-cli --json finance forecast
```

Para consultar uma ou mais datas específicas:

```bash
hubla-cli --json finance forecast \
  --date 2026-09-30 \
  --date 2026-10-31
```

Cada item de `forecasts` apresenta:

- `availableNowInCents`: saldo já disponível no momento da consulta;
- `receivableReleasingInCents`: recebíveis atuais com data de liberação até a data-alvo;
- `reserveReleasingInCents`: parte estimada da reserva atual liberada até a data-alvo;
- `projectedAvailableInCents`: soma dos três componentes;
- `remainingReceivableInCents` e `remainingReservedInCents`: valores ainda pendentes depois da data-alvo.

O cronograma de recebíveis usa as datas de liberação retornadas pela Hubla e precisa reconciliar exatamente com `receivableInCents`. Se o portal retornar dados incompletos ou incompatíveis, o comando falha em vez de apresentar um total parcial.

O portal não fornece uma agenda futura para a reserva de saldo. O CLI distribui `reservedInCents` pelas vendas conhecidas ainda dentro da regra de 30 dias. Essa parte é marcada com `reserveScheduleEstimated: true`. A projeção considera somente o retrato atual e não inclui novas vendas, reembolsos ou chargebacks depois da consulta. A taxa de saque também não é descontada. Rode o comando novamente quando a data estiver próxima.

## Operações que alteram a conta

Operações mutáveis são bloqueadas por padrão:

```bash
hubla-cli --json sales refund INVOICE_ID
```

O comando acima falha sem `--confirm`. Fluxo correto:

```bash
# 1. Ler e conferir o alvo
hubla-cli --json sales get INVOICE_ID

# 2. Executar uma vez após a confirmação específica do usuário
hubla-cli --json sales refund INVOICE_ID --confirm

# 3. Ler novamente e validar o estado
hubla-cli --json sales get INVOICE_ID
```

O mesmo princípio vale para saques, cancelamentos, convites, alterações de acesso, produtos, ofertas, turmas, colaboradores, integrações e cupons. Não repita escritas automaticamente depois de timeout, erro 5xx ou resposta ambígua.

## Exportações

Respostas binárias exigem `--output` para evitar que dados de uma exportação sejam despejados no terminal ou no log do agente:

```bash
hubla-cli --json call sales export \
  --params '{"offer_ids":["OFFER_ID"],"has_selected_all":false}' \
  --confirm \
  --output ./vendas.xlsx
```

O CLI não substitui um arquivo existente sem `--force`.

## Perfis para mais de uma conta

```bash
hubla-cli --profile pessoal login
hubla-cli --profile empresa login

hubla-cli --profile empresa --json sales list
hubla-cli --profile pessoal logout
```

O nome do perfil aceita letras, números, ponto, hífen e sublinhado. Cada perfil mantém seu próprio token.

## Skill e compatibilidade com agentes

```bash
hubla-cli --json skill install --agent auto
hubla-cli --json skill status --agent auto
```

Alvos suportados:

| Agente | Local global usado |
| --- | --- |
| Codex, OpenCode e Pi | `~/.agents/skills/hubla-cli` |
| Claude Code | `~/.claude/skills/hubla-cli` |
| Hermes | `$HERMES_HOME/skills/hubla-cli` ou `~/.hermes/skills/hubla-cli` |
| OpenClaw | `$OPENCLAW_STATE_DIR/skills/hubla-cli` ou `~/.openclaw/skills/hubla-cli` |
| Antigravity | `~/.gemini/config/skills/hubla-cli` |
| Outros compatíveis | `~/.agents/skills/hubla-cli` |

Use `--agent claude`, `--agent hermes`, `--agent openclaw`, `--agent antigravity` (ou `--agent agy`), `--agent codex`, `--agent opencode`, `--agent pi`, `--agent generic` ou `--agent all` para escolher explicitamente.

O arquivo distribuído está em [`skills/hubla-cli/SKILL.md`](skills/hubla-cli/SKILL.md), portanto também pode ser revisado antes da instalação.

## API avançada

Quando um recurso ainda não estiver encapsulado, `api` aceita apenas um serviço conhecido e um caminho relativo. URLs completas e hosts externos são rejeitados.

```bash
# GET não exige confirmação
hubla-cli --json api web GET /business

# Toda chamada raw diferente de GET exige confirmação
hubla-cli --json api web POST /rota-conhecida \
  --body '{"campo":"valor"}' \
  --confirm
```

Serviços: `web`, `product`, `members_area`, `access`, `creators`, `crm`, `data`, `pay`, `member_portal`, `certificate` e `functions`.

## Uso como biblioteca Python

```python
from hubla_cli import HublaClient

client = HublaClient.from_profile()
products = client.products.list(page_size=100)
sales = client.sales.list(statuses=["paid"], page_size=25)
```

Toda escrita na biblioteca também exige `confirm=True`.

## Variáveis de ambiente

Úteis em automações controladas e ambientes sem armazenamento local:

| Variável | Uso |
| --- | --- |
| `HUBLA_EMAIL` | E-mail da conta. |
| `HUBLA_PASSWORD` | Senha; só é usada com `--allow-password-login`. Prefira `login --interactive`. |
| `HUBLA_REFRESH_TOKEN` | Token renovável fornecido externamente. |
| `HUBLA_SIGN_KEY` | Sobrescreve a configuração pública descoberta automaticamente. |
| `HUBLA_TIMEOUT` | Timeout em segundos. |
| `HUBLA_REQUEST_ID` | Ativa ou desativa `x-request-id`. |
| `HUBLA_CLI_AGENT` | Alvo usado pelo instalador de skill. |
| `HUBLA_CLI_VERSION` | Versão publicada instalada pelos scripts. |
| `HUBLA_CLI_PYTHON` | Caminho de um Python 3.10+ que deve ser usado. |
| `HUBLA_CLI_MANAGED_PYTHON_VERSION` | Versão gerenciada instalada quando Python está ausente; padrão `3.12`. |
| `HUBLA_CLI_UV_VERSION` | Versão do bootstrap uv; padrão fixado pelo release. |
| `HUBLA_CLI_HOME` | Diretório do ambiente isolado do instalador. |
| `HUBLA_CLI_BIN_DIR` | Diretório dos wrappers do comando. |

Não coloque credenciais no repositório nem em comandos que ficam no histórico do shell.

## Atualização

Rode novamente o instalador do seu sistema. Ele atualiza o ambiente isolado e a skill gerenciada.

## Solução de problemas

### `hubla-cli: command not found`

No Linux ou macOS, abra um novo terminal. Para a sessão atual:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

No Windows, abra um novo PowerShell para carregar o `PATH` de usuário atualizado.

### Login inválido

Confira o e-mail e a senha no portal Hubla. Muitas tentativas podem bloquear temporariamente o login. Se a mensagem citar `SIGN_IN_GATE`/`MFA_REQUIRED`, a senha está certa e a Hubla espera o código do e-mail: rode `hubla-cli login --interactive` uma vez, no terminal de quem recebe o código, sem repetir o login por scripts.

### A API retornou 404 ou 422

Atualize o CLI. Se persistir, o contrato do portal pode ter mudado. Abra uma issue sem incluir e-mail, token, senha, cookie, payload pessoal ou cabeçalhos de autenticação.

### A skill não apareceu

```bash
hubla-cli --json skill status --agent auto
hubla-cli --json skill install --agent NOME_DO_AGENTE
```

Alguns agentes carregam novas skills apenas em uma sessão nova.

## Desenvolvimento

```bash
git clone https://github.com/pycodebr/hubla-cli.git
cd hubla-cli
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
pytest --cov=hubla_cli --cov-report=term --cov-fail-under=80 -q
ruff check .
ruff format --check .
mypy src/hubla_cli --ignore-missing-imports --check-untyped-defs
python -m build
```

Leia [CONTRIBUTING.md](CONTRIBUTING.md) antes de enviar mudanças e [SECURITY.md](SECURITY.md) antes de relatar uma vulnerabilidade.

## Licença

[MIT](LICENSE). Hubla e demais marcas citadas pertencem aos seus respectivos titulares.
