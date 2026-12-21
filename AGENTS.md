# AGENTS.md — simulador-nuvem (fidelidade de contratos de API)

Repositório local do simulador de nuvem. O trabalho aqui é **fidelidade de contrato**: cada
superfície em `specs/<provedor>/*.schema.json` declara colunas que precisam existir na documentação
**oficial** do provedor, com URL e data. Nada é preenchido por analogia, por plausibilidade ou por
exemplo inventado — o que a fonte não publica fica em `unverified`, **fora** do artefato.

## Sessões paralelas

Estas regras valem para toda sessão que trabalhe neste repositório, inclusive as que só
editam documentação, e prevalecem sobre rotinas antigas deste arquivo. A branch principal é
`main` (`origin/HEAD -> origin/main`).

1. **ISOLAMENTO.** Cada sessão usa o seu próprio `git worktree` e a sua própria branch
   `sessao/<tarefa>`. Nunca duas sessões no mesmo diretório. O checkout principal
   (`D:\Projetos\Simulador`) fica reservado para integração e deploy da `main`; a sessão não
   edita nem commita ali. Exemplo, a partir do checkout principal:
   `git worktree add .worktrees/<tarefa> -b sessao/<tarefa> origin/main`.
   Em worktree novo, `.venv` é ignorado pelo git e não é copiado: aponte-o para o `.venv` do
   checkout principal (junção/symlink) para conseguir rodar build e testes.

2. **INÍCIO.** Antes de editar, rode `git fetch --prune origin`, parta da branch principal
   atualizada (`origin/main`) e verifique `git worktree list` e as branches `sessao/*`
   (locais e remotas) para saber o que as outras sessões estão alterando. Não edite, faça
   checkout, rebase ou limpeza no worktree nem na branch de outra sessão; se houver
   sobreposição, avise o usuário antes de continuar.

3. **COMMITS.** Pequenos, apenas dos arquivos da própria tarefa. Faça `git add` explícito
   dos caminhos da tarefa; não inclua mudanças nem arquivos de outra sessão, logs, caches
   ou segredos. Não faça commit no worktree principal nem diretamente na `main`.

4. **PROIBIDO.** `git reset --hard`; `git push --force` na branch principal (e
   `--force-with-lease`/qualquer reescrita dela); `git checkout`, `git restore`, `git stash`
   ou `git clean` sobre alterações que a sessão não fez; e reescrever um arquivo inteiro
   sem antes reler a versão atual. Em conflito, preserve as duas intenções; se houver
   dúvida, pergunte ao usuário.

### Deploy: só pelo `publicar.ps1`

**A única forma de fazer deploy é:**

```powershell
pwsh -File deploy\vps02\scripts\publicar.ps1
```

Ele é o portão obrigatório do deploy do simulador na VPS-02 (HML; a VPS-01 de produção do
CloudPilot não recebe o simulador). Hoje esse deploy é manual, por scripts PowerShell no
Windows. O CI (`.github/workflows/sonar-analysis.yml`) só roda a análise SonarQube em
push/PR para `main`/`master`; não faz build, teste nem deploy. Não há migration neste
repositório: as migrations são do CloudPilot e, na HML, são aplicadas pelo `hml-migrate`
(`alembic upgrade head`) dentro do `deploy.ps1 -Action Up`/`SyncProd`, que também toma o
`pg_dump` antes. O caminho de publicação existente é o `build-push.ps1` (as cinco imagens
`simulador-*`, tag do commit) seguido das ações `Images`, `Env`, `Units` e `Up` do
`deploy/vps02/scripts/deploy.ps1`. Essas peças, o `rollback.ps1` e as demais ações de
manutenção continuam existindo, mas **não podem ser chamadas diretamente para publicar**:
quem publica é o `publicar.ps1`. `Plan`, `Status`, `K8sStatus`, `Backup` e inspeções
somente-leitura continuam permitidos diretamente.

O `publicar.ps1` roda do worktree da sessão, com a árvore limpa, e aplica os itens 5 e 6
nesta ordem: trava; fetch + rebase sobre `origin/main`; em conflito para e manda preservar
as duas intenções (pergunta ao usuário se houver dúvida); exige a tag `producao` e confere
com `git merge-base --is-ancestor` que o commit em produção é ancestral do candidato; roda
o build e a suíte completa (`pytest tools\synthetic_clouds\tests`); integra na `main` com
push normal (sem force), atualiza o worktree principal por fast-forward e só então publica
a partir da `main` limpa. Não há deploy com árvore suja nem de outra branch.

**Trava.** É o diretório `<git-common-dir>/deploy-producao.lock`, criado com `mkdir` atômico
(existe um só para todos os worktrees). Se já existir, pare imediatamente e avise o usuário;
o script não prossegue. Trava abandonada só pode ser removida com autorização explícita do
usuário; nunca automaticamente, nunca por outra sessão. O script não tem opção de destravar.
Só depois dessa autorização a remoção manual é:
`Remove-Item -LiteralPath (Join-Path (git rev-parse --path-format=absolute --git-common-dir) 'deploy-producao.lock') -Recurse -Force`.

**Tag `producao`.** Registra o último commit efetivamente publicado pelo `publicar.ps1`, no
`refs/tags` compartilhado pelos worktrees (a tag é local; o script não a empurra ao
`origin`). Hoje o repositório não tem nenhuma tag; o script falha fechado enquanto
`producao` não existir. A linha de base inicial (o commit que já está em produção) só pode
ser estabelecida com autorização do usuário; não invente a tag. O script só move
`producao` depois de o deploy terminar com sucesso. Se qualquer passo falhar, libera a
própria trava sem mover a tag. Em caso de dúvida ou de falha depois de o deploy remoto ter
terminado, não rode outro deploy: avise o usuário e apure.

A trava é liberada pelo próprio script tanto no sucesso quanto na falha; se o processo for
morto (trava órfã), ela permanece e só sai com autorização do usuário.

## Documentação, prompts e handoffs vivem no AFFiNE (decidido em 2026-12-03)

**Todo artefato de documentação, prompt e handoff é criado no AFFiNE**
(`https://affine.cloudpilot.app.br`, workspace CloudPilot `3607fa8c-0a6e-48b7-854c-8de08f2142a1`),
não só no repositório. Documento que existe apenas em `docs/`, `specs/*.md`, `.agents/`, `.kiro/` ou
`.artifacts/` e não existe no AFFiNE é lacuna a fechar na mesma entrega. Isso inclui planos, relatórios
de revisão, relatórios finais, designs, instruções de agente (steering/skills), memórias do projeto e
capturas da documentação oficial usadas como evidência.

A árvore no painel "Organizar" é **esta**, e nenhum documento do projeto mora fora dela:

```
Equipe - Simulador                        (node amE9Nl3ckY5JTyCg4luMK)
└── Espaço da Equipe - Simulador          (node 6ak4AilJvgSO3eHs7yMy4)
    └── Simulador - Biblioteca de Prompts (node I_6a-vwnQqnNQ5TmymVUp)
        ├── Simulador Documentation       (node l8X8iX4ELYalNCajSMAwa)
        ├── Simulador Prompt Library      (node q__KmvGNdbajZSbvPkEoS)
        └── Simulador Specs & Handoffs    (node jVCw3JIdKims5oeS4vsms)
```

Três bases, uma página-índice cada **dentro da própria pasta**:

| Base | Página-índice (doc id) | O que entra |
|---|---|---|
| Simulador Documentation | `VSL3hm0CRhGb6wBw0OPxw` | `AGENTS.md`, READMEs, `docs/**`, `docs/regression/**`, runbooks de `deploy/`, capturas da documentação oficial (`docs-*`, `azdocs`, `.agents/tasks/*/docs-f*`) |
| Simulador Prompt Library | `Lm5nrCgcTeUlTtf-YUmnt` | steering (`.kiro/steering`), skills/personas de agente (`.agents/skills`), prompts de execução |
| Simulador Specs & Handoffs | `XHGP55gxoB4kFqCkDgjW6` | `specs/**` (contratos por superfície), planos, revisões, relatórios finais e designs de `.agents/tasks/**`, memórias do projeto (`.kiro/memories`) |

**A ponte MCP (`affine-bridge`) cria e move pastas**, ao contrário do MCP nativo do AFFiNE (que só tem
`create_document`, `read_document`, `update_document`, `update_document_meta`, `doc_search`). O caminho
para colocar um documento na base certa é `create_doc_from_markdown` com `folderId` (ou
`move_organize_node` para um link que já existe) — **não** criar no root e deixar solto. Documento em
`(unfiled)` é erro de publicação, não um estado aceitável.

Como publicar (o caminho oficial é o script do CloudPilot; ele grava via o MCP nativo do AFFiNE, com
`AFFINE_MCP_TOKEN` do ambiente, e põe o bloco Type/Area/Status/Owner/Source/Tags no topo):

```powershell
pwsh -File D:\Projetos\cloudpilot-deploy\scripts\affine\publish-doc.ps1 -Path <arquivo.md> `
  -Title "Simulador — <título>" -Type <Guide|Spec|Plan|Report|Prompt|Runbook|Reference> `
  -Area "Simulador / <Documentation|Prompt Library|Specs & Handoffs>" -Owner Simulador `
  -Source "https://github.com/efcunha/simulador/blob/main/<caminho>" `
  -FolderId <folderId da base>                                           # -DocId <id> atualiza em vez de criar

# folderId das bases do Simulador (arvore `Equipe - CloudPilot`, workspace
# 3607fa8c-0a6e-48b7-854c-8de08f2142a1):
#   Simulador Documentation    l8X8iX4ELYalNCajSMAwa
#   Simulador Prompt Library   q__KmvGNdbajZSbvPkEoS
#   Simulador Specs & Handoffs jVCw3JIdKims5oeS4vsms
```

Regras:

* Título começa com `Simulador — `. Documento acima de ~70 mil caracteres é dividido em `(parte n/m)` em
  fronteira de seção, fora de cerca de código.
* Depois de criar ou atualizar uma página, **acrescente-a ao índice da base** (a página-índice é uma
  lista de links, não tabela: tabela com links chega vazia ao AFFiNE).
* Atualizou um `.md` do repositório que já existe no AFFiNE? Republique com `-DocId`, não crie outra página.
* Logs brutos de execução (`.txt` de pytest, `--verify`, baselines), código vendorizado e caches não são
  documentação e ficam fora. Segredos nunca entram: nem no AFFiNE, nem no log.
