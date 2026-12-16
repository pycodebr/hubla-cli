# Changelog

Todas as mudanças relevantes deste projeto serão registradas aqui.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o projeto usa [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [Não lançado]

## [0.5.0] - 2026-12-16

### Adicionado

- `hubla-cli login --interactive`: login do portal com o código de verificação enviado por e-mail quando a Hubla
  responde `SIGN_IN_GATE` (`MFA_REQUIRED`). Só roda em terminal interativo; o código é pedido com entrada oculta e
  validado em `POST /auth/signin/password/verify-code`, como no portal.
- `hubla-cli login --status`: diz se a sessão salva do portal funciona, sem login por senha (saída 0 ou 2).
- Opção global `--allow-password-login` (biblioteca: `allow_password_login=True`), única forma de permitir login por
  `HUBLA_EMAIL`/`HUBLA_PASSWORD`.
- Erros `SignInGateError`, `MfaRequiredError`, `VerificationCodeError` e `PortalSessionExpiredError`.
- Registro local (`0600`) do último bloqueio de login, sem desafio nem código, para não pedir outro e-mail antes de
  `nextRetryDate`.

### Alterado

- A sessão salva do perfil tem prioridade sobre `HUBLA_EMAIL`/`HUBLA_PASSWORD`; sem sessão, ou com a sessão recusada,
  o cliente falha com “sessão do portal expirada: rode hubla login --interactive” em vez de entrar por senha.
- Token renovável devolvido na renovação substitui o salvo; arquivo de sessão com permissão aberta é recusado.
- `logout` apaga a sessão salva mesmo com `HUBLA_EMAIL`/`HUBLA_PASSWORD` no ambiente (só recusa com
  `HUBLA_REFRESH_TOKEN`).

### Corrigido

- `members.find_exact_by_email` (portal e API pública) não achava o membro quando a busca da Hubla ainda indexava o
  e-mail antigo da conta, embora a listagem já mostrasse o novo. Sem correspondência exata na busca, o cliente lê os
  membros do produto sem termo de busca e compara o e-mail exato; `change_cohorts_with_readback` passa a funcionar
  nesses casos.
- O bloqueio `SIGN_IN_GATE` deixou de aparecer como “credenciais inválidas”, e o cliente não repete o login por senha
  depois dele (nem na repetição após HTTP 401).
- Falha de rede na autenticação é relatada como erro de rede (`AuthNetworkError`).

## [0.4.1] - 2026-11-09

### Corrigido

- `dateStart`/`dateEnd` com fuso são convertidos para UTC antes de ir à API pública, que ignora o fuso do texto
  e cortava o dia de Brasília três horas antes.
- O catálogo de produtos da API pública inclui produtos do tipo combo (ofertas de combos ficavam fora de
  `global_offers` e da conversão de IDs).

## [0.4.0] - 2026-11-09

### Adicionado

- Backend da API pública oficial da Hubla (`--backend public|auto`, `HUBLA_BACKEND`), autenticado pelo token de
  integração (`HUBLA_API_TOKEN` ou `hubla-cli login --api-token`), sem login no portal.
- Vendas, produtos e ofertas, membros, convite gratuito sem oferta, assinaturas por comprador, desativação de
  assinatura, reembolsos e cupons pela API pública, no mesmo formato de resposta do portal.
- `hubla-cli api public <MÉTODO> /v1/...` para chamadas cruas à API pública.
- Espera limitada em HTTP 429 nas leituras da API pública; escritas nunca são repetidas.
- Documentação das lacunas e diferenças em `docs/public-api.md`.

### Corrigido

- A listagem de faturas pela API pública envia `dateStart` para manter o histórico completo, como no portal.

## [0.3.0] - 2026-09-27

### Adicionado

- Relatório paginado das carteiras BRL/USD, cotação atual de saque e filtros da carteira internacional nas vendas e métricas.
- Seleção explícita de conta colaboradora por comando, com token temporário e verificação da conta assumida.
- Hubla Agents: início, conversas, insights, oportunidades, fluxos de agentes, personas, Second Brain, bases de conhecimento e canais.

### Corrigido

- Login de colaborador sem negócio próprio, desde que a Hubla confirme acesso a outras contas.
- Troca de conta colaboradora validada em leituras reais; o token de roleplay chega como texto puro (HTTP 201), não JSON.
- Totais do extrato não duplicam registros de movimentação e a carteira de vendas usa `international` em minúsculas.

## [0.2.1] - 2026-09-04

### Adicionado

- Paginação reconciliada para vendas, assinaturas, ofertas, turmas e membros.
- Leitura de detalhe de turma e das seções da área de membros.
- Busca exata de membro por produto e e-mail, com detecção de resultado ambíguo ou filtro ignorado.
- Troca de turmas com confirmação explícita e readback do conjunto final.
- Snapshot normalizado das seções associadas a uma turma.

## [0.2.0] - 2026-09-04

### Adicionado

- `finance forecast` projeta o saldo disponível para saque em uma ou mais datas. Sem `--date`, compara o último dia do mês atual com o último dia do mês seguinte.
- `finance.all_movements` percorre os cursores do extrato financeiro e elimina movimentos repetidos pelo identificador.
- O resultado separa saldo já disponível, recebíveis com liberação prevista e liberação estimada da reserva de saldo.

### Segurança e integridade

- O cronograma de recebíveis precisa reconciliar exatamente com `receivableInCents`; divergências interrompem a projeção.
- A reserva usa o saldo atual como total obrigatório e informa que a distribuição por data é uma estimativa sujeita a novas vendas, reembolsos e chargebacks.
- O fuso `America/Sao_Paulo` é aplicado por padrão e o pacote inclui a base IANA para manter o mesmo comportamento no Windows.
- A etapa de auditoria de dependências atualiza o `pip` antes da análise para não manter vulnerabilidades do bootstrap da imagem de CI.

## [0.1.2] - 2026-09-03

### Corrigido

- Se um ambiente virtual não tiver `pip` e o `ensurepip` falhar, os instaladores agora recriam o ambiente com o Python gerenciado antes de abortar.
- O instalador do Windows habilita TLS 1.2 sem remover protocolos existentes, inclusive no subprocesso que instala o uv.
- A CI executa o bootstrap completo no Windows PowerShell 5.1, além do PowerShell moderno usado na matriz principal.

## [0.1.1] - 2026-09-03

### Corrigido

- O prompt para agentes agora separa instalação e autenticação: o agente instala o CLI e a skill, mostra `hubla-cli login` e aguarda o usuário concluir o login em outro terminal.
- A skill proíbe executar o login pelo terminal interno do agente ou receber credenciais pelo chat.
- A documentação esclarece que terminal e agente precisam compartilhar computador, usuário do sistema e ambiente.
- Os instaladores agora verificam Python, `venv` e `pip` e instalam automaticamente Python 3.12 via uv quando necessário.

## [0.1.0] - 2026-09-03

### Adicionado

- Cliente Python para recursos de conta, vendas, reembolsos, assinaturas, produtos, membros, métricas, finanças, afiliados, cupons, vitrines, grupos e integrações.
- Login interativo com senha mascarada por asteriscos e persistência somente do token renovável.
- TUI Rich/prompt_toolkit somente leitura.
- Saída JSON estável, catálogo executável e invocação genérica de recursos.
- Travas explícitas para operações mutáveis e exportações sensíveis.
- Instaladores Bash e PowerShell em escopo de usuário.
- Agent Skill com instalação automática para harnesses compatíveis.
- Testes, lint, build e CI multiplataforma.

[Não lançado]: https://github.com/pycodebr/hubla-cli/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/pycodebr/hubla-cli/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/pycodebr/hubla-cli/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/pycodebr/hubla-cli/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/pycodebr/hubla-cli/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/pycodebr/hubla-cli/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/pycodebr/hubla-cli/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/pycodebr/hubla-cli/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/pycodebr/hubla-cli/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/pycodebr/hubla-cli/releases/tag/v0.1.0
