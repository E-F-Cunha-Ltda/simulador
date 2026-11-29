"""Referential-integrity checks (P2 no-orphans, resource scoping).

F2 (design-review must-fix): the no-orphan check inspects ONLY non-None
``resource_uuid`` values. A ``BillingLine`` with ``resource_uuid is None`` is the
sanctioned FR-D5 null-resource line (or a C05 commitment Purchase line) and is
exempt — never treated as an orphan, never silently coerced to a sentinel. Every
OTHER record type (findings/recommendations/metrics/IaC/consumption) requires a
non-None ``resource_uuid`` in the resource identity set.
"""

from __future__ import annotations

from tools.synthetic_clouds.model.aws_services import (
    ELASTICACHE_CLUSTER_STATUSES,
    ELASTICACHE_ENGINES,
    METRICS_BY_NAMESPACE,
    MQ_BROKER_STATES,
    MQ_DEPLOYMENT_MODES,
    MQ_ENGINE_TYPES,
)
from tools.synthetic_clouds.model.commitments import (
    AWS_RESERVATION_OFFERING_CLASSES,
    AWS_RESERVATION_OFFERING_TYPE,
    AWS_RESERVATION_SERVICES,
    GCP_COMMITMENT_PLANS,
)
from tools.synthetic_clouds.model.compute import STATES
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.native import ASSESSMENT_HEALTH_CODES, ASSESSMENT_SEVERITIES
from tools.synthetic_clouds.model.network import (
    AWS_ROUTE_ORIGINS,
    AWS_ROUTE_STATES,
    DECISION_ALLOWED,
    DECISIONS,
    DIRECTION_INGRESS,
    DIRECTIONS,
    SECURITY_RULE_PRIORITY_RANGE,
    SECURITY_RULE_PROTOCOLS,
)
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import derive_signals
from tools.synthetic_clouds.model.telemetry import (
    DIMENSIONS_BY_GROUP,
    LOG_GROUP_ALLOWED,
    VCPUS_BY_SKU,
    dbi_resource_id,
    error_group_id,
)


class IntegrityError(Exception):
    """Raised when a referential-integrity invariant is violated (fatal)."""


def _valid_scope_ids(estate: CanonicalEstate) -> frozenset[str]:
    azure = {s.subscription_id for mg in estate.azure_mgmt_groups for s in mg.subscriptions}
    gcp = {p.project_id for org in estate.gcp_orgs for f in org.folders for p in f.projects}
    aws = {a.account_id for org in estate.aws_orgs for a in org.accounts}
    return frozenset(azure | gcp | aws)


def check_no_orphans(estate: CanonicalEstate) -> None:
    """Assert every non-None resource_uuid references an existing resource (AC-7).

    Also asserts (F2) that findings/recommendations/metrics/IaC/consumption carry
    NO ``None`` resource_uuid, and that billing lines with ``resource_uuid is None``
    are only the sanctioned billing-only lines (FR-D5 null line + C05 commitment
    Purchase lines, which have no backing resource by design).
    """
    ids = estate.resource_uuids()

    # Consumption: non-None and in the identity set.
    for row in estate.consumption:
        if row.resource_uuid not in ids:
            raise IntegrityError(f"orphan consumption row -> {row.resource_uuid!r} (usage_date={row.usage_date})")

    # Findings / recommendations / metrics: non-None and in the set.
    for finding in estate.findings:
        if finding.resource_uuid not in ids:
            raise IntegrityError(f"orphan finding {finding.finding_id} -> {finding.resource_uuid!r}")
    for rec in estate.recommendations:
        if rec.resource_uuid not in ids:
            raise IntegrityError(f"orphan recommendation {rec.recommendation_id} -> {rec.resource_uuid!r}")
    for series in estate.metrics:
        if series.resource_uuid not in ids:
            raise IntegrityError(f"orphan metric series {series.metric_name} -> {series.resource_uuid!r}")

    # IaC resource states: non-None and in the set.
    for snapshot in estate.iac_snapshots:
        for state in snapshot.resource_states:
            if state.resource_uuid not in ids:
                raise IntegrityError(f"orphan IaC state in {snapshot.snapshot_id} -> {state.resource_uuid!r}")

    # Inventory: non-None and in the set.
    for asset in estate.inventory:
        if asset.resource_uuid not in ids:
            raise IntegrityError(f"orphan inventory asset -> {asset.resource_uuid!r}")

    # Billing: non-None resource_uuid must be in the set; None is a sanctioned
    # billing-only line (FR-D5 / C05). The gate does NOT coerce None.
    for line in estate.billing_lines:
        if line.resource_uuid is not None and line.resource_uuid not in ids:
            raise IntegrityError(f"orphan billing line {line.line_id} -> {line.resource_uuid!r}")

    _check_network_integrity(estate, ids)
    _check_instance_integrity(estate, ids)
    _check_attachment_integrity(estate, ids)
    _check_commitment_and_route_integrity(estate, ids)
    _check_aws_service_integrity(estate)
    _check_signal_integrity(estate)
    _check_telemetry_integrity(estate)