* Nenhuma entrega fecha com handoff, prompt ou relatório só no disco.

### Publicar não é arquivar — e o índice não se reescreve (medido em 2026-12-07)

**O `publish-doc.ps1` grava o documento e NÃO o coloca na árvore Organizar.** Ele chama o MCP nativo
(`create_document`/`update_document`), que não conhece pasta: o documento publicado por ele nasce **sem nó de
pasta** e continua sendo lacuna até alguém arquivá-lo. Medido: quatro documentos publicados em 2026-12-07 (três
etapas do deploy do Kubernetes e o prompt do preço de nó) ficaram soltos, e publicar de novo não os moveria.

O arquivamento é uma **segunda** chamada, na ponte `affine-bridge`: `add_organize_link` (`folderId` + `type=doc` +
`targetId`) para documento novo, `move_organize_node` (`nodeId` + `parentId`) para um que já tem nó. E a ponte só
faz isso se o perfil deixar: `AFFINE_TOOL_PROFILE` (`read_only` | `core` | `authoring` | `full`) e
`AFFINE_DISABLED_GROUPS`. **O `authoring` não serve para arquivar** — `add_organize_link`, `create_folder` e
`move_organize_node` estão no grupo `experimental`, que o `authoring` exclui. O perfil que arquiva sem poder apagar
é **`full` + `AFFINE_DISABLED_GROUPS=destructive,admin,cleanup`**: entra tudo o que escreve, fica de fora
`delete_doc`, `delete_folder`, `delete_organize_link` e `replace_doc_with_markdown`. Foi o que ficou em
`~/.dsh/profiles/desktop/cordis.patch.yml` em 2026-12-07; o perfil vale para todas as sessões daquele profile, e
o rollback é restaurar o backup e reiniciar. O CLI externo `affine-cli`
(`go install github.com/tomohiro-owada/affine-cli@latest`) **não resolve** este passo: ele não tem comando de
pasta/organize.

**No índice, acrescente — não substitua o corpo.** As páginas-índice são feitas de referências de página, e o
export em markdown as achata: as seções de contratos do índice de Specs & Handoffs saem como `-` vazio, e um
`replace` do corpo inteiro trocaria as referências por texto sem link. O caminho que funciona é `append_block`
com `placement.afterBlockId` no último item da seção certa, no formato dos vizinhos —
`- [título](/workspace/<workspace>/<docId>)` —, `move_block` quando o item está na seção errada, e depois acertar
o `Total nesta base` do parágrafo de abertura. Referência nativa (`LinkedPage`) também funciona, mas sai como id
no export; numa seção feita de links com título, siga os vizinhos.

## Rodar

A config de pytest, ruff e mypy **já existe** em `tools/synthetic_clouds/pyproject.toml`. Não
crie config na raiz — o próprio arquivo registra que isso violaria o NFR-5 deste projeto.

```powershell
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --ready        # 49 superficies PRONTO
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --matrix       # gerado / falta / bloqueado
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --audit aws    # colunas inventadas
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --destinations # onde cada superficie CHEGA
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --scores       # a nota, no formato do AWS Emulator
```

## Fidelidade **e** disponibilidade são duas medidas (2026-11-27)

A matriz (`--matrix`) mede **fidelidade de artefato**: existe renderer, existe teste golden, existe
contrato citado. Isso **não** é disponibilidade. Um artefato fiel, provado contra a documentação, que
morre no diretório de saída não chega a ninguém — e a medição que separa as duas coisas é o
`--destinations`.

O `--destinations` deriva o destino de cada superfície de **três** fontes, nesta ordem:

1. a **spec** decide o destino — o bloco `delivery` de cada `.schema.json`, com a URL que o sustenta;
2. o **consumidor** decide o caminho — rota ao viva ou artefato publicado, declarado em
   `fidelity/destinations.py::LIVE_API_SURFACES` (é uma tabela *declarada*, porque o emulador é código
   e o que ele serve está no código dele);
3. o **entregador** decide o que existe — `deliver/core.py::PUBLISHED_SURFACES` é a fonte única.
   *(2026-11-27, Bloco 4)* Cinco superfícies sem leitor no CloudPilot (VPC flow logs e Config snapshot da AWS,
   export OCSF do Security Hub, NSG e VNet flow logs da Azure) são **sob demanda**: ficam fora da entrega diária
   e só são publicadas com `python -m tools.synthetic_clouds.deliver --include-opt-in` (ou `DELIVERY_INCLUDE_OPT_IN=1`).
   O estado mora na tabela `deliver/surfaces.py` (`opt_in`), **não** no bloco `delivery` da spec, que
   descreve o contrato do provedor. O `--destinations` as mostra como *SOB DEMANDA*: nem lacuna, nem publicada.
   Medição atual: **11 publicadas · 5 sob demanda · 44 rotas ao vivo · 0 lacunas** (60 superfícies).

Duas regras que o `--destinations` impõe e que os testes exigem:

* **Superfície bloqueada pela documentação não é lacuna de entrega** — não há artefato para publicar.
  Contar as duas como a mesma coisa faria o número dizer mais do que a evidência sustenta.
* **Destino fora da pilha não é lacuna de entrega** — quando o destino nativo é um serviço que o
  simulador não emula (Cloud Logging, Log Analytics, Event Hubs), a peça que falta é o serviço
  inteiro, não a publicação. São contados à parte.

Medido em 2026-11-27, **antes** da execução das entregas: **49 superfícies = 5 publicadas +
31 rotas ao vivo + 11 artefato-não-publicado + 2 fora da pilha**. As **10 lacunas de entrega** eram
artefatos que o gerador produzia com fidelidade provada e que **nenhum entregador publicava** — entre
elas as três de rede (VPC flow logs da AWS, NSG e VNet flow logs da Azure) e o CUR 2.0.

**Depois da execução (2026-11-27): 49 superfícies = 15 publicadas + 34 rotas ao viva + 0
artefato-não-publicado + 0 fora da pilha, e 0 lacunas de entrega.** A execução entregou as dez
(a tabela `deliver/surfaces.py` diz, por superfície, onde vai e o que não vai) e as três
"fora da pilha" deixaram de estar fora: os serviços que faltavam — **Security Hub** no `aws-sim`,
**Cloud Logging** no `gcp-sim` e **Log Analytics + Event Hubs + Logic Apps** no `azure-sim` —
passaram a ser emulados, e as duas superfícies que estavam **bloqueadas pela documentação**
passaram a ser geradas. A nota do `--scores` passou de 96,97 % para **100,00 %**.

### Os três serviços que faltavam (2026-11-27)

"Não é publicação que falta, é o serviço." As três superfícies cujo destino nativo é um serviço
que a pilha não emulava tinham a peça inteira por construir:

| Serviço | Emulador | Rota |
|---|---|---|
| **AWS Security Hub** | `aws-sim` | `POST /findings` (REST-JSON, GetFindings) — servindo os findings do estate projetados a ASFF pelo **mesmo** renderer de `aws/security-hub-asff` |
| **GCP Cloud Logging** | `gcp-sim` | `POST /v2/entries:list` + `GET /v2/{parent}/logs` — o destino nativo dos VPC flow logs |
| **Azure Log Analytics + Event Hubs + Logic Apps** | `azure-sim` | `GET /{scope}/providers/Microsoft.OperationalInsights/workspaces` (+ `/tables`, `POST /v1/workspaces/{id}/query`) |

**Uma rota emulada não é uma leitura do consumidor.** São coisas diferentes: a primeira é o que o
simulador serve, a segunda é o que o produto chama. O `--consumers` mede a segunda, e o veredito
das três continua a ser **sem leitura** — porque a medição do D3 (2026-10-14) não encontrou
leitura de ASFF nem de OCSF no produto, e o produto não mudou.

### A entrega (`deliver/surfaces.py` e `deliver/surfaces_delivery.py`)

A tabela diz, para cada superfície, **a loja**, **o prefixo**, **o que se publica** e **o que fica
de fora**. Três regras que ela impõe e que os testes exigem:

* **A chave é a do render.** Nada reescreve o caminho: o renderer do flow log emite
  `AWSLogs/<conta>/vpcflowlogs/<região>/<ano>/<mês>/<dia>/` e o do Config emite
  `AWSLogs/<conta>/Config/<região>/…`. Reescrever o caminho seria inventar um namespace, e a entrega
  que publica sob um nome que ninguém lê é a entrega muda que `test_deliver_namespace.py` existe para
  apanhar.
* **O `include` não trunca a chave.** O Config snapshot declara `include="AWSLogs"` porque é o que se
  publica — mas a chave publicada é `AWSLogs/<rest>`, e não `<rest>`. O primeiro ensaio publicava
  `1/Config/…` (sem o `AWSLogs`), e o teste de integração apanhou-o.
* **O material de conferência nunca sai.** `_provenance.json`, `field_projection/`,
  `notifications/`, `extracted/`, `shape/` — o `_provenance.json` é o andaime deste projecto e
  nenhuma nuvem o publica.

**A reexecução não duplica, e o motivo não é o mesmo em cada loja.** No S3 e no Blob a chave é
determinística e sobrescreve. No BigQuery o `insertAll` é *append-only*, e por isso as linhas que
a entrega vai inserir são **apagadas antes**, **pela chave que as nomeia**.

**A chave que nomeia a linha não é a coluna que carrega o dia.** Medido contra um BigQuery emulator
vivo (docker/Kiri, `ghcr.io/jjviscomi/bqemulator`, 2026-11-27): a primeira implementação apagava pela
coluna do dia e inseria todas as linhas, e a **segunda execução duplicou a tabela** (10 → 20 linhas)
sem que o `insertAll` reclamasse. Cada superfície declara as duas coisas:

| Superfície | Coluna do dia | Chave que nomeia a linha |
|---|---|---|
| `gcp/billing-export-pricing` | `pricing_as_of_time` | `pricing_as_of_time` |
| `gcp/security-command-center-findings-bigquery` | `event_time` | `finding_id` |
| `gcp/cloud-asset-inventory-compute-instance` | **nenhuma** — é um retrato de todo o estate | `name` |

O asset inventory **não tem coluna de dia** (é um retrato do estate inteiro, e todas as suas linhas
pertencem à entrega); as findings **abrangem muitos dias** (apagar pelo dia deixaria para trás as
linhas dos outros dias, e a reexecução duplicaria exatamente essas).

