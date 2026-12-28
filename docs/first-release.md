# Primeira publicação: Google Play e TestFlight

Este roteiro leva um app que já compila até a primeira instalação por testadores.
Você precisa administrar o repositório do app e ter acesso à conta de desenvolvedor
da loja escolhida. Para fazer só iOS, siga a preparação e pule para [Apple](#apple).

| Ambiente | Android | iOS |
| --- | --- | --- |
| `signed` | Gera APK e AAB assinados | Gera IPA para a App Store |
| `internal` | Envia um novo AAB ao teste interno | Envia um novo IPA ao TestFlight |

`internal` recompila o projeto. Cada execução usa uma plataforma. A publicação
para o público vem [depois dos testes](#distribuição-pública).

## Preparação

Se o app usa [assinatura em runners separados](isolated-release.md),
siga a tabela desse fluxo ao cadastrar credenciais. A chave de assinatura
fica apenas em `signed` ou `signed-ios`. No iOS esse fluxo exige o certificado
de distribuição e o perfil do app, além da chave de API para o envio.

Opcional: para [separar as chaves por plataforma](release-approval.md#optional-isolation-by-platform),
substitua `signed` e `internal` nos comandos `gh` e `send_file` pelos nomes
dos ambientes GitHub de cada plataforma. Mantenha os nomes originais no
`release.toml` e na CLI. A aprovação pode ser configurada separadamente.

1. Na raiz do app, confira o `release.toml`. `android.package_name` deve coincidir
   com o `applicationId` de release; `ios.bundle_id`, com o Bundle Identifier do
   target. Confira também o scheme compartilhado e o projeto ou workspace do Xcode.
   Se ainda não tem configuração, siga o [início rápido](../README.md#quick-start).
   Este roteiro usa assinatura Android `injected` e iOS `automatic`. Confira os
   destinos antes de continuar:

   ```toml
   [environments.signed]
   destinations = ["artifacts"]

   [environments.internal]
   destinations = ["play", "testflight"]

   [environments.internal.play]
   track = "internal"
   ```

2. No GitHub do **app**, abra **Settings → Environments**. Crie ou confira
   `signed` e `internal`. Restrinja os dois à branch de lançamento. Configure
   a [aprovação](release-approval.md) antes de cadastrar chaves. Proteja também
   `signed` se ele receber credenciais que permitem publicar. Se o plano não
   permitir a proteção necessária, use a [execução local](#execução-local).
3. Confira `.github/workflows/release.yml`. Em um job próprio, use
   `environment: ${{ inputs.environment }}` e passe os secrets ao passo de
   deploy. Com o workflow reutilizável da v2.6.0, passe também
   `github-environment: ${{ inputs.environment }}` em `with`, como no
   [exemplo](release-approval.md#3-point-the-workflow-at-it). O `adopt`
   não adiciona esse campo automaticamente. Limite as escolhas do formulário
   aos ambientes configurados.
4. Para os comandos abaixo, abra **Bash** na raiz do app com a
   [CLI do GitHub](https://cli.github.com/) autenticada. Confira o destino
   antes de enviar qualquer arquivo:

   ```bash
   gh auth status
   REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
   printf 'Destino: %s\n' "$REPO"
   ```

   Pare se o destino não for o repositório do app. Na mesma sessão, prepare
   uma pasta privada fora do checkout e uma função para enviar arquivos:

   ```bash
   umask 077
   KEYS="$HOME/.mobile-keys/$REPO"
   mkdir -p "$KEYS"
   send_file() (
     set -eo pipefail
     test -s "$3" || { echo "Arquivo ausente ou vazio: $3" >&2; exit 1; }
     encoded=$(base64 < "$3" | tr -d '\n')
     printf '%s' "$encoded" | gh secret set "$2" --repo "$REPO" --env "$1"
   )
   ```

   Mantenha `set -x` desligado. Base64 é reversível. Nunca cole arquivos,
   senhas ou a saída de `base64` em commits, logs ou tickets. Guarde uma
   cópia de recuperação em cofre seguro. Para campos de texto, use
   **Settings → Environments → nome → Environment secrets → Add environment
   secret**. Os nomes abaixo são literais. Não duplique os valores nos
   secrets gerais do repositório ou da organização.

## Android

### 1. Preparar a chave de upload

Se já existe um AAB enviado, use a chave de upload cadastrada. Compare o
SHA-256 do certificado com o de **Upload key certificate** na área de
assinatura do Play Console. Se perdeu a chave, solicite a redefinição da
[chave de upload](https://developer.android.com/studio/publish/app-signing).
Criar outra chave localmente não muda o certificado aceito pela loja.

Para um app novo, use `keytool` do JDK:

```bash
keytool -genkeypair -storetype JKS -keystore "$KEYS/upload.jks" \
  -alias upload -keyalg RSA -keysize 2048 -validity 10000
```

Digite e confirme uma senha forte gerada no cofre. Preencha nome, unidade,
organização, cidade, estado e país com os dados do titular. Confira o resumo:
responda `yes` (ou `sim`) se correto. No pedido de senha da chave, pressione
Enter para usar a mesma senha do arquivo. Se já existir o alias, pare e
confira a chave existente. Confira o certificado:

```bash
keytool -list -v -keystore "$KEYS/upload.jks" -alias upload
```

Digite a senha do arquivo. Confira `PrivateKeyEntry` e anote o SHA-256.
Com Play App Signing, esta chave assina o envio; o Google assina o app
entregue aos usuários com a chave de assinatura do app.

### 2. Cadastrar a assinatura nos dois ambientes

```bash
send_file signed MOBILE_RELEASE_ANDROID_KEYSTORE_BASE64 "$KEYS/upload.jks"
send_file internal MOBILE_RELEASE_ANDROID_KEYSTORE_BASE64 "$KEYS/upload.jks"
```

Em **cada** ambiente, adicione também estes três secrets de texto:

| Nome | Valor |
| --- | --- |
| `MOBILE_RELEASE_ANDROID_KEYSTORE_PASSWORD` | Senha do arquivo |
| `MOBILE_RELEASE_ANDROID_KEY_ALIAS` | `upload` ou o alias existente |
| `MOBILE_RELEASE_ANDROID_KEY_PASSWORD` | Senha da chave; igual à do arquivo se você pressionou Enter |

Confira os nomes com `gh secret list --repo "$REPO" --env signed` e repita
com `--env internal`. Devem aparecer os quatro nomes Android em cada um.

### 3. Gerar e conferir o primeiro AAB

Se o workflow do app contém `actions/upload-artifact` para `signed`, abra
**Actions → Release → Run workflow**. Escolha a branch permitida, `signed`
e `android`. Confira os três campos antes de executar. Depois de `Success`,
abra **Artifacts**, baixe o ZIP e extraia o `.aab`. Em repositório público,
qualquer pessoa com login e acesso de leitura pode baixar esses pacotes.

O workflow reutilizável da v2.6.0 deixa `dist/` no runner e não envia
artefatos ao GitHub. Nesse caso, gere o primeiro pacote pela
[execução local](#execução-local). Use o `.aab` de `dist/signed/android/`.

```bash
read -r -p 'Caminho do AAB extraído: ' AAB
jarsigner -verify "$AAB"
keytool -printcert -jarfile "$AAB"
```

Confira `jar verified` e o mesmo SHA-256 da etapa 1. Pare se o pacote
estiver sem assinatura ou se o certificado divergir.

### 4. Fazer o primeiro envio no Play Console

1. No [Play Console](https://play.google.com/console/), selecione a conta
   correta. Em **Todos os apps → Criar app**, preencha idioma, nome, tipo,
   preço e declarações. Se o app já existe, abra o cadastro dele.
2. Em **Testes → Teste interno → Testadores**, crie ou selecione uma lista,
   inclua as contas Google de teste e salve.
3. Em **Versões → Criar nova versão**, configure o Play App Signing, envie
   o AAB e preencha as notas. Confira o pacote, o código de versão e a faixa
   **Teste interno**. Se algo divergir, salve o rascunho e pare.
4. Revise, resolva os bloqueios indicados pelo console e inicie a distribuição
   interna. Compartilhe o link de adesão com a lista. Confira se um testador
   consegue aceitar o convite com a conta cadastrada e instalar pelo Play.

### 5. Autorizar os próximos envios

1. Selecione o projeto no Google Cloud e habilite a
   [Google Play Android Developer API](https://console.cloud.google.com/apis/library/androidpublisher.googleapis.com).
2. Em [IAM e administrador → Contas de serviço](https://console.cloud.google.com/iam-admin/serviceaccounts),
   crie uma conta dedicada. Copie o e-mail. Não precisa conceder acesso de
   proprietário ao projeto Google Cloud.
3. No Play Console, em **Usuários e permissões → Convidar novos usuários**,
   informe esse e-mail. Restrinja ao app e conceda visualização das informações
   do app e publicação nas faixas de teste. Confirme o convite.
4. No Google Cloud, abra a conta → **Chaves → Adicionar chave → Criar nova
   chave → JSON**. Se a política bloquear a criação, pare e consulte o
   administrador. Mova o download para `$KEYS/play.json` e envie somente a
   `internal`:

   ```bash
   send_file internal MOBILE_RELEASE_GOOGLE_PLAY_JSON_BASE64 "$KEYS/play.json"
   gh secret list --repo "$REPO" --env internal
   ```

5. Para a **próxima versão**, siga [Enviar para teste](#enviar-para-teste)
   com `android`. Se o Google responder `403`, confira o projeto da API, o
   e-mail convidado e as permissões do app antes de repetir.
   [Referência do Google](https://developers.google.com/android-publisher/getting_started).

## Apple

1. Na [conta Apple Developer](https://developer.apple.com/account/), confira
   a inscrição ativa no Apple Developer Program, os contratos aceitos e o
   **Team ID** de dez caracteres em **Membership details**.
2. Em **Certificates, Identifiers & Profiles → Identifiers → + → App IDs →
   App**, registre um **Explicit Bundle ID** igual ao do projeto. Se já
   existir, confira a equipe e as capacidades. Para extensões, veja
   [perfis e capacidades](ios-profiles.md).
3. Em [App Store Connect](https://appstoreconnect.apple.com/) → **Apps → + →
   New App**, escolha iOS, nome, idioma, o Bundle ID registrado e um SKU
   interno único. Confira os dados e crie o cadastro uma única vez.
4. Em **Users and Access → Integrations → App Store Connect API**, o
   **Account Holder** solicita acesso, se necessário. Após a liberação, o
   titular ou um Admin abre **Team Keys → Generate API Key**. Dê um nome
   identificável e escolha o menor papel que permite os envios necessários.
   Para upload, comece com **Developer**. Confirme separadamente o acesso ao
   provisionamento e à assinatura de distribuição. Uma chave de equipe
   alcança todos os apps da conta dentro do papel concedido.
5. Copie **Issuer ID** e **Key ID**. Baixe o `.p8` uma única vez, faça
   backup seguro e mova-o para `$KEYS/apple.p8`.
   [Instruções da Apple](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/).
6. Em `internal`, adicione `MOBILE_RELEASE_APP_STORE_KEY_ID` e
   `MOBILE_RELEASE_APP_STORE_ISSUER_ID` como secrets de texto. Envie o arquivo:

   ```bash
   send_file internal MOBILE_RELEASE_APP_STORE_PRIVATE_KEY_BASE64 "$KEYS/apple.p8"
   gh secret list --repo "$REPO" --env internal
   ```

   Se também quiser gerar um IPA com `signed`, proteja esse ambiente antes
   de repetir a etapa 6 nele. A chave de API pode autorizar uploads mesmo
   quando a configuração atual só gera arquivos.
7. Confira a equipe em dois pontos:
   - **Archive:** em Xcode → target → **Signing & Capabilities → Release**,
     confira **Automatically manage signing** e **Team** em todos os targets.
     Se a equipe vier da esteira, confira se `DEVELOPMENT_TEAM` resolve para
     o Team ID no build de Release. O `.p8` autentica a API; o Xcode precisa
     conseguir usar ou criar certificados e perfis para essa equipe.
   - **Exportação:** se o job lê `vars.MOBILE_RELEASE_IOS_TEAM_ID`, use
     **Environment variables → Add environment variable** em cada ambiente
     usado. Informe `MOBILE_RELEASE_IOS_TEAM_ID` com o Team ID. O workflow
     reutilizável da v2.6.0 não repassa essa variável; nele, defina `team_id`
     em `[ios]` do `release.toml` se esse identificador puder ser público.
     O Team ID é diferente do Issuer ID e do Key ID.
8. Siga [Enviar para teste](#enviar-para-teste) com `ios`. O IPA de `signed`
   usa exportação para a loja; para instalar no aparelho, use o TestFlight.

## Enviar para teste

1. Em **Actions → Release → Run workflow**, escolha a branch permitida,
   `internal` e uma plataforma. Confira os destinos no `release.toml` da
   revisão: `play` com faixa `internal` ou `testflight`. Se houver produção
   ou `app-store`, pare. O workflow usa `-yes` e não pedirá confirmação na CLI.
2. Execute. Com revisores obrigatórios, **Waiting** significa que o GitHub
   aguarda a aprovação. Abra **Review deployments**, confira commit, branch,
   plataforma e ambiente. Se divergirem, use **Reject**. Caso contrário,
   selecione `internal` e **Approve and deploy**.
3. Após `Success`, confirme o resultado na loja:
   - **Google Play:** confira o novo `versionCode` no teste interno e atualize
     pela conta de teste. Se o número já foi usado, gere um maior. Com
     `timestamp`, espere virar o minuto UTC antes de gerar outro pacote.
   - **TestFlight:** a CLI termina antes do processamento da Apple. Em
     **Apps → app → TestFlight**, aguarde o processamento e responda às
     perguntas de exportação, se aparecerem. Em **Internal Testing**, crie
     um grupo, adicione usuários do App Store Connect com acesso ao app e
     selecione o build. Confira a instalação pelo convite no TestFlight.

Se o upload terminar com erro de conexão, confira o número na loja antes
de repetir. A loja pode ter recebido o pacote.

## Execução local

Na raiz do app, use a CLI e as [ferramentas do projeto](../README.md#installation).
Para iOS, use um Mac com Xcode. O cofre local e os secrets do GitHub são
independentes. Para configurar só a plataforma escolhida, use o plano
interativo abaixo. Na v2.6.0, isole o cache do Fastlane na simulação para
que ela não marque as dependências como instaladas antes do build.

```bash
mobile-release version
XDG_CACHE_HOME="$(mktemp -d)" mobile-release deploy -env signed -platform android -dry-run
```

Em `Configure them now?`, responda `yes` se quiser cadastrar as credenciais
que faltam. Selecione o cofre autorizado e informe os arquivos originais
(sem Base64), o alias e as senhas quando solicitados. Isso grava as credenciais
mesmo em uma simulação. Para apenas ver o plano, responda `no`.
Confira `environment: signed`, `destinations: artifacts`, `platforms: android`
e a ausência de credenciais pendentes. Com a revisão commitada e limpa:

```bash
mobile-release deploy -env signed -platform android
```

Responda `yes` a `Publish signed?` apenas para o plano acima. `Ctrl+C` cancela antes da confirmação.
Confira os arquivos em `dist/signed/android/`. Para enviar a próxima versão,
repita os dois comandos de
`deploy` com `-env internal` e a plataforma desejada. Confira a faixa ou
TestFlight antes de digitar `internal`. A aprovação do GitHub só cobre os
jobs do GitHub.

## Distribuição pública

Os dois ambientes deste guia terminam no teste interno. Quando o app estiver
pronto, complete a ficha, capturas, privacidade, classificação e requisitos
de acesso à produção da loja. No Play Console, promova a versão testada para
**Produção**, confira países e distribuição e envie para análise. No App Store
Connect, crie ou abra a versão, selecione o build testado, escolha a liberação
manual e use **Add for Review → Submit for Review**. Depois da aprovação,
confira a versão e libere-a quando autorizado. Mantenha essa decisão separada
do envio a testadores.
