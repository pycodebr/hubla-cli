# Autenticação e credenciais

## Fluxo de login

1. `hubla-cli login` pede o e-mail.
2. O prompt de senha usa modo password do `prompt_toolkit`, exibindo um asterisco por caractere.
3. O cliente obtém a configuração pública do Firebase em `https://app.hub.la/__/firebase/init.json`.
4. E-mail e senha são enviados diretamente ao endpoint Firebase usado pelo portal.
5. O ID token valida `/business`. Para um login exclusivamente colaborador, um 404 nessa rota é aceito somente se `/user/roleplay/my-access` retornar ao menos uma conta acessível.
6. Somente depois dessa validação o token renovável é persistido.
7. A variável local que contém a senha é descartada ao sair do fluxo.

O CLI não recebe nem salva a senha em opção de linha de comando. Isso evita que ela apareça no histórico do shell ou na lista de processos.

## Bloqueio de login (`SIGN_IN_GATE`) e código por e-mail

A Hubla registrou uma função de bloqueio no login do Firebase. Quando ela exige verificação, `accounts:signInWithPassword` responde HTTP 400 com `BLOCKING_FUNCTION_ERROR_RESPONSE` e o marcador `SIGN_IN_GATE.<base64url>` na mensagem. O JSON decodificado tem `result` e, conforme o caso, `challengeId` (43 caracteres), `nextRetryDate` ou `blockedUntil`. O CLI decodifica o marcador com as mesmas regras do portal:

| `result` | Erro no CLI | Significado |
| --- | --- | --- |
| `MFA_REQUIRED` | `MfaRequiredError` | A Hubla enviou um código de 6 dígitos ao e-mail; `nextRetryDate` é o primeiro horário para pedir outro. |
| `MFA_BLOCKED` | `SignInGateError` | Tentativas esgotadas até `blockedUntil`. |
| `PASSWORD_CHANGE_REQUIRED` | `SignInGateError` | A Hubla exige troca de senha e enviou o link por e-mail. |
| `USER_DISABLED`, `PROVIDER_NOT_ALLOWED`, `SIGN_IN_UNAVAILABLE` | `SignInGateError` | Conta bloqueada, login por senha não permitido ou indisponível; marcador malformado conta como indisponível. |

Depois de um bloqueio, a mesma instância de `HublaAuth` não tenta a senha de novo: `get_token()`, a repetição após HTTP 401 e `login()` devolvem o mesmo erro sem rede. O `challengeId` fica só em memória e não aparece em `str()`, `repr()`, logs ou arquivos.

`hubla-cli login --interactive` conclui o desafio pelo fluxo oficial do portal:

1. login por senha uma única vez;
2. com `MFA_REQUIRED`, pede o código com entrada oculta (só em terminal interativo; nunca por argumento, ambiente ou stdin redirecionado);
3. `POST https://backend-bff-web.platform.hub.la/api/v1/auth/signin/password/verify-code` com `{"challengeId": "...", "code": 123456}` (número), sem `Authorization`;
4. a resposta `200/201 {"token": "..."}` traz um custom token, trocado em `accounts:signInWithCustomToken` por ID token e token renovável (login por custom token não passa pela função de bloqueio);
5. erros: `verify-code-invalid` (pode digitar de novo, até 3 vezes), `code-expired`, `blocked-user-auth-attempt` (cerca de 15 minutos) e `user-disabled`;
6. lê `/business` e só então salva o token renovável.

O CLI guarda em `profiles/<perfil>.login-gate.json` (`0600`) apenas o resultado e as datas do último bloqueio, nunca o desafio ou o código, e recusa um novo login antes de `nextRetryDate`/`blockedUntil`. O portal não tem opção “confiar neste dispositivo”; ele envia ao BFF o cabeçalho `x-device-data` (impressão digital do navegador, cookie de 30 dias), que o CLI não gera.

## Armazenamento

A ordem é:

1. cofre suportado pela biblioteca `keyring` e pelo sistema operacional;
2. arquivo privado no diretório retornado por `platformdirs`.

O arquivo contém e-mail, tipo de armazenamento, método do login (`password` ou `password+email_code`), data e, apenas no fallback, token renovável. Em POSIX, o diretório recebe `0700` e o arquivo `0600`. A gravação usa arquivo temporário e `os.replace` para evitar perfil parcial. Um arquivo de sessão com permissão para grupo ou outros usuários é recusado até ser corrigido (`chmod 600`).

O token renovável dá acesso de leitura e escrita a tudo o que a conta faz no portal, sem senha e sem novo código, até ser revogado. Para revogar de verdade, troque a senha da conta na Hubla (o Firebase invalida os tokens renováveis) ou peça ao suporte; `logout` apaga só a cópia local.