**A entrega não ganha dependências.** O transporte é `urllib` da stdlib: o SDK `azure-storage-blob`
não está no `.venv` do gerador. O `Put Blob` do Azurite é assinado à mão, com a chave de
desenvolvimento **publicada** do Azurite.

### A entrega foi **executada** contra os emuladores vivos (2026-11-27)

Fechar a lacuna no papel não é publicar. A entrega foi corrida contra os emuladores a correr, e o que
entrou foi lido de volta pela API de cada um: **2 388 objectos** no `adobe/s3mock`, **51 blobs por
superfície** no `azurite` (lidos pelo `GET ?comp=list` assinado), e a **idempotência** provada no
`bqemulator` (três execuções → 10, 10, 10 linhas, com o DDL do próprio estate).

**As duas coisas que faltavam, fechadas e medidas (2026-11-27).** O estate **não criava** as
tabelas `findings` nem `assets_<assetType>` (o `02_tables.sql` que o `gcp-bq-provision` executa
não as incluía), e as linhas do `resource_schema` eram **planas com pontos**, enquanto a tabela do
BigQuery é `resource STRUCT<…>`. As duas estão fechadas:

* o `02_tables.sql` do renderer da topologia **declara as duas tabelas**, com o nome que o
  serviço dá (`assets_<assetType>` — o `assetType` com o ponto trocado por `_`) e com
  `resource STRUCT<version STRING, discovery_document_uri STRING, …>`;
* o `render/gcp_asset_inventory.py` emite as linhas do `resource_schema` **aninhadas** — `resource`
  como o objecto que é (`{"version": …, "data": …, "location": …}`), porque **uma coluna não pode
  carregar um ponto** e as chaves achatadas eram descartadas em silêncio pelo `insertAll`.

**Medido contra o `bqemulator` vivo** (`ghcr.io/jjviscomi/bqemulator`, porta 10103): o `CREATE
SCHEMA` + os dois `CREATE TABLE` → **200**; o `insertAll` das **24** linhas do asset inventory →
**200**, e a leitura de volta devolve `totalRows: 24` com o `resource` como **STRUCT de 7 campos**;
o `insertAll` das **66** linhas das findings → **200**, `totalRows: 66`, com o `finding` STRUCT a
carregar o conteúdo real. **O 404 fechou.**

**O `CREATE TABLE` do asset inventory não pode vir do renderer** — o `render/gcp_asset_inventory.py`
diz que emite *"asset DATA and the export REQUEST, never a `CREATE TABLE`"*, porque *"the ExportAssets
service creates the table; no customer DDL"* é o mecanismo documentado. O DDL é **do estate**
(`gcp_bigquery_topology`), não do exportador — e é o `gcp-bq-provision` que o executa.

**O `asset inventory` publica o schema publicado, não o envelope.** A spec é explícita: o conjunto
`asset_message` é *"the envelope carried by BOTH destinations … **Not a BigQuery table schema**"*, e o
`resource_schema` é *"Published verbatim at exporting-to-bigquery#resource_schema"*. Publicar o
envelope na tabela seria publicar uma forma que o provedor não documenta para ela.

### A assinatura do Azurite — medida contra o emulador vivo, não deduzida

O `Put Blob` do Azurite é assinado com **SharedKey**, e a forma da assinatura tem três detalhes
que, cada um errado, dão **403** (ou **400**), e que a documentação não resolve sozinha. Todos
foram medidos contra um Azurite **a correr** (`docker run … mcr.microsoft.com/azure-storage/azurite`),
e o `--debug` do emulador — que regista a `StringToSign` que calculou — é o que fecha a dúvida:

* **A chave da conta é descodificada de base64.** O HMAC assina os **bytes crus** da chave; assinar
  com o texto base64 produz outro digest. Medido: o texto dá
  `…LQoidx1blPg7ts327birCeWd1yi4A3ormU+Lf7p8sWo=` e o emulador calcula
  `…ejo0mpx0opjwWNUveZSUgPK0nc5h9WOs6Fe7Z97paFM=`.
* **A query canónica usa dois-pontos**, não igual: `\ncomp:list`, não `\ncomp=list`.
* **A conta aparece duas vezes** no recurso canónico: o URL do Azurite é *path-style*
  (`/devstoreaccount1/<container>/<blob>`) e o recurso canónico prefixa a conta outra vez
  (`/devstoreaccount1/devstoreaccount1/<container>/<blob>`).

E um quarto detalhe, que dá **400** e não 403: **criar o contentor exige `?restype=container`**.
Sem a query, o pedido não casa com nenhum padrão do *swagger* do emulador — *"Incoming URL doesn't
match any of swagger defined request patterns"*.

**A assinatura é feita sobre o caminho em bruto** — o mesmo texto que vai na URL. Assinar uma
segunda codificação assinaria uma cadeia diferente da que o emulador verifica.

**Como verificar contra o emulador vivo** (a verificação de 2026-11-27):

```powershell
# Blob Storage (Azure) -- 10100
docker run -d --name azurite-f1 -p 10100:10000 mcr.microsoft.com/azure-storage/azurite `
  azurite-blob --blobHost 0.0.0.0 --blobPort 10000 --location /data --skipApiVersionCheck

# S3 (AWS) -- 10101
docker run -d --name s3mock-f1 -p 10101:9090 `
  -e COM_ADOBE_TESTING_S3MOCK_STORE_INITIAL_BUCKETS=synthetic-focus12-daily-full `
  docker.io/adobe/s3mock:latest

# BigQuery (GCP) -- 10102
docker run -d --name bq-f1 -p 10102:9050 -e PROJECTS=test-proj -e DATA_DIR=/data `
  ghcr.io/jjviscomi/bqemulator:latest
```

O Azurite tem de ser o **mesmo** `azurite-blob` com `--skipApiVersionCheck`: sem a flag, o emulador
rejeita a versão da API com um 400 antes de chegar à assinatura.

**O `--debug` do Azurite é o oráculo da assinatura**: com `--debug /data/debug.log`, o emulador
regista a `StringToSign` que calculou, e é isso que fecha a dúvida sobre a forma da cadeia.

### Uma spec pode discordar de si mesma — e a `delivery` é onde isso aparece

`aws/security-hub-asff` declarava `delivery.kind: "s3"` e, no **mesmo bloco**, `format:
"CSV|OCSF_JSON"` com um `format_note` que dizia *"ASFF is NOT an available export format"*. A spec
sabia; o `kind` não acompanhava. Como o `FindingsOutput.Format` não aceita ASFF, **não há entrega em
S3 para essa superfície** — publicar o `findings.json` seria inventar uma entrega que a AWS não faz.
O `kind` passou a `read_api`, e a superfície saiu das lacunas: o destino nativo é a API
`GetFindings`, e na medição de 2026-11-27 o Security Hub **também não era emulado** pela pilha
(medido: zero referências a `securityhub` em todo o `aws-sim`) — foi emulado nesse dia, e a rota
`POST /findings` ficou declarada em `fidelity/destinations.py::LIVE_API_SURFACES`. A exportação do
mesmo dado, em OCSF_JSON, é a superfície **distinta** `aws/security-hub-ocsf-export` — e é essa que
se publica no bucket.

**Quando o `kind` de uma spec discordar do `format` do mesmo bloco, o `format` tem a razão**: o
`kind` é um resumo, o `format` é o que a documentação publica.

### Duas superfícies da Azure são publicadas pelo **exportador**, não pela tabela

A tabela `deliver/surfaces.py` descreve o que a entrega lê da **árvore de render**. Duas
superfícies da Azure **não passam por lá**: o `azure-sim` tem o **seu próprio exportador**
(`emulators/azure-sim/azure_sim/exporter/`), que escreve o export FOCUS e o export do dataset
clássico no Blob Storage, na pasta de run que o `path_template` das specs declara
(`<rootDirectory>/<exportName>/[YYYYMMDD-YYYYMMDD]/[RunID]/`).

| Superfície | `exportName` | O que é publicado |
|---|---|---|
| `azure/cost-management-export-focus12` | `focus-cost` | as partes FOCUS + o `manifest.json` |
| `azure/cost-management-export-cost-details` | `cost-details` | `cost-details-ea.csv` (55 colunas) + o `manifest.json` |

As duas **partilham a janela e o `runId`** do plano — é o mesmo run com dois datasets — e o
`runId` é determinístico (`compute_run_id`), nunca `datetime.now()`. O export do cost details
**reusa o renderer** `tools.synthetic_clouds.render.azure_cost_management_cost_details` pela API
pública `render()`, e o seu manifesto declara `agreement="ea"` **incondicionalmente**: a lista de
colunas publicada **é** a do contrato Enterprise Agreement, e um manifesto que dissesse `mca` por
cima de um ficheiro EA seria uma afirmação falsa sobre os bytes ao lado dele. O `settings.agreement`
continua a governar o export FOCUS.

**O nome do manifesto é `manifest.json`** (a convenção de `exporter/layout.py`), e **não**
`_manifest.json` — que é o que as specs mostram no exemplo. É a **mesma divergência** que o export
FOCUS já carregava; não foi introduzida aqui, e mudar a parte do FOCUS partiria a superfície
`azure/cost-management-export-manifest`, que já está publicada.

### O placar de fidelidade (`--scores`)

O `--scores` publica a nota no **formato que o AWS Emulator publica** (`scores.json.gz`: envelope com
`commit`, `schemaVersion`, `scoredAt` e `units`, cada unidade com `detail`, `kind`, `outcome`,
`services` e `unitId`). O nome do serviço leva o prefixo `synthetic.` — o AWS Emulator usa o
namespace do modelo Smithy, e sem o prefixo o arquivo pareceria uma medição da AWS.

Sete conferências por superfície: `spec`, `coverage`, `columns`, `records`, `values`, `golden`,
`delivery`. O placar é uma **medição, não um portão** — sai com 0 mesmo com falhas, porque existe para
publicá-las; `--strict` é quem transforma a medição em portão.

**Duas regras do placar que são decisões, não implementação:**

* **Coluna `unverified` não é um campo do artefato.** A conferência de `columns` falha por coluna
  **inventada** — a regra inviolável — e **não** por coluna documentada ausente, porque o próprio
  auditor declara que parte da contagem pode ser **posicional** e não ausência real (o NSG da Azure
  modela as 13 posições do `flowTuples` como caminhos próprios, e o artefato entrega o campo como uma
  string separada por vírgula). A conferência autoritativa de presença continua sendo o **teste
  golden**, que confronta o artefato com a spec arquivo a arquivo. A presença por conjunto é
  *publicada* no detalhe, com a ressalva — medida ambíptica precisa ser dita.
