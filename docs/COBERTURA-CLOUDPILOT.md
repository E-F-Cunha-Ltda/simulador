# Cobertura do CloudPilot pelo Simulador

> Medido em 2026-11-28, ramo `feat/cloudpilot-coverage-contract`. CloudPilot em `a46b977c` (arvore suja, somente leitura). As linhas das tabelas vem de `tools/synthetic_clouds/fidelity/cloudpilot_reads.py`; `tests/test_cloudpilot_reads.py` confere contagens, ids, estados e as duas pontas (arquivo do Simulador e `arquivo:linha` do CloudPilot). Este documento e escrito a mao e nao e gerado por `specs/_tools/`.

## 1. Resumo

<!-- counts: covered=76 partial=16 missing=27 not-needed=6 total=125 -->

<!-- forms: strict=31 broad=153 generated=60 -->

Leituras inventariadas: **125** = **76 covered**, **16 partial**, **27 missing**, **6 not-needed**.

* `covered`: ha rota ou superficie no Simulador **e** um teste de fidelidade do lado do Simulador. Nao significa que o parser real do CloudPilot ja foi exercitado: isso e o teste de contrato do consumidor (rodada seguinte). Enquanto ele nao existe, as linhas `covered` ficam em `PENDING_CONTRACT_TEST`.
* `partial`: ha rota, mas falta prova campo a campo, `api-version` ou a spec da resposta.
* `missing`: nao ha rota/superficie. Nem toda lacuna e fechavel: a coluna de nota diz quando a fonte oficial nao basta (nada e inventado).
* `not-needed`: superficie do Simulador que o CloudPilot nao le (medido por `--consumers`).

## 2. Leituras de custo

