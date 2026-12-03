#!/bin/sh
# Runs inside the generator image (sim-generate.service). Generates the due day(s), delivers them
# to s3mock / the BigQuery emulator / Azurite, then extends the azure-sim estate window to today.
# Every step always runs; the exit status is non-zero if any failed, so a bad day shows up as a
# failed unit instead of a silent gap.
#
# Delivery is NOT `tick --deliver`: that path calls deliver_day() with its localhost defaults and
# ignores DELIVERY_* (measured on vps-02, 2026-12-03: "Connection refused" on localhost:9090/9050/
# 8080). `python -m tools.synthetic_clouds.deliver` is the entry point that reads DELIVERY_*.
# Each generated day not yet in _state/delivered.txt is delivered and recorded on success, so a
# failed delivery is retried by the next run and a backfill delivers every day it produced.
set -u
OUT=/app/tools/synthetic_clouds/out/daily
LEDGER="$OUT/_state/delivered.txt"
mkdir -p "$OUT/_state"
touch "$LEDGER"
echo "[generate-day] $(date -Iseconds) tick"
python -m tools.synthetic_clouds.schedule tick
tick_rc=$?
deliver_rc=0
for dir in $(find "$OUT" -mindepth 1 -maxdepth 1 -type d -name '20[0-9][0-9]-[0-9][0-9]-[0-9][0-9]' | sort); do
  day=$(basename "$dir")
  grep -qx "$day" "$LEDGER" && continue
  echo "[generate-day] $(date -Iseconds) deliver $day"
  if python -m tools.synthetic_clouds.deliver --day "$day"; then
    echo "$day" >>"$LEDGER"
  else
    deliver_rc=1
  fi
done
echo "[generate-day] $(date -Iseconds) estate refresh"
python /opt/hml-bin/estate_refresh.py
refresh_rc=$?
echo "[generate-day] disk: $(df -h "$OUT" | tail -n 1)"
echo "[generate-day] tick_rc=${tick_rc} deliver_rc=${deliver_rc} refresh_rc=${refresh_rc}"
if [ "${tick_rc}" -ne 0 ] || [ "${deliver_rc}" -ne 0 ] || [ "${refresh_rc}" -ne 0 ]; then
  exit 1
fi