* **Superfície bloqueada é pulada, não reprovada** — senão o placar diria 0 % num lugar onde o projeto
  decidiu, com razão, não fazer.

O placar **não remede** o motor: ele agrega o que já foi medido (auditor, matriz, cobertura golden,
mapa de destinos). Medir duas vezes diverge, e a divergência depois precisa ser investigada — foi o
que aconteceu na primeira versão, que acusou renderers corretos.

### O índice das medições (`manifest.jsonl`)

O `--scores --out <ficheiro>` grava o `scores.json.gz` **e acrescenta uma linha ao `manifest.jsonl`**
que fica ao lado dele. O índice é um **log append-only**: uma medição por linha, em JSON Lines, e a
última linha é a medição mais recente.

**O `manifest.jsonl` não é o formato do AWS Emulator — não existe lá.** Medido contra o release
`v1.0.665` (2026-11-27): o release traz **um único asset**, o `scores.json.gz`, e a árvore do
repositório não tem nenhum `manifest.jsonl` (o `grep` por `manifest` devolve manifestos de export
S3, do CloudFormation, do CodeArtifact — outra coisa). O AWS Emulator não precisa de um índice
porque cada release publica uma nota e **o release é o índice**. O simulador é diferente: produz uma
nota por dia gerado, e nada no repositório dizia qual era a última. O índice é o que falta.

A linha carrega o suficiente para o consumidor decidir se quer o ficheiro e detectar que ele trocou:
`commit`, `scoredAt`, o `score` (caminho, `sha256`, `bytes`, `schemaVersion` do `.gz`), a `rate`,
os contadores de `units`, os `services` e o número de `surfaces`. **Não** carrega o `units` inteiro
— o placar já o carrega, e duplicá-lo num índice que cresce a cada dia seria crescer sem necessidade.
E **não** carrega nada que possa divergir do placar: os contadores são derivados do **documento
publicado**, não de uma segunda medição. Um índice que discordasse do `.gz` que indexa seria pior
do que nenhum índice.

`fidelity/manifest.py::verify_entry` é a verificação que faz o índice valer: compara o `sha256` e
o tamanho do ficheiro com o que a linha diz, e diz se divergem.

