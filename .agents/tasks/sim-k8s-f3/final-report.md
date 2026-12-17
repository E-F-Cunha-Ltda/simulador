# SIM-K8S-F3 — Billing AWS/Azure com os nomes válidos, proteção contra artefato velho, sem cópias das units `hml-*`

**Branch:** `fix/sim-k8s-f3-billing-names` · **Base:** `origin/main` (`2b82ec13`) · **PR:** [#20](https://github.com/E-F-Cunha-Ltda/simulador/pull/20)
**Worktree:** `D:\Projetos\Simulador\.worktrees\sim-k8s-f3` · **Alvo de runtime:** VPS-02 (HML) — nunca a VPS-01.
**Fechado em:** 2026-12-17 · **Fase:** `[SIM-K8S-F3]`

## 1. O que a fase fecha

A SIM-K8S-F2 deixou a proteção contra artefato velho só no GCP, e a SIM-K8S-F1 trocou os nomes do
estate sem regerar o billing entregue. O resultado medido na HML: **40 valores distintos** de
`aws:eks:cluster-name` no billing entregue, nenhum igual ao nome publicado pela API do EKS.

| Achado | O que a fase faz | Estado |
|---|---|---|
| 1. Billing AWS com nomes antigos | A entrega passa a **conferir** o artefato que vai publicar (CUR legado, FOCUS 1.2, CUR 2.0) e a recusar o que um renderer velho produziu; a janela entregue é regenerada em série com a imagem nova. | código fechado · regeneração em curso |
| 2. Azure | O escopo `MC_<rg>_<cluster>_<location>` e a tag de cluster passam pelo mesmo judging; o `azure-sim` recusa um bundle montado que nomeie um cluster que ninguém publica. | código fechado · medido |
| 3. Proteção contra artefato velho | Estendida de GCP para **AWS e Azure** (`tools/synthetic_clouds/deliver/cluster_names.py` + `deliver/core.py`). | fechado |
| 4. Cópias das units `hml-*` | As 11 cópias saem do Simulador; `-Action Units` recusa copiar uma unit `hml-*`; `-Action SyncProd` lê as cinco units do dono. | fechado |
| 5. Preço publicado | Medido e **declarado**: as superfícies de preço de lista servem o preço de lista; o desconto negociado do simulador só existe no billing e passa a ser declarado sintético na spec. | fechado |
| 6. Regeneração do export GKE | A regeneração em série da janela entregue está em curso, durável, na VPS-02. | **em curso** (ver §5 e §7) |

## 2. O judging do nome publicado (um só lugar)

`tools/synthetic_clouds/generate/naming.py::resource_name` é a **fonte única** do nome publicado
(`eks-cluster-0171`, `aks-cluster-0043`, `gke-cluster-0077`). O novo módulo
`tools/synthetic_clouds/deliver/cluster_names.py` decide, por essa função, se um nome é publicado.
Ele recusa:

- o nome legado com underscore (`eks_cluster-0171`), que a regra da CloudPilot hoje aceitaria;
- as decorações da regra FR-D3 (`TEMP-eks_cluster-0081`, `prodeks_cluster-0171COPY`,
  `eks_cluster-0021_FINAL_v2`, `eks_cluster-0201 (do not delete)`);
- o nome de um cluster que não existe.

## 3. Testes (falham ANTES, passam DEPOIS)

| Teste | ANTES | DEPOIS |
|---|---|---|
| `tools/synthetic_clouds/tests/test_deliver_aws_stale_guard.py` (novo) | `ModuleNotFoundError: No module named 'tools.synthetic_clouds.deliver.cluster_names'` (2 erros de coleta) | 9 passed |
| `tools/synthetic_clouds/tests/test_deliver_azure_stale_guard.py` (novo) | `ImportError: cannot import name 'cluster_names' from 'tools.synthetic_clouds.deliver'` | 7 passed |
| `tools/synthetic_clouds/tests/test_list_price_surfaces.py` (novo) | as specs FOCUS não declaravam o preço negociado sintético | 4 passed |
| `test_vps02_units.py::test_the_simulator_keeps_no_copy_of_the_hml_units` (novo) | as 11 cópias presentes | passa |
| `test_vps02_units.py::test_the_units_action_refuses_to_copy_an_hml_unit` (novo) | sem recusa | passa |
| `emulators/azure-sim/azure_sim/tests/test_k8s_bundle_guard.py` (novo, fora da suíte do gerador) | o `azure-sim` aceitava o bundle com o nome antigo | 2 passed |

Prova de falha ANTES: `git stash push -- tools/synthetic_clouds/deliver/core.py` e a coleta da suíte
quebra com os dois erros de importação acima; com o stash desfeito, os testes passam.

### Suíte completa do gerador — baseline x final

| | casos coletados | passed | skipped | failed | exit |
|---|---|---|---|---|---|
| baseline (`origin/main` @ `2b82ec13`, worktree limpo) | 1928 | 1908 | 20 | 0 | 0 (1230,65 s) |
| final (`fix/sim-k8s-f3-billing-names` @ `946b3308`) | 1910 | 1890 | 20 | **0** | **0** (969,72 s) |

A diferença de 18 casos é **estrutural e explicada arquivo a arquivo**: a remoção das 8 units
`hml-*.container` (item 4) tira 8 × 5 = **40 casos** dos testes parametrizados por unit em
`test_vps02_units.py` (239 → 201), e a fase adiciona **22 casos** novos (9 + 7 + 4 no guard e na
spec de preço, mais 2 em `test_vps02_units.py`): 1928 − 40 + 22 = 1910. **Nenhum teste que passava
no baseline falhou.**

## 4. Medições na HML (VPS-02)

### Antes (2026-12-17, começo da fase)

- `focus_cost_records`: 40 valores distintos de `aws:eks:cluster-name`; nenhum igual ao nome publicado.
- BigQuery do gcp-sim, tabela `gcp_billing_export_resource_v1_ba_gcp_1`: **19.314** linhas GKE com o
  nome legado, **4.181** com nome decorado (`TEMP-`, `prod...COPY`, `_FINAL_v2`, `(do not delete)`),
  **14** sem o rótulo `goog-k8s-cluster-name`, em 213 dos 276 dias com linhas GKE.
- O guard novo, rodado contra o artefato real de 2026-12-17 dentro da imagem nova:
  **5.184 problemas** — o guard acha o defeito nos arquivos de verdade.

### Depois (o que a regeneração já provou)

- **Guard contra o artefato regenerado: 0 problemas.** Medido no container do backfill, sobre o
  diretório do dia renderizado com o código novo:

```
DAY 2026-01-02 render: 123-medium-USD problems: 0
DAY 2026-05-31 render: 123-medium-USD problems: 0
DAYS_MEASURED 2
```

- **BigQuery, dias já regenerados: 100 % com o nome publicado.**

  | dia | legado | novo | decorado | sem rótulo |
  |---|---|---|---|---|
  | 2026-01-31 | 0 | 112 | 0 | 0 |
  | 2026-02-14 | 0 | 114 | 0 | 0 |
  | 2026-05-31 | 0 | 112 | 0 | 0 |
  | 2026-12-17 (ainda não regenerado) | 93 | 0 | 20 | 0 |

- **Azure (Cost Management do `azure-sim`):** o escopo publicado
  `MC_sub-01_aks-cluster-0043_westeurope` responde a query sem grouping com 350 linhas de custo
  (2026-01-01 …), e o bundle do `sim-k8s-state` já carrega o nome publicado.
- **Preço (item 5):** Azure Retail Prices serve `azure-aks-node-d4s = 0.192 USD/Hours` (lista);
  a Price Sheet serve `0.1632` (= 0,192 × 0,85, o preço **contratado**); o AWS Price List serve
  0,0960000000 e 0,0416000000 (lista). Ou seja: **as superfícies de preço de lista já serviam o
  preço de lista**; o desconto negociado do gerador (`CONTRACTED_DISCOUNT=0.85`) só aparece no
  billing. A fase **declara** isso como sintético no bloco `notes` das duas specs FOCUS, sem
  alterar nenhum código de preço.

**Antes — a backup:** `pg_dump` do `hml-postgres` antes de qualquer mutação:
`/home/deploy/backups/hml-db-20261217-145111.sql.gz`, **65.134.661 bytes**, sha256
`fd7c348b8d5c36837b8413eb3577bc142fac3ab52a8acbfd8d74e6aeae26841b`.

## 5. Operação (a regeneração em curso)

- Imagem `ghcr.io/efcunha/simulador-generator:946b3308` construída (Windows) e carregada na vps-02
  por `docker save | ssh | podman load`; `simulador-azure-sim:a6ccacc5` também foi construída.
- Regeneração **em série** com `deploy/vps02/scripts/backfill.ps1 -Action Start -Regenerate -Redeliver`
  (um container transitório por dia, `-SubDir` próprio, nunca dois em paralelo no volume `sim-out`).
- O export da AWS é *month-to-date*: o último escritor vence, então os dias de fim de mês da janela
  reescrevem o mês inteiro; depois disso a janela inteira segue, dia a dia.
- **Runner durável:** unit `systemd --user` `sim-f3-backfill` na vps-02
  (`/home/deploy/sim-f3-runner.sh`, log `/home/deploy/sim-f3-backfill.log`). Ele **sobrevive à
  sessão** e continua sozinho.
- **Ritmo medido:** `gen=232 s deliver=65 s` (2026-01-31), `gen=159 s deliver=65 s` (2026-02-14),
  `elapsed=305 s` (2026-05-31) — **~275 s por dia**, um container por vez.
- **Janela:** 275 dias (2026-01-01 … 2026-02-14 e 2026-05-01 … 2026-12-17) ⇒ **≈21 h em série**.
  Concluídos até o fechamento deste relatório: 2026-01-31, 2026-02-14, 2026-05-31 (todos `rc=0`),
  com 2026-06-30 em curso.

## 6. Conflito registrado (branch de outra sessão)

A branch `infra/vps02-quadlet-sync` (head `227cfa02`, 'sync the 47 Quadlets with production') **ainda
carrega 13 arquivos `hml-*`** em `deploy/vps02/quadlet/` (as 11 units, mais `hml-gcp-worker.container` e
`hml.network`). Esta fase **não editou** essa branch. Se ela for mesclada depois desta, as cópias voltam
e o `-Action Units` recusa copiar — o guard do item 4 é justamente para isso, mas o dono precisa
decidir se a branch descarta as cópias ou se o Simulador volta a hospedá-las.

## 7. Pendências e riscos residuais

1. **A regeneração da janela inteira não terminou** (≈21 h em série, ritmo de ~275 s/dia). Ela é
   durável e continua na vps-02 sem intervenção. **O card do Plane fica aberto** até a medição final
   de 0 e 0 no BigQuery do gcp-sim — esta fase não fecha aquele número por medição própria.
2. **A medição no `hml-postgres` (`focus_cost_records`) depende do CloudPilot.** O simulador
   entrega o artefato novo; quem o reingere é o leitor de CUR/S3 do produto, que é a `[CP-K8S-F3]`.
   O simulado antes desta fase (40 valores distintos de `aws:eks:cluster-name`) só muda quando o
   CloudPilot reingerir.
3. **As units `sim-*` da vps-02 ainda não foram trocadas** para a tag nova: isso exige recriar os
   containers de longa duração do simulador (o restart do plano de dados da HML), o que a fase não
   fez. O guard do azure-sim está no código e nos testes, **não** no container em serviço
   (`sim-azure` ainda roda `a2fd5672`).
4. **Gap de proteção no GCP (herdado da SIM-K8S-F2, não desta fase):** `gcp_artifact_problems` casa
   o nome inteiro com `^gke_cluster-\d+$` ou `^gke-cluster-\d+$`. Os **nomes decorados**
   (`TEMP-gke_cluster-0007`, `prodgke_cluster-0147COPY`, `_FINAL_v2`, `(do not delete)`) **não
   casam com nenhum dos dois** e, portanto, **não são recusados pelo guard do GCP** — só saem porque
   a regeneração escreve o nome publicado. O judging único de `cluster_names.py` já sabe recusá-los
   (`is_published_cluster_name`); estender o guard do GCP para usá-lo é uma linha de código, mas
   pertence a outra fase (o item 3 desta fase é AWS e Azure).
