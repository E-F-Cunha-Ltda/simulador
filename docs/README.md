# `docs/` — o acervo de documentação do simulador

> Índice de **tudo** que está documentado no repositório, com o que cada
> documento responde. Medido em **2026-11-27**, na revisão `dd23ded2`.

Este arquivo substitui o índice que existia apenas como uma tabela de nove
linhas no [`README.md` da raiz](../README.md) — que cobria 6 dos 18 documentos
desta pasta e nenhum dos 14 de `regression/`. Um índice que não cobre o acervo
não é índice: é uma lista de favoritos.

## Como este acervo se divide

| Grupo | Quantos | O que são |
|---|---|---|
| **Comece aqui** | 1 | O caminho de entrada para quem chega agora. |
| **Estado e decisões** | 4 | Onde o projeto está, o que ficou pendente e por quê. |
| **Contratos** | 5 | O formato de cada superfície, o que o consumidor lê e a integração. |
| **Referência técnica** | 2 | A rede e o contrato do OpenCost. |
| **Operação** | 2 | A geração diária e a automação com o CloudPilot. |
| **Evidências** | 14 | Um mapa de impacto por onda, com o que foi medido. |
| **Gêmeas em inglês** | 8 | Tradução de parte do acervo. |

## 0. Comece aqui

| Documento | Para que |
|---|---|
| [`GETTING_STARTED.md`](GETTING_STARTED.md) | **O checklist de 15 minutos:** clonar, preparar o `.venv`, validar os contratos, subir os emuladores, provar uma superfície de ponta a ponta e saber onde continuar lendo. Traz o estado medido (com o comando de cada número) e o troubleshooting rápido. **Não tem gêmea em inglês** — ausência declarada, não esquecida. |

## 1. Estado e decisões

| Documento | Para que |
|---|---|
| [`ESTADO.md`](ESTADO.md) | **O documento de estado.** O que está pronto, o que está bloqueado e por quê, o que mudou em cada onda, e — desde 2026-11-27 — a **seção consolidada de pendências**. (`ESTADO.en.md` é a gêmea.) |
| [`DECISOES-PENDENTES.md`](DECISOES-PENDENTES.md) | **As decisões que travavam trabalho verificável**, com a pergunta, as opções, o custo de cada uma, a decisão tomada e o estado. Os itens **F1–F7** (2026-11-27) são os que a medição de fidelidade e de destino levantou. (`DECISOES-PENDENTES.en.md` é a gêmea.) |
| [`NAO-COMPROVADOS.md`](NAO-COMPROVADOS.md) | **As 293 lacunas declaradas**, cada uma com o motivo que a spec registra. Derivado das specs: **nunca editar à mão** — regenerar com `specs\_tools\gerar-registro-nao-comprovados.py`. (`NAO-COMPROVADOS.en.md` é a gêmea.) |
| [`POSTURA-SEGURANCA.md`](POSTURA-SEGURANCA.md) | Os checks de segurança do gerador e dos emuladores: quais são, como o consumidor os produz, e o que cada um mede. (`POSTURA-SEGURANCA.en.md` é a gêmea.) |

## 2. Contratos

| Documento | Para que |
|---|---|
| [`INGESTAO-D3-SEGURANCA.md`](INGESTAO-D3-SEGURANCA.md) | **A ingestão pelo D3**: a forma de findings que o CloudPilot lê, a impressão do dedup, e o que o simulador entrega para ela. (`INGESTAO-D3-SEGURANCA.en.md` é a gêmea.) |
| [`CONTRATO-APIS-GCP.md`](CONTRATO-APIS-GCP.md) | O contrato das APIs do GCP que o `gcp-sim` serve, com a fonte de cada rota. (`CONTRATO-APIS-GCP.en.md` é a gêmea.) |
| [`MODELO-REDE.md`](MODELO-REDE.md) | A topologia de rede: quem fala com quem, em que porta, por que caminho. (`MODELO-REDE.en.md` é a gêmea.) |
| [`INTEGRACAO-CLOUDPILOT-TLS.md`](INTEGRACAO-CLOUDPILOT-TLS.md) | Hostnames reais, TLS, STS e a automação que sobrevive a restart. |
| [`k8s-sim-opencost-contract.md`](k8s-sim-opencost-contract.md) | O contrato do `/allocation/compute` do `k8s-sim`, com a fonte de cada campo. **Não tem gêmea em inglês** — e essa ausência é conhecida e nomeada no `ESTADO.md`. |

## 3. Operação

| Documento | Para que |
|---|---|
| [`AGENDAMENTO.md`](AGENDAMENTO.md) | A geração diária: horário, lag, retenção e a entrega aos emuladores. (`AGENDAMENTO.en.md` é a gêmea.) |