`python -m tools...` acha o pacote pelo próprio CWD e **não** precisa de `PYTHONPATH`. Os scripts
de auditoria em `specs\_tools\` são executados por caminho e inserem a raiz no `sys.path` sozinhos
(`audit_sources.py`, `gerar-registro-nao-comprovados.py`), então `PYTHONPATH` também não é
necessário para eles.

**A suíte completa é `pytest tools\synthetic_clouds\tests`, nunca `pytest` puro.** Medido em
2026-10-29: um `pytest` sem caminho coleta também os testes dos **emuladores**
(`emulators/*/**/tests`), que exigem `boto3`/`botocore` e o próprio pacote no `sys.path` — coisas
que o `.venv` do gerador não tem —, além de diretórios alheios (`uvcache/`, `pytest-of-*`): a
rodada coletou **1661 casos com 23 erros de coleção** e abortou antes de rodar qualquer teste. A
nota anterior sobre `attic/` ficou obsoleta: `attic/` não existe na árvore nem no histórico git
deste repositório (`git ls-tree HEAD attic` vazio), e o `collect_ignore_glob` do `conftest.py` da
raiz é vestigial. A suíte leva ~9–10 min: a rodada medida em 2026-11-27, na revisão
`dd23ded2` com a entrega nova, deu **1177 passed, 20 skipped** (1197 casos coletados) — 9m25s
(566 s). A medição do fim do dia de 2026-11-27, com os três serviços novos emulados e as duas
superfícies desbloqueadas, deu **1282 passed, 20 skipped** (1302 casos coletados) — 8m35s (515 s). `collected` e `passed` não são o mesmo número — os 20 skip são testes que não rodam por
**decisão** (a fixture `real_parser` e as fixtures GCP sem label condicional). Se for citar "quantos
testes tem", diga qual dos dois está usando; rode em background.

**ruff: a forma oficial é com `--config` (medido em 2026-10-29, ruff 0.17.1).**
`ruff check tools\synthetic_clouds --config tools\synthetic_clouds\pyproject.toml` responde
**Found 4 errors**: `deliver/core.py:160` (`S310`), `deliver/core.py:276` (`S608`) e
`tests/test_gcp_topology_render.py:99`/`:281` (`N802`, nomes de teste com "FinOps"). Sem
`--config`, o mesmo comando responde **Found 42 errors**: os mesmos 4 **+ 38 `I001`**. A diferença
é a classificação first-party de `tools.*`, que depende do `src` — `src = ["."]` resolve contra o
`project_root`, e o `project_root` muda conforme a config é descoberta (hierarquicamente) ou
passada (`--config`). Só a forma com `--config` classifica `tools.synthetic_clouds` como
first-party; por isso os 38 `I001` da outra execução são falso positivo, não dívida. A medição
anterior (2026-10-15, ruff 0.17.0) era o inverso — `All checks passed!` sem `--config` e 31 erros
com; os números mudaram com a versão/descoberta, e a causa exata dessa inversão **não foi
fechada**. O que importa hoje: os **4 erros reais** são dívida nomeada (2 de segurança em
`deliver/core.py`, 2 de nome de teste), e `ruff check … --config …` é o relatório oficial.

**Não rode `ruff --fix`.** Na forma sem `--config` ele reordenaria 38 imports por uma
classificação errada; e os 4 achados da forma correta não são auto-corrigíveis.

**mypy é `-p`, não caminho.** `mypy -p tools.synthetic_clouds --config-file
tools\synthetic_clouds\pyproject.toml` funciona e usa a config do pacote
(`explicit_package_bases`, `mypy_path = "../.."`). Medido em 2026-10-29 (mypy 2.4.0): **10 erros**
— 6 `no-any-return`, 3 `no-untyped-call`, 1 `call-arg` — em 5758 arquivos checados; os 21
`import-untyped` de stubs de pyarrow não aparecem mais. `mypy tools\synthetic_clouds` — a mesma
coisa escrevendo um **caminho** em vez do **nome do pacote** — falha com *"Source file found twice
under different module names"* e **não checa nada**. Não é `PYTHONPATH`: o erro é idêntico com e
sem ele.

**O número do mypy desceu para 9 em 2026-11-27** (a entrega nova scanou o `read()` do `urlopen`
como `bytes`, e o `no-any-return` do `deliver/core.py` desapareceu). O baseline de referência
continua a ser **10** — o número subiu porque o `deliver/core.py` ganhou linhas.

## Documentos gerados — nunca editar à mão

`docs/NAO-COMPROVADOS.md` (e a gêmea `.en.md`) são **derivados das specs**. Cada linha vem de um
`unverified` com o motivo que a spec já registrava. Mudou um motivo numa spec? Regere:

```powershell
.\.venv\Scripts\python.exe specs\_tools\gerar-registro-nao-comprovados.py   # -> "293 itens em 49 superficies"
```

O gerador **está versionado** em `specs/_tools/`; a nota anterior de que ele existia só na árvore
local (`.artifacts/`, fora do git) ficou obsoleta. Ele é **não destrutivo por construção**: o
preâmbulo de cada documento é preservado byte a byte (a única exceção é a citação do próprio
gerador), os três números do bloco "Números" são recalculados das specs, o corpo das seções é
reconciliado com a spec e rodar duas vezes não muda nada (idempotente). Ele mantém PT e EN a partir
das mesmas specs.

**A gêmea EN fala inglês — e o motivo EN mora na spec, ao lado do PT.** O `reason` da spec é a
razão normativa e fala português; o motivo do registo EN é uma **tradução**, e **não há tradutor no
código**. Por isso a spec carrega um `reason_en` opcional, escrito à mão ao lado do `reason`, e o
gerador usa-o quando existe.

**Sem `reason_en`, o gerador não mexe no motivo EN que o documento já tem.** Duas regras
contrárias já custaram trabalho, e as duas medem-se:

* a passage EN **partia** com `KeyError` (a correcção do motivo só existia para o `"pt"`), e o
  documento EN ficava **congelado** — nunca reflectia uma correcção do motivo;
* corrigido o `KeyError`, a passage EN **escrevia o PT da spec por cima das traduções feitas à
  mão** — medido: **64 linhas de 384** passaram a português num documento cujo cabeçalho diz
  "declared reason" e cujo resto é inglês.

A regra que fecha as duas: em `en`, um motivo só é substituído quando a spec traz o `reason_en`
**dele**. Sem ele, o motivo EN existente fica em paz; e uma linha **nova** nasce com o PT e
precisa de tradução — o que é o registo de que a tradução ainda não existe, e não um documento em
português disfarçado.

**O `reason_en` é uma chave a mais na spec, e a spec é o ficheiro de verdade.** Uma linha nova
nasce sem ela, e a primeira vez que a spec a escreve obriga a traduzir o motivo — que é o
trabalho que a gêmea EN exige e que ninguém faz por máquina.

Os documentos de `docs/` são **versionados e limpos** (`git ls-files docs` rastreia 24 arquivos em
2026-10-29). Para conferir o próprio trabalho em qualquer doc, use `git status --porcelain --
<arquivo>` e releia o arquivo — `git diff` sozinho não mostra arquivo nunca commitado.

## Quando a evidência não existe

Caminho honesto e o esperado, não uma falha:

1. Procurar de novo, e **registrar as URLs consultadas com data e o que cada uma devolveu**.
2. Se a fonte nomeia o campo e não o valor (ou nomeia outra coisa), isso é **evidência a favor da
   recusa** — escreva no motivo, não só a ausência.
3. Deixar o item em `unverified` com motivo citável, espelhado no `model_gaps` do relatório de
   proveniência.
4. Não fechar a lacuna por dedução. Um residual declarado não é dívida; um valor inventado é dívida
   que mente em silêncio.

**Um residual pode ser uma lacuna esperando só uma leitura.** O `severity_id` do export OCSF estava
declarado como *"a tabela não foi lida nesta execução"* — e era verdade. `base_event.json` não existe
em nenhuma tag do OCSF: os atributos base vivem no `dictionary.json` da raiz (258 KB na 1.6.0), que
é grande demais para `web_fetch` ler no meio. Baixe com `gh api` e leia localmente com grep. Ao ler um
enum, confira se ele é **igual em outra tag**: um valor estável entre versões fecha a lacuna sem
depender da versão, que em geral é a lacuna vizinha.

## Duas regras que os testes já impõem (aprendidas em 2026-10-15)

**Coluna cita DOCUMENTAÇÃO; contrato de máquina é evidência de leitura, não citação.**
`is_official_url()` aceita o host de documentação (`cloud.google.com`, `docs.cloud.google.com`,
`docs.aws.amazon.com`) e **rejeita** o endpoint de discovery (`…googleapis.com/$discovery/…`).
Ao ler uma enum ou um schema num discovery, grave a **página de documentação** no `source_url` da
coluna e ponha o endpoint em `reference_urls`, com uma nota dizendo onde cada coisa foi lida.
Um teste (`test_todo_campo_cita_documentacao_oficial`) reprova o resto — e ele tem razão: a
citação precisa ser legível por uma pessoa, não por uma máquina.

**Preencher uma coluna exige declarar a fonte, e o guard exige declarar ANTES.**
Os renderers chamam `_require_projection(...)` contra o conjunto `*_PROJECTED` (o nome concreto
varia por renderer: `_ITEM_PROJECTED`, `_GROUP_PROJECTED`, `_FIREWALL_PROJECTED`, ...): um valor
não nulo numa coluna fora desse conjunto é erro de render, com a mensagem *"preencheu colunas sem
fonte no modelo canonico (lacuna, nao valor)"*. É proposital: quando um campo deixa de ser `None`,
você tem de dizer de onde vem o valor. Ao entrar no conjunto, escreva **por que** entra —
*"renomear o campo do consumidor não é inventar o campo"* é uma justificativa válida; abrir o portão
em silêncio não é.

## Como o consumidor final consome este artefato (D3)

O `AwsSecurityFinding` não tem membro para `evidence`, `exposure`, `impact` e `fingerprint`, que o
FinOps exige como `NOT NULL`. A solução está em `UserDefinedFields`, o mapa livre que a AWS
publica para isso — e o renderer ASFF preenche com fatias do modelo. A regra da impressão está em
`render/security_hub.py::_fingerprint` e em `docs/INGESTAO-D3-SEGURANCA.md` (seção *"O que já está
entregue e onde isso vale"*). **Se você mudar a regra da impressão, o deduplicador do consumidor
para de deduplicar** — ela não inclui o status justamente por isso.

Terceiros (blog, fórum, relato) **não** entram na spec. Podem ser citados no
`CONTRATO-APIS-GCP.md` como sinal não normativo, com data, quando decidem o mesmo ponto.

## O que mais existe hoje (e não passa pelo gate de export)

As **49 superfícies** de `specs/` são o gate do gerador: spec + renderer + teste golden. O que os
emuladores servem é maior do que esse gate, e há duas categorias para não confundir:

- **Rotas ao vivo de superfícies que também têm export.** O `gcp-sim` serve SCC findings (gRPC
  :8088), Compute firewalls (REST) e a lista de clusters do Kubernetes Engine
  (`container.googleapis.com`) ao vivo. O export correspondente existe em `specs/` e é gerado — e,
  no caso de `gcp/container-clusters`, passou a ter renderer em 2026-11-27, que é o que faltava
  para deixar de estar bloqueado.
- **Contratos que não têm superfície de export.** A descoberta de cluster EKS/AKS (resposta de API)
  e o contrato OpenCost do `k8s-sim`. Eles não entram na matriz de fidelidade porque não há artefato
  a conferir contra uma spec; o contrato está nos documentos específicos e nos testes do emulador
  (`docs/k8s-sim-opencost-contract.md`, `docs/INTEGRACAO-CLOUDPILOT-TLS.md`, `docs/regression/`).

**Fechado em 2026-10-29 pela S4b1-E** (o registro aqui é que atrasou; o commit é `a64b8414`). O
consumidor passou a keyar a descoberta pelo **id nativo** do cluster (EKS ARN / AKS ARM id / GKE
selfLink) e a enviar `filter=cluster:"<id nativo>"` ao OpenCost, mas o `k8s-sim` só resolvia o
**nome** e o **uuid do estate** (o fixture `clusters.json` não carregava o id nativo) — com a config
nova o allocation respondia `200` com `data: []`. A correção foi carregar o id nativo no fixture
(`native_id` por cluster — **309 clusters**: 75 EKS, 111 GKE, 123 AKS) e aceitá-lo como alias,
**sem publicá-lo**: o que o contrato publica continua sendo o **nome**. O addendum datado está em
`docs/k8s-sim-opencost-contract.md` e em `docs/regression/mapa-impacto-s4b1d.md` (§8 e o addendum
S4b1-E).

## Onde o simulador roda para a homologação do CloudPilot (decidido em 2026-12-02)

A homologação (HML) do CloudPilot lê os dados do simulador **numa instância própria**, a
**`cloudpilot-vps-02`** (Contabo, `85.208.156.93`; rede privada `10.0.0.2/22`). A produção do
CloudPilot fica na **`cloudpilot-vps-01`** (`86.48.21.112`; `10.0.0.1` na rede privada) e **não**
recebe o simulador.

**Os dois ambientes (decisão do dono em 2026-12-08).**

| Ambiente | Host | Papel |
|---|---|---|
| **PRODUÇÃO** | **VPS-01** `cloudpilot-vps-01` · `86.48.21.112` (DNS `cloudpilot.app.br`) | a aplicação CloudPilot **e o CIP** |
| **DESENVOLVIMENTO / HOMOLOGAÇÃO — não é produção** | **VPS-02** `cloudpilot-vps-02` · `85.208.156.93` | observabilidade (Prometheus/Loki/Grafana), Plane, AFFiNE, **simuladores** e o stack `hml-*` do CloudPilot |

**Por que não na vps-01.** O simulador atende o CloudPilot dando **alias de rede a hostnames
reais** (`management.azure.com`, `login.microsoftonline.com`, `*.googleapis.com`). Na rede da
produção esses aliases capturam também as contas **reais** — foi o que o sequestro do `sts.*` fez
em 2026-10-28 (`account_mismatch` numa credencial válida). A regra é a mesma: **alias de hostname
real nunca entra numa rede onde rode uma conta real.** Usar só `endpoint_overrides` não basta:
SCC (gRPC), Compute, Container e Infra Manager do GCP dependem do hostname.

**Exceção decidida (2026-12-04, FEAT-006):** `sts.amazonaws.com`, `sts.us-east-1.amazonaws.com` e `eks.us-east-1.amazonaws.com` são alias do `sim-front` **somente** na rede `cloudpilot-hml` da vps-02 (o caminho de escrita governada do EKS no CloudPilot disca esses nomes sem endpoint override). Nunca na vps-01, nunca num compose: `test_vps02_units.py::test_aws_write_path_aliases_only_on_sim_front_in_the_hml_network` reprova o resto. Detalhes em `deploy/vps02/README.md`.
**Proxy de BigQuery no gcp-sim: contorno do emulador de terceiros, não do contrato (decisão A, 2026-12-04, FEAT-006).**
O BigQuery liga `FROM t, UNNEST(labels) AS labels WHERE labels.key ...` (o alias do array desaninhado sombreia a
coluna); é a forma que a página GKE cost allocation publica
(`https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cost-allocations`, lida em 2026-12-04) e a que o
CloudPilot envia (`k8s_finops/providers/gcp.py`). O `bqemulator` (DuckDB) responde
`Binder Error: Ambiguous reference to column name "labels"`. O `gcp-sim` serve `/bigquery/**` quando
`GCP_SIM_BIGQUERY_UPSTREAM` está definido (`gcp_sim/routers/bigquery_proxy.py`) e renomeia **só** o alias igual à
coluna (`labels__unnest`) e as referências pontilhadas a ele; query sem colisão e qualquer outra requisição passam byte
a byte, e o SQL do produto não muda. O `server` de `bigquery.googleapis.com` do `tls-front/nginx.conf` aponta para o
`gcp-sim`, que encaminha ao `bigquery-emulator:9050` (HML: `sim-gcp.container`; local: `compose.gcp.yaml`).
`emulators/gcp-sim/tests/test_bigquery_proxy.py` e `tests/contract_cloudpilot/test_bigquery_proxy_contract.py`
(a query publicada responde pelo proxy igual ao emulador com o alias renomeado à mão) provam o contorno.
**Dois outros comportamentos do simulador que a FEAT-006 decidiu (2026-12-04).** O `tick` redata os eventos semeados
para o próprio relógio, de forma determinística (`event_stamp = at - (as_of - created_at)`, field manager `sim-tick`,
sem `datetime.now` no gerador), mantendo dedupe e contagens iguais ao bundle: sem isso a janela de 1 h do produto
só via os eventos dos controllers (decisão B). O `aws-sim` executa o programa do **próprio** documento SSM do
CloudPilot (`AWS_SIM_K8S_SSM_DOCUMENT`, `aws_sim/ssm_node.py`) contra o apiserver do cluster, e os read sets
`ops`, `nodes`, `metrics` e `consolidation` do caminho privado do EKS terminam `Success` (decisão 6).

**Por que não na máquina local.** A ingestão do CloudPilot é agendada e precisaria alcançar o
simulador a partir da VPS; um túnel reverso para a máquina do operador não é possível.

**O desenho na vps-02:**

* o simulador (`azure-sim`, `azurite`, `gcp-sim`, `bigquery-emulator`, `aws-sim`, `s3mock`,
  `k8s-sim`, `tls-front`) e um **CloudPilot de HML completo** (backend, workers, beat, **Postgres e
  Redis próprios**) numa rede podman **só deles**, separada da rede `cloudpilot` que já existe na
  vps-02 (Plane, AFFiNE, observabilidade);
* units **Quadlet** no usuário `deploy` (podman 6.1.4 rootless, linger ativo) — o mesmo modelo da
  vps-01. **Não há `docker` nem `compose` na instância**: os `scripts/synthetic-clouds/*.ps1` e os
  `compose*.yaml` são o caminho local, não o da VPS;
* imagens **construídas no Windows** a partir de um commit limpo. O plano era publicá-las no GHCR; no deploy
  (2026-12-03) elas foram **copiadas por ssh** (`docker save | ssh -C | podman load`, `deploy.ps1 -Action Images`):
  **as imagens `simulador-*` nunca foram publicadas no GHCR** e as units não têm `Pull=`;
* **credencial do GHCR na vps-02 (mudou em 2026-12-08):** existe agora um PAT por ambiente em
  `/etc/cloudpilot/registry.env` (root:root 0600) e o login virou parte do deploy
  (`/usr/local/bin/registry-auth`, instalado de `infra/contabo/stack/scripts/registry-auth.sh` do repo
  do CloudPilot). Isso **não** muda o desenho do simulador: as imagens `simulador-*` continuam fora do
  registry, então o caminho de cópia por ssh segue sendo o das units `sim-*`. O que passa a ser possível é a
  vps-02 puxar do GHCR as imagens do **CloudPilot** (backend/frontend do stack `hml-*`) em vez de copiá-las;
* **nenhuma porta do simulador publicada no host**. O acesso do navegador ao CloudPilot de HML é por **túnel SSH** (decisão de 2026-12-03): só hml-backend (127.0.0.1:8020) e hml-frontend (127.0.0.1:3020) publicam, em loopback; nenhuma mudança de Traefik, DNS ou ufw. Traefik da vps-01 só entraria numa decisão futura;
* **limite de memória por unit**: a vps-02 não tem swap.

**Medido em 2026-12-01/02, antes do deploy.** Simulador em regime (perfis azure/gcp `small`, aws
`medium`): **≈3,7 GiB** de RAM (`azure-sim` 2,0 GiB, `aws-sim` 895 MiB, `bigquery-emulator`
377 MiB, `s3mock` 214 MiB, `gcp-sim` 211 MiB, `azurite` 75 MiB), CPU ≈0 em repouso, subida a frio
**340 s**, imagens ≈1,1 GB. A vps-02: 8 vCPU, 23 GiB (≈18 GiB disponíveis com os ≈6 GiB que já
rodam), 267 GB livres. O consumo do CloudPilot de HML só foi medido depois do deploy (abaixo).

**Armadilha medida: `docker cp` no cliente Kiri.** O `gcp-up.ps1` copia as fixtures para os volumes
com `docker cp` num container auxiliar; no Kiri o comando **sai com 0 e não copia nada**, e o
`gcp-sim` cai com `fixtures dir not found: /fixtures/gcp_rest_fixtures` (e o `gcp-bq-provision`
com `FileNotFoundError` no `_provenance.json`). Um bind mount mais `cp -r` num `busybox`
funciona. O deploy na VPS não herda esse mecanismo.

**A chave de host da vps-02** gravada no `known_hosts` é
`SHA256:fudm3517dGgCIbEtXWJakNcz1Cdxn9uqcW8bhyKhfHk` (ED25519). O perfil do MCP
`ssh-cloudpilot-vps-02` ainda fixava outra (`SHA256:JnYItqfE…`) e recusa a conexão: atualize o
`trustedHostKey` depois de conferir a chave pelo console da Contabo.

**Implementação (`deploy/vps02/`, branch `feat/simulador-vps02-hml`; implantada na vps-02 em 2026-12-03).** Units Quadlet
`sim-*` e `hml-*` (19 containers, 8 volumes, rede `cloudpilot-hml` 10.90.0.0/24), timer
`sim-generate.timer` (12:00 America/Sao_Paulo, **habilitado** depois de uma execução medida; primeira execução
agendada 2026-12-04 12:00) e os scripts `scripts/*.ps1`. Relatório final com as medições:
`.agents/tasks/simulador-vps02/final-report.md`. Fatos que a implementação mediu ou corrigiu e que valem para quem mexer aqui:

* **Chave privada na imagem.** O `COPY emulators/azure-sim` do `Containerfile` levava o diretório
  `tls/` (git-ignorado) com `ca.key` e `server.key` para dentro da imagem do azure-sim. Os
  `.dockerignore` (raiz, `emulators/k8s-sim` e o `Containerfile.dockerignore` do podman) agora excluem
  `**/tls`, `*.key`, `*.pem`, `*.p12`, `*.pfx`. O `compose.yaml` passou a montar `emulators/azure-sim/tls`
  em `/app/emulators/azure-sim/tls` (somente leitura), como o `compose.tls-front.yaml` já fazia; na VPS os certificados
  vêm de `~/.config/cloudpilot-hml/tls`. A CA de HML é **própria** (`deploy/vps02/scripts/gen-tls.ps1`, fora do repositório)
  e o `ca.key` nunca sai do Windows. `test_vps02_no_private_key_in_context.py` reprova se uma chave chegar a qualquer imagem.
* **O gerador só escreve sob `/app/tools/synthetic_clouds`** (NFR-4/NFR-5): `schedule tick` e `--out` recusam outro caminho.
  Por isso os volumes `sim-render` e `sim-out` são montados em `.../out/render` e `.../out/daily`. As opções
  `--config/--state/--out` do `schedule` vão **depois** de `tick`, não antes. A imagem do gerador precisa de
  `pandas`, `pyarrow`, `pydantic` e `cryptography` e de `/app/docs/synthetic-clouds` gravável (gabarito).
* **Sem `docker cp`:** o `sim-render` (one-shot) renderiza direto no volume; `sim-gcp`, `sim-gcp-provision` e `sim-aws` o
  montam somente leitura.
* **`ENVIRONMENT` do CloudPilot é um `Literal`** (`development|staging|production|test`): HML usa `staging`.
  A senha do admin é `ADMIN_BOOTSTRAP_SECRET`. `COST_SYNC_CRON_HOUR` é em **UTC**.
* **Medido localmente (Docker, perfil medium, sem entrega):** um dia gerado em 31 s, 12 157 artefatos, 198 MB.

**O que está implantado (medido na vps-02 em 2026-12-03).** Imagens `simulador-*:df5e39fb`,
`cloudpilot-backend:f8ac5a1c` (a mesma da produção; a vps-02 subiu de `a3ea27b0` para `f8ac5a1c` em 2026-12-03 pelo `SyncProd`) e `cloudpilot-frontend:f8ac5a1c-hml`. Desvios do desenho
encontrados no deploy, corrigidos e versionados:

* **Postgres é `pgvector/pgvector:0.8.7-pg17`**, não `postgres:17-alpine`: a migração 084 exige a extensão `vector`
  (a mesma versão do pgvector da produção).
* **O Infisical de HML é configurado por script** (`deploy.ps1 -Action Infisical`: projeto, identidade, chave KMS,
  verificação de cifra/decifra). A identidade tem papel de admin no projeto KMS de HML, não um papel só de KMS.
* **A entrega não é `tick --deliver`**: esse caminho ignora os `DELIVERY_*` e manda tudo para `localhost`. O
  `bin/generate-day.sh` gera com `tick` e entrega cada dia ainda não entregue com
  `python -m tools.synthetic_clouds.deliver --day`, registrando-o em `_state/delivered.txt`.
* **O `bqemulator` guarda os dados em `/var/lib/bqemulator`** (o `BQEMU_DATA_DIR` da imagem); `DATA_DIR` não é lido.
  O volume `sim-bq-data` montado em `/data` ficava vazio e as tabelas viviam na camada do container, perdidas num
  restart. Corrigido na fase D: o volume vai em `/var/lib/bqemulator` (108 MB depois do provisionamento e da entrega).
* **Reiniciar o `sim-bq` reinicia em cascata** (`Requires=`): `sim-gcp-provision` (≈90 s de carga), `sim-gcp`,
  `sim-front`, `hml-backend`, e **para** `hml-worker` e `hml-beat`, que **não voltam sozinhos**:
  `systemctl --user start hml-worker hml-beat` depois. A cascata completa levou ≈6 min.
* **Worker e beat precisam de `CHOWN SETUID SETGID`** para trocar de usuário, e o health check deles é "o celery está
  rodando" (o da imagem só serve para a API). O certificado do front cobre todos os aliases, incluindo
  `opencost.synthetic-clouds.test`.
* **A conta AWS `static_keys` não ganha `external_account_id` por nenhuma API** do CloudPilot, e a promoção do CUR exige
  esse campo com 12 dígitos (*"CUR payer account configuration must be a 12-digit AWS account ID"*): 0 linhas promovidas
  até ele existir. O `seed-hml-accounts.ps1` grava `911368690069` direto no banco de HML (idempotente).
* **O plano do workspace `CloudPilot HML` foi para `enterprise`** só no banco de HML (o `free` permite 2 contas).

**Alinhar o HML à versão da produção (`deploy.ps1 -Action SyncProd`, 2026-12-03).** A HML roda a **mesma tag** que a vps-01. A ação lê a tag do `backend`, `celery-worker`, `celery-beat` e `frontend` da vps-01 (só `podman ps`, nada lá é tocado; tags diferentes entre si abortam), constrói o frontend HML (`VITE_API_URL=http://localhost:8020`, tag `<tag>-hml`) a partir de um worktree temporário e limpo do commit em `D:\Projetos\cloudpilot-deploy\.worktrees\hml-<tag>` (removido no fim; nunca do checkout sujo; `packages/ui` recebe `npm ci` e `npm run build` dentro do worktree), copia backend e frontend por `docker save | ssh | podman load` (sem token do GHCR), reescreve **só** as cinco units `hml-backend/worker/beat/migrate/frontend` (as units do simulador mantêm a tag `df5e39fb`), faz o `pg_dump` pré-migração (`Backup-HmlDatabase`), para os quatro serviços, reexecuta `hml-migrate` (`alembic upgrade head`) e sobe backend, worker, beat e frontend com a checagem de `MemAvailable` (aborta abaixo de 6 GiB). Repetível: se o HML já roda a tag, termina sem backup nem reinício. `-ProdTag <tag>` força uma tag. Pré-requisito local: a imagem `cloudpilot-backend:<tag>` no docker (ou `docker login ghcr.io` para o pull). Medido na primeira execução: tag `f8ac5a1c`, backup `~/backups/hml-db-20261203-160259.sql.gz` (433 920 bytes, modo 600), alembic em `179_v179_plane_sync_plugin (head)`, os 4 serviços `healthy`, vps-01 `HEALTHY` antes e depois.

