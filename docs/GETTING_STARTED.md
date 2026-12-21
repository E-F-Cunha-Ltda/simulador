# Getting Started — o simulador em 15 minutos

> **Type**: Guide | **Area**: Simulador / Documentation | **Status**: Final | **Owner**: Simulador | **Source**: https://github.com/efcunha/simulador/blob/main/docs/GETTING_STARTED.md | **Tags**: simulador, documentation, onboarding, gerador, emuladores, fidelidade

> [!NOTE]
> Origem: `docs/GETTING_STARTED.md` · Tipo: Guide · Área: Simulador / Documentation · Tags: onboarding, gerador, emuladores, fidelidade

> Checklist prático para um desenvolvedor novo ficar operacional rápido: validar os contratos, subir os emuladores, provar uma superfície de ponta a ponta e saber onde continuar lendo — sem falar com a nuvem real em momento algum.

---

## Objetivo

Ao fim deste guia você deve conseguir:

- Validar o contrato das specs e a matriz de fidelidade **sem** subir nada nem falar com nuvem real
- Subir os quatro emuladores e alcançá-los pelos endpoints de desenvolvimento
- Provar uma superfície de ponta a ponta: **gerar → entregar → ler**
- Reconhecer as quatro regras que não se negociam neste repositório
- Saber onde continuar lendo conforme o seu perfil

---

## Pré-requisitos

Instalado e funcionando:

- **Python 3.12** — o repositório usa um `.venv` próprio (medido em 2026-12-03: CPython 3.12.10)
- **PowerShell 7+** — a automação é `.ps1`; `pwsh` é o interpretador, não o `powershell.exe` 5.1
- **Docker + docker compose** — a pilha local sobe por compose, um fragmento por plano
- **git** com acesso de leitura ao repositório
- (Opcional) a ponte MCP do AFFiNE — só para publicar documentação, nunca para rodar o simulador

**Nenhuma credencial de nuvem é necessária.** O simulador nunca fala com a nuvem real, e o `aws-sim` **recusa subir** se detectar material de credencial real no ambiente (`emulators/aws-sim/aws_sim/guard.py`).

```powershell
# Verificar
& .\.venv\Scripts\python.exe --version      # esperado: Python 3.12.10
docker --version
docker compose version
pwsh -c '$PSVersionTable.PSVersion'
```

---

## Checklist de 15 minutos

### 1. Clonar o repositório

```powershell
git clone https://github.com/efcunha/simulador.git
cd simulador
```

O repositório tem três partes, e saber qual delas você está tocando evita metade dos erros:

| Parte | Onde | O que é |
|---|---|---|
| **Gerador** | `tools/synthetic_clouds/` | Deriva os artefatos a partir das specs citadas; tem os gates de fidelidade. |
| **Emuladores** | `emulators/` | Servem os mesmos dados pelas APIs de cada nuvem: `aws-sim`, `azure-sim`, `gcp-sim`, `k8s-sim`. |
| **Deployment** | `deploy/`, `scripts/` | Compose de cada plano, front TLS com os hostnames reais e a automação da integração. |

### 2. Preparar o interpretador (uma vez)

```powershell
& "C:\Users\<voce>\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -U pip
& .\.venv\Scripts\python.exe -m pip install pandas pyarrow pydantic pytest ruff mypy
```

Os **emuladores** têm dependências próprias — `fastapi`/`uvicorn` em todos, `boto3`/`botocore` nos testes do `aws-sim` — e cada um fixa o ambiente no próprio `Containerfile`. Eles **não rodam no `.venv` do gerador**, e isso não é configuração faltando: é o desenho.

### 3. Validar os contratos (sem subir nada)

```powershell
& .\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --ready       # PRONTO: 60, exit 0
& .\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --matrix      # gerado / falta / bloqueado
& .\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --audit aws   # coluna inventada (também: gcp, azure)
& .\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --scores      # a nota, no formato do AWS Emulator
```

`--ready` é **portão, não relatório**: sai não-zero enquanto houver superfície com registro quebrado, sem coluna inventada e com teste que confronte a spec. `--scores` é **medição**: sai zero mesmo com falhas, porque existe para publicá-las; quem transforma a medição em portão é `--strict`.

### 4. Subir os emuladores e validar acesso

```powershell
cd deploy\synthetic-clouds
Copy-Item .env.example .env          # ajuste as portas, se preciso
..\..\scripts\synthetic-clouds\up.ps1
```