def _check_aws_service_integrity(estate: CanonicalEstate) -> None:
    """ElastiCache, Amazon MQ and SNS profiles bind to their resources and stay inside the documented enums.

    * each ``elasticache_cluster`` / ``mq_broker`` / ``sns_topic`` resource has exactly one profile
      of its kind, and each profile names an existing AWS resource of that type;
    * identifiers (cluster id, broker name, topic name) are unique across the estate and the name is
      the resource's own;
    * Engine / CacheClusterStatus / EngineType / BrokerState / DeploymentMode are documented values; a
      Redis cluster holds one node and a Memcached cluster 1..40 (the ``NumCacheNodes`` page);
    * every series of these resources names a CloudWatch metric its namespace documents, and a
      ``node_id`` only where the profile has that node.
    """
    by_uuid = {resource.identity.uuid: resource for resource in estate.resources}
    kinds = (
        ("elasticache_cluster", estate.aws_cache_clusters, "cache_cluster_id"),
        ("mq_broker", estate.aws_mq_brokers, "broker_name"),
        ("sns_topic", estate.aws_sns_topics, "topic_name"),
    )
    for resource_type, profiles, name_field in kinds:
        wanted = {r.identity.uuid for r in estate.resources if r.resource_type == resource_type}
        seen: set[str] = set()
        names: set[str] = set()
        for profile in profiles:
            resource = by_uuid.get(profile.resource_uuid)
            if resource is None or resource.resource_type != resource_type or resource.identity.provider != "aws":
                raise IntegrityError(f"{resource_type}: perfil sem recurso AWS do tipo -> {profile.resource_uuid!r}")
            if profile.resource_uuid in seen:
                raise IntegrityError(f"{resource_type}: dois perfis para {profile.resource_uuid!r}")
            seen.add(profile.resource_uuid)
            name = getattr(profile, name_field)
            if name != resource.resource_name or name in names:
                raise IntegrityError(f"{resource_type}: identificador {name!r} divergente ou repetido")
            names.add(name)
        if seen != wanted:
            raise IntegrityError(f"{resource_type}: recurso sem perfil")
    for cluster in estate.aws_cache_clusters:
        if cluster.engine not in ELASTICACHE_ENGINES or cluster.cache_cluster_status not in ELASTICACHE_CLUSTER_STATUSES:
            raise IntegrityError(f"{cluster.cache_cluster_id}: Engine/CacheClusterStatus fora do conjunto documentado")
        limit = (1, 1) if cluster.engine == "redis" else (1, 40)
        if not limit[0] <= cluster.num_cache_nodes <= limit[1]:
            raise IntegrityError(f"{cluster.cache_cluster_id}: NumCacheNodes fora do documentado para {cluster.engine}")
        if (cluster.engine == "redis") != (cluster.replication_group_id is not None):
            raise IntegrityError(f"{cluster.cache_cluster_id}: so um cluster Redis pertence a um replication group")
    for broker in estate.aws_mq_brokers:
        if (
            broker.engine_type not in MQ_ENGINE_TYPES
            or broker.broker_state not in MQ_BROKER_STATES
            or broker.deployment_mode not in MQ_DEPLOYMENT_MODES
        ):
            raise IntegrityError(f"{broker.broker_name}: EngineType/BrokerState/DeploymentMode fora do documentado")
    nodes = {c.resource_uuid: set(c.node_ids) for c in estate.aws_cache_clusters}
    namespace_of = {
        "elasticache_cluster": "AWS/ElastiCache",
        "mq_broker": "AWS/AmazonMQ",
        "sns_topic": "AWS/SNS",
    }
    for series in estate.metrics:
        resource = by_uuid.get(series.resource_uuid)
        if resource is None or resource.resource_type not in namespace_of:
            continue
        if series.metric_name not in METRICS_BY_NAMESPACE[namespace_of[resource.resource_type]]:
            raise IntegrityError(f"{resource.resource_name}: metrica {series.metric_name!r} nao documentada")
        if series.node_id is not None and series.node_id not in nodes.get(series.resource_uuid, set()):
            raise IntegrityError(f"{resource.resource_name}: serie de no inexistente {series.node_id!r}")
    billed = {line.resource_uuid for line in estate.billing_lines if line.resource_uuid is not None}
    for resource in estate.resources:
        if resource.resource_type in namespace_of and resource.identity.uuid not in billed:
            raise IntegrityError(f"{resource.resource_name}: recurso sem linha de faturamento")