**Medido na vps-02 (2026-12-03):** os 15 containers de longa duração somam 6,5–7,5 GB em regime (duas amostras do `podman stats`); `MemAvailable` caiu de
19 180 MiB para ≈13–14 GiB. Um dia gerado ocupa ≈174 MB em `sim-out` (dia 1 do mês, cresce com o mês); a entrega
diária soma ≈1 MB no s3mock e ≈18 MB no BigQuery. Ingestão de um dia no banco de HML: AWS cur-legacy 2 970 linhas
(3 dias), GCP 1 110, Azure 475. Os aliases de hostname real resolvem para `10.90.0.x` só na rede `cloudpilot-hml`;
os containers da rede `cloudpilot` da vps-02 e o backend da produção na vps-01 resolvem os endereços públicos reais.
## Cobertura Kubernetes dos três clusters (EKS, AKS, GKE) — kwokctl + KWOK + Karpenter KWOK (2026-12-04)

Um cluster Kubernetes **real** (kube-apiserver, etcd, kube-controller-manager, kube-scheduler, KWOK, metrics-server) por
nuvem, semeado a partir do estate, para o código real do CloudPilot (`k8s_finops`) ler. Documento completo (arquitetura,
D1/D2/D3, limites, deploy da vps-02): `docs/k8s-kwok-clusters.md`. Matriz aba × nuvem medida e os 15
achados A13 do CloudPilot: `docs/regression/k8s-cobertura-abas.md`. Métricas do Karpenter: `docs/k8s-sim-karpenter-metrics.md`.