O `up.ps1` **sequencia** os três planos de nuvem — cada um mantém o seu fragmento de compose, porque fundir os três é exatamente o que as decisões de fase evitaram. Ele falha por nuvem e sai não-zero se alguma não subiu, para que pilha parcial nunca seja reportada como sucesso.

| Plano | Compose | Serviços | Portas no host (dev) |
|---|---|---|---|
| Azure | `compose.yaml` | `azurite` + `azure-sim` | 8080 (API) · 10000 (blob) — 443/TLS dentro da rede |
| GCP | `compose.gcp.yaml` | `bigquery-emulator` + `gcp-bq-provision` + `gcp-sim` | 9050 (BigQuery REST) · 9060 (BigQuery gRPC) · 8085 (REST) · 8087 (gRPC); o 8088 do SCC e o 443 do Azure são internos à rede |
| AWS | `compose.aws.yaml` | `s3mock` + `aws-sim` | 9090 (S3) · 8086 (Query/JSON) |
| Kubernetes | `compose.k8s.yaml` | `k8s-sim` | 8089 é o **upstream** na bridge (HTTP puro); quem publica é o front TLS |

Conferir que subiu:

```powershell
docker compose ps                                     # no diretório de cada plano: serviços "Up"
..\..\scripts\synthetic-clouds\aws-smoke.ps1          # smoke do plano AWS
..\..\scripts\synthetic-clouds\gcp-smoke.ps1          # render -> provision -> leitura (o gcp-sim exige as fixtures)
```

> ⚠️ Para o **CloudPilot** falar com a pilha pelos **hostnames reais** (`management.azure.com`, `*.googleapis.com`, `login.microsoftonline.com`), use a automação idempotente de `deploy/synthetic-clouds/integration/` (`cold-start.ps1`, `ensure-cloudpilot.ps1`). **Alias de hostname real nunca entra numa rede onde rode uma conta real** — foi assim que o sequestro do `sts.*` de 2026-10-28 produziu `account_mismatch` numa credencial válida. Use `endpoint_overrides` quando bastar; o alias só na rede do simulador.

### 5. (Opcional) Provar uma superfície de ponta a ponta

O ciclo completo de uma superfície é o mesmo em qualquer nuvem: **render → entrega → leitura**. Dois caminhos curtos:

```powershell
# Azure: um export unico de Cost Management dentro do azure-sim (com -WhatIf nao executa nada)
..\..\scripts\synthetic-clouds\export_once.ps1 -WhatIf

# GCP: o ciclo inteiro do plano (render -> provision -> leitura pela API)
..\..\scripts\synthetic-clouds\gcp-smoke.ps1
```

Provar que o artefato **chega** é outra medição, e ela tem comando próprio:

```powershell
& .\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --destinations   # onde cada superficie CHEGA
& .\.venv\Scripts\python.exe -m tools.synthetic_clouds.fidelity --consumers      # onde o CONSUMIDOR le
```

Fidelidade não é disponibilidade: um artefato fiel, provado contra a documentação, que morre no diretório de saída não chega a ninguém. `--destinations` mostra, por superfície, a **loja**, o **prefixo**, o **que se publica** e o **que fica de fora**; `--consumers` separa o que o produto **lê** do que o simulador apenas **serve**.

---

## Regras que não se negociam

1. **Nada fora desta árvore.** O simulador é autônomo: não escreve em banco, container ou repositório de terceiros, e nunca fala com a nuvem real.
2. **Fidelidade aferida, não presumida.** Todo nome de campo, tipo, unidade, formato de data, layout de path e tipo de arquivo vem de **documentação oficial do provedor**, citada com URL e data.
3. **Nenhum campo inventado.** O que não estiver documentado fica em `unverified` e **fora** do artefato até ser comprovado. Não existe "parece razoável" neste projeto.
4. **Nada de credencial ou chamada faturável.** Sem credencial real, sem chamada faturável, e o `aws-sim` recusa subir com material de credencial no ambiente.

E duas consequências operacionais que custam caro quando esquecidas:

- **Documento gerado nunca se edita à mão.** `docs/NAO-COMPROVADOS.md` (e a gêmea `.en.md`) é derivado das specs: mudou um motivo numa spec, **regere** com `specs\_tools\gerar-registro-nao-comprovados.py`.
- **Documentação, prompt e handoff vivem também no AFFiNE** (`https://affine.cloudpilot.app.br`, base *Simulador Documentation*). Documento que existe só no disco é lacuna a fechar na mesma entrega.