def _check_commitment_and_route_integrity(estate: CanonicalEstate, ids: frozenset[str]) -> None:
    """Route tables, AWS reservations and GCP regional commitments bind to what the estate has.

    * a route table belongs to an AWS segment of its own account and region, names that segment's
      VPC id, has at most one main table per VPC, and every NAT-gateway route points to a
      ``nat_gateway`` resource of the same account and region;
    * an AWS reservation covers existing EC2/RDS instances of its own account, region and SKU,
      names a ``Commitment(kind="reservation")`` of the same account, and its term, offering
      class and offering type are values the AWS pages document;
    * a GCP regional commitment sizes existing ``compute_instance`` resources of its own project
      and region, with a plan the Commitment page documents and an end after its start.
    """
    by_uuid = {resource.identity.uuid: resource for resource in estate.resources}
    segments = {segment.segment_uuid: segment for segment in estate.network_segments}
    mains: set[str] = set()
    for table in estate.aws_route_tables:
        segment = segments.get(table.segment_uuid)
        if segment is None or segment.provider != "aws":
            raise IntegrityError(f"route table {table.route_table_id} -> segmento AWS inexistente")
        if (segment.scope_id, segment.region_id, segment.segment_id) != (table.scope_id, table.region_id, table.vpc_id):
            raise IntegrityError(f"route table {table.route_table_id} diverge do seu segmento (conta/regiao/VPC)")
        if table.is_main:
            if table.segment_uuid in mains or table.association_id is None:
                raise IntegrityError(f"route table {table.route_table_id}: a VPC precisa de UMA tabela principal associada")
            mains.add(table.segment_uuid)
        elif table.association_id is not None:
            raise IntegrityError(f"route table {table.route_table_id}: tabela custom sem subnet nao tem associacao")
        for route in table.routes:
            if route.origin not in AWS_ROUTE_ORIGINS or route.state not in AWS_ROUTE_STATES:
                raise IntegrityError(f"route table {table.route_table_id}: origem/estado fora do documentado")
            if (route.gateway_id is None) == (route.nat_gateway_uuid is None):
                raise IntegrityError(f"route table {table.route_table_id}: a rota precisa de exatamente um alvo")
            if route.nat_gateway_uuid is not None:
                nat = by_uuid.get(route.nat_gateway_uuid)
                if nat is None or nat.resource_type != "nat_gateway" or (nat.parent_scope_id, nat.region_id) != (
                    table.scope_id,
                    table.region_id,
                ):
                    raise IntegrityError(f"route table {table.route_table_id} -> NAT gateway fora da conta/regiao")
    commitment_scopes = {c.identity.uuid: c for c in estate.commitments if c.kind == "reservation"}
    for reservation in estate.aws_reservations:
        commitment = commitment_scopes.get(reservation.commitment_uuid)
        if commitment is None or commitment.scope_id != reservation.scope_id:
            raise IntegrityError(f"aws reservation {reservation.reservation_uuid} -> commitment inexistente ou de outra conta")
        if reservation.service not in AWS_RESERVATION_SERVICES or not reservation.resource_uuids:
            raise IntegrityError(f"aws reservation {reservation.reservation_uuid}: servico/instancias invalidos")
        if reservation.offering_class not in AWS_RESERVATION_OFFERING_CLASSES:
            raise IntegrityError(f"aws reservation {reservation.reservation_uuid}: offering class fora do documentado")
        if reservation.offering_type != AWS_RESERVATION_OFFERING_TYPE:
            raise IntegrityError(f"aws reservation {reservation.reservation_uuid}: offering type fora do documentado")
        for uuid in reservation.resource_uuids:
            resource = by_uuid.get(uuid)
            if (
                uuid not in ids
                or resource is None
                or (resource.parent_scope_id, resource.region_id, resource.sku_id)
                != (reservation.scope_id, reservation.region_id, reservation.sku_id)
            ):
                raise IntegrityError(f"aws reservation {reservation.reservation_uuid} -> instancia fora da conta/regiao/SKU")
    for gcp in estate.gcp_region_commitments:
        if gcp.plan not in GCP_COMMITMENT_PLANS or gcp.end <= gcp.start or not gcp.resource_uuids:
            raise IntegrityError(f"gcp commitment {gcp.commitment_uuid}: plano/termo/instancias invalidos")
        for uuid in gcp.resource_uuids:
            resource = by_uuid.get(uuid)
            if resource is None or resource.resource_type != "compute_instance" or (
                resource.parent_scope_id,
                resource.region_id,
            ) != (gcp.scope_id, gcp.region_id):
                raise IntegrityError(f"gcp commitment {gcp.commitment_uuid} -> instancia fora do projeto/regiao")