## 4. Evidências — `regression/`

Um mapa de impacto por onda. Cada um registra **o que foi medido**, com o
comando que reproduz a medição — é a evidência de que a onda fechou.

| Documento | Onda |
|---|---|
| [`regression/mapa-impacto-s3.md`](regression/mapa-impacto-s3.md) | S3 |
| [`regression/mapa-impacto-s4b1d.md`](regression/mapa-impacto-s4b1d.md) | S4b1-D — o `k8s-sim` aceita o id nativo do cluster |
| [`regression/mapa-impacto-s4b2c.md`](regression/mapa-impacto-s4b2c.md) | S4b2-C — o `k8s-sim` na rede do CloudPilot |
| [`regression/mapa-impacto-s4b2e.md`](regression/mapa-impacto-s4b2e.md) | S4b2-E — o `k8s-sim` por HTTPS |
| [`regression/mapa-impacto-s4b2g.md`](regression/mapa-impacto-s4b2g.md) | S4b2-G — a API do Kubernetes no `k8s-sim` |
| [`regression/mapa-impacto-s4b2h.md`](regression/mapa-impacto-s4b2h.md) | S4b2-H — o Prometheus no `k8s-sim` |
| [`regression/mapa-impacto-s4b2i.md`](regression/mapa-impacto-s4b2i.md) | S4b2-I — a Model API do Kubecost |
| [`regression/mapa-impacto-s4b3a.md`](regression/mapa-impacto-s4b3a.md) | S4b3-A — a árvore FOCUS/S3 no perfil `medium` |
| [`regression/mapa-impacto-s4b3b.md`](regression/mapa-impacto-s4b3b.md) | S4b3-B — a entrega diária publica no export que o consumidor lê |
| [`regression/mapa-impacto-s4b3c.md`](regression/mapa-impacto-s4b3c.md) | S4b3-C — a entrega diária roda sozinha |
| [`regression/mapa-impacto-s4b3d.md`](regression/mapa-impacto-s4b3d.md) | S4b3-D |
| [`regression/mapa-impacto-s4b3e.md`](regression/mapa-impacto-s4b3e.md) | S4b3-E |
| [`regression/mapa-impacto-s4b3f.md`](regression/mapa-impacto-s4b3f.md) | S4b3-F |
| [`regression/mapa-impacto-s4b3g.md`](regression/mapa-impacto-s4b3g.md) | S4b3-G — o plano Kubernetes de ponta a ponta |

## 5. Documentação fora desta pasta

| Documento | Onde | Para que |
|---|---|---|
| [`README.md` da raiz](../README.md) | raiz | A porta de entrada: as três partes do repositório e o estado medido. |
| [`AGENTS.md`](../AGENTS.md) | raiz | O contrato operacional para agentes: como rodar, o que nunca editar à mão, o que fazer quando a evidência não existe. |
| [`specs/README.md`](../specs/README.md) | `specs/` | O contrato que cada spec `.md` e cada `*.schema.json` precisa cumprir. |
| [`tools/synthetic_clouds/README.md`](../tools/synthetic_clouds/README.md) | `tools/` | O gerador em detalhe: estrutura, método, os gates e as armadilhas conhecidas. |
| [`deploy/synthetic-clouds/README.md`](../deploy/synthetic-clouds/README.md) | `deploy/` | A stack de deploy: compose por plano, portas, variáveis de ambiente e rede. |
| [`deploy/synthetic-clouds/integration/README.md`](../deploy/synthetic-clouds/integration/README.md) | `deploy/` | A automação de integração com o CloudPilot: `cold-start.ps1` e `ensure-cloudpilot.ps1`. |

E as **31 specs em prosa** (`specs/<provedor>/*.md`), uma por superfície: o
formato do artefato, o mecanismo de entrega e o que a documentação **não**
afirma. A lista completa está no [`specs/README.md`](../specs/README.md).

## Regras de manutenção

1. **Documento novo entra aqui.** Uma linha na tabela do grupo certo, com o
   que ele responde — não só o nome.
2. **A gêmea em inglês acompanha.** Onde existe `.en.md`, ela nasce junto ou
   fica declarada como ausente (o caso do `k8s-sim-opencost-contract.md`).
3. **`NAO-COMPROVADOS.md` é derivado.** Mudou um motivo numa spec? Regere o
   registro; **nunca** edite o documento à mão.
4. **Números de estado têm data.** Um número que se apresenta como "atual"
   precisa da medição que o produziu. Números dentro de um marco datado são
   registro histórico e **não** se reescrevem.
5. **Documento no Notion.** O acervo também é publicado na base *Simulador
   Documentation* do espaço de equipe; a cópia canônica continua sendo o
   arquivo no repositório.