---

## Pontos de entrada no código

### Engenheiro do gerador

1. `tools/synthetic_clouds/fidelity/` — o motor de fidelidade: `spec.py`, `checker.py`, `matrix.py`, `destinations.py`, `cloudpilot_reads.py`, `scores.py`
1. `tools/synthetic_clouds/render/` — um renderer por superfície; é onde o artefato nasce
1. `tools/synthetic_clouds/deliver/surfaces.py` — a tabela que diz, por superfície, onde a entrega vai e o que não vai
1. `tools/synthetic_clouds/schedule/` — a geração diária, o ledger e o wrapper da tarefa do Windows
1. `specs/<provedor>/*.schema.json` — o inventário de campos legível por máquina, derivado da spec. **A fonte da verdade.**

### Engenheiro dos emuladores

1. `emulators/azure-sim/azure_sim/` — ARM, Resource Graph, network, Container Service, cost export, Defender, Monitor, deployment stacks, token
1. `emulators/aws-sim/aws_sim/` — Query + S3 REST, STS, EC2, S3, Config, IAM, EKS, ECS, ELB, RDS, Lambda, DynamoDB, CloudWatch, CloudFormation, SSO
1. `emulators/gcp-sim/` — REST (compute, container, Config/Infra Manager, recommender, monitoring, catalog, budgets, CRM, storage) e gRPC (monitoring e SCC)
1. `emulators/k8s-sim/` — o contrato OpenCost: `/allocation/compute`, `/clusterInfo`, `/healthz`
1. `deploy/synthetic-clouds/tls-front/` — o front nginx que publica os hostnames reais e encaminha para o emulador certo

### Engenheiro de plataforma

1. `deploy/synthetic-clouds/` — um compose por plano, o front TLS e a automação da integração
1. `deploy/synthetic-clouds/integration/` — `cold-start.ps1` e `ensure-cloudpilot.ps1`, idempotentes
1. `deploy/vps02/` — as units Quadlet `sim-*`/`hml-*` da homologação (`README.md` é o runbook)
1. `scripts/synthetic-clouds/` — `up`, `down`, `smoke` de AWS/GCP, `export_once`, `run_azure_sim`

---

## Rodar as validações mínimas

```powershell
# Suite do gerador -- SEMPRE com o caminho explicito
& .\.venv\Scripts\python.exe -m pytest tools\synthetic_clouds\tests -q

# Lint e tipo usam a configuracao do pacote -- SEMPRE com --config / -p
& .\.venv\Scripts\ruff.exe check tools\synthetic_clouds --config tools\synthetic_clouds\pyproject.toml
& .\.venv\Scripts\python.exe -m mypy -p tools.synthetic_clouds --config-file tools\synthetic_clouds\pyproject.toml
```

Cinco armadilhas medidas, todas reproduzíveis:

- **A suíte é `pytest tools\synthetic_clouds\tests`.** Um `pytest` puro coleta também os testes dos emuladores (exigem `boto3`/`botocore` e o pacote no `sys.path`), além de diretórios alheios: a rodada coletou 1661 casos com 23 erros de coleção e abortou antes de rodar qualquer teste (medido em 2026-10-29).
- **A suíte leva ~15–16 minutos nesta árvore** (medido em 2026-12-03: 943 s para 1592 casos). Rode em background, não interativo.
- **Os 20 skips são decisões, não falhas.** A fixture `real_parser` carrega o parser da plataforma consumidora, que não faz parte deste repositório; e fixtures GCP dependem de labels condicionais. Um skip não é um teste que passou.
- **Quatro testes medem o repositório do CloudPilot, não o simulador.** `test_cloudpilot_reads.py` e `test_cloudpilot_contract_cost_aws.py` fixam linhas de `parser.py` e contagens do frontend do consumidor; quando ele muda, o pin defasa e o teste falha apontando para lá. Em 2026-12-03 a árvore deu **1568 passed, 20 skipped, 4 failed**, e as quatro falhas eram exatamente esses pins.
- **`ruff` sempre com `--config`.** Com ela, a árvore responde **4 erros** — dívida nomeada, não auto-corrigível. Sem ela, o mesmo código respondeu **66 erros** (medido em 2026-12-03), porque `tools.synthetic_clouds` deixa de ser classificado como first-party e os 62 imports viram falso positivo `I001`. **Não rode `ruff --fix`** nessa forma.
- **`mypy` é `-p`, não caminho.** `mypy tools\synthetic_clouds` falha com *"Source file found twice under different module names"* e **não checa nada**.