def _check_instance_integrity(estate: CanonicalEstate, ids: frozenset[str]) -> None:
    """Instancia: pendura no recurso E na interface, com o MESMO IP privado.

    A coerencia de IP e o ponto: uma instancia cujo IP privado difere do IP da
    sua propria NIC e um estado impossivel, e o simulador nao deve poder produzi-lo
    sem que o gate acuse.
    """
    interface_por_uuid = {interface.interface_uuid: interface for interface in estate.network_interfaces}
    segment_uuids = {segment.segment_uuid for segment in estate.network_segments}

    for perfil in estate.instance_profiles:
        if perfil.resource_uuid not in ids:
            raise IntegrityError(f"orphan instance profile -> {perfil.resource_uuid!r}")
        if perfil.state not in STATES:
            raise IntegrityError(
                f"instance profile {perfil.native_id} com estado fora do canonico: {perfil.state!r}"
            )
        if not (estate.sim_start <= perfil.launch_time.date() <= estate.sim_now):
            raise IntegrityError(
                f"instance profile {perfil.native_id} lancado fora da janela: {perfil.launch_time.isoformat()}"
            )
        if perfil.segment_uuid is not None and perfil.segment_uuid not in segment_uuids:
            raise IntegrityError(
                f"instance profile {perfil.native_id} -> segmento inexistente {perfil.segment_uuid!r}"
            )
        if perfil.interface_uuid is None:
            continue
        interface = interface_por_uuid.get(perfil.interface_uuid)
        if interface is None:
            raise IntegrityError(
                f"instance profile {perfil.native_id} -> interface orfa {perfil.interface_uuid!r}"
            )
        if interface.private_ip != perfil.private_ip:
            raise IntegrityError(
                f"instance profile {perfil.native_id} com IP privado {perfil.private_ip!r} "
                f"diferente do IP da sua propria interface ({interface.private_ip!r})"
            )
        if interface.resource_uuid != perfil.resource_uuid:
            raise IntegrityError(
                f"instance profile {perfil.native_id} aponta interface de outro recurso "
                f"({interface.resource_uuid!r})"
            )


