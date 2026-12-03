#!/bin/sh
# One-shot render (sim-render.service). Replaces the `docker cp` of gcp-up.ps1 / aws-up.ps1:
# the generator writes straight into the named volume, which the consumers mount read-only
# (sim-gcp at /fixtures, sim-gcp-provision at /provision, sim-aws at /render).
#
# The volume is mounted INSIDE /app/tools/synthetic_clouds/out because the generator refuses to
# write anywhere else (NFR-4/NFR-5 write boundary). Both renders go to scratch dirs first and
# are swapped in only when both succeeded, so a failed render never leaves a half tree.
set -eu
OUT=/app/tools/synthetic_clouds/out/render
cd "$OUT"
rm -rf .run-gcp .run-aws
python -m tools.synthetic_clouds --seed "${SEED}" --profile "${GCP_PROFILE}" \
  --emit gcp_bigquery_topology,gcp_rest_fixtures --out "$OUT/.run-gcp"
python -m tools.synthetic_clouds --seed "${SEED}" --profile "${AWS_PROFILE}" \
  --emit focus_aws --out "$OUT/.run-aws"
rm -rf gcp_bigquery_topology gcp_rest_fixtures aws_focus
mv .run-gcp/*/render/gcp_bigquery_topology .run-gcp/*/render/gcp_rest_fixtures .
mv .run-aws/*/render/aws_focus .
rm -rf .run-gcp .run-aws
ls -1