```powershell
pwsh -File deploy\k8s-kwok\cluster.ps1 -Action up|seed|karpenter|verify|tick|gate|status|karpenter-down|down -Cloud eks|aks|gke|all
# sempre -At 2026-02-10T12:00:00Z no seed/tick (sem -At o tick usa o relógio de parede e o tick.txt muda)
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.k8s_content --cloud aws|azure|gcp --as-of 2026-02-10T12:00:00Z --out <dir>
.\.venv\Scripts\python.exe -m tools.synthetic_clouds.k8s_seed ...        # idempotente: segunda execução, changes=0
# contrato contra o CloudPilot real (somente leitura; interpretador do CloudPilot; clusters up/seed/karpenter antes):
$env:K8S_CONTRACT='1'; $env:PYTHONDONTWRITEBYTECODE='1'
D:\Projetos\cloudpilot-deploy\backend\.venv\Scripts\python.exe -m pytest tests\contract_cloudpilot -p no:cacheprovider -q   # 71 passed, 170 s
```

Fatos medidos que valem para quem mexer aqui:

* **A medição de partida mudou.** `--ready` e `--matrix` reportam **60** superfícies (a lista de 49 acima é anterior),
  `--destinations` 60 (11 publicadas, 5 sob demanda, 44 rotas ao vivo, 0 lacunas), `--scores` 100,00 % (415/415 contadas),
  ruff 4 erros nomeados, mypy 9. `baseline.json` do task guarda os números. O contrato novo mora em
  `specs/k8s-cluster/*.contract.json`, **fora** do glob `specs/*/*.schema.json`, para não virar superfície de export.
* **Suíte do gerador medida em 2026-12-04** (fim do trabalho, branch `feat/k8s-kwok-coverage`): **1875 passed, 4 failed,
  20 skipped** (1899 coletados), 818 s; no início do trabalho, 1568 passed com as mesmas 4 falhas.
  **As 4 falhas** (`test_cloudpilot_contract_cost_aws.py` 2, `test_cloudpilot_reads.py` 2) são deriva do pino do
  repositório CloudPilot, que avançou: não vêm deste trabalho.
  **Medição de 2026-12-07** (branch `fix/k8s-node-price`, com a correção do `capacitystatus`): **1879 passed,
  20 skipped, 0 failed** (1899 coletados), 28m17s — as 4 falhas de deriva não apareceram nesta rodada.
* **`mypy -p tools.synthetic_clouds` rodado de um worktree checa o checkout pai** (caminhos absolutos do venv): em módulo
  novo use `mypy -m <módulo> --config-file tools\synthetic_clouds\pyproject.toml`; a forma `-p` oficial vale no checkout principal.
* **Estado e chaves.** `deploy/k8s-kwok/.state/` (tokens, kubeconfigs, bundles) é git-ignorado e está em todo
  `.dockerignore`; testes reprovam se chegar a uma imagem. A PKI de HML dos clusters é gerada por
  `deploy/vps02/scripts/gen_k8s_pki.py` (via `gen-tls.ps1`) em `%LOCALAPPDATA%\simulador-vps02\k8s`; `ca.key` nunca sobe.
* **O front troca o bearer por um token estático.** Local: `sim-seed` (`system:masters`); vps-02: `cloudpilot` com o
  ClusterRole `cloudpilot-hml` (leitura `*/*`, patch/update só em deployments, statefulsets, `/scale`, cronjobs e grupos Karpenter).
  Um `403` numa ação governada em HML é um verbo que falta nesse ClusterRole.
* **kcm com allowlist (D3) e apiserver sem `TaintNodesByCondition`.** Sem a allowlist o HPA muda réplicas e o `podgc`/GC
  apagam pods semeados; sem a flag nenhum nó novo (nem os do Karpenter) tira o taint `not-ready`. Gate de 15 min passou nas três nuvens.
* **StatefulSet:** o seeder escreve `OnDelete` até os pods terem `updateRevision` e só então `RollingUpdate`
  (o controller apagava o pod semeado). O CronJob cria um Job real por dia (0 2 * * * UTC): as contagens de Job/Pod derivam após 3 dias.
* **`metrics.k8s.io`:** o KWOK serve `/metrics/nodes/<n>/metrics/resource` com a regra `sim-usage-from-annotation`; o
  metrics-server usa `Hostname` e cada nó é alias (docker) ou `AddHost` (podman) do controller KWOK. Bate com `usage_at(t)` do bundle.
* **Karpenter:** EKS e GKE têm Service/Pod `karpenter` cujo `podIP` é o do shim (`k8s-sim`, `/karpenter/<aws|gcp>/metrics`);
  AKS **nunca** tem (NAP gerenciado). NodePool/NodeClaim/NodeClass fiéis ficam intactos (o KWOK só trata `KWOKNodeClass`);
  `kwok-lab` é o pool vivo. Séries `price_estimate`/`interruption_*` do EKS são sintéticas e marcadas `(synthetic: simulador)`.
* **Testes novos** (medido 2026-12-04): contrato `tests/contract_cloudpilot` 71; vps02 (units, K8s, chaves, apiserver) 280;
  `k8s-sim` 201 passed/1 skipped (venv próprio, fora do repositório); aws-sim, azure-sim e gcp-sim têm testes novos e a mesma
  lista de falhas de ambiente que o HEAD anterior (47, 3 e 12-13). Rode cada emulador no próprio venv.
* **GCP/BigQuery:** o `gcp-sim` serve `/bigquery/**` na frente do `bqemulator` quando `GCP_SIM_BIGQUERY_UPSTREAM` está
  definido, só para o alias de `UNNEST(labels) AS labels` (acima, em "Onde o simulador roda"). **HML:** as units
  Kubernetes (`k8s-*`, `sim-k8s-*`) estão **implantadas desde 2026-12-04** e revalidadas em 2026-12-05; os fatos medidos
  estão na seção seguinte e em `deploy/vps02/README.md` ("Kubernetes simulators").
* **Escopo que fecha e o que não fecha.** Cada aba tem célula OK/LIMITE/ACHADO nas três nuvens. Não fecham, e estão
  asseridos: `providerID kwok://` e capacidade aproximada dos nós do `kwok-lab`; nomes sintéticos de série; NAP do AKS
  inobservável; preço do nó só no EKS — o `capacitystatus` do Price List é documentado (dicionário do CUR) e passou a ser
  emitido em 2026-12-07, então o EKS resolve preço; AKS/GKE não, porque o produto só precifica pelo Price List da AWS;
  storage/network 0 no modo nativo; escritas só no EKS; modo Prometheus recusado pelo anti-SSRF do produto na HML; sem
  logs/exec.

### Deploy na vps-02 e validação por aba (medido 2026-12-04/05)

**Implantado em 2026-12-04 19:00-20:05** (commits `3fb74bda`, `fba1c1c9`, `6096904e` sobre `387ede3d`) e **revalidado em
2026-12-05**. Relatório: `.agents/tasks/k8s-kwok-coverage/deploy-vps02-report.md`; runbook e as duas regressões
encontradas: `deploy/vps02/README.md` ("Kubernetes simulators").

* **Estado final (2026-12-05 18:00Z):** 23 containers `k8s-*` + `sim-k8s-*` ativos, três pods `Running`, `-Action
  K8sStatus` rc 0, `sim-k8s-tick` **bem-sucedido nos três clusters** (68/72/63 mudanças), `sim-k8s-tick.timer` e
  `sim-generate.timer` `waiting`. `MemAvailable` **9 886 MiB** (24 038 total, sem swap), nenhum OOM kill no kernel desde
  o conserto. A parte Kubernetes em regime mede **≈2,4 GB** (`podman stats`), dentro dos 4040 MiB.
* **O `sim-generate` de 2026-12-04 falhou (GCP timeout) e o de 2026-12-05 12:00 passou:** entregou os dias 2026-12-04 e
  2026-12-05 (`gcp_rows` 2 390 e 2 406, `errors: []`, `tick_rc=0 deliver_rc=0 refresh_rc=0`). A pendência está fechada.
* **Regressão 1 — units reescritas de um gerador velho.** Em 2026-12-04 22:00 os `.container` no host foram regerados de um
  checkout anterior a `3fb74bda`/`6096904e`: sem `AddCapability=NET_BIND_SERVICE` no apiserver e com os limites antigos
  (48m/40M). Os containers em execução mantiveram o `--memory`, mas o `daemon-reload` reaplicou o `MemoryHigh` pequeno em
  todas as units: etcd a 74 MB contra um teto de 63 MB (`memory.events` high 2,7 M no EKS e 10,9 M no AKS), load average
  **88** em 8 vCPU, `Handler timeout` no apiserver e o tick horário falhando em EKS e AKS. Conserto: regerar, copiar,
  `daemon-reload` e reiniciar os componentes na ordem de dependência; depois o load caiu para 17 e o tick passou.
  **Reiniciar um apiserver com a unit errada é crash loop (EPERM no `exec`)** — confira as units antes, não depois.
* **Regressão 2 — `sim-aws` estrangulado.** 1,05 GB contra `MemoryHigh=1020M`: toda chamada S3 pendurava até o timeout, a
  ingestão do CUR falhava com *"S3 discovery failed: Read timeout"* e o discovery de clusters AWS dava **504** (o endpoint
  tem teto de 30 s). Subiu para `1600m`/`1360M` (pico +50 %).
* **Ingestão do CUR virou FOCUS (commit `36d7bb55`).** O parser legado só guarda `resourceTags/user:*` e descarta
  `resourceTags/aws:*`, então `focus_cost_records.tags->>'aws:eks:cluster-name'` nunca existia e o EKS sincronizava 0
  registros. Com `export_format=focus` sobre o export `focus12-full`: 4 965 linhas resource-grain promovidas para 2026-12
  e **13 registros do EKS** sincronizados. O `_dates_to_sync` substitui o período, então não houve dupla contagem.
