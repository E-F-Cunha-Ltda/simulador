#!/bin/sh
# Runs inside the generator image (sim-generate.service). Generates the due day(s) and
# delivers them to s3mock / the BigQuery emulator / Azurite, then extends the azure-sim
# estate window to today. Both steps always run; the exit status is non-zero if either failed,
# so a bad day shows up as a failed unit instead of a silent gap.
set -u

echo "[generate-day] $(date -Iseconds) tick --deliver"
python -m tools.synthetic_clouds.schedule tick --deliver
tick_rc=$?

echo "[generate-day] $(date -Iseconds) estate refresh"
python /opt/hml-bin/estate_refresh.py
refresh_rc=$?

echo "[generate-day] disk: $(df -h /app/tools/synthetic_clouds/out/daily | tail -n 1)"
echo "[generate-day] tick_rc=${tick_rc} refresh_rc=${refresh_rc}"
if [ "${tick_rc}" -ne 0 ] || [ "${refresh_rc}" -ne 0 ]; then
  exit 1
fi
