# Azure — Cost Management export: dataset clássico de cost details (actual / amortized)

## 1. Identificação

| Item | Valor |
|---|---|
| Nome oficial da superfície | **Microsoft Cost Management "Cost and usage details" file** — no portal: *Cost and usage details (actual)*, *Cost and usage details (amortized)*, *Cost and usage details (usage only)*. A documentação usa "cost details (formerly known as usage details)". |
| Documento oficial (índice de schemas) | "Cost Management dataset schema index" — https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/schema-index — consultado em **2026-11-27** |
| Documento oficial (semântica dos campos) | "Understand cost details fields" — https://learn.microsoft.com/en-us/azure/cost-management-billing/automate/understand-usage-details-fields — consultado em **2026-11-27** |
| Documentos oficiais (listas de colunas por contrato) | EA: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea · MCA: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca · MPA: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner · CSP: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription · Pay-as-you-go: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go — todos consultados em **2026-11-27** |
| **Artefacto oficial (a leitura que desbloqueou a superfície)** | **Amostra de dados da própria Microsoft**: `dataset-examples.zip` no release `microsoft/finops-toolkit` v15 (**2026-10-28**) — https://github.com/microsoft/finops-toolkit/releases/download/v15/dataset-examples.zip — membros `EA-Cost-Actual.csv` e `EA-Cost-Amortized.csv` — consultada em **2026-11-27** |
| Versão/schema de referência | **EA: `2023-12-01-preview`** (a versão cujo cabeçalho o artefacto oficial reproduz byte a byte). MCA/MPA/CSP: `2023-12-01-preview`. Pay-as-you-go (MOSA): `2019-11-01`. |

## 2. Resposta direta à pergunta de escopo

> **A Microsoft publica um artefacto conferível do dataset clássico de cost details?**
> **SIM — desde 2026-11-27: há um artefacto oficial (a amostra de dados da própria Microsoft) além
> da lista de nomes.** O artefacto cobre o contrato **Enterprise Agreement** na versão
> **`2023-12-01-preview`**; os outros quatro contratos continuam **descritos e não emitidos**.

O que a Microsoft publica **desde sempre**, para o dataset clássico:

- uma **lista autoritativa de NOMES de coluna e a sua ORDEM**, por tipo de contrato e por versão
  de dataset (§4). Não são reconstruídos nem inferidos: são citáveis.

O que a Microsoft **NÃO** publica, nem em 2026-11-27:

- **tabela de tipos** por coluna — nenhuma página do dataset clássico tem coluna "DataType" (a
  página equivalente do dataset FOCUS *tem*);
- **nullability / obrigatoriedade do VALOR** por coluna;
- **unidade** por coluna;
- **formato de timestamp** por coluna (a forma observada é MM/DD/YYYY, mas vem da amostra, não da
  página);
- **enumeração completa de valores permitidos**, com cinco excepções publicadas no texto
  (`PublisherType`, `ChargeType`, `Frequency`, `PricingModel`, `IsAzureCreditEligible`).

**A leitura que mudou o estado da superfície (2026-11-27):** o release `microsoft/finops-toolkit`
v15 traz `dataset-examples.zip`, que contém **os próprios ficheiros de cost details da Microsoft**
(`EA-Cost-Actual.csv` e `EA-Cost-Amortized.csv`). Medido nesse dia:

| Medida | Valor |
|---|---|
| Colunas do cabeçalho de `EA-Cost-Actual.csv` | **55** |
| Corresponde à lista publicada para a versão `2023-12-01-preview` do contrato EA? | **sim, byte a byte — mesmo nome, mesma ordem** |
| Linhas do ficheiro *actual* | **135 253** (varredura completa) |
| Linhas do ficheiro *amortizado* (verificadas) | **11 511** |
| O ficheiro amortizado tem o mesmo cabeçalho? | **sim** — responde a "actual e amortizado partilham a lista de colunas?" |
| Aritmética do ficheiro | `EffectivePrice = CostInBillingCurrency / Quantity` em **3 790** das 4 000 linhas verificadas (e também no amortizado) |
| Colunas vazias em **100%** das linhas | `ServiceInfo1`, `ReservationId`, `ReservationName`, `AvailabilityZone`, `InvoiceSectionId` |
| BOM | o ficheiro oficial traz BOM UTF-8 no cabeçalho; o artefacto daqui **não** traz (divergência declarada) |

É esse artefacto que autoriza `type_source: "format-observed"` no conjunto **EA**: a Microsoft
descreve o campo normativamente (a tabela de campos da página da versão) **e** o formato oficial
fixa a representação (a amostra). Sem ele, o conjunto EA ficaria como os outros quatro — nome sem
tipo, fora do artefacto.

**Os outros quatro contratos (MCA, MPA, CSP, MOSA) continuam sem artefacto oficial**, logo as suas
colunas ficam `evidence: "name-only"`: descritas, verificadas quanto ao nome e à ordem, **fora do
artefacto**. Não é uma limitação do renderer: é ausência de evidência.

## 3. Mecanismo e entrega

| Item | Valor documentado | Fonte (2026-11-27) |
|---|---|---|
| Caminho | `StorageContainer/StorageDirectory/ExportName/[YYYYMMDD-YYYYMMDD]/[RunID]/` | https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports |
| Formato | **CSV** (`None`, `Gzip`) ou **Parquet** (`None`, `Snappy`). | idem (tabela "Which datasets support Parquet format and compression?") |
| Particionamento | Sempre habilitado, por tamanho, cada arquivo descomprimido < 1 GB; cada partição tem **cabeçalho**. | idem |
| Manifesto | `_manifest.json` na pasta da run; ver spec `cost-management-export-manifest.md`. | idem |
| Fuso horário | UTC. "Exports are scheduled using Coordinated Universal Time (UTC). The Exports API always uses and displays UTC." | idem |
| Codificação | A documentação recomenda *File origin* `65001: Unicode (UTF-8)` ao abrir o CSV no Excel, indicando UTF-8. | idem (FAQ sobre caracteres ilegíveis) |
| Escopos | EA: enrollment, department, account, subscription, resource group. MCA: billing account, billing profile, invoice section, subscription, resource group. MPA: customer, subscription, resource group. | idem |
| Frequências | One-time; daily export of month-to-date costs; monthly export of last month's costs; monthly export of last billing month's costs. | idem |
| Retenção | Portal até 13 meses; REST API até 7 anos (Actual, Amortized, FOCUS). | idem |
| Management group | Só o dataset **usage only**, em CSV sem compressão: "Only the cost and usage details (Usage) dataset is available in CSV format without any compression." | idem |
| Métricas | *actual* = "standard usage and purchase charges"; *amortized* = "amortized costs for purchases like Azure reservations and Azure savings plan for compute". | idem |
| **Artefacto desta superfície** | `cost-details-ea.csv` — o ficheiro de custo **actual** do contrato EA, versão `2023-12-01-preview`, escrito por `render/azure_cost_management_cost_details.py` | o `.schema.json`, bloco `delivery.artifact` |

### 3.1 Convenção de atualização de dados (relevante para fidelidade temporal)