A senha nunca faz parte do formato salvo.

## Renovação

O ID token fica apenas em memória. Antes da expiração, o cliente usa o token renovável para obter outro. Depois de uma resposta 401, faz uma única renovação forçada e uma única repetição da requisição. Se a Hubla devolver um token renovável novo, ele substitui o salvo no perfil.

Ordem da sessão do portal: `HUBLA_REFRESH_TOKEN` (só no perfil `default`), depois a sessão salva pelo login. Sem sessão, ou com a renovação recusada (`TOKEN_EXPIRED`, `INVALID_REFRESH_TOKEN`, conta desativada), o cliente levanta `PortalSessionExpiredError` (“sessão do portal expirada: rode hubla login --interactive”) e não tenta a senha. Falha de rede na renovação é relatada como erro de rede, não como sessão expirada. O login por senha com `HUBLA_EMAIL`/`HUBLA_PASSWORD` só acontece com `--allow-password-login` ou `HublaClient.from_profile(allow_password_login=True)`; `HublaAuth.from_environment()` também ignora `HUBLA_PASSWORD` sem essa opção.

`hubla-cli login --status` informa se a sessão salva funciona (renova o ID token e lê `/business`), com origem, armazenamento, caminho, permissão do arquivo, método do login e o último bloqueio. Nunca faz login por senha. Código de saída 0 com sessão válida e 2 nos demais casos.

O transporte não implementa repetição automática genérica para timeout ou erro 5xx. Isso evita duplicar operações financeiras ou destrutivas.

## Perfis

Cada `--profile NOME` usa metadados e entrada de cofre próprios. Nomes são validados e não podem conter separador de diretório, o que impede escape do diretório de configuração.

O perfil `default` pode usar `HUBLA_REFRESH_TOKEN` do ambiente e, só com `--allow-password-login`, `HUBLA_EMAIL`/`HUBLA_PASSWORD`. Um perfil nomeado **não** herda essas credenciais: exige seu próprio login salvo. Isso evita consultar ou alterar a conta errada quando o ambiente contém credenciais de outro proprietário.

`--profile` escolhe a identidade que faz login. `--account USER_ID` escolhe, apenas durante um comando, uma conta presente em `account accessible` para a qual aquela identidade recebeu colaboração. O CLI verifica o `userId`, solicita um custom token em `POST /user/roleplay/sign-in`, troca esse token pela sessão Firebase oficial e confere `GET /user/roleplay/reference` antes de executar a ação. O token da conta assumida fica somente em memória, não substitui nem persiste o perfil de login. Não selecione contas por nome ambíguo.

O fluxo de troca de conta foi testado com transportes simulados e validado com um login real de colaborador em leituras de status, produtos e workflows da conta selecionada. O endpoint `/user/roleplay/sign-in` retorna o custom token como texto puro em HTTP 201; ele deve ser lido como texto, sem tentar decodificar JSON ou registrar seu conteúdo. Alterações em produção não foram usadas para validar permissões de escrita.

## Ambientes automatizados

`HUBLA_REFRESH_TOKEN` é a opção preferida para um ambiente efêmero. `HUBLA_EMAIL` e `HUBLA_PASSWORD` também são aceitos, mas o operador deve usar um gerenciador de segredos e impedir que os valores entrem em logs.

`HUBLA_SIGN_KEY` é opcional e apenas substitui a configuração pública descoberta. Uma chave de configuração Firebase exposta ao navegador não substitui as credenciais da conta.

## API pública

`hubla-cli login --api-token` pede o token de integração da API pública sem exibi-lo, faz uma leitura de teste e o
salva no cofre do sistema (ou em `profiles/<perfil>.api.json` com permissão `0600`). `HUBLA_API_TOKEN` no ambiente
tem prioridade. `hubla-cli logout --api-token` remove o token salvo. O token não expira por sessão: revogue-o no
painel da Hubla se vazar.

## Logout

`hubla-cli logout` remove primeiro a entrada correspondente do cofre e só então apaga os metadados do perfil e o registro do último bloqueio de login. Se o cofre estiver bloqueado ou falhar, o comando retorna erro e preserva o perfil para não declarar um logout que não aconteceu. O comando não revoga sessões em outros dispositivos; para isso, use os controles oficiais da conta.

Quando a sessão vem de `HUBLA_REFRESH_TOKEN`, `logout` retorna erro e orienta a remover a variável do processo. `HUBLA_EMAIL`/`HUBLA_PASSWORD` no ambiente não impedem o logout, porque não são usados sem `--allow-password-login`. O CLI não pode apagar o segredo mantido pelo ambiente que o iniciou.
