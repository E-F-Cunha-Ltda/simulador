# SIM-K8S-F3 — Billing AWS/Azure com os nomes válidos, proteção contra artefato velho, sem cópias das units `hml-*`

**Branch:** `fix/sim-k8s-f3-billing-names` · **Base:** `origin/main` (`2b82ec13`) · **PR:** [#20](https://github.com/E-F-Cunha-Ltda/simulador/pull/20)
**Worktree:** `D:\Projetos\Simulador\.worktrees\sim-k8s-f3` · **Alvo de runtime:** VPS-02 (HML) — nunca a VPS-01.

## 1. O que a fase fecha

A SIM-K8S-F2 deixou a proteção contra artefato velho só no GCP, e a SIM-K8S-F1 trocou os nomes do
estate sem regerar o billing entregue. O resultado medido na HML: **40 valores distintos** de
`aws:eks:cluster-name` no billing entregue, nenhum igual ao nome publicado pela API do EKS.

| Achado | O que a fase faz |
|---|---|
| 1. Billing AWS com nomes antigos | A entrega passa a **conferir** o artefato que vai publicar (CUR legado, FOCUS 1.2, CUR 2.0) e a recusar o que um renderer velho produziu; a janela entregue é regenerada em série com a imagem nova. |
| 2. Azure | O escopo `MC_<rg>_<cluster>_<location>` e a tag de cluster passam pelo mesmo judging; o `azure-sim` recusa um bundle montado que nomeie um cluster que ninguém publica. |
| 3. Proteção contra artefato velho | Estendida de GCP para **AWS e Azure** (`tools/synthetic_clouds/deliver/cluster_names.py` + `deliver/core.py`). |
| 4. Cópias das units `hml-*` | As 11 cópias saem do Simulador; `-Action Units` recusa copiar uma unit `hml-*`; `-Action SyncProd` lê as cinco units do dono. |
| 5. Preço publicado | Medido e **declarado**: as superfícies de preço de lista servem o preço de lista; o desconto negociado do simulador só existe no billing e passa a ser declarado sintético na spec. |
| 6. Regeneração do export GKE | A regeneração em série da janela entregue continua em curso (ver §5). |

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
| `tools/synthetic_clouds/tests/test_deliver_azure_stale_guard.py` (novo) | `ImportError: cannot import name 'cluster_names' from 'tools.synthetic_clouds.deliver'` | 6 passed |
| `test_vps02_units.py::test_the_simulator_keeps_no_copy_of_the_hml_units` (novo) | as 11 cópias presentes | passa |
| `test_vps02_units.py::test_the_units_action_refuses_to_copy_an_hml_unit` (novo) | sem recusa | passa |
| `tools/synthetic_clouds/tests/test_list_price_surfaces.py` (novo) | as specs FOCUS não declaravam o preço negociado sintético | 4 passed |
| `emulators/azure-sim/azure_sim/tests/test_k8s_bundle_guard.py` (novo) | o `azure-sim` aceitava o bundle com o nome antigo | 2 passed |

## 4. Medições na HML (VPS-02)

**Antes (2026-12-17):**

- `focus_cost_records`: 40 valores distintos de `aws:eks:cluster-name`; nenhum igual ao nome publicado.
- BigQuery do gcp-sim: **28.834** linhas GKE com o nome legado e **15** sem o rótulo `goog-k8s-cluster-name`.
- O guard novo, rodado contra o artefato real de 2026-12-17 dentro da imagem nova:
  **5.184 problemas** — o guard acha o defeito nos arquivos de verdade.

**Antes — a backup:** `pg_dump` do `hml-postgres` antes de qualquer mutação:
`/home/deploy/backups/hml-db-20261217-145111.sql.gz`, **65.134.661 bytes**, sha256
`fd7c348b8d5c36837b8413eb3577bc142fac3ab52a8acbfd8d74e6aeae26841b`.

## 5. Operação

- Imagem `ghcr.io/efcunha/simulador-generator:a6ccacc5` construída (Windows, chave do repo) e carregada
  na vps-02 por `docker save | ssh | podman load`; a imagem `simulador-azure-sim:a6ccacc5` também foi
  construída.
- Regeneração **em série** com `deploy/vps02/scripts/backfill.ps1 -Action Start -Regenerate -Redeliver`
  (um container transitório por dia, `-SubDir` próprio, nunca dois em paralelo no volume `sim-out`).
- O export da AWS é *month-to-date*: o último escritor vence, então os dias de fim de mês da janela
  reescrevem o mês inteiro; depois disso a janela inteira segue, dia a dia.

## 6. Conflito registrado (branch de outra sessão)

A branch `infra/vps02-quadlet-sync` (head `227cfa02`, "sync the 47 Quadlets with production") **ainda
carrega 13 arquivos `hml-*`** em `deploy/vps02/quadlet/` (as 11 units, mais `hml-gcp-worker.container` e
`hml.network`). Esta fase **não editou** essa branch. Se ela for mesclada depois desta, as cópias voltam
e o `-Action Units` recusa copiar — o guard do item 4 é justamente para isso, mas o dono precisa
decidir se a branch descarta as cópias ou se o Simulador volta a hospedá-las.

## 7. Pendências

- A regeneração da janela inteira (229 dias) é longa (≈4 min por dia medido): ela **continua em curso**
  no final desta fase; o card do Plane fica aberto até a medição final de 0/0 no BigQuery do gcp-sim.
- As imagens `simulador-azure-sim:a6ccacc5` e `simulador-generator:a6ccacc5` estão construídas, mas
  **as units `sim-*` da vps-02 ainda não foram trocadas** para a tag nova: isso exige recriar os
  containers de longa duração do simulador (o restart do plano de dados da HML), o que a fase não fez.
  O guard do azure-sim, portanto, está no código e nos testes, e **não** no container em serviço.
