"""Per-cloud Kubernetes cluster content bundle (consumed by the seeder, the sims and the k8s-sim)."""
from tools.synthetic_clouds.k8s_content.bundle import BUNDLE_SCHEMA_VERSION, build_bundle, write_bundle

__all__ = ["BUNDLE_SCHEMA_VERSION", "build_bundle", "write_bundle"]