- Runs diárias do dataset de cost and usage produzem **duas execuções por dia nos primeiros cinco dias do mês**: uma com os dados do mês corrente e outra (não visível no run history) com todos os custos do mês anterior. Motivo documentado: "latent usage and charges are included in the invoice up to 72 hours after the calendar month is closed."
- Ajuste de arredondamento (*rounding adjustment*) é emitido **no nível de billing profile (MCA) ou enrollment (EA)** quando a fatura é gerada, com `MeterCategory`, `MeterSubCategory` e `ChargeType` iguais a `RoundingAdjustment`. Campos válidos no registro: `BillingAccountId`, `BillingAccountName`, `BillingPeriodStartDate`, `BillingPeriodEndDate`, `BillingProfileId`, `BillingProfileName`. São **dois** ajustes separados: um para first-party e outro para marketplace, e não existem em mês aberto.
- Atributos ausentes (ex.: subscription IDs) passam a ser **null ou vazio**, em vez do GUID vazio `00000000-0000-0000-0000-000000000000`. Afeta unused reservations, unused savings plan e ajustes de arredondamento.

Fonte: https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports e https://learn.microsoft.com/en-us/azure/cost-management-billing/automate/understand-usage-details-fields — consultado em 2026-11-27

## 4. Campos (nomes verificados por contrato)

**Todos os nomes abaixo estão VERIFIED.** O casing é reproduzido **exatamente** como aparece na
página oficial de cada contrato, inclusive onde é inconsistente (ver §6).

**Semântica de `Obrigatório` (campo `required` do `.schema.json`):** significa **"a coluna está
sempre presente no export"** — o provedor enumera a lista de colunas por contrato e versão, e cada
coluna listada é uma posição fixa do arquivo. **Não** significa "o valor nunca é nulo": a nulidade
dos valores é um eixo separado, e para este dataset a Microsoft só a descreve em prosa (ver §5).
Por isso **as 270 colunas são `required: true`, cada uma dentro do seu contrato**.

**Escopo obrigatório — leia antes de usar `required`.** Este dataset é o único do diretório com
**cinco conjuntos disjuntos**. O provedor não publica uma lista única: publica uma lista por
contrato e versão, e essa lista varia. Consequências verificadas:

| Fato | Valor |
|---|---|
| Contratos (conjuntos) | 5 |
| União de todos os nomes distintos | **130** |
| Soma das linhas de conjunto | **270** |
| Nomes presentes nos **5** contratos simultaneamente | **0** |

Ou seja: **nenhum nome de coluna vale para todos os contratos.** `required: true` nesta superfície
é sempre **relativo ao conjunto** (`sets[].name`, ex.: `"Enterprise Agreement (EA) [2023-12-01-preview]"`), nunca uma afirmação global.
Um artefacto de um contrato contém **apenas** as colunas daquele contrato.

> **Tipo / Unidade / Formato data/hora / Valores permitidos.** Para o contrato **EA**
> (`2023-12-01-preview`) o tipo vem do **artefacto oficial** (`format-observed`: a Microsoft não publica
> tabela de tipos, mas o ficheiro oficial fixa a representação) e o `.schema.json` carrega
> `type` preenchido. Para MCA, MPA, CSP e MOSA **não há artefacto oficial**: o `type` é **nulo**
> (a ausência é a informação correcta) e o qualificador é `evidence: "name-only"`, o que os retira
> do artefacto. Ver §4.2 e §5.

### 4.1 Enterprise Agreement (EA) — versão `2023-12-01-preview` — 55 colunas — **é o conjunto que o artefacto entrega**

Fonte: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea — consultado em 2026-11-27