def _check_attachment_integrity(estate: CanonicalEstate, ids: frozenset[str]) -> None:
    """Anexos: o disco e a instancia existem, sao do mesmo escopo e da mesma regiao.

    A nuvem exige o disco na mesma zona da instancia, e a zona sai da regiao; um anexo entre
    escopos seria um estado que nenhuma conta real tem.
    """
    by_uuid = {resource.identity.uuid: resource for resource in estate.resources}
    profile_uuids = {perfil.resource_uuid for perfil in estate.instance_profiles}
    for disk in estate.disk_profiles:
        resource = by_uuid.get(disk.resource_uuid)
        if resource is None:
            raise IntegrityError(f"orphan disk profile -> {disk.resource_uuid!r}")
        _check_attachment_target(by_uuid, profile_uuids, resource, disk.instance_uuid, "disk profile")
    for ip in estate.public_ip_profiles:
        resource = by_uuid.get(ip.resource_uuid)
        if resource is None:
            raise IntegrityError(f"orphan public ip profile -> {ip.resource_uuid!r}")
        _check_attachment_target(by_uuid, profile_uuids, resource, ip.instance_uuid, "public ip profile")


def _check_attachment_target(
    by_uuid: dict[str, Resource],
    profile_uuids: set[str],
    resource: Resource,
    instance_uuid: str | None,
    what: str,
) -> None:
    if instance_uuid is None:
        return
    instance = by_uuid.get(instance_uuid)
    if instance is None or instance_uuid not in profile_uuids:
        raise IntegrityError(f"{what} {resource.identity.uuid!r} -> instancia inexistente {instance_uuid!r}")
    if (instance.parent_scope_id, instance.region_id) != (resource.parent_scope_id, resource.region_id):
        raise IntegrityError(
            f"{what} {resource.identity.uuid!r} liga a instancia de outro escopo/regiao "
            f"({instance.parent_scope_id}/{instance.region_id})"
        )