---

## Sinais de ambiente saudável

- `fidelity --ready` termina em `PRONTO: 60 superficies …`, exit 0
- `fidelity --matrix` termina em `gerado=60  falta=0  bloqueado=0`
- `fidelity --audit <provedor>` termina em `com coluna inventada=0`
- `fidelity --scores` publica `nota=100.00%` com `falhou=0`
- `docker compose ps` mostra os serviços `Up` em cada plano que você subiu
- `aws-smoke.ps1` e `gcp-smoke.ps1` passam
- A suíte do gerador passa — ou falha **apenas** nos *pins* de contrato do CloudPilot, que medem o repositório do consumidor (um pin defasado é aviso de que ele mudou, não defeito do simulador)

---

## Troubleshooting rápido

| Sintoma | Primeira verificação |
|---|---|
| `--ready` sai não-zero | `--matrix`: separa `falta` de `bloqueado`; o motivo está na spec da superfície, não no renderer |
| teste de fidelidade acusa coluna | Coluna **inventada** é a regra inviolável — confira `--audit <provedor>` e o `_require_projection` do renderer |
| `pytest` aborta na coleta | Rodou `pytest` puro. Use `pytest tools\synthetic_clouds\tests` |
| `mypy.exe` falha com *"uv trampoline failed to canonicalize script path"* | Medido em 2026-12-03: use `python -m mypy` (o módulo funciona; o atalho `.exe` está quebrado no `.venv`) |
| `ruff` responde dezenas de `I001` | Faltou `--config tools\synthetic_clouds\pyproject.toml` |
| `gcp-sim` sobe mas não responde | Ele exige as fixtures renderizadas: rode `gcp-smoke.ps1` (render → provision → leitura) |
| `s3mock` esvaziou o bucket | O store é em memória: recriar o container apaga; rode `aws-up.ps1` de novo |
| `aws-sim` recusa subir | O guard detectou material de credencial real no ambiente — é o comportamento correto |
| `docker cp` no cliente Kiri sai 0 e não copia | Medido em 2026-12-01/02: use bind mount + `cp -r`. O `gcp-up.ps1` usa `docker cp` e falha em silêncio nesse cliente; o deploy da VPS não herda esse mecanismo |
| `--destinations` mostra *SOB DEMANDA* | Cinco superfícies sem leitor no consumidor ficam fora da entrega diária; só entram com `--include-opt-in` |

---

## Próximas leituras

| Perfil | Documento |
|---|---|
| Todos | [`docs/README.md`](README.md) — o índice do acervo; [`README.md`](../README.md) — a porta de entrada |
| Antes de gerar | [`specs/README.md`](../specs/README.md) — o contrato que cada spec cumpre; [`tools/synthetic_clouds/README.md`](../tools/synthetic_clouds/README.md) — o gerador em detalhe |
| Emular | [`deploy/synthetic-clouds/README.md`](../deploy/synthetic-clouds/README.md) — compose, portas e variáveis; [`CONTRATO-APIS-GCP.md`](CONTRATO-APIS-GCP.md); [`k8s-sim-opencost-contract.md`](k8s-sim-opencost-contract.md) |
| Integrar com o CloudPilot | [`INTEGRACAO-CLOUDPILOT-TLS.md`](INTEGRACAO-CLOUDPILOT-TLS.md); [`MODELO-REDE.md`](MODELO-REDE.md); [`AGENDAMENTO.md`](AGENDAMENTO.md) |
| Operar a homologação | [`deploy/vps02/README.md`](../deploy/vps02/README.md) — os passos da fase C |
| Entender o que falta | [`ESTADO.md`](ESTADO.md); [`DECISOES-PENDENTES.md`](DECISOES-PENDENTES.md); [`NAO-COMPROVADOS.md`](NAO-COMPROVADOS.md) (derivado, nunca editado à mão) |
| Antes de commitar | [`AGENTS.md`](../AGENTS.md) — o contrato operacional: como rodar, o que nunca editar, o que fazer quando a evidência não existe |