| Campo | Tipo | Obrigatório | Unidade | Formato data/hora | Valores permitidos | Descrição | Fonte |
|---|---|---|---|---|---|---|---|
| `InvoiceSectionName` | string | sim | — | — | — | Name of the EA department or MCA invoice section. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `AccountName` | string | sim | — | — | — | Display name of the EA enrollment account or pay-as-you-go billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `AccountOwnerId` | string | sim | — | — | — | Unique identifier for the EA enrollment account or pay-as-you-go billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `SubscriptionId` | string | sim | — | — | — | Unique identifier for the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `SubscriptionName` | string | sim | — | — | — | Name of the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceGroup` | string | sim | — | — | — | Name of the [resource group](../../azure-resource-manager/management/overview.md) the resource is in. Not all charges come from resources deployed to resource groups. Charges that don't have a resource group are shown as null or empty, `Others`, or `Not applicable`. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceLocation` | string | sim | — | — | — | The Azure region where the resource is deployed, also referred to as the datacenter location where the resource is running. For an example using Virtual Machines, see [What's the difference between MeterRegion and ResourceLocation](/azure/virtual-machines/vm-usage#what-is-the-difference-between-meter-region-and-resource-location). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `Date` | datetime | sim | — | MM/DD/YYYY | — | The usage or purchase date of the charge. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ProductName` | string | sim | — | — | — | Name of the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `MeterCategory` | string | sim | — | — | — | Name of the classification category for the meter. For example, `Cloud services` and `Networking`. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `MeterSubCategory` | string | sim | — | — | — | Name of the meter subclassification category. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `MeterId` | string | sim | — | — | — | The unique identifier for the meter. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `MeterName` | string | sim | — | — | — | The name of the meter. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `MeterRegion` | string | sim | — | — | — | The name of the Azure region associated with the meter. It generally aligns with the resource location, except for certain global meters that are shared across regions. In such cases, the meter region indicates the primary region of the meter. The meter is used to track the usage of specific services or resources, mainly for billing purposes. Each Azure service, resource, and region have its own billing meter ID that precisely reflects how its consumption and price are calculated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `UnitOfMeasure` | string | sim | — | — | — | The unit of measure for billing for the service. For example, compute services are billed per hour. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `Quantity` | decimal | sim | — | — | — | The number of units used by the given product or service for a given day. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `EffectivePrice` | decimal | sim | — | — | — | Blended unit price for the period. Blended prices average out any fluctuations in the unit price, like graduated tiering, which lowers the price as quantity increases over time. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `CostInBillingCurrency` | decimal | sim | — | — | — | Cost of the charge in the billing currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `CostCenter` | string | sim | — | — | — | The cost center defined for the subscription for tracking costs (only available in open billing periods for MCA accounts). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ConsumedService` | string | sim | — | — | — | Name of the service the charge is associated with. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceId` | string | sim | — | — | — | Unique identifier of the [Azure Resource Manager](/rest/api/resources/resources) resource. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `Tags` | json | sim | — | — | — | Tags assigned to the resource. Doesn't include resource group tags. Can be used to group or distribute costs for internal chargeback. For more information, see [Organize your Azure resources with tags](../../azure-resource-manager/management/tag-resources.md). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `OfferId` | string | sim | — | — | — | Name of the Azure offer, which is the type of Azure subscription that you have. For more information, see supported [Microsoft Azure offer details](https://azure.microsoft.com/support/legal/offer-details/). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `AdditionalInfo` | json | sim | — | — | — | Service-specific metadata. For example, an image type for a virtual machine. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ServiceInfo1` | string | sim | — | — | — | Service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ServiceInfo2` | string | sim | — | — | — | Legacy field with optional service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceName` | string | sim | — | — | — | Name of the resource. Not all charges come from deployed resources. Charges that don't have a resource type are shown as null or empty, `Others` , or `Not applicable`. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ReservationId` | string | sim | — | — | — | Unique identifier for the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ReservationName` | string | sim | — | — | — | Name of the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `UnitPrice` | decimal | sim | — | — | — | The price for a given product or service inclusive of any negotiated discount that you might have on top of the market price (PayG price column) for your contract. For more information, see [Pricing behavior in cost details](../automate/automation-ingest-usage-details-overview.md#pricing-behavior-in-cost-and-usage-details). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ProductOrderId` | string | sim | — | — | — | Unique identifier for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ProductOrderName` | string | sim | — | — | — | Unique name for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `Term` | integer | sim | — | — | — | The length of the term for a reservation, savings plan, or other term-based purchase, such as a Marketplace subscription. Terms can be any length that the offer defines, shown as a duration such as `P1M` (one month), `P1Y` (one year), or `P3Y` (three years). Empty for charges without a term, such as pay-as-you-go usage. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `PublisherType` | string | sim | — | — | `Microsoft`, `Azure`, `Marketplace` | Supported values: `Microsoft`, `Azure`, `Marketplace`. For MCA accounts, the value can be `Microsoft` for first party charges and `Marketplace` for third party charges. For EA and pay-as-you-go accounts, the value is `Azure`. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `PublisherName` | string | sim | — | — | — | The name of the publisher. For first-party services, the value should be listed as Microsoft or Microsoft Corporation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ChargeType` | string | sim | — | — | `Usage`, `Purchase`, `Refund` | Indicates whether the charge represents usage (Usage), a purchase (Purchase), or a refund (Refund). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `Frequency` | string | sim | — | — | `OneTime`, `Recurring`, `UsageBased` | Indicates whether a charge is expected to repeat. Charges can either happen once (OneTime), repeat on a monthly or yearly basis (Recurring), or be based on usage (UsageBased). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `PricingModel` | string | sim | — | — | `OnDemand`, `Reservation`, `Spot`, `SavingsPlan`, `SpotPlus` | Identifier that indicates how the meter is priced. (Values: `OnDemand`, `Reservation`, `Spot`, `SavingsPlan`, and `SpotPlus`). `SpotPlus` appears on Spot Plus virtual machine usage. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `AvailabilityZone` | string | sim | — | — | — | This field is included only for AWS-connected accounts via the cross-cloud cost management connector, and is not applicable to native Azure resources. It represents the specific AWS Availability Zone where the resource usage occurred. Note: This field is no longer supported, as the cross-cloud connector has been deprecated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingAccountId` | string | sim | — | — | — | Unique identifier for the root billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingAccountName` | string | sim | — | — | — | Name of the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingCurrencyCode` | string | sim | — | — | — | Currency associated with the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingPeriodStartDate` | datetime | sim | — | MM/DD/YYYY | — | The start date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingPeriodEndDate` | datetime | sim | — | MM/DD/YYYY | — | The end date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingProfileId` | string | sim | — | — | — | Unique identifier of the EA enrollment, pay-as-you-go subscription or MCA billing profile. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `BillingProfileName` | string | sim | — | — | — | Name of the EA enrollment, pay-as-you-go subscription or MCA billing profile. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `InvoiceSectionId` | string | sim | — | — | — | Unique identifier for the EA department or MCA invoice section. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `IsAzureCreditEligible` | string | sim | — | — | `True`, `False` | Indicates if the charge is eligible to be paid for using Azure credits (Values: `True` or `False`). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `PartNumber` | string | sim | — | — | — | Identifier used to get specific meter pricing. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `PayGPrice` | decimal | sim | — | — | — | The market price, also referred to as retail or list price, for a given product or service. For more information, see [Pricing behavior in cost details](../automate/automation-ingest-usage-details-overview.md#pricing-behavior-in-cost-and-usage-details). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `PlanName` | string | sim | — | — | — | Marketplace plan name. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `ServiceFamily` | string | sim | — | — | — | Service family that the service belongs to. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `CostAllocationRuleName` | string | sim | — | — | — | Name of the Cost Allocation rule that's applicable to the record. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `benefitId` | string | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |
| `benefitName` | string | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-ea#version-2023-12-01-preview) — 2026-11-27 |

#### 4.1.1 A forma que o artefacto oficial fixa, coluna a coluna

Medido na amostra oficial (`EA-Cost-Actual.csv`, 135 253 linhas). Onde a coluna está sempre vazia,
**nenhuma representação observável existe** — e o tipo declarado é a forma textual que a
descrição oficial enuncia, com o valor a sair sempre vazio.

| Coluna | Forma observada na amostra oficial | Primeiro valor na amostra |
|---|---|---|
| `InvoiceSectionName` | texto | `ACM` |
| `AccountName` | texto | `ACM Team` |
| `AccountOwnerId` | texto | `acm@testea.onmicrosoft.com` |
| `SubscriptionId` | texto | `ed570627-0265-4620-bb42-bae06bcfa914` |
| `SubscriptionName` | texto | `Trey Research IT` |
| `ResourceGroup` | texto | `petsupply-rg` |
| `ResourceLocation` | texto | `All Regions` |
| `Date` | data MM/DD/YYYY | `06/12/2024` |
| `ProductName` | texto | `Azure DNS - Public Queries` |
| `MeterCategory` | texto | `Azure DNS` |
| `MeterSubCategory` | texto | `Inter-Region` |
| `MeterId` | texto | `d54686f0-77ff-43f3-9e7c-2099030d32a7` |
| `MeterName` | texto | `Public Queries` |
| `MeterRegion` | texto | `North America` |
| `UnitOfMeasure` | inteiro + texto | `1M` |
| `Quantity` | decimal + inteiro | `0.000144` |
| `EffectivePrice` | decimal + inteiro | `0.4` |
| `CostInBillingCurrency` | decimal + inteiro | `0.0000576` |
| `CostCenter` | texto | `ACM9000` |
| `ConsumedService` | texto | `Microsoft.Network` |
| `ResourceId` | texto | `/subscriptions/9ec51cfd-5ca7-4d76-8101-dd0a4abc5674/resource` |
| `Tags` | texto | `"CostCenter": "1234","Cost department": "Marketing","env": "` |
| `OfferId` | texto | `MS-AZR-0017P` |
| `AdditionalInfo` | objecto JSON | `{"AccountName":"bai52238044515004711258a","PoolName":"azurep` |
| `ServiceInfo1` | sempre vazia na amostra | _(vazio)_ |
| `ServiceInfo2` | texto | `Canonical` |
| `ResourceName` | texto | `demo.sabbour.me` |
| `ReservationId` | texto | `f39d1c73-af74-4308-9083-fbf5efab37d1` |
| `ReservationName` | texto | `ProdDS1VMReservation` |
| `UnitPrice` | decimal + inteiro | `0.4` |
| `ProductOrderId` | texto | `802a9e8b-e860-4d5f-b63b-c5bdf7ee2446` |
| `ProductOrderName` | texto | `Compute savings plan, 3 Years` |
| `Term` | inteiro | `36` |
| `PublisherType` | texto | `Azure` |
| `PublisherName` | texto | `Microsoft` |
| `ChargeType` | texto | `Usage` |
| `Frequency` | texto | `UsageBased` |
| `PricingModel` | texto | `OnDemand` |
| `AvailabilityZone` | sempre vazia na amostra | _(vazio)_ |
| `BillingAccountId` | inteiro | `8611537` |
| `BillingAccountName` | texto | `Trey Research Demo (DO NOT USE)` |
| `BillingCurrencyCode` | texto | `USD` |
| `BillingPeriodStartDate` | data MM/DD/YYYY | `06/01/2024` |
| `BillingPeriodEndDate` | data MM/DD/YYYY | `06/30/2024` |
| `BillingProfileId` | inteiro | `8611537` |
| `BillingProfileName` | texto | `Trey Research Demo (DO NOT USE)` |
| `InvoiceSectionId` | sempre vazia na amostra | _(vazio)_ |
| `IsAzureCreditEligible` | texto | `True` |
| `PartNumber` | texto | `T6Z-00026` |
| `PayGPrice` | decimal + inteiro | `0.4` |
| `PlanName` | texto | `Public` |
| `ServiceFamily` | texto | `Compute` |
| `CostAllocationRuleName` | texto | `PartnerCommunityDemo` |
| `benefitId` | texto | `/providers/Microsoft.BillingBenefits/savingsPlanOrders/802a9` |
| `benefitName` | texto | `Compute_SavingsPlan_11-07-2022_09-55` |

### 4.2 Microsoft Customer Agreement (MCA) — versão `2023-12-01-preview` — 65 colunas — **descritas, não emitidas**

Fonte: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca — consultado em 2026-11-27

Sem artefacto oficial que fixe a forma das colunas, estas ficam `evidence: "name-only"`: o nome e a
ordem são verificados, o tipo não é publicado e **não entra no artefacto**.

| `invoiceId` | — | sim | — | — | — | The unique document ID listed on the invoice PDF. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `previousInvoiceId` | — | sim | — | — | — | Reference to an original invoice if the line item is a refund. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingAccountId` | — | sim | — | — | — | Unique identifier for the root billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingAccountName` | — | sim | — | — | — | Name of the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingProfileId` | — | sim | — | — | — | Unique identifier of the EA enrollment, pay-as-you-go subscription or MCA billing profile. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingProfileName` | — | sim | — | — | — | Name of the EA enrollment, pay-as-you-go subscription or MCA billing profile. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `invoiceSectionId` | — | sim | — | — | — | Unique identifier for the EA department or MCA invoice section. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `invoiceSectionName` | — | sim | — | — | — | Name of the EA department or MCA invoice section. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `resellerName` | — | sim | — | — | — | The name of the reseller associated with the subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `resellerMpnId` | — | sim | — | — | — | ID for the reseller associated with the subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `costCenter` | — | sim | — | — | — | The cost center defined for the subscription for tracking costs (only available in open billing periods for MCA accounts). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingPeriodEndDate` | — | sim | — | — | — | The end date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingPeriodStartDate` | — | sim | — | — | — | The start date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `servicePeriodEndDate` | — | sim | — | — | — | The end date of the rating period that defined and locked pricing for the consumed or purchased service. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `servicePeriodStartDate` | — | sim | — | — | — | The start date of the rating period that defined and locked pricing for the consumed or purchased service. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `date` | — | sim | — | — | — | The usage or purchase date of the charge. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `serviceFamily` | — | sim | — | — | — | Service family that the service belongs to. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `productOrderId` | — | sim | — | — | — | Unique identifier for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `productOrderName` | — | sim | — | — | — | Unique name for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `consumedService` | — | sim | — | — | — | Name of the service the charge is associated with. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `meterId` | — | sim | — | — | — | The unique identifier for the meter. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `meterName` | — | sim | — | — | — | The name of the meter. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `meterCategory` | — | sim | — | — | — | Name of the classification category for the meter. For example, Cloud services and Networking. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `meterSubCategory` | — | sim | — | — | — | Name of the meter subclassification category. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `meterRegion` | — | sim | — | — | — | The name of the Azure region associated with the meter. It generally aligns with the resource location, except for certain global meters that are shared across regions. In such cases, the meter region indicates the primary region of the meter. The meter is used to track the usage of specific services or resources, mainly for billing purposes. Each Azure service, resource, and region have its own billing meter ID that precisely reflects how its consumption and price are calculated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `ProductId` | — | sim | — | — | — | Unique identifier for the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `ProductName` | — | sim | — | — | — | Name of the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `SubscriptionId` | — | sim | — | — | — | Unique identifier for the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `subscriptionName` | — | sim | — | — | — | Name of the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `publisherType` | — | sim | — | — | — | Supported values: Microsoft, Azure, Marketplace. For MCA accounts, the value can be Microsoft for first party charges and Marketplace for third party charges. For EA and pay-as-you-go accounts, the value is Azure. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `publisherId` | — | sim | — | — | — | The ID of the publisher. It's only available after the invoice is generated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `publisherName` | — | sim | — | — | — | The name of the publisher. For first-party services, the value should be listed as Microsoft or Microsoft Corporation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `resourceGroupName` | — | sim | — | — | — | Name of the resource group the resource is in. Not all charges come from resources deployed to resource groups. Charges that don't have a resource group are shown as null or empty, Others, or Not applicable. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceId` | — | sim | — | — | — | Unique identifier of the Azure Resource Manager resource. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `resourceLocation` | — | sim | — | — | — | The Azure region where the resource is deployed, also referred to as the datacenter location where the resource is running. For an example using Virtual Machines, see What's the difference between MeterRegion and ResourceLocation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `location` | — | sim | — | — | — | The normalized location used to resolve inconsistencies in region names sent by different Azure Resource Providers (RPs). The normalized location is based strictly on the resource location sent by RPs in usage data and is programmatically normalized to mitigate inconsistencies. Purchases and Marketplace usage might be shown as blank or unassigned. For example, US East. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `effectivePrice` | — | sim | — | — | — | Blended unit price for the period. Blended prices average out any fluctuations in the unit price, like graduated tiering, which lowers the price as quantity increases over time. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `quantity` | — | sim | — | — | — | The number of units used by the given product or service for a given day. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `unitOfMeasure` | — | sim | — | — | — | The unit of measure for billing for the service. For example, compute services are billed per hour. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `chargeType` | — | sim | — | — | — | Indicates whether the charge represents usage (Usage), a purchase (Purchase), or a refund (Refund). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `billingCurrency` | — | sim | — | — | — | Currency associated with the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `pricingCurrency` | — | sim | — | — | — | Currency used when rating based on negotiated prices. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `costInBillingCurrency` | — | sim | — | — | — | Cost of the charge in the billing currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `costInPricingCurrency` | — | sim | — | — | — | Cost of the charge in the pricing currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `costInUsd` | — | sim | — | — | — | Cost of the charge in USD currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `paygCostInBillingCurrency` | — | sim | — | — | — | The amount of Pay-As-You-Go (PayG) cost before tax in billing currency. You can compute paygCostInBillingCurrency by multiplying PayGPrice, quantity and exchangeRatePricingToBilling. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `paygCostInUsd` | — | sim | — | — | — | The amount of Pay-As-You-Go (PayG) cost before tax in USD currency. You can compute paygCostInUsd by multiplying PayGPrice and quantity. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `exchangeRatePricingToBilling` | — | sim | — | — | — | Exchange rate used to convert the cost in the pricing currency to the billing currency. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `exchangeRateDate` | — | sim | — | — | — | Date the exchange rate was established. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `isAzureCreditEligible` | — | sim | — | — | — | Indicates if the charge is eligible to be paid for using Azure credits (Values: True or False). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `serviceInfo1` | — | sim | — | — | — | Service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `serviceInfo2` | — | sim | — | — | — | Legacy field with optional service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `additionalInfo` | — | sim | — | — | — | Service-specific metadata. For example, an image type for a virtual machine. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `tags` | — | sim | — | — | — | Tags assigned to the resource. Doesn't include resource group tags. Can be used to group or distribute costs for internal chargeback. For more information, see Organize your Azure resources with tags. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `PayGPrice` | — | sim | — | — | — | The market price, also referred to as retail or list price, for a given product or service. For more information, see Pricing behavior in cost details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `frequency` | — | sim | — | — | — | Indicates whether a charge is expected to repeat. Charges can either happen once (OneTime), repeat on a monthly or yearly basis (Recurring), or be based on usage (UsageBased). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `term` | — | sim | — | — | — | Displays the term for the validity of the offer. For example: For reserved instances, it displays 12 months as the Term. For one-time purchases or recurring purchases, Term is one month (SaaS, Marketplace Support). Not applicable for Azure consumption. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `reservationId` | — | sim | — | — | — | Unique identifier for the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `reservationName` | — | sim | — | — | — | Name of the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `pricingModel` | — | sim | — | — | — | Identifier that indicates how the meter is priced. (Values: On Demand, Reservation, Spot, and SavingsPlan) | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `unitPrice` | — | sim | — | — | — | The price for a given product or service inclusive of any negotiated discount that you might have on top of the market price (PayG price column) for your contract. For more information, see Pricing behavior in cost details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `costAllocationRuleName` | — | sim | — | — | — | Name of the Cost Allocation rule that's applicable to the record. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `benefitId` | — | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `benefitName` | — | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |
| `provider` | — | sim | — | — | — | Identifier for product category or Line of Business. For example, Azure and Microsoft 365. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca#version-2023-12-01-preview) — 2026-11-27 |

### 4.3 Microsoft Partner Agreement (MPA) — versão `2023-12-01-preview` — 70 colunas — **descritas, não emitidas**

Fonte: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner — consultado em 2026-11-27

| `invoiceId` | — | sim | — | — | — | The unique document ID listed on the invoice PDF. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `previousInvoiceId` | — | sim | — | — | — | Reference to an original invoice if the line item is a refund. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingAccountId` | — | sim | — | — | — | Unique identifier for the root billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingAccountName` | — | sim | — | — | — | Name of the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingProfileId` | — | sim | — | — | — | Unique identifier of the EA enrollment, pay-as-you-go subscription or MCA billing profile. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingProfileName` | — | sim | — | — | — | Name of the EA enrollment, pay-as-you-go subscription or MCA billing profile. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `invoiceSectionId` | — | sim | — | — | — | Unique identifier for the EA department or MCA invoice section. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `invoiceSectionName` | — | sim | — | — | — | Name of the EA department or MCA invoice section. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `partnerTenantId` | — | sim | — | — | — | Identifier for the partner's Microsoft Entra tenant. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `partnerName` | — | sim | — | — | — | Name of the partner Microsoft Entra directory tenant. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `resellerName` | — | sim | — | — | — | The name of the reseller associated with the subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `resellerMpnId` | — | sim | — | — | — | ID for the reseller associated with the subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `customerTenantId` | — | sim | — | — | — | Identifier of the Microsoft Entra directory tenant of the customer's subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `customerName` | — | sim | — | — | — | Name of the Microsoft Entra directory tenant for the customer's subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `costCenter` | — | sim | — | — | — | The cost center defined for the subscription for tracking costs (only available in open billing periods for MCA accounts). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingPeriodEndDate` | — | sim | — | — | — | The end date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingPeriodStartDate` | — | sim | — | — | — | The start date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `servicePeriodEndDate` | — | sim | — | — | — | The end date of the rating period that defined and locked pricing for the consumed or purchased service. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `servicePeriodStartDate` | — | sim | — | — | — | The start date of the rating period that defined and locked pricing for the consumed or purchased service. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `date` | — | sim | — | — | — | The usage or purchase date of the charge. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `serviceFamily` | — | sim | — | — | — | Service family that the service belongs to. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `productOrderId` | — | sim | — | — | — | Unique identifier for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `productOrderName` | — | sim | — | — | — | Unique name for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `consumedService` | — | sim | — | — | — | Name of the service the charge is associated with. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `meterId` | — | sim | — | — | — | The unique identifier for the meter. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `meterName` | — | sim | — | — | — | The name of the meter. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `meterCategory` | — | sim | — | — | — | Name of the classification category for the meter. For example, Cloud services and Networking. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `meterSubCategory` | — | sim | — | — | — | Name of the meter subclassification category. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `meterRegion` | — | sim | — | — | — | The name of the Azure region associated with the meter. It generally aligns with the resource location, except for certain global meters that are shared across regions. In such cases, the meter region indicates the primary region of the meter. The meter is used to track the usage of specific services or resources, mainly for billing purposes. Each Azure service, resource, and region have its own billing meter ID that precisely reflects how its consumption and price are calculated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `ProductId` | — | sim | — | — | — | Unique identifier for the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `ProductName` | — | sim | — | — | — | Name of the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `SubscriptionId` | — | sim | — | — | — | Unique identifier for the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `subscriptionName` | — | sim | — | — | — | Name of the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `publisherType` | — | sim | — | — | — | Supported values: Microsoft, Azure, Marketplace. For MCA accounts, the value can be Microsoft for first party charges and Marketplace for third party charges. For EA and pay-as-you-go accounts, the value is Azure.. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `publisherId` | — | sim | — | — | — | The ID of the publisher. It's only available after the invoice is generated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `publisherName` | — | sim | — | — | — | The name of the publisher. For first-party services, the value should be listed as Microsoft or Microsoft Corporation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `resourceGroupName` | — | sim | — | — | — | Name of the resource group the resource is in. Not all charges come from resources deployed to resource groups. Charges that don't have a resource group are shown as null or empty, Others, or Not applicable. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceId` | — | sim | — | — | — | Unique identifier of the Azure Resource Manager resource. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `resourceLocation` | — | sim | — | — | — | The Azure region where the resource is deployed, also referred to as the datacenter location where the resource is running. For an example using Virtual Machines, see What's the difference between MeterRegion and ResourceLocation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `location` | — | sim | — | — | — | The normalized location used to resolve inconsistencies in region names sent by different Azure Resource Providers (RPs). The normalized location is based strictly on the resource location sent by RPs in usage data and is programmatically normalized to mitigate inconsistencies. Purchases and Marketplace usage might be shown as blank or unassigned. For example, US East. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `effectivePrice` | — | sim | — | — | — | Blended unit price for the period. Blended prices average out any fluctuations in the unit price, like graduated tiering, which lowers the price as quantity increases over time. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `quantity` | — | sim | — | — | — | The number of units used by the given product or service for a given day. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `unitOfMeasure` | — | sim | — | — | — | The unit of measure for billing for the service. For example, compute services are billed per hour. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `chargeType` | — | sim | — | — | — | Indicates whether the charge represents usage (Usage), a purchase (Purchase), or a refund (Refund). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `billingCurrency` | — | sim | — | — | — | Currency associated with the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `pricingCurrency` | — | sim | — | — | — | Currency used when rating based on negotiated prices. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `costInBillingCurrency` | — | sim | — | — | — | Cost of the charge in the billing currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `costInPricingCurrency` | — | sim | — | — | — | Cost of the charge in the pricing currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `costInUsd` | — | sim | — | — | — | Cost of the charge in USD currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `paygCostInBillingCurrency` | — | sim | — | — | — | The amount of Pay-As-You-Go (PayG) cost before tax in billing currency. You can compute paygCostInBillingCurrency by multiplying PayGPrice, quantity and exchangeRatePricingToBilling. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `paygCostInUsd` | — | sim | — | — | — | The amount of Pay-As-You-Go (PayG) cost before tax in USD currency. You can compute paygCostInUsd by multiplying PayGPrice and quantity. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `exchangeRatePricingToBilling` | — | sim | — | — | — | Exchange rate used to convert the cost in the pricing currency to the billing currency. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `exchangeRateDate` | — | sim | — | — | — | Date the exchange rate was established. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `isAzureCreditEligible` | — | sim | — | — | — | Indicates if the charge is eligible to be paid for using Azure credits (Values: True or False). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `serviceInfo1` | — | sim | — | — | — | Service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `serviceInfo2` | — | sim | — | — | — | Legacy field with optional service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `additionalInfo` | — | sim | — | — | — | Service-specific metadata. For example, an image type for a virtual machine. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `tags` | — | sim | — | — | — | Tags assigned to the resource. Doesn't include resource group tags. Can be used to group or distribute costs for internal chargeback. For more information, see Organize your Azure resources with tags. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `partnerEarnedCreditRate` | — | sim | — | — | — | Rate of discount applied if there's a partner earned credit (PEC), based on partner admin link access. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `partnerEarnedCreditApplied` | — | sim | — | — | — | Indicates whether the partner earned credit was applied. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `PayGPrice` | — | sim | — | — | — | The market price, also referred to as retail or list price, for a given product or service. For more information, see Pricing behavior in cost details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `frequency` | — | sim | — | — | — | Indicates whether a charge is expected to repeat. Charges can either happen once (OneTime), repeat on a monthly or yearly basis (Recurring), or be based on usage (UsageBased). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `term` | — | sim | — | — | — | Displays the term for the validity of the offer. For example: For reserved instances, it displays 12 months as the Term. For one-time purchases or recurring purchases, Term is one month (SaaS, Marketplace Support). Not applicable for Azure consumption. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `reservationId` | — | sim | — | — | — | Unique identifier for the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `reservationName` | — | sim | — | — | — | Name of the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `PricingModel` | — | sim | — | — | — | Identifier that indicates how the meter is priced. (Values: On Demand, Reservation, Spot, and SavingsPlan) | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `unitPrice` | — | sim | — | — | — | The price for a given product or service inclusive of any negotiated discount that you might have on top of the market price (PayG price column) for your contract. For more information, see Pricing behavior in cost details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `benefitId` | — | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `benefitName` | — | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |
| `provider` | — | sim | — | — | — | Identifier for product category or Line of Business. For example, Azure and Microsoft 365. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner#version-2023-12-01-preview) — 2026-11-27 |

### 4.4 Cloud Solution Provider (CSP) subscription — versão `2023-12-01-preview` — 56 colunas — **descritas, não emitidas**

Fonte: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription — consultado em 2026-11-27

| `billingAccountName` | — | sim | — | — | — | Name of the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `partnerName` | — | sim | — | — | — | Name of the partner Microsoft Entra directory tenant. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `resellerName` | — | sim | — | — | — | The name of the reseller associated with the subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `resellerMpnId` | — | sim | — | — | — | ID for the reseller associated with the subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `customerTenantId` | — | sim | — | — | — | Identifier of the Microsoft Entra tenant of the customer's subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `customerName` | — | sim | — | — | — | Name of the Microsoft Entra tenant for the customer's subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `costCenter` | — | sim | — | — | — | The cost center defined for the subscription for tracking costs (only available in open billing periods for MCA accounts). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `billingPeriodEndDate` | — | sim | — | — | — | The end date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `billingPeriodStartDate` | — | sim | — | — | — | The start date of the billing period. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `servicePeriodEndDate` | — | sim | — | — | — | The end date of the rating period that defined and locked pricing for the consumed or purchased service. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `servicePeriodStartDate` | — | sim | — | — | — | The start date of the rating period that defined and locked pricing for the consumed or purchased service. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `date` | — | sim | — | — | — | The usage or purchase date of the charge. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `serviceFamily` | — | sim | — | — | — | Service family that the service belongs to. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `productOrderId` | — | sim | — | — | — | Unique identifier for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `productOrderName` | — | sim | — | — | — | Unique name for the product order. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `consumedService` | — | sim | — | — | — | Name of the service the charge is associated with. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `meterId` | — | sim | — | — | — | The unique identifier for the meter. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `meterName` | — | sim | — | — | — | The name of the meter. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `meterCategory` | — | sim | — | — | — | Name of the classification category for the meter. For example, Cloud services and Networking. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `meterSubCategory` | — | sim | — | — | — | Name of the meter subclassification category. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `meterRegion` | — | sim | — | — | — | The name of the Azure region associated with the meter. It generally aligns with the resource location, except for certain global meters that are shared across regions. In such cases, the meter region indicates the primary region of the meter. The meter is used to track the usage of specific services or resources, mainly for billing purposes. Each Azure service, resource, and region have its own billing meter ID that precisely reflects how its consumption and price are calculated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `ProductId` | — | sim | — | — | — | Unique identifier for the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `ProductName` | — | sim | — | — | — | Name of the product. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `SubscriptionId` | — | sim | — | — | — | Unique identifier for the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `subscriptionName` | — | sim | — | — | — | Name of the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `publisherType` | — | sim | — | — | — | Supported values: Microsoft, Azure, Marketplace. For MCA accounts, the value can be Microsoft for first party charges and Marketplace for third party charges. For EA and pay-as-you-go accounts, the value is Azure. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `publisherId` | — | sim | — | — | — | The ID of the publisher. It's only available after the invoice is generated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `publisherName` | — | sim | — | — | — | The name of the publisher. For first-party services, the value should be listed as Microsoft or Microsoft Corporation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `resourceGroupName` | — | sim | — | — | — | Name of the resource group the resource is in. Not all charges come from resources deployed to resource groups. Charges that don't have a resource group are shown as null or empty, Others, or Not applicable. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `ResourceId` | — | sim | — | — | — | Unique identifier of the Azure Resource Manager resource. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `resourceLocation` | — | sim | — | — | — | The Azure region where the resource is deployed, also referred to as the datacenter location where the resource is running. For an example using Virtual Machines, see What's the difference between MeterRegion and ResourceLocation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `location` | — | sim | — | — | — | The normalized location used to resolve inconsistencies in region names sent by different Azure Resource Providers (RPs). The normalized location is based strictly on the resource location sent by RPs in usage data and is programmatically normalized to mitigate inconsistencies. Purchases and Marketplace usage might be shown as blank or unassigned. For example, US East. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `effectivePrice` | — | sim | — | — | — | Blended unit price for the period. Blended prices average out any fluctuations in the unit price, like graduated tiering, which lowers the price as quantity increases over time. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `quantity` | — | sim | — | — | — | The number of units used by the given product or service for a given day. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `unitOfMeasure` | — | sim | — | — | — | The unit of measure for billing for the service. For example, compute services are billed per hour. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `chargeType` | — | sim | — | — | — | Indicates whether the charge represents usage (Usage), a purchase (Purchase), or a refund (Refund). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `billingCurrency` | — | sim | — | — | — | Currency associated with the billing account. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `pricingCurrency` | — | sim | — | — | — | Currency used when rating based on negotiated prices. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `costInBillingCurrency` | — | sim | — | — | — | Cost of the charge in the billing currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `costInUsd` | — | sim | — | — | — | Cost of the charge in USD currency before credits or taxes. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `exchangeRatePricingToBilling` | — | sim | — | — | — | Exchange rate used to convert the cost in the pricing currency to the billing currency. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `exchangeRateDate` | — | sim | — | — | — | Date the exchange rate was established. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `serviceInfo1` | — | sim | — | — | — | Service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `serviceInfo2` | — | sim | — | — | — | Legacy field with optional service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `additionalInfo` | — | sim | — | — | — | Service-specific metadata. For example, an image type for a virtual machine. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `tags` | — | sim | — | — | — | Tags assigned to the resource. Doesn't include resource group tags. Can be used to group or distribute costs for internal chargeback. For more information, see Organize your Azure resources with tags. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `PayGPrice` | — | sim | — | — | — | The market price, also referred to as retail or list price, for a given product or service. For more information, see Pricing behavior in cost details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `frequency` | — | sim | — | — | — | Indicates whether a charge is expected to repeat. Charges can either happen once (OneTime), repeat on a monthly or yearly basis (Recurring), or be based on usage (UsageBased). | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `term` | — | sim | — | — | — | Displays the term for the validity of the offer. For example: For reserved instances, it displays 12 months as the Term. For one-time purchases or recurring purchases, Term is one month (SaaS, Marketplace Support). Not applicable for Azure consumption. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `reservationId` | — | sim | — | — | — | Unique identifier for the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `reservationName` | — | sim | — | — | — | Name of the purchased reservation instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `PricingModel` | — | sim | — | — | — | Identifier that indicates how the meter is priced. (Values: On Demand, Reservation, Spot, and SavingsPlan) | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `unitPrice` | — | sim | — | — | — | The price for a given product or service inclusive of any negotiated discount that you might have on top of the market price (PayG price column) for your contract. For more information, see Pricing behavior in cost details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `benefitId` | — | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `benefitName` | — | sim | — | — | — | Unique identifier for the purchased savings plan instance. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |
| `provider` | — | sim | — | — | — | Identifier for product category or Line of Business. For example, Azure and Microsoft 365. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-mca-partner-subscription#version-2023-12-01-preview) — 2026-11-27 |

### 4.5 Pay-as-you-go (MOSA) — versão `2019-11-01` — 24 colunas — **descritas, não emitidas**

Fonte: https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go — consultado em 2026-11-27

| `SubscriptionGuid` | — | sim | — | — | — | Unique identifier for the Azure subscription. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ResourceGroup` | — | sim | — | — | — | Name of the resource group the resource is in. Not all charges come from resources deployed to resource groups. Charges that don't have a resource group are shown as null or empty, Others, or Not applicable. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ResourceLocation` | — | sim | — | — | — | The Azure region where the resource is deployed, also referred to as the datacenter location where the resource is running. For an example using Virtual Machines, see What's the difference between MeterRegion and ResourceLocation. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `UsageDateTime` | — | sim | — | — | — | The usage date of the charge in yyyy-mm-dd format. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `MeterCategory` | — | sim | — | — | — | Name of the classification category for the meter. For example, Cloud services and Networking. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `MeterSubCategory` | — | sim | — | — | — | Name of the meter subclassification category. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `MeterId` | — | sim | — | — | — | The unique identifier for the meter. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `MeterName` | — | sim | — | — | — | The name of the meter. Purchases and Marketplace usage might be shown as blank or unassigned. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `MeterRegion` | — | sim | — | — | — | The name of the Azure region associated with the meter. It generally aligns with the resource location, except for certain global meters that are shared across regions. In such cases, the meter region indicates the primary region of the meter. The meter is used to track the usage of specific services or resources, mainly for billing purposes. Each Azure service, resource, and region have its own billing meter ID that precisely reflects how its consumption and price are calculated. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `UsageQuantity` | — | sim | — | — | — | The number of units used by the given product or service for a given day. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ResourceRate` | — | sim | — | — | — | The price for a given product or service that represents the actual rate that you end up paying per unit. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `PreTaxCost` | — | sim | — | — | — | Cost of the charge before credits or taxes. You can compute PreTaxCost by multiplying ResourceRate with UsageQuantity. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ConsumedService` | — | sim | — | — | — | Name of the service the charge is associated with. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ResourceType` | — | sim | — | — | — | Type of resource instance. Not all charges come from deployed resources. Charges that don't have a resource type are shown as null or empty, Others , or Not applicable. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `InstanceId` | — | sim | — | — | — | Unique identifier of the Azure Resource Manager resource. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `Tags` | — | sim | — | — | — | Tags assigned to the resource. Doesn't include resource group tags. Can be used to group or distribute costs for internal chargeback. For more information, see Organize your Azure resources with tags. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `OfferId` | — | sim | — | — | — | Name of the Azure offer, which is the type of Azure subscription that you have. For more information, see supported Microsoft Azure offer details. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `AdditionalInfo` | — | sim | — | — | — | Service-specific metadata. For example, an image type for a virtual machine. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ServiceInfo1` | — | sim | — | — | — | Service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ServiceInfo2` | — | sim | — | — | — | Legacy field with optional service-specific metadata. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ServiceName` | — | sim | — | — | — | The service family that the service belongs to. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `ServiceTier` | — | sim | — | — | — | Name of the service subclassification category. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `Currency` | — | sim | — | — | — | See BillingCurrency. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |
| `UnitOfMeasure` | — | sim | — | — | — | The unit of measure for billing for the service. For example, compute services are billed per hour. | [schema](https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-pay-as-you-go#version-2019-11-01) — 2026-11-27 |

### 4.6 Totais por contrato

| Contrato | Versão | Colunas | Emitíveis | Geráveis | No artefacto |
|---|---|---|---|---|---|
| Enterprise Agreement (EA) | `2023-12-01-preview` | 55 | 55 | 55 | **sim** |
| Microsoft Customer Agreement (MCA) | `2023-12-01-preview` | 65 | 0 | 0 | não |
| Microsoft Partner Agreement (MPA) | `2023-12-01-preview` | 70 | 0 | 0 | não |
| Cloud Solution Provider (CSP) subscription | `2023-12-01-preview` | 56 | 0 | 0 | não |
| Pay-as-you-go (MOSA) | `2019-11-01` | 24 | 0 | 0 | não |

## 5. Campos não comprovados

Registrados no `.schema.json` (bloco `unverified`), com o motivo e a citação:

| Nome | Tipo de lacuna | Motivo |
|---|---|---|
| `AccountId` | campo | Publicado pela Microsoft apenas nas versoes 2024-08-01 e 2026-10-01 do contrato EA, que sao as que a pagina da versao 2023-12-01-preview (a que a amostra oficial reproduz) nao inclui. Sem artefacto oficial que fixe a forma destas versoes, a coluna fica fora do artefacto. |
| `ResourceLocationNormalized` | campo | Publicado pela Microsoft apenas nas versoes 2024-08-01 e 2026-10-01 do contrato EA; ver a nota de 'AccountId'. |
| `PriceFactors` | campo | Publicado pela Microsoft apenas na versao 2026-10-01 do contrato EA; ver a nota de 'AccountId'. |
| `SupplementalChargeDetails` | campo | Publicado pela Microsoft apenas na versao 2026-10-01 do contrato EA; ver a nota de 'AccountId'. |
| `data types for all classic cost details columns` | tópico | A Microsoft nao publica tabela de tipos para o dataset classico, e a amostra oficial que fixa a forma (EA-Cost-Actual.csv) cobre o contrato EA na versao 2023-12-01-preview -- essas colunas passam a ter tipo e a entrar no artefacto. Para MCA, MPA, CSP e MOSA nao ha artefacto oficial que fixe a forma: as suas colunas ficam 'name-only' e fora do artefacto. Declarado, nao inventado. |
| `nullability / required flag for all classic cost details columns` | tópico | Nao publicado pela Microsoft para o dataset classico. O que a amostra oficial permite afirmar e' que a coluna consta do cabecalho de TODAS as linhas; a obrigatoriedade de VALOR nao e' publicada. |
| `units and currency semantics per column` | tópico | As descricoes indicam moeda para algumas colunas ('CostInBillingCurrency' e' 'Cost of the charge in the billing currency'), mas nao existe declaracao de unidade por coluna. |
| `timestamp format for Date, UsageDateTime, billingPeriodStartDate, servicePeriodStartDate etc.` | tópico | A pagina oficial da a semantica das datas ('The usage or purchase date of the charge') e nao publica o formato; o formato MM/DD/YYYY e' o que a amostra oficial usa nas tres colunas de data (135 253 linhas verificadas). Nao ha declaracao ISO 8601/UTC publicada. |
| `allowed values for ChargeType, Frequency, PricingModel, PublisherType, Term` | tópico | Cinco colunas publicam o dominio por extenso no texto (PublisherType, ChargeType, Frequency, PricingModel, IsAzureCreditEligible) e a amostra oficial confirma alguns deles; as restantes enunciam exemplos ilustrativos ('such as'), que nao sao enumeracao. |
| `exact casing of benefitId / benefitName / PayGPrice / payGPrice / PricingModel / pricingModel` | tópico | A grafia e' inconsistente entre as paginas de schema e, dentro de uma pagina, entre versoes do dataset. Ver a seccao de divergencias do ficheiro .md. |
| `whether actual and amortized differ in column set` | tópico | RESOLVIDO pela medicao: o ficheiro amortizado oficial tem o MESMO cabecalho (11 511 linhas verificadas), ou seja, actual e amortizado partilham a lista de colunas. O que resta em aberto e' a reparticao -- no amortizado a quantidade e' reassignada e o preco efectivo muda --, reparticao que o modelo canonico nao modela: e' por isso que o artefacto entrega o ficheiro de custo ACTUAL (ExportType=ActualCost). |

## 6. Divergências conhecidas

| Divergência | O que a medição mostra |
|---|---|
| `Tags` é um **objecto** JSON no dataset clássico (`{"CostCenter": "1234", ...}`), ao contrário do FOCUS 1.2, que codifica as tags como lista de pares `[chave, valor]`. | medido na amostra oficial |
| O ficheiro oficial traz **BOM UTF-8**; o artefacto daqui não traz. | medido |
| `ProductName` ≠ `ConsumedService` na mesma linha (ex.: `Azure DNS - Public Queries` e `Microsoft.Network`): são campos distintos. | medido |
| `CostCenter` (coluna) ≠ tag `CostCenter` do mesmo recurso (ex.: `ACM9000` vs `1234`): a coluna é o centro de custo **da assinatura**. | medido |
| `MeterCategory` (`Azure DNS` na amostra) ≠ `ServiceFamily` (`Compute`): o vocabulário do dataset clássico não é o do `ServiceCategory` do modelo. | medido |
| `Term`: a página descreve uma duração (`P1M`, `P1Y`), a amostra mostra um número de meses (`36`). | medido |
| `benefitId` é um **ARM id** (`/providers/Microsoft.Capacity/reservationOrders/<guid>/reservations/<guid>`) e `benefitName` é um **nome** — apesar de a página repetir "Unique identifier" nos dois. | medido |
| `BillingProfileId` = `BillingAccountId` na conta EA (`8611537` em todas as linhas da amostra). | medido |
| `ReservationId`/`ReservationName` ficam **vazias** mesmo nas 684 linhas com reserva ou savings plan: o ficheiro usa `benefitId`/`benefitName`. | medido |

## 7. O que o renderer entrega e o que fica vazio

O renderer `azure_cost_management_cost_details` (ficheiro
`tools/synthetic_clouds/render/azure_cost_management_cost_details.py`) escreve **dois** ficheiros
na pasta de entrega:

- `cost-details-ea.csv` — as linhas do ficheiro de custo clássico, com o cabeçalho de **55** colunas
  na ordem publicada;
- `_provenance.json` — o relatório irmão: as colunas emitidas, a separação preenchido/vazio
  observada nesta corrida, e o **grupo + motivo** de cada coluna que sai vazia em todas as linhas.

**28 das 55 colunas recebem valor** (todas com fonte no modelo canónico, declarada uma a uma em
`value_sources`) e **27 saem vazias**, declaradas uma a uma:

| Grupo | Significado | Colunas |
|---|---|---|
| **B** | o artefacto oficial deixa a coluna vazia em **todas** as linhas, ou a página diz que não se aplica a este dataset | `ServiceInfo1`, `ServiceInfo2`, `ReservationId`, `ReservationName`, `AvailabilityZone`, `InvoiceSectionId` |
| **C** | aplicável, mas o modelo canónico **não carrega** o dado | `AccountName`, `AccountOwnerId`, `InvoiceSectionName`, `MeterCategory`, `MeterSubCategory`, `MeterId`, `MeterName`, `ProductName`, `CostCenter`, `OfferId`, `AdditionalInfo`, `ProductOrderId`, `ProductOrderName`, `Term`, `IsAzureCreditEligible`, `PartNumber`, `PlanName`, `CostAllocationRuleName`, `ResourceGroup`, `ResourceId`, `benefitId` |

A **guarda** (`_require_projection`) recusa um valor em qualquer coluna fora do conjunto projectado,
com a mensagem do projecto para esse caso — *"sem fonte no modelo canonico (lacuna, nao valor)"*.
Uma coluna que o artefacto oficial deixa vazia fica vazia, e a largura do ficheiro nunca muda em
silêncio.

## 8. Regra de ouro aplicada

O que a Microsoft **não** afirma, o simulador **não** afirma.

- Os **nomes** e a **ordem** vêm da lista publicada (fonte primária, citada por contrato e versão).
- Os **tipos** do contrato EA vêm do **artefacto oficial da própria Microsoft**, não de analogia:
  `type_source: "format-observed"`, com o exemplo observado citado em `type_note`.
- Os **tipos** dos outros quatro contratos **não** são publicados nem observáveis: ficam nulos, e as
  colunas ficam `name-only` — **fora do artefacto**.
- O que o modelo canónico **não** tem é declarado como lacuna (`group: "C"`), com o motivo; nunca
  preenchido com um valor plausível.
- **Nenhum** valor inventado. Uma lacuna declarada não é dívida; um valor inventado é dívida que
  mente em silêncio.