### AWS

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `cost-aws-cur-discover` | aws | `backend/app/services/cur_ingestion/s3_reader.py:122` | `tools/synthetic_clouds/deliver/surfaces.py::aws/bcm-data-exports-focus12` | covered | {prefix}/{export_name}/data/billing_period=YYYY-MM/<exec>/*.parquet | Layout BCM publicado no S3 do s3mock pela entrega. Teste: `tools/synthetic_clouds/tests/test_deliver_surfaces.py`. |
| `cost-aws-cur2-columns` | aws | `backend/app/services/cur_ingestion/parser.py:162` | `specs/aws/bcm-data-exports-cur2.schema.json`<br>`tools/synthetic_clouds/render/cur2_aws.py` | covered | 13 colunas de _CUR2_COLUMNS (fallback product_region; a spec traz product_region_code) | Conferido por teste contra a spec; prova com o parser real fica para FEAT-004. Teste: `tools/synthetic_clouds/tests/test_cur2_aws_render.py`. |
| `cost-aws-cur2-split` | aws | `backend/app/services/cur_ingestion/parser.py:180` | `specs/aws/bcm-data-exports-cur2.schema.json` | partial | 11 colunas split_line_item_* (Split Cost Allocation Data) | A spec cita split_line_item_*, mas o renderer so as preenche se o estate tiver Split Cost Allocation; a medicao e do FEAT-004. |
| `cost-aws-focus-columns` | aws | `backend/app/services/cur_ingestion/parser.py:123` | `specs/aws/bcm-data-exports-focus12.schema.json`<br>`tools/synthetic_clouds/render/focus_aws.py` | covered | BilledCost, BillingPeriodStart e demais de _FOCUS_COLUMNS | Round-trip do parser em test_focus_parser_roundtrip.py. Teste: `tools/synthetic_clouds/tests/test_focus_aws_render.py`. |
| `cost-aws-cur-dialect` | aws | `backend/app/services/cur_ingestion/parser.py:270` | `specs/aws/bcm-data-exports-cur2.schema.json`<br>`specs/aws/bcm-data-exports-focus12.schema.json` | covered | dialeto escolhido pelas colunas do arquivo, nao por export_format | export_format nao e lido por backend/app; o dialeto sai das colunas. Teste: `tools/synthetic_clouds/tests/test_focus_parser_roundtrip.py`. |
| `cost-aws-cur-legacy` | aws | `backend/app/services/cur_ingestion/parser.py:105` | none | missing | colunas lineItem/* do CUR legado | Adiado: nenhuma spec; cur2/focus bastam se a conta HML usar export_format focus ou cur2. |
| `cost-aws-ce-costs` | aws | `backend/app/services/providers/aws/costs.py:457` | `emulators/aws-sim/aws_sim/api/ce.py::GetCostAndUsage` | covered | TimePeriod, Granularity, Metrics, GroupBy, NextPageToken | Rota servida; resposta nao e superficie de fidelidade (sem spec). Teste: `emulators/aws-sim/aws_sim/tests/test_ce.py`. |
| `cost-aws-ce-health` | aws | `backend/app/services/cloud_health/aws_collector.py:174` | `emulators/aws-sim/aws_sim/api/ce.py::GetCostAndUsage` | covered | TimePeriod, Metrics, Granularity | Mesma rota de custo. Teste: `emulators/aws-sim/aws_sim/tests/test_ce.py`. |


### AZURE

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `cost-azure-query` | azure | `backend/app/services/azure_ingestion/reader.py:111` | `emulators/azure-sim/azure_sim/api/cost_management.py::Microsoft.CostManagement/query` | partial | UsageDate, CostInBillingCurrency, Currency + dimensoes de reader.py | Rota servida; api-version ainda TODO-verificar (cost_management.py) e sem spec da resposta (FEAT-003). |
| `cost-azure-query-usage` | azure | `backend/app/services/providers/azure/costs.py:23` | `emulators/azure-sim/azure_sim/api/cost_management.py::Microsoft.CostManagement/query` | partial | colunas da agregacao query.usage | Mesma rota da Query; mesma pendencia. |
| `cost-azure-focus-mapper` | azure | `backend/app/services/focus/azure_mapper.py:198` | `emulators/azure-sim/azure_sim/api/cost_management.py::Microsoft.CostManagement/query` | partial | ChargeType, PricingModel (dimensoes da Query) | Depende das dimensoes que a Query devolve; export FOCUS do Azure nao tem leitor no CloudPilot. |


### GCP

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `cost-gcp-bq-reader` | gcp | `backend/app/services/gcp_ingestion/reader.py:82` | `specs/gcp/billing-export-detailed.schema.json`<br>`tools/synthetic_clouds/render/gcp_bigquery.py` | covered | colunas selecionadas do export BigQuery (invoice.month, labels, credits, cost_type...) | Servido pelo bqemulator, nao pelo gcp-sim; prova campo a campo e FEAT-004. Teste: `tools/synthetic_clouds/tests/test_gcp_billing_spec_fidelity.py`. |
| `cost-gcp-bq-costs` | gcp | `backend/app/services/providers/gcp/costs.py:145` | `specs/gcp/billing-export-detailed.schema.json`<br>`tools/synthetic_clouds/render/gcp_bigquery.py` | covered | service.description, project.id, sku.description, location.region, cost, credits[].amount, currency, usage_start_time | SQL do consumidor roda sobre o DDL do estate no bqemulator. Teste: `tools/synthetic_clouds/tests/test_gcp_billing_spec_fidelity.py`. |
| `cost-gcp-focus-mapper` | gcp | `backend/app/services/focus/gcp_mapper.py:23` | `specs/gcp/billing-export-detailed.schema.json` | covered | invoice.month, invoice.invoice_id, labels[{key,value}], credits, cost_type | Colunas do export detalhado. Teste: `tools/synthetic_clouds/tests/test_gcp_invoice_tables.py`. |


## 3. Leituras ao vivo (APIs dos provedores)

### AWS

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `aws-ec2-regions` | aws | `backend/app/services/providers/aws/resources.py:83` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeRegions` | covered | Regions[].RegionName | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-instances` | aws | `backend/app/services/providers/aws/resources.py:98` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeInstances`<br>`specs/aws/ec2-describe-instances.schema.json` | covered | Reservations[].Instances[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-vpcs` | aws | `backend/app/services/providers/aws/resources.py:197` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeVpcs` | covered | Vpcs[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-vpc-attribute` | aws | `backend/app/services/providers/aws/resources.py:204` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeVpcAttribute` | covered | EnableDnsHostnames, EnableDnsSupport | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-security-groups` | aws | `backend/app/services/providers/aws/resources.py:235` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeSecurityGroups`<br>`specs/aws/ec2-describe-security-groups.schema.json` | covered | SecurityGroups[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-addresses` | aws | `backend/app/services/providers/aws/resources.py:395` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeAddresses` | covered | Addresses[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-volumes` | aws | `backend/app/services/providers/aws/resources.py:433` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeVolumes` | covered | Volumes[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-nat-gateways` | aws | `backend/app/services/providers/aws/resources.py:554` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeNatGateways` | covered | NatGateways[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-route-tables` | aws | `backend/app/services/providers/aws/resources.py:564` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeRouteTables` | covered | RouteTables[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-ec2-instance-status` | aws | `backend/app/services/cloud_health/aws_collector.py:221` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeInstanceStatus` | covered | InstanceStatuses[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-eks-nodes-ec2` | aws | `backend/app/services/k8s_finops/addons/nodes/ec2_inventory.py:119` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeInstances` | covered | Reservations[].Instances[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ec2.py`. |
| `aws-s3-list-buckets` | aws | `backend/app/services/providers/aws/resources.py:126` | `emulators/aws-sim/aws_sim/api/s3.py::list_buckets`<br>`specs/aws/s3-list-buckets.schema.json` | covered | Buckets[], Owner | Teste: `emulators/aws-sim/aws_sim/tests/test_s3.py`. |
| `aws-s3-public-access-block` | aws | `backend/app/services/providers/aws/security.py:187` | `emulators/aws-sim/aws_sim/api/s3.py::publicAccessBlock`<br>`specs/aws/s3-get-public-access-block.schema.json` | covered | PublicAccessBlockConfiguration | Teste: `emulators/aws-sim/aws_sim/tests/test_s3.py`. |
| `aws-s3-acl` | aws | `backend/app/services/providers/aws/security.py:243` | `emulators/aws-sim/aws_sim/api/s3.py::_bucket_acl`<br>`specs/aws/s3-get-bucket-acl.schema.json` | covered | Grants, Owner | Teste: `emulators/aws-sim/aws_sim/tests/test_s3.py`. |
| `aws-s3-policy` | aws | `backend/app/services/providers/aws/security.py:272` | `emulators/aws-sim/aws_sim/api/s3.py::_bucket_policy`<br>`specs/aws/s3-get-bucket-policy.schema.json` | covered | Policy | Teste: `emulators/aws-sim/aws_sim/tests/test_s3.py`. |
| `aws-s3-location` | aws | `backend/app/services/providers/aws/security.py:311` | `emulators/aws-sim/aws_sim/api/s3.py::location`<br>`specs/aws/s3-get-bucket-location.schema.json` | covered | LocationConstraint | GetBucketLocation servido (FEAT-002): LocationConstraint da regiao do bucket do estate; null para us-east-1, como a pagina documenta. Bucket so do store de artefatos: 400 (o consumidor cai no default). Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-rds-instances` | aws | `backend/app/services/providers/aws/resources.py:147` | `emulators/aws-sim/aws_sim/api/rds.py::DescribeDBInstances` | covered | DBInstances[] | Teste: `emulators/aws-sim/aws_sim/tests/test_rds.py`. |
| `aws-rds-instances-obs` | aws | `backend/app/services/cloud_obs/service_discovery.py:255` | `emulators/aws-sim/aws_sim/api/rds.py::DescribeDBInstances` | covered | DBInstances[] | Teste: `emulators/aws-sim/aws_sim/tests/test_rds.py`. |
| `aws-lambda-functions` | aws | `backend/app/services/providers/aws/resources.py:173` | `emulators/aws-sim/aws_sim/api/lambda_.py::_PATH` | covered | Functions[] | Teste: `emulators/aws-sim/aws_sim/tests/test_lambda.py`. |
| `aws-elbv2-load-balancers` | aws | `backend/app/services/providers/aws/resources.py:472` | `emulators/aws-sim/aws_sim/api/elbv2.py::DescribeLoadBalancers` | covered | LoadBalancers[] | Teste: `emulators/aws-sim/aws_sim/tests/test_elbv2.py`. |
| `aws-elbv2-tags` | aws | `backend/app/services/providers/aws/resources.py:514` | `emulators/aws-sim/aws_sim/api/elbv2.py::DescribeTags` | covered | TagDescriptions[] | Teste: `emulators/aws-sim/aws_sim/tests/test_elbv2.py`. |
| `aws-elbv2-target-groups` | aws | `backend/app/services/providers/aws/resources.py:481` | none | missing | TargetGroups[] | elbv2.py serve so DescribeLoadBalancers e DescribeTags (o plano dizia servido; medido que nao). |
| `aws-elbv2-target-health` | aws | `backend/app/services/providers/aws/resources.py:486` | none | missing | TargetHealthDescriptions[] | Mesma lacuna do DescribeTargetGroups. |
| `aws-eks-clusters` | aws | `backend/app/services/providers/aws/resources.py:268` | `emulators/aws-sim/aws_sim/api/eks.py::/clusters` | covered | cluster{name,arn,endpoint,version,...} | Teste: `emulators/aws-sim/aws_sim/tests/test_eks.py`. |
| `aws-eks-nodegroup` | aws | `backend/app/services/providers/aws/resources.py:285` | `emulators/aws-sim/aws_sim/api/eks.py::describe_nodegroup`<br>`specs/aws/eks-describe-nodegroup.schema.json` | partial | nodegroup{...} | FEAT-002: so clusterName, nodegroupName e status (ACTIVE). Os outros 22 membros (nodeRole, instanceTypes, scalingConfig, subnets...) sao unverified: o modelo nao tem node groups. O consumidor aplica defaults (resources.py:288-312). Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-eks-addon` | aws | `backend/app/services/providers/aws/resources.py:330` | `emulators/aws-sim/aws_sim/api/eks.py::describe_addon`<br>`specs/aws/eks-describe-addon.schema.json` | partial | addon{...} | FEAT-002: so addonName, clusterName e status para os tres add-ons gerenciados. addonVersion e serviceAccountRoleArn sao unverified (sem fonte no modelo); o consumidor aplica default vazio. Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-iam-credential-report` | aws | `backend/app/services/providers/aws/security.py:475` | `emulators/aws-sim/aws_sim/api/iam.py::GetCredentialReport`<br>`specs/aws/iam-get-credential-report.schema.json` | covered | Content (CSV) | Teste: `tools/synthetic_clouds/tests/test_aws_iam_credential_report_fidelity.py`. |
| `aws-iam-list-users` | aws | `backend/app/services/providers/aws/security.py:552` | `emulators/aws-sim/aws_sim/api/iam.py::ListUsers`<br>`specs/aws/iam-list-users.schema.json` | covered | Users[] | FEAT-002: Arn, CreateDate, Path, UserName, PasswordLastUsed dos usuarios do modelo (os mesmos do credential report renderizado). UserId e unverified (sem fonte); o consumidor le UserName e Arn. Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-iam-login-profile` | aws | `backend/app/services/providers/aws/security.py:561` | `emulators/aws-sim/aws_sim/api/iam.py::GetLoginProfile`<br>`specs/aws/iam-get-login-profile.schema.json` | covered | LoginProfile | FEAT-002: LoginProfile.UserName para usuario com senha; sem senha, NoSuchEntity 404 (documentado). CreateDate e unverified: o modelo nao tem a data da senha inicial. Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-iam-mfa-devices` | aws | `backend/app/services/providers/aws/security.py:568` | `emulators/aws-sim/aws_sim/api/iam.py::ListMFADevices`<br>`specs/aws/iam-list-mfa-devices.schema.json` | covered | MFADevices[] | FEAT-002: um MFADevice (so UserName) por usuario com mfa_active; sem MFA a lista e vazia. SerialNumber e EnableDate sao unverified (o modelo nao diz o tipo do dispositivo nem a data). Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-config-compliance` | aws | `backend/app/services/providers/aws/security.py:604` | `emulators/aws-sim/aws_sim/api/config_service.py::DescribeComplianceByConfigRule`<br>`specs/aws/config-describe-compliance-by-config-rule.schema.json` | covered | ComplianceByConfigRules[] | Teste: `tools/synthetic_clouds/tests/test_aws_config_compliance_fidelity.py`. |
| `aws-config-details` | aws | `backend/app/services/providers/aws/security.py:620` | `emulators/aws-sim/aws_sim/api/config_service.py::GetComplianceDetailsByConfigRule` | covered | EvaluationResults[] | Teste: `emulators/aws-sim/aws_sim/tests/test_config_service.py`. |
| `aws-organizations` | aws | `backend/app/services/providers/aws/org_discovery.py:211` | `emulators/aws-sim/aws_sim/api/organizations.py::ListAccounts` | covered | Accounts[] | Teste: `emulators/aws-sim/aws_sim/tests/test_organizations.py`. |
| `aws-sts` | aws | `backend/app/services/providers/aws/connection_validator.py:113` | `emulators/aws-sim/aws_sim/api/sts.py::GetCallerIdentity`<br>`emulators/aws-sim/aws_sim/api/sts.py::AssumeRole` | covered | Account, Arn, UserId, Credentials | Teste: `emulators/aws-sim/aws_sim/tests/test_sts.py`. |
| `aws-sso-list-accounts` | aws | `backend/app/services/sso/aws_sso_service.py:1997` | none | missing | accountList[] | sso.py serve GetRoleCredentials e o fluxo OIDC; ListAccounts do portal SSO nao e servido. |
| `aws-sso-list-roles` | aws | `backend/app/services/sso/aws_sso_service.py:2156` | none | missing | roleList[] | Idem para ListAccountRoles. |
| `aws-sso-role-credentials` | aws | `backend/app/services/sso/credential_resolver.py:375` | `emulators/aws-sim/aws_sim/api/sso.py::/federation/credentials` | covered | roleCredentials{...} | Teste: `emulators/aws-sim/aws_sim/tests/test_sso.py`. |
| `aws-sso-oidc` | aws | `backend/app/services/sso/oidc_client.py:281` | `emulators/aws-sim/aws_sim/api/sso.py::/device_authorization`<br>`emulators/aws-sim/aws_sim/api/sso.py::/client/register` | covered | clientId, deviceCode, accessToken | Teste: `emulators/aws-sim/aws_sim/tests/test_sso.py`. |
| `aws-cw-alarms` | aws | `backend/app/services/cloud_health/aws_collector.py:48` | `emulators/aws-sim/aws_sim/api/cloudwatch.py::DescribeAlarms` | covered | MetricAlarms[], CompositeAlarms[] | Teste: `emulators/aws-sim/aws_sim/tests/test_cloudwatch.py`. |
| `aws-cw-metrics` | aws | `backend/app/services/cloud_obs/aws_metrics.py:365` | `emulators/aws-sim/aws_sim/api/cloudwatch.py::ListMetrics`<br>`emulators/aws-sim/aws_sim/api/cloudwatch.py::GetMetricData` | covered | Metrics[], MetricDataResults[] | Teste: `emulators/aws-sim/aws_sim/tests/test_cloudwatch.py`. |
| `aws-health-events` | aws | `backend/app/services/cloud_health/aws_collector.py:314` | `emulators/aws-sim/aws_sim/api/health.py::DescribeEvents`<br>`emulators/aws-sim/aws_sim/api/health.py::DescribeEventDetails` | covered | events[], successfulSet[] | Teste: `emulators/aws-sim/aws_sim/tests/test_health.py`. |
| `aws-cfn-drift` | aws | `backend/app/services/drift_detector.py:206` | `emulators/aws-sim/aws_sim/api/cloudformation.py::DetectStackDrift`<br>`emulators/aws-sim/aws_sim/api/cloudformation.py::DescribeStackResourceDrifts` | covered | StackDriftDetectionId, StackResourceDrifts[] | Teste: `emulators/aws-sim/aws_sim/tests/test_cloudformation.py`. |
| `aws-tagging` | aws | `backend/app/services/finops_cost_intelligence/cost_allocation_tag_checker.py:56` | `emulators/aws-sim/aws_sim/api/resourcegroupstaggingapi.py::GetResources` | covered | ResourceTagMappingList[] | Teste: `emulators/aws-sim/aws_sim/tests/test_resourcegroupstaggingapi.py`. |
| `aws-ecs` | aws | `backend/app/services/cloud_obs/service_discovery.py:328` | `emulators/aws-sim/aws_sim/api/ecs.py::ListServices`<br>`emulators/aws-sim/aws_sim/api/ecs.py::ListClusters` | covered | serviceArns[], clusterArns[] | Teste: `emulators/aws-sim/aws_sim/tests/test_ecs.py`. |
| `aws-dynamodb` | aws | `backend/app/services/cloud_obs/service_discovery.py:380` | `emulators/aws-sim/aws_sim/api/dynamodb.py::ListTables` | covered | TableNames[] | Teste: `emulators/aws-sim/aws_sim/tests/test_dynamodb.py`. |
| `aws-elasticache` | aws | `backend/app/services/cloud_obs/service_discovery.py:485` | none | missing | CacheClusters[] | Sem rota no aws-sim; descoberta de servico de observabilidade. |
| `aws-mq` | aws | `backend/app/services/cloud_obs/service_discovery.py:532` | none | missing | BrokerSummaries[] | Sem rota no aws-sim. |
| `aws-sns` | aws | `backend/app/services/cloud_obs/service_discovery.py:576` | none | missing | Topics[] | Sem rota no aws-sim. |
| `aws-rds-pi` | aws | `backend/app/services/database_insights/client.py:281` | none | missing | GetResourceMetrics etc. | Performance Insights sem rota. |
| `aws-cw-logs` | aws | `backend/app/services/database_insights/client.py:602` | none | missing | events[] | CloudWatch Logs sem rota. |
| `aws-xray` | aws | `backend/app/services/ops/cloud_traces.py:205` | none | missing | TraceSummaries[] | X-Ray sem rota. |
| `aws-pricing` | aws | `backend/app/services/finops_cost_intelligence/rightsizing_detector.py:68` | none | missing | PriceList[] | Pricing GetProducts sem rota. |
| `aws-commit-ri` | aws | `backend/app/services/providers/aws/commitments.py:173` | `emulators/aws-sim/aws_sim/api/ec2.py::DescribeReservedInstances` | partial | ReservedInstances[] | FEAT-002: o estate nao tem reservas AWS (so Savings Plans), entao o conjunto ReservedInstances e vazio e correto; ha guard que falha se o modelo ganhar reservas. Nao exercita o caminho com dados no HML. Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |
| `aws-commit-rds-ri` | aws | `backend/app/services/providers/aws/commitments.py:184` | `emulators/aws-sim/aws_sim/api/rds.py::DescribeReservedDBInstances` | partial | ReservedDBInstances[] | FEAT-002: idem EC2 - conjunto ReservedDBInstances vazio e verdadeiro (nenhuma reserva no estate). Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |
| `aws-commit-sp` | aws | `backend/app/services/providers/aws/commitments.py:201` | `emulators/aws-sim/aws_sim/api/savingsplans.py::DescribeSavingsPlans`<br>`specs/aws/savingsplans-describe-savings-plans.schema.json` | partial | savingsPlans[] | FEAT-002: savingsPlanId, savingsPlanArn, state, currency das SPs do estate. savingsPlanType, termDurationInSeconds, commitment, region, start/end etc. sao unverified: o Commitment e a janela simulada com valor placeholder. Sem savingsPlanType o mapper do consumidor nao classifica o servico (limitacao). Teste: `tools/synthetic_clouds/tests/test_aws_read_api_fidelity.py`. |
| `aws-ce-sp-coverage` | aws | `backend/app/services/providers/aws/commitments.py:226` | `emulators/aws-sim/aws_sim/api/ce.py::DataUnavailableException` | partial | SavingsPlansCoverages[] | FEAT-002: bloqueado por falta de fonte. Responde DataUnavailableException (400), desfecho documentado na pagina; o consumidor devolve cobertura vazia. Nenhum percentual e inventado. Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |
| `aws-ce-sp-utilization` | aws | `backend/app/services/providers/aws/commitments.py:251` | `emulators/aws-sim/aws_sim/api/ce.py::DataUnavailableException` | partial | SavingsPlansUtilization | FEAT-002: bloqueado: o Commitment so tem status Used/Unused e valor placeholder, sem total/usado/ocioso por hora. DataUnavailableException documentada. Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |
| `aws-ce-ri-utilization` | aws | `backend/app/services/providers/aws/commitments.py:303` | `emulators/aws-sim/aws_sim/api/ce.py::DataUnavailableException` | partial | UtilizationsByTime[] | FEAT-002: o estate nao tem reservas; DataUnavailableException documentada, e o consumidor degrada para vazio. Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |
| `aws-ce-sp-recommendation` | aws | `backend/app/services/providers/aws/commitment_recommendations.py:131` | `emulators/aws-sim/aws_sim/api/ce.py::GetSavingsPlansPurchaseRecommendation` | partial | SavingsPlansPurchaseRecommendation | FEAT-002: documento vazio (sem Metadata, sem Summary): toda a recomendacao e estimativa calculada pela AWS, sem fonte no estate. O consumidor le 'sem recomendacao' (commitment_recommendations.py:137-139). Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |
| `aws-ce-ri-recommendation` | aws | `backend/app/services/providers/aws/commitment_recommendations.py:165` | `emulators/aws-sim/aws_sim/api/ce.py::GetReservationPurchaseRecommendation` | partial | Recommendations[] | FEAT-002: Recommendations vazio. O consumidor indexa [0] e reporta 'unavailable' (IndexError), achado do lado CloudPilot (commitment_recommendations.py:171); o simulador nao contorna. Teste: `emulators/aws-sim/aws_sim/tests/test_commitment_and_identity_reads.py`. |


### AZURE

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `azure-vms` | azure | `backend/app/services/providers/azure/resources.py:63` | `emulators/azure-sim/azure_sim/api/compute.py::virtualMachines`<br>`specs/azure/azure-resource-graph-virtual-machines.schema.json` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-disks` | azure | `backend/app/services/providers/azure/resources.py:92` | `emulators/azure-sim/azure_sim/api/compute.py::disks` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-public-ips` | azure | `backend/app/services/providers/azure/resources.py:124` | none | missing | value[] publicIPAddresses | network.py serve so networkSecurityGroups (FEAT-003). |
| `azure-storage` | azure | `backend/app/services/providers/azure/resources.py:150` | `emulators/azure-sim/azure_sim/api/storage.py::storageAccounts` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-sql` | azure | `backend/app/services/providers/azure/resources.py:171` | `emulators/azure-sim/azure_sim/api/sql.py::Microsoft.Sql/servers` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-nsg` | azure | `backend/app/services/providers/azure/security.py:65` | `emulators/azure-sim/azure_sim/api/network.py::networkSecurityGroups`<br>`specs/azure/arm-network-security-group-rules.schema.json` | covered | value[] | Teste: `tools/synthetic_clouds/tests/test_azure_nsg_rules_fidelity.py`. |
| `azure-assessments` | azure | `backend/app/services/providers/azure/security.py:158` | `emulators/azure-sim/azure_sim/api/defender.py::assessments`<br>`specs/azure/security-assessments-list.schema.json` | covered | value[] | Teste: `tools/synthetic_clouds/tests/test_azure_defender_assessments_fidelity.py`. |
| `azure-reservations` | azure | `backend/app/services/providers/azure/commitments.py:58` | `emulators/azure-sim/azure_sim/api/cost_management.py::Microsoft.Capacity/reservations` | covered | value[] reservations | Teste: `emulators/azure-sim/azure_sim/tests/test_api_cost_management.py`. |
| `azure-drift-whatif` | azure | `backend/app/services/providers/azure/drift.py:8` | `emulators/azure-sim/azure_sim/api/deployment_stacks.py::deploymentStacksWhatIfResults`<br>`specs/azure/deployment-stacks-what-if.schema.json` | covered | properties.diff | Teste: `emulators/azure-sim/azure_sim/tests/test_deployment_stacks.py`. |
| `azure-resourcehealth-availability` | azure | `backend/app/services/cloud_health/azure_collector.py:377` | none | missing | value[].properties.availabilityState | Sem rota. O estate nao tem estado de saude: so forma/envelope e value=[] sao fechaveis (FEAT-003). |
| `azure-resourcehealth-events` | azure | `backend/app/services/cloud_health/azure_collector.py:572` | none | missing | value[] | Idem. |
| `azure-alerts-management` | azure | `backend/app/services/cloud_health/azure_collector.py:113` | none | missing | value[] | Idem; nao ha alertas no estate. |
| `azure-metric-alerts` | azure | `backend/app/services/cloud_health/azure_collector.py:202` | `emulators/azure-sim/azure_sim/api/monitor.py::metricAlerts` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-alert-incidents` | azure | `backend/app/services/cloud_health/azure_collector.py:219` | `emulators/azure-sim/azure_sim/api/monitor.py::incidents` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-vms-health` | azure | `backend/app/services/cloud_health/azure_collector.py:422` | `emulators/azure-sim/azure_sim/api/compute.py::virtualMachines` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-resources-failed` | azure | `backend/app/services/cloud_health/azure_collector.py:470` | `emulators/azure-sim/azure_sim/api/containerservice.py::/subscriptions/{subscription_id}/resources` | partial | value[] com provisioningState | A rota existe para a descoberta de AKS; o filtro de provisioningState nao foi verificado. |
| `azure-activity-logs` | azure | `backend/app/services/cloud_health/azure_collector.py:508` | none | missing | value[] eventos | Sem rota Microsoft.Insights/eventtypes. |
| `azure-advisor` | azure | `backend/app/services/cloud_health/azure_collector.py:675` | `emulators/azure-sim/azure_sim/api/advisor.py::Microsoft.Advisor/recommendations` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_api_resource_plane.py`. |
| `azure-aks-list` | azure | `backend/app/services/k8s_finops/cluster_discovery.py:13` | `emulators/azure-sim/azure_sim/api/containerservice.py::managedClusters` | covered | value[] | Teste: `emulators/azure-sim/azure_sim/tests/test_containerservice_discovery.py`. |
| `azure-aks-get-by-id` | azure | `backend/app/services/k8s_finops/addons/aks_nap.py:148` | none | missing | documento do managedCluster por id | Rotas so listam; GET por id nao e servido. |
| `azure-token` | azure | `backend/app/services/providers/azure/commitments.py:55` | `emulators/azure-sim/azure_sim/api/token.py::oauth2/v2.0/token` | covered | access_token | Teste: `emulators/azure-sim/azure_sim/tests/test_api_core.py`. |


### GCP

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `gcp-compute-instances` | gcp | `backend/app/services/providers/gcp/resources.py:78` | `emulators/gcp-sim/gcp_sim/routers/compute.py::aggregated/instances`<br>`specs/gcp/compute-instances-rest.schema.json` | covered | items{zone}.instances[] | Teste: `emulators/gcp-sim/tests/test_routers.py`. |
| `gcp-compute-disks` | gcp | `backend/app/services/providers/gcp/resources.py:143` | none | missing | items{zone}.disks[] | gcp-sim serve so aggregated/instances (FEAT-003). |
| `gcp-compute-addresses` | gcp | `backend/app/services/providers/gcp/resources.py:180` | none | missing | items{region}.addresses[] | FEAT-003. |
| `gcp-compute-global-addresses` | gcp | `backend/app/services/providers/gcp/resources.py:205` | none | missing | items[] globalAddresses | FEAT-003. |
| `gcp-sqladmin` | gcp | `backend/app/services/providers/gcp/resources.py:231` | none | missing | items[] (sqladmin v1beta4) | FEAT-003. |
| `gcp-storage-buckets` | gcp | `backend/app/services/providers/gcp/resources.py:106` | `emulators/gcp-sim/gcp_sim/routers/storage.py::/storage/v1/b` | covered | items[] | Teste: `emulators/gcp-sim/tests/test_routers.py`. |
| `gcp-functions` | gcp | `backend/app/services/providers/gcp/resources.py:264` | `emulators/gcp-sim/gcp_sim/routers/functions.py::functions` | covered | functions[] | Teste: `emulators/gcp-sim/tests/test_routers.py`. |
| `gcp-firewalls` | gcp | `backend/app/services/providers/gcp/security.py:120` | `emulators/gcp-sim/gcp_sim/routers/compute.py::global/firewalls`<br>`specs/gcp/compute-firewalls.schema.json` | covered | items[] | Teste: `tools/synthetic_clouds/tests/test_gcp_compute_firewalls_fidelity.py`. |
| `gcp-scc-findings` | gcp | `backend/app/services/providers/gcp/security.py:84` | `emulators/gcp-sim/gcp_sim/routers/scc.py::findings`<br>`specs/gcp/scc-findings.schema.json` | covered | listFindingsResults[] | Teste: `emulators/gcp-sim/tests/test_security_posture.py`. |
| `gcp-commitments` | gcp | `backend/app/services/providers/gcp/commitments.py:151` | none | missing | items{region}.commitments[] | FEAT-003. |
| `gcp-crm-projects` | gcp | `backend/app/services/providers/gcp/connection_validator.py:142` | `emulators/gcp-sim/gcp_sim/routers/cloudresourcemanager.py::/v1/projects` | covered | projects[] | Teste: `emulators/gcp-sim/tests/test_inventory_routers.py`. |
| `gcp-bq-datasets` | gcp | `backend/app/services/providers/gcp/connection_validator.py:291` | `tools/synthetic_clouds/render/gcp_bigquery_topology.py` | covered | datasets[] | Servido pelo bqemulator; DDL do estate. Teste: `tools/synthetic_clouds/tests/test_gcp_bigquery_topology_render.py`. |
| `gcp-drift` | gcp | `backend/app/services/providers/gcp/drift.py:30` | `emulators/gcp-sim/gcp_sim/routers/infra_manager.py::resourceDrifts`<br>`specs/gcp/infrastructure-manager-resource-drift.schema.json` | covered | resourceDrifts[] | Teste: `emulators/gcp-sim/tests/test_infra_manager.py`. |
| `gcp-health-alerts` | gcp | `backend/app/services/cloud_health/gcp_collector.py:71` | none | missing | alerts[] | monitoring.py serve so timeSeries. |
| `gcp-alert-policies` | gcp | `backend/app/services/cloud_health/gcp_collector.py:111` | none | missing | alertPolicies[] | Ha spec (monitoring-alert-policies), mas nao ha rota. |
| `gcp-time-series` | gcp | `backend/app/services/cloud_health/gcp_collector.py:188` | `emulators/gcp-sim/gcp_sim/routers/monitoring.py::timeSeries`<br>`specs/gcp/monitoring-time-series.schema.json` | covered | timeSeries[] | Teste: `emulators/gcp-sim/tests/test_monitoring_grpc.py`. |
| `gcp-instances-nonrunning` | gcp | `backend/app/services/cloud_health/gcp_collector.py:332` | `emulators/gcp-sim/gcp_sim/routers/compute.py::aggregated/instances` | covered | items{zone}.instances[] | Teste: `emulators/gcp-sim/tests/test_routers.py`. |
| `gcp-logging-entries` | gcp | `backend/app/services/cloud_health/gcp_collector.py:399` | `emulators/gcp-sim/gcp_sim/routers/logging.py::entries:list` | covered | entries[] | Teste: `emulators/gcp-sim/tests/test_logging.py`. |
| `gcp-service-health` | gcp | `backend/app/services/cloud_health/gcp_collector.py:457` | `emulators/gcp-sim/gcp_sim/routers/servicehealth.py::events` | covered | events[] | Teste: `emulators/gcp-sim/tests/test_routers.py`. |
| `gcp-recommender` | gcp | `backend/app/services/cloud_health/gcp_collector.py:581` | `emulators/gcp-sim/gcp_sim/routers/recommender.py::recommendations`<br>`specs/gcp/recommender-recommendations.schema.json` | covered | recommendations[] | Teste: `emulators/gcp-sim/tests/test_inventory_routers.py`. |
| `gcp-error-reporting` | gcp | `backend/app/services/cloud_health/gcp_collector.py:620` | none | missing | errorGroupStats[] | Error Reporting sem rota. |
| `gcp-bq-health` | gcp | `backend/app/services/cloud_health/gcp_collector.py:287` | `specs/gcp/billing-export-detailed.schema.json` | partial | linhas do export | Servido pelo bqemulator; a consulta parametrizada nao foi executada nesta rodada. |
| `gcp-gke-list` | gcp | `backend/app/services/k8s_finops/cluster_discovery.py:336` | `emulators/gcp-sim/gcp_sim/routers/container.py::clusters`<br>`specs/gcp/container-clusters.schema.json` | covered | clusters[] | Teste: `tools/synthetic_clouds/tests/test_gcp_container_clusters.py`. |
| `gcp-gke-get` | gcp | `backend/app/services/k8s_finops/addons/gke_nap.py:159` | none | missing | cluster por nome | container.py so lista. |


## 4. Superficies do Simulador sem leitor no CloudPilot

| id | nuvem | CloudPilot (arquivo:linha) | Simulador | estado | campos consumidos | nota |
|---|---|---|---|---|---|---|
| `surface-aws-vpc-flow-logs` | aws | none | `specs/aws/vpc-flow-logs-s3.schema.json` | not-needed | n/a | Nenhum leitor de flow log no CloudPilot (--consumers, 2026-10-14). |
| `surface-aws-security-hub-export` | aws | none | `specs/aws/security-hub-ocsf-export.schema.json` | not-needed | n/a | Nenhum leitor de OCSF/ASFF no CloudPilot; a rota GetFindings do aws-sim existe sem leitor. |
| `surface-aws-config-snapshot` | aws | none | `specs/aws/aws-config-snapshot-s3.schema.json` | not-needed | n/a | O CloudPilot le DescribeComplianceByConfigRule, nao o snapshot no S3. |
| `surface-azure-cost-exports` | azure | none | `specs/azure/cost-management-export-focus12.schema.json` | not-needed | n/a | Exports FOCUS/cost-details/manifest do Azure sem leitor: o CloudPilot usa a Query API. |
| `surface-azure-flow-logs` | azure | none | `specs/azure/nsg-flow-logs-v2.schema.json` | not-needed | n/a | Nenhum leitor de NSG/VNet flow logs no CloudPilot. |
| `surface-gcp-flow-logs-budgets-catalog` | gcp | none | `specs/gcp/billing-budgets.schema.json` | not-needed | n/a | Sem leitor no CloudPilot para VPC flow logs, billing budgets e catalogo de SKUs (docs/INGESTAO-D3-SEGURANCA.md, --consumers). |


## 5. Formularios

Arquivos `.tsx` de `frontend/src` (sem testes/stories): busca estrita `<form|useForm(|<Form` = **31**; busca ampla (`<input|<select|<textarea|onSubmit|FormCard|FormField|<Input|<Select|<Textarea`) = **153**, dos quais **60** sao os pares `components/forms/generated/*.{skeleton,behavior}.tsx` (30 formularios) e **93** sao escritos a mao.

**Reconciliacao com os 34 do brief:** a busca estrita reproduz **31**, nao 34, e nenhuma variante testada chega a 34 (a ampla da 153 e 93 sem os gerados). Os 3 arquivos de diferenca nao puderam ser identificados a partir do brief; por isso a matriz cobre os 153 arquivos da busca ampla, agrupados em familias abaixo, e o numero 34 fica registrado como nao reproduzido.

Classes: **INTERNAL** = configuracao do proprio CloudPilot, nenhuma opcao ou validacao vem de API de nuvem; **CLOUD-CONFIG** = credenciais/endpoint que apontam o CloudPilot para o Simulador (configuracao, nao dados); **CLOUD-SOURCED** = opcoes ou dados vem de leituras de nuvem (ver secoes 2 e 3).

Confirmado por leitura: login, convite, equipe, API keys, webhooks, plugins, alertas, regras de dimensao de custo e appsec chamam so rotas do proprio backend (`/auth`, `/api-keys/`, `/webhooks/`, `/plugins/*`, `/appsec/*`, `/cost-dimensions/*`): **nao precisam de dado do Simulador**.

| familia | arquivos (`frontend/src/`) | campos | classe | hook -> API | schema / rota backend (`backend/app/`) |
|---|---|---|---|---|---|

| Login / convite / equipe | routes/login.tsx, routes/accept-invitation.tsx, routes/_auth/settings/team.tsx | email, password, invitation token, member role | INTERNAL | useAuthStore, useInviteMember -> /auth, /workspaces/* | schemas/auth.py, workspace_members.py; api/v1/auth.py, workspace_members.py |

| API keys / webhooks / plugins | routes/_auth/settings/api-keys.tsx, routes/_auth/settings/webhooks.tsx, routes/_auth/plugins.tsx | name, scopes, url, events, secret, plugin config | INTERNAL | /api-keys/, /webhooks/, /plugins/{install,config,test}/{slug} | api/v1/api_keys.py, webhooks.py, plugins.py |

| Alertas (regras) | routes/_auth/settings/alerts.tsx, components/forms/generated/alerts.* | name, metric/condition, threshold, channel, recipients, account scope (lista vem do banco do CloudPilot) | INTERNAL | useAlertRules, useCreateAlertRule | schemas/analytics_thresholds.py; api/v1/alerts.py |

| Regras de dimensao de custo | pages/finops/cost-dimensions/RuleFormDialog.tsx, CostDimensionsPage.tsx, PreviewPanel.tsx | name, description, dimension_key/value, priority, matchers[] | INTERNAL (preview le custo ja ingerido) | useCostDimensionPreview -> /cost-dimensions/* | schemas/cost_dimension.py; api/v1/cost_dimensions.py |

| Appsec | components/appsec/Appsec{Targets,Scans,Findings}Section.tsx | target url, scan type, finding status | INTERNAL | useAppsec* -> /appsec/* | schemas/appsec.py; api/v1/appsec.py |

| Contas de nuvem | routes/_auth/settings/cloud-accounts.tsx, components/cloud-accounts/{AuthTypeConversion,AccountPicker,RegionField,IngestionControl}.tsx, forms/generated/{cloud-accounts,auth-type-conversion,account-picker}.* | name, provider, default_region, auth_type, access_key/secret_key, role_arn, external_id, expected_account_id, credentials_json, billing_table, tenant_id/client_id/client_secret/subscription_id; SSO: contas e roles listadas | CLOUD-CONFIG (credenciais/endpoint) + CLOUD-SOURCED (SSO: ListAccounts/ListAccountRoles) | useCreateCloudAccount, useConnectionCheck, useSsoAccounts/useSsoRoles -> /cloud-accounts/*, /cloud-accounts/sso/* | schemas/cloud_account.py, sso_batch_reauth.py; api/v1/cloud_accounts.py, aws_sso.py |

| Fonte de custo (CUR/BigQuery/Azure) | routes/_auth/settings/cost-source.tsx, forms/generated/cost-source.* | enabled, s3_bucket, s3_prefix, export_name, export_format (default focus no form; cur-legacy no schema), region, endpoint_url, s3_force_path_style, endpoint_overrides{sts,gcp_base_url,gcp_bigquery_endpoint,azure_authority,azure_base_url} | CLOUD-CONFIG (aponta o CloudPilot para o Simulador); dados lidos: custo CUR2/FOCUS, BigQuery, Query API | useCurConfig, useCurFreshness, useCostSourceStatus -> /cur-ingestion/* | schemas/cur_ingestion.py; api/v1/cur_ingestion.py |

| Orcamentos | routes/_auth/finops/budgets/{page.tsx,sections/CreateBudgetForm.tsx}, components/budgets/StrategySelector.tsx, forms/generated/{create-budget,delete-budget}.* | name, type, limitUsd, period, periodStart/End, autoReset, scope{kind,value,provider}, alertTiers[] | CLOUD-SOURCED (escopo: contas/servicos/regioes do custo ingerido; sugestao de limite) | useBudgetSuggestion -> /finops/budgets/suggest-limit; useCloudAccounts | schemas/budgets.py; api/v1/finops.py |

| Forecast de orcamento | routes/_auth/finops/budget-forecast/sections/*.tsx (9), forms/generated/forecast-controls.* | scope, assumptions, scenarios, horizon | CLOUD-SOURCED (historico de custo ingerido) | /finops/budget-forecast/* | api/v1/finops.py |

| Custo por recurso | routes/_auth/finops/resource-cost/sections/{ResourceCostSearchForm,ResourceCostTrendChart}.tsx, forms/generated/resource-cost-search.* | account, resource search, period | CLOUD-SOURCED (catalogo de recursos vem de CUR com resource id; freshness do CUR) | useResourceCatalog -> /finops-cost-intelligence/resource-catalog; useCurFreshness | schemas/finops_cost_intelligence.py; api/v1/finops_cost_intelligence.py |

| Rightsizing / oportunidades | routes/_auth/finops/rightsizing/sections/*.tsx, routes/_auth/finops/opportunities/{page.tsx,components/OpportunityTransitionDialog.tsx,sections/OpportunityFilterBar.tsx}, forms/generated/{RightsizingFilterBar,opportunity-*}.* | provider, account, service, status, assignee, snooze, dismiss reason | CLOUD-SOURCED (filtros sobre recomendacoes derivadas de custo/pricing) | useOpportunityPage -> /opportunities/* | schemas/opportunity.py; api/v1/opportunities.py |

| Drift / IaC | routes/_auth/finops/drift/components/{AddStackModal,EditStackModal,RemediationDrawer,ScanScheduleModal,UnmanagedImportWizard}.tsx, drift/sections/DriftResourceTable.tsx, routes/_auth/iac-generator.tsx, forms/generated/{add-iac-stack,edit-stack,scan-schedule,unmanaged-import-wizard}.* | account, stack name/arn, cron schedule, resources selecionados | CLOUD-SOURCED (stacks CloudFormation / what-if Azure / resourceDrifts GCP) | useStackDiscovery, useDriftResources -> /drift/* | schemas/drift.py; api/v1/drift.py, iac.py |

| Kubernetes FinOps | pages/finops/kubernetes/{tabs/ConfigTab,tabs/ActionsTab,tabs/RightsizingTab}.tsx, components/{AddonLifecycleSection,ClusterAddonsSection,ClusterPicker,ClusterSelector,AccountSelector}.tsx, components/management/*, components/power-schedules/*, components/k8s-finops/KubeconfigPanel.tsx, components/k8s-governance/{BudgetForm,BudgetDashboard,ClusterSelector}.tsx, forms/generated/{kubernetes-budget,kubeconfig-panel}.* | cluster (descoberta EKS/GKE/AKS), kubeconfig, OpenCost endpoint, budget, power schedule, change request | CLOUD-SOURCED (descoberta de clusters, add-ons EKS) + k8s-sim/OpenCost | useClusterDiscovery, useK8sClusterIntegration -> /finops/kubernetes/* | schemas/k8s_finops.py, k8s_cluster_management.py, k8s_governance_budgets.py, kubeconfig.py; api/v1/k8s_*.py |

| Operacoes / observabilidade | routes/_auth/operations/{alarms,events,logs,metrics,resources,traces}.tsx, components/ops/*, components/ops/database-insights/*, routes/_auth/admin/platform/*.tsx | account, service, metric, time range, log query, instance | CLOUD-SOURCED (alarmes, metricas, eventos, logs, traces, RDS) | useCloudHealth, useCloudMetricQuery, useDatabaseInsights* -> /ops/*, /cloud-metrics/*, /database-insights/* | schemas/operations.py, cloud_health.py, cloud_metrics.py, database_insights.py; api/v1/operations.py, cloud_metrics.py, database_insights.py |

| Seguranca / compliance / custos | routes/_auth/security.tsx, routes/_auth/costs.tsx, pages/compliance/CompliancePage.tsx, components/costs/{CostFilterBar,ExportButton}.tsx | provider, account, severity, period, filtros | CLOUD-SOURCED (findings, Config, custo unificado) | useSecurityFindings, useCostAnalysis -> /security/*, /costs/* | schemas/security.py, compliance.py, costs.py; api/v1/security.py, costs.py |

| Receitas de automacao | routes/_auth/finops/automation-recipes/sections/{Meta,Steps,Trigger}Section.tsx, forms/generated/recipe-* | name, trigger, steps[] | INTERNAL (acoes de escrita fora do escopo de leitura) | /automation-recipes/* | schemas/automation_recipe.py; api/v1/automation_recipes.py |

| Componentes genericos | components/ui/{FormCard,LanguageSelector}.tsx, components/layout/CommandPalette.tsx, components/chat/{ChatInput,ChatSidebar}.tsx, components/dashboard/DashboardProviderSelect.tsx, forms/generated/{confirm-dialog,date-range-picker,model-selector,api-keys,webhooks,SSOAuthFlow}.*, FinOps GreenOps drawer | idioma, busca, mensagem, provider, intervalo de datas | INTERNAL | - | - |



Dependencias de dado dos formularios CLOUD-SOURCED, por leitura: custo (secao 2) alimenta orcamentos, forecast, custo por recurso, rightsizing e oportunidades; as leituras `aws-sso-list-accounts`/`aws-sso-list-roles` alimentam o seletor de contas SSO; `aws-eks-*`, `azure-aks-*` e `gcp-gke-*` alimentam a descoberta de clusters; CloudWatch/Health/Resource Health/Alerts alimentam Operacoes. As lacunas `missing` dessas leituras sao as que bloqueiam o formulario correspondente em HML.

## 6. Decisoes abertas

1. **CUR legado.** `export_format` (`Literal["cur-legacy","focus"]`, default `cur-legacy` em `schemas/cur_ingestion.py`; default `focus` em `cost-source.tsx`) **nao e lido por `backend/app` para escolher o parser**: `_detect_dialect` (`cur_ingestion/parser.py`) decide pelas colunas do arquivo (`focus`, `cur-legacy` ou `cur2`). Nenhum seed no repositorio fixa o formato das contas HML. **Posicao:** nao implementar o legado agora (`closable-from-official-docs, deferred`); configurar as contas HML com `focus` ou `cur2`. Se o usuario quiser o legado, e uma decisao nova.
2. **Superficies sem leitor** (secao 4) permanecem como estao: nao removidas, sem investimento novo.
3. **Recomendacoes de compra (CE)**: saida de modelo da AWS, sem fonte no estate. Opcoes: resposta vazia contract-correta (`partial`) ou `blocked`. Decisao registrada na rodada FEAT-002.
4. **Resource Health / Alerts do Azure**: so a forma e `value: []` sao fechaveis; valores de saude seriam inventados. Decisao na rodada FEAT-003.

## 7. Recomendacoes do lado do CloudPilot (fora de escopo, nada foi alterado la)

* Configurar as contas HML com `export_format` `focus` ou `cur2` e `endpoint_overrides` apontando para os emuladores.
* Alinhar o default de `export_format` entre `schemas/cur_ingestion.py` (`cur-legacy`) e `cost-source.tsx` (`focus`), ou remover o campo, ja que o backend nao o le.
* Tornar o `api-version` da Cost Management Query e das chamadas Resource Health/Alerts configuravel para HML.

## 8. Metodo

Leituras do CloudPilot enumeradas por busca em `backend/app/services` (providers, `cloud_health`, `cloud_obs`, `cur_ingestion`, `azure_ingestion`, `gcp_ingestion`, `k8s_finops`, `database_insights`, `sso`, `ops`, `drift_detector`) e cruzadas com as rotas dos tres emuladores (decoradores `@router`, `_ACTIONS`, caminhos). Correcao medida: o plano dizia que `aws-sim` servia `DescribeTargetGroups`/`DescribeTargetHealth` e `ListAccounts` do SSO; **nao serve** (`elbv2.py`: so `DescribeLoadBalancers` e `DescribeTags`; `sso.py`: so `GetRoleCredentials` e OIDC). `GetDimensionValues` e servido pelo `aws-sim`, mas o CloudPilot so o cita como permissao IAM em `cloud_provisioning.py`, nao o chama.
Limite: a tabela cobre as chamadas encontradas por busca de texto; chamadas montadas dinamicamente podem escapar.