* **Id duplicado do GKE custava o dobro.** O `cluster_account_map` carregava `projects/...` **e**
  `https://container.googleapis.com/v1/projects/...` para o mesmo cluster: o Overview mostrava 4 clusters e $325,29 em vez
  de 3 e $162,65 ($169,49 no total com o EKS). O `PUT /config` **não remove** clusters de outra nuvem
  (`_merge_clusters_of_other_clouds`), então a limpeza exige `DELETE /config` e re-semear. 773 linhas órfãs apagadas.
* **Matriz medida na HML por túnel SSH + Playwright (2026-12-05):** Overview/Allocation/Chargeback/Governance/Config/Nós &
  Autoscaling/Operações **OK nas três nuvens**, com duas exceções medidas: **AKS sem custo** (o `Cost Management` do produto
  consulta o node resource group `MC_sub-01_aks-cluster-0043_westeurope`, que só o bundle alimenta — e o bundle tem
  `cost_days` de 2026-01-01 a 2026-02-10, fora da janela do relógio; é o **limite 16** do `docs/k8s-kwok-clusters.md`), e
  **Rightsizing bloqueado** em EKS/AKS (`409`, exige 7 dias consecutivos de uso medido; os clusters nasceram em 2026-12-04,
  então só destrava em 2026-12-11) e sem recomendações no GKE (`200`, mesma razão). `service_proxy_unreachable` no Karpenter
  do EKS e do GKE é o **ACHADO A13 nº 1** (o produto passa `_preload_content` ao `call_api`), não uma falha do simulador.
  Zero erro de console não tratado; `/api/` 200 exceto o `409` intencional do Rightsizing.
* **O Allocation/Chargeback do EKS mostra 23 % do custo do cluster** (medido em 2026-12-05, **limite 17** do
  `docs/k8s-kwok-clusters.md`): `aws.py:1338` aplica a fatia duas vezes (`cpu = namespace_cost × cpu_pct`,
  `mem = namespace_cost × mem_pct`, com `namespace_cost = daily_total × (cpu_pct+mem_pct)/2`), então `cpu+mem`
  soma `2 × Σ weight²` — **1,5998 de 6,8436 (23,38 %)** com 13 namespaces. O `allocation.py:212-222` soma
  `cpu+mem`, e o Overview lê `total_cost_usd`; o GKE fecha 100,00 % porque o `gcp.py` reparte de forma
  complementar. **Consequência visível na tela:** com o GKE em US$ 162,65, a visão "Todos" parece só GCP
  (o EKS entra com 1 % do total); os filtros AWS/Azure **funcionam** (`overview?provider=aws` = 6,8436), o
  buraco é a soma do Allocation. Não é defeito do simulador: o custo de cluster que ele entrega está certo.
* **O AKS respondia ZERO e o Azure ficava vazio (corrigido em 2026-12-05).** O custo do AKS tem uma fonte só: o
  `cost_days` do bundle, cuja janela é a do billing do estado (termina em `sim_now`, 2026-02-14). O produto pergunta por
  dia de **relógio** (`get_cluster_costs(id, d, d)`, `to` exclusivo = `end_date + 1`), então toda consulta de dezembro
  voltava sem linha, `get_cluster_costs` caía no `if cluster_total_cost <= 0: return []` e o sync gravava 0 registros com
  `success`. Correção no emulador (`azure_sim/k8s_bundle.py::cost_rows_for_window`): dia que o bundle cobra é servido
  verbatim; dia fora do horizonte é servido enrolando o perfil no próprio comprimento, sem relógio. Medido: AKS de 0 para
  **13 registros** e US$ 5,0614 no dia 2026-12-04. **Regerar o bundle não resolve** — `cost_days` vem das linhas de
  billing do estado, não do `--as-of`.
* **Dois defeitos do produto impediam os números de fecharem (corrigidos em 2026-12-05, com autorização do dono).** No
  `cloudpilot-deploy`, branch `fix/k8s-cost-attribution` (commit `d52d078f`, **sem push e fora do `main`**):
  `azure.py::_sum_query_rows` somava **toda** célula numérica da linha, inclusive o `UsageDate` (inteiro `YYYYMMDD`) — o
  AKS mostrava **US$ 40 522 418,81**; e `aws.py::_build_cluster_cost_rows` aplicava a fatia duas vezes, deixando
  `cpu + mem` em **23,38 %** do total (limite 17). A HML roda `cloudpilot-backend:524bdcfe-k8scost`, derivada de
  `524bdcfe` só com esses dois arquivos (`backend/Dockerfile.k8s-costattr`); rollback = voltar as units para `524bdcfe`.
  Depois da correção, **AWS, Azure e GCP fecham `overview == allocation == chargeback`** (US$ 2,70 / US$ 4,75 / US$ 162,65)
  e a suíte do produto passa com **1390 passed, 4 skipped, 8 xfailed**.



## Armadilhas de ambiente (medidas em 2026-10-15, 2026-10-29 e 2026-10-31)

**A documentação do GCP mudou de slug.** O padrão antigo
`cloud.google.com/<produto>/docs/reference/rest/v1/...` devolve **404 numa página HTML** — uma
página de erro, não um "não existe". O conteúdo real migrou para `docs.cloud.google.com`. Ao ver
404 com boilerplate, troque o host antes de concluir que a página não existe: foi exatamente o que
aconteceu com a página de recommenders e com a do Recommender REST, e me custou duas buscas inúteis.

**O `web_search` falhou com `MATRIX_TOOL_REQUEST_FAILED`** (duas vezes seguidas, com queries
diferentes e que já tinham funcionado antes no mesmo dia). Não reexperimente três vezes: o
contorno é buscar a fonte de máquina, que é melhor de qualquer jeito para evidência:
`Invoke-WebRequest "https://<api>/$discovery/rest?version=v1" -OutFile <arquivo>` e ler local.
Para o Recommender, o discovery de 216 KB foi a leitura que **fez o trabalho**: tem o template de
path, os padrões regex e o `Valid Values` do parâmetro, e é a mesma máquina que a AWS usa no
`API_Reference` (`API_*.md`, que devolve a lista completa onde o `.html` trunca).

**Fonte de máquina grande demais para `web_fetch`.** `web_fetch` trunca o meio do arquivo. Para
JSON de 100 KB ou mais, baixe e leia local: foi assim que o `dictionary.json` do OCSF (258 KB na
tag 1.6.0) entregou a enum de `severity_id` e fechou aquela lacuna. Para GitHub, use
`gh api repos/ocsf/ocsf-schema/contents/dictionary.json?ref=1.6.0 --jq .content`.

**Classificadores por regex sobre texto livre erram em silêncio.** A triagem da fila
(`inventario-nao-comprovados.py`) devolveu "1 item em espera de leitura no GCP" quando eram 6,
porque os motivos dizem *"a página publica isto, mas não foi transcrito nesta passada"* — espera
de leitura escrita numa palavra que a regex não procurava. A correção não foi afinar a regex: foi
escrever `auditar-classificador.py`, que **importa** o padrão do inventário e compara com uma rede
de captura mais ampla, para tornar o furo visível. Se um item casar na rede e não no padrão do
inventário, o inventário tem furo — corrija o inventário, nunca o auditor.

**Testes dos emuladores não rodam no `.venv` do gerador.** Cada emulador fixa o próprio ambiente no
`Containerfile`; os testes do `aws-sim`, por exemplo, importam `boto3`/`botocore`, que não estão
instalados no venv da raiz. Rodaram lá, eles falham na coleção — não é defeito do teste. O
`k8s-sim` deixou de ser a exceção: tem `Containerfile` e serviço no `compose.k8s.yaml` desde a
**S4b2-B**, e desde a **S4b2-E** é publicado por TLS no front, sob
**`https://opencost.synthetic-clouds.test`** — `k8s-sim:8089` é o **upstream** do front na bridge,
em HTTP puro. Os testes dele rodam a partir de `emulators/k8s-sim`, que tem `pyproject.toml` próprio
(`fastapi`/`uvicorn`), e não do venv da raiz.

### Série diária longa: 90 dias (piloto) e 213 dias (medido 2026-12-06)

A tela precisa de série longa; o produto tinha 31 dias no GKE, 2 no AKS e 1 no EKS. Três peças destravam sete meses, uma
de cada dono: **gerador** (`schedule tick --date <D>` + `bin/backfill-days.sh`, sempre em série — ver `deploy/vps02/README.md`),
**bundle** (`k8s_content --sim-start/--window-days`, 213 `cost_days` em 10 s) e **produto** (`K8S_MAX_BACKFILL_DAYS`,
setting no lugar da constante de 30 dias).

Piloto de 90 dias: `clusters_synced=273, clusters_failed=0, total_records_synced=3536`; EKS 91 / AKS 91 / GKE 78 dias, com
`overview == allocation == chargeback` e `cpu+mem == total`. Extensão: EKS **214** (US$ 859,29), AKS **214** (US$ 1 128,53),
GKE **89** (US$ 241,54) — o `overview` aceita sete meses e casa com o banco; `allocations`/`chargeback` recusam >90 dias
com **422**.

Quatro defeitos medidos no caminho: (1) `settings` é import **local** naquele módulo e a linha nova no escopo do módulo
dava `NameError` — o sync respondia `200 syncing` e gravava zero (corrigido com `_max_backfill_days()` testado); (2) a
janela maior **trocava o cluster do bundle** pela regra de maior custo (`aks_cluster-0016` no lugar de `0043`) e o AKS
respondia 0 linhas — corrigido com `--cluster`/`K8S_CLUSTER_<CLOUD>`, e o nome do GKE tem espaço, o pin vai como
argumento próprio; (3) o `_dates_to_sync` é **por workspace**, então um cluster sem histórico nunca recebe backfill
enquanto os outros estiverem em dia; (4) o BigQuery recusa `insertAll` acima de ~5,4 GB (timeout), o que impede encher os
buracos do export GCP. Limites que precisam entrar no repo: `sim-bq` 2g→6g→12g, `hml-backend` 1500m→3500m,
`hml-worker` 4g→6g. O sync de 213 dias roda em container próprio (`k8s-sync`) porque os deploys da outra sessão recriam
o `hml-worker` e matam a tarefa no meio.