---

## Estado medido

Números **medidos em 2026-12-03**, na revisão `3b9460d7` (branch `feat/simulador-vps02-hml`, árvore limpa). Se um número divergir do código, **o comando ganha do número** — a coluna "Como medir" é a definição.

| Métrica | Valor | Como medir |
|---|---|---|
| Superfícies especificadas | **60** | `specs/**/*.schema.json` |
| Superfícies **PRONTO** | **60** | `fidelity --ready` → `PRONTO: 60`, exit 0 |
| Falta gerar · bloqueadas pela doc | **0 · 0** | `fidelity --matrix` → `gerado=60 falta=0 bloqueado=0` |
| Onde cada superfície **chega** | **11 publicadas · 5 sob demanda · 44 rotas ao vivo · 0 lacuna de entrega** | `fidelity --destinations` |
| Onde o **consumidor lê** | **30 por API ao vivo · 6 por artefato publicado · 24 sem leitura declarada** | `fidelity --consumers` |
| Nota de fidelidade | **100,00 %** — 420 unidades, 415 contadas, 415 passou, 0 falhou, 5 pulado | `fidelity --scores` |
| Coluna inventada | **0** em qualquer provedor | `fidelity --audit <aws\|gcp\|azure>` |
| Specs em prosa | **32** (`specs/<provedor>/*.md`) | `Get-ChildItem specs -Recurse -Filter *.md` |
| Arquivos versionados | **690** | `git ls-files` |
| Testes (1592 casos) | **1568 passam · 20 skip · 4 falham** — as 4 são *pins* contra o repositório do CloudPilot | `pytest tools\synthetic_clouds\tests -q` |

`colunas obrigatórias sem tipo publicado (4)` aparece no `--matrix` e **é residual da spec, não do gerador**: a Azure publica nomes sem tipo no cost details, o NSG/VNet modelam posições dentro de uma string, e o SCC tem 4 colunas sem tipo publicado. Essas colunas ficam **fora** do artefato, por decisão — inventar o tipo seria a única alternativa, e ela é proibida.

---

## Ambiente de homologação (vps-02) num relance

| Item | Valor |
|---|---|
| VPS de homologação | `cloudpilot-vps-02` (Contabo `85.208.156.93`; rede privada `10.0.0.2/22`) |
| Produção do CloudPilot | `cloudpilot-vps-01` (`86.48.21.112`) — **não** recebe o simulador |
| Runtime | Podman rootless 6.1.4 + Quadlet, usuário `deploy` — **não há `docker` nem `compose` na instância** |
| Rede da pilha | `cloudpilot-hml` (`10.90.0.0/24`), 19 containers (`sim-*`, `hml-*`), 8 volumes |
| Portas publicadas | Nenhuma do simulador. Só `hml-backend` (`127.0.0.1:8020`) e `hml-frontend` (`127.0.0.1:3020`), em loopback, alcançadas por **túnel SSH** |
| Geração diária | `sim-generate.timer`, 12:00 `America/Sao_Paulo`, `Persistent=true` — **instalado e não habilitado** até uma execução ser medida (pico de RAM e duração) |
| Deploy | `deploy/vps02/scripts/deploy.ps1 -Action Plan` primeiro; depois `Snapshot`, `Images`, `Env`, `Certs`, `Units`, `Up`, `Status` |
| Chave de host | `SHA256:fudm3517dGgCIbEtXWJakNcz1Cdxn9uqcW8bhyKhfHk` (ED25519) — conferir no console da Contabo antes de confiar |
| Runbook | [`deploy/vps02/README.md`](../deploy/vps02/README.md) |

> **Estado da implantação:** a implementação está **no repositório** (`deploy/vps02/`, fase B, 2026-12-03) e a **fase C foi executada**: a HML da vps-02 está de pé desde 2026-12-04 (com o simulador, os três clusters KWOK e o backend do CloudPilot). O estado medido e o runbook estão em [`deploy/vps02/README.md`](../deploy/vps02/README.md) — inclusive a ordem das acções, o backup do banco antes da migração e o rollback.

> **Histórico:** a pilha local é `docker compose` (os `scripts/synthetic-clouds/*.ps1`); na VPS o caminho é Quadlet. Os dois mécanismos não são intercambiáveis, e confundir um com o outro é o erro mais comum de quem chega agora.