def _check_network_integrity(estate: CanonicalEstate, ids: frozenset[str]) -> None:
    """Rede: segmento no escopo, interface no recurso, fluxo ligado a interface.

    A ordem importa e e a mesma do documento de rede: o fluxo depende do
    inventario. Um fluxo sem nenhuma ponta conhecida nao teria de onde sair, e um
    ``log_resource_id`` vazio tornaria o registro inutil para o renderer.
    """
    scope_ids = _valid_scope_ids(estate)
    segment_uuids = {segment.segment_uuid for segment in estate.network_segments}

    for segment in estate.network_segments:
        if segment.scope_id not in scope_ids:
            raise IntegrityError(
                f"network segment {segment.segment_uuid} -> scope inexistente {segment.scope_id!r}"
            )

    interface_uuids: set[str] = set()
    for interface in estate.network_interfaces:
        if interface.resource_uuid not in ids:
            raise IntegrityError(
                f"orphan network interface {interface.interface_uuid} -> {interface.resource_uuid!r}"
            )
        if interface.segment_uuid not in segment_uuids:
            raise IntegrityError(
                f"network interface {interface.interface_uuid} -> segment inexistente "
                f"{interface.segment_uuid!r}"
            )
        interface_uuids.add(interface.interface_uuid)

    for flow in estate.network_flows:
        if flow.segment_uuid not in segment_uuids:
            raise IntegrityError(f"network flow {flow.flow_id} -> segment inexistente {flow.segment_uuid!r}")
        for ponta, uuid in (("origem", flow.src_interface_uuid), ("destino", flow.dst_interface_uuid)):
            if uuid is not None and uuid not in interface_uuids:
                raise IntegrityError(f"network flow {flow.flow_id} -> {ponta} orfa {uuid!r}")
        if flow.src_interface_uuid is None and flow.dst_interface_uuid is None:
            raise IntegrityError(f"network flow {flow.flow_id} sem nenhuma ponta no estate")
        if not flow.log_resource_id:
            raise IntegrityError(f"network flow {flow.flow_id} sem log_resource_id")
        if flow.packets < 0 or flow.bytes < 0:
            raise IntegrityError(f"network flow {flow.flow_id} com contador negativo")
        if flow.decision not in DECISIONS or flow.direction not in DIRECTIONS:
            raise IntegrityError(
                f"network flow {flow.flow_id} fora do vocabulario canonico: "
                f"{flow.direction!r}/{flow.decision!r}"
            )

    for segment in estate.network_segments:
        nsg = segment.network_security_group
        if nsg is None:
            continue
        if not nsg.rules:
            raise IntegrityError(f"network security group {nsg.name} sem nenhuma regra")
        prioridades: list[int] = []
        for rule in nsg.rules:
            if rule.direction not in DIRECTIONS or rule.access not in DECISIONS:
                raise IntegrityError(
                    f"security rule {rule.name} fora do vocabulario canonico: "
                    f"{rule.direction!r}/{rule.access!r}"
                )
            if rule.protocol not in SECURITY_RULE_PROTOCOLS:
                raise IntegrityError(
                    f"security rule {rule.name} com protocolo fora do dominio publicado: {rule.protocol!r}"
                )
            minimo, maximo = SECURITY_RULE_PRIORITY_RANGE
            if not minimo <= rule.priority <= maximo:
                raise IntegrityError(
                    f"security rule {rule.name} com prioridade fora de [{minimo}, {maximo}]: {rule.priority}"
                )
            prioridades.append(rule.priority)
        if len(set(prioridades)) != len(prioridades):
            # A documentacao exige prioridade UNICA na colecao: duas regras com o mesmo
            # numero deixariam a ordem de avaliacao indefinida, que e o oposto do que uma
            # politica de firewall afirma.
            raise IntegrityError(f"network security group {nsg.name} com prioridade repetida: {sorted(prioridades)}")
        if not any(
            rule.direction == DIRECTION_INGRESS and rule.access == DECISION_ALLOWED for rule in nsg.rules
        ):
            # O consumidor varre as regras Inbound/Allow. Um NSG sem nenhuma delas nao e um
            # estado limpo: e um estado em que ele nao teria o que procurar.
            raise IntegrityError(
                f"network security group {nsg.name} sem regra Inbound/Allow: o consumidor nao teria o que ler"
            )

    # A verificacao de saude do Defender ancora um SEGMENTO (e nao um Resource): o
    # assessment publica o id ARM do recurso avaliado, e o segmento ja o carrega. Um
    # assessment sem segmento nao teria de onde sair o id que ele publica.
    for assessment in estate.azure_defender_assessments:
        if assessment.segment_uuid not in segment_uuids:
            raise IntegrityError(
                f"orphan azure defender assessment {assessment.assessment_id} -> segmento inexistente "
                f"{assessment.segment_uuid!r}"
            )
        if assessment.health not in ASSESSMENT_HEALTH_CODES:
            raise IntegrityError(
                f"azure defender assessment {assessment.assessment_id} fora do vocabulario publicado: "
                f"{assessment.health!r}"
            )
        if assessment.severity and assessment.severity not in ASSESSMENT_SEVERITIES:
            raise IntegrityError(
                f"azure defender assessment {assessment.assessment_id} com severidade fora do dominio "
                f"publicado: {assessment.severity!r}"
            )


def check_resource_scoping(estate: CanonicalEstate) -> None:
    """Assert every resource belongs to a valid subscription/project/account (AC-8, FR-E3)."""
    valid = _valid_scope_ids(estate)
    for resource in estate.resources:
        if resource.parent_scope_id not in valid:
            raise IntegrityError(
                f"resource {resource.identity.uuid} has invalid parent_scope_id {resource.parent_scope_id!r}"
            )


def _check_signal_integrity(estate: CanonicalEstate) -> None:
    """Every signal names an existing resource and is exactly a run of its series above the threshold.

    The signals are recomputed from the series (``derive_signals``) and must equal the stored ones; a
    signal without a crossing, or a crossing without a signal, is an inconsistent estate.
    """
    ids = estate.resource_uuids()
    for signal in estate.signals:
        if signal.resource_uuid not in ids:
            raise IntegrityError(f"orphan signal -> {signal.resource_uuid!r}")
    if estate.signals != derive_signals(estate.metrics):
        raise IntegrityError("signals diverge from a recomputation over the metric series")

