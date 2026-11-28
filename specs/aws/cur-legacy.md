# AWS Legacy Cost and Usage Report (CUR)

## 1. Identificacao
| Item | Valor |
|---|---|
| Superficie | `aws/cur-legacy` — *Legacy Cost and Usage Reports* (formato `lineItem/...`, nao e o CUR 2.0) |
| Dicionario de dados (raiz) | https://docs.aws.amazon.com/cur/latest/userguide/data-dictionary.html |
| Paginas de colunas | identity-columns, billing-columns, Lineitem-columns, product-columns, pricing-columns, reservation-columns, savingsplans-columns, discount-details, split-line-item-columns, resource-tags-columns, cost-categories-columns (todas em `.../cur/latest/userguide/<pagina>.html`) |
| Entrega | https://docs.aws.amazon.com/cur/latest/userguide/understanding-report-versions.html |
| Data de consulta | 2026-11-28 |

Fonte do arquivo: `specs/aws/cur-legacy.schema.json` (205 colunas estaticas; `resourceTags/user:<chave>`, `resourceTags/aws:*` e `costCategory/*` sao PADROES documentados, em `column_patterns`).

## 2. Entrega
* Versionamento "create new report version": `<prefixo>/<relatorio>/yyyymmdd-yyyymmdd/<assemblyId>/<relatorio>-<n>.csv.gz`.
* "Overwrite existing report": `<prefixo>/<relatorio>/yyyymmdd-yyyymmdd/<relatorio>-<n>.csv.gz`.
* Athena (Parquet): `<prefixo>/<relatorio>/yyyymmdd-yyyymmdd/<relatorio>.parquet` — os tipos Parquet nao sao publicados; nao e gerado.
* O manifesto (`<relatorio>-Manifest.json`) e descrito so em prosa: nao e escrito; a execucao fica no `_provenance.json` irmao.

## 3. Tipo das colunas
O dicionario nao publica tipo por coluna. O relatorio e documentado como CSV ("csv = the format of the report files"); a celula CSV e texto, e e essa a representacao registrada (`type: string`, `type_source: format-observed`). Nenhum tipo numerico/timestamp e afirmado. Formato publicado so para 4 datas (`YYYY-MM-DDTHH:mm:ssZ`).

## 4. Colunas presentes
Segundo o dicionario, Identity, Bill e LineItem estao em todo relatorio e as demais "so se o uso do mes gerar dados". O renderer emite as colunas obrigatorias mais as opcionais que alguma linha preenche. Colunas sem fonte no modelo (`BlendedCost`, `BlendedRate`, `UsageType`) estao presentes e vazias; `reservation/*`, `savingsPlan/*`, `splitLineItem/*` e `costCategory/*` nao sao emitidas.

## 5. Nao comprovado
Ver `unverified` no `.schema.json` (tipos semanticos, tipos Parquet, chaves do manifesto, cabecalho/delimitador/codificacao do CSV, formato do `assemblyId`, preenchimento do numero do arquivo, limite de `savingsPlan/SavingsPlanArn`, formato de `savingsPlan/StartTime|EndTime`, formatacao numerica).