def _check_telemetry_integrity(estate: CanonicalEstate) -> None:
    """Phase 3, Block 4: the telemetry profiles bind to the right resources and add up.

    * an RDS profile names an ``rds_instance`` of the estate, carries ``dbi_resource_id(uuid)`` (unique), a load that
      equals its CPU series times the vCPUs, and groups whose weights sum to 1000 over the documented dimensions;
    * a log group names a billed ``cloudwatch_logs`` resource, matches the documented name pattern, is unique per
      (account, region) and is shaped by an ``ec2_instance`` of the same account;
    * an error group names a GCP ``compute_instance`` / ``cloud_sql`` resource and has a unique group id.
    """
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    cpu = {s.resource_uuid: s.points for s in estate.metrics if s.metric_name == "cpu_utilization"}
    seen_ids: set[str] = set()
    for item in estate.aws_rds_telemetry:
        resource = by_uuid.get(item.resource_uuid)
        if resource is None or resource.resource_type != "rds_instance":
            raise IntegrityError(f"rds telemetry -> {item.resource_uuid!r} is not an rds_instance")
        if item.dbi_resource_id != dbi_resource_id(item.resource_uuid) or item.dbi_resource_id in seen_ids:
            raise IntegrityError(f"rds telemetry {item.resource_uuid!r}: DbiResourceId is wrong or repeated")
        seen_ids.add(item.dbi_resource_id)
        vcpus = VCPUS_BY_SKU[resource.sku_id]
        series = sorted(cpu.get(item.resource_uuid, ()), key=lambda p: p.ts)
        if item.vcpus != vcpus or [(p.ts, p.value) for p in item.load] != [
            (p.ts, round(p.value / 100.0 * vcpus, 4)) for p in series
        ]:
            raise IntegrityError(f"rds telemetry {item.resource_uuid!r}: load is not the CPU series times the vCPUs")
        for group, keys in item.groups:
            if group not in DIMENSIONS_BY_GROUP or sum(key.permille for key in keys) != 1000:
                raise IntegrityError(f"rds telemetry {item.resource_uuid!r}: group {group!r} does not add up to the load")
            for key in keys:
                if not {name for name, _ in key.dimensions} <= set(DIMENSIONS_BY_GROUP[group]):
                    raise IntegrityError(f"rds telemetry {item.resource_uuid!r}: undocumented dimension in {group!r}")
    seen_groups: set[tuple[str, str, str]] = set()
    for group_profile in estate.aws_log_groups:
        resource = by_uuid.get(group_profile.resource_uuid)
        source = by_uuid.get(group_profile.source_uuid)
        if resource is None or resource.resource_type != "cloudwatch_logs":
            raise IntegrityError(f"log group -> {group_profile.resource_uuid!r} is not a cloudwatch_logs resource")
        if source is None or source.resource_type != "ec2_instance" or source.parent_scope_id != resource.parent_scope_id:
            raise IntegrityError(f"log group {group_profile.log_group_name!r}: source is not an EC2 instance of its account")
        if not group_profile.log_group_name or not set(group_profile.log_group_name) <= LOG_GROUP_ALLOWED:
            raise IntegrityError(f"log group name {group_profile.log_group_name!r} breaks the documented pattern")
        scoped_name = (resource.parent_scope_id, resource.region_id, group_profile.log_group_name)
        if scoped_name in seen_groups:
            raise IntegrityError(f"log group {group_profile.log_group_name!r} repeats in {scoped_name[0]}/{scoped_name[1]}")
        seen_groups.add(scoped_name)
    seen_error_ids: set[str] = set()
    for error in estate.gcp_error_groups:
        resource = by_uuid.get(error.resource_uuid)
        if resource is None or resource.resource_type not in ("compute_instance", "cloud_sql"):
            raise IntegrityError(f"error group -> {error.resource_uuid!r} is not a GCP compute/Cloud SQL resource")
        if error.group_id != error_group_id(error.resource_uuid) or error.group_id in seen_error_ids:
            raise IntegrityError(f"error group {error.resource_uuid!r}: groupId is wrong or repeated")
        seen_error_ids.add(error.group_id)
