#!/bin/sh
# History backfill, run inside the generator image (see scripts/backfill.ps1).
# Usage: backfill-days.sh <from YYYY-MM-DD> <to YYYY-MM-DD>
# Same two steps and the same ledger as generate-day.sh: `schedule tick --date D` generates the day
# (deterministic: seed/profile come from schedule/config.json), `deliver --day D` delivers it with
# the DELIVERY_* endpoints, and the day is recorded in _state/delivered.txt only on success.
# Days are processed oldest first. Retention (config retention_days) prunes generated day directories
# under out/daily that are older than the target day minus the window; it never touches s3mock, Azurite,
# the BigQuery emulator or azure-sim, so delivered data stays in the stores.
# SUBDIR (optional) makes this run use its own scratch root and scheduler state under out/daily/<SUBDIR>, so a second
# run over a disjoint month range can proceed in parallel without sharing state.json or its retention pruning;
# the delivered ledger stays shared. Delivery targets are the same stores.
# REDELIVER=1 delivers days that are already in the ledger again (without a second ledger line); with
# DELIVERY_TARGETS=aws it rewrites only the S3 month-to-date objects. Needed when two runs delivered days of
# the same month out of order: the CUR/FOCUS objects of a month are month-to-date and the last writer wins.
# In a SUBDIR run each day directory is removed after its delivery succeeds (scratch only, never the stores).
# REGENERATE=1 regenerates every day with the current code, even when its directory already exists: an
# artifact rendered by an older build wins over the code otherwise (the day is never regenerated, and the
# delivery refuses such an artifact). A delivery refused by the stale-artifact guard also triggers one
# regeneration of the day before the run gives up on it.
# Aborts before a day when MemAvailable is below FLOOR_KB (default 6 GiB).
set -u
FROM=${1:?from date}
TO=${2:?to date}
FLOOR_KB=${FLOOR_KB:-6291456}
BASE=/app/tools/synthetic_clouds/out/daily
LEDGER="$BASE/_state/delivered.txt"
OUT=$BASE
TICK_ARGS=""
if [ -n "${SUBDIR:-}" ]; then
  OUT="$BASE/$SUBDIR"
  TICK_ARGS="--state $OUT/_state/state.json --out $OUT"
fi
mkdir -p "$BASE/_state" "$OUT/_state"
touch "$LEDGER"
min_kb=999999999
start=$(date +%s)
rc=0
day=$FROM
while [ "$day" \< "$TO" ] || [ "$day" = "$TO" ]; do
  avail=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
  [ "$avail" -lt "$min_kb" ] && min_kb=$avail
  if [ "$avail" -lt "$FLOOR_KB" ]; then
    echo "[backfill] ABORT $day: MemAvailable ${avail} kB below floor ${FLOOR_KB} kB"
    rc=2
    break
  fi
  delivered=0; grep -qx "$day" "$LEDGER" && delivered=1
  if [ "$delivered" = 1 ] && [ "${REDELIVER:-0}" != 1 ]; then
    echo "[backfill] $day already delivered"
  else
    t0=$(date +%s)
    if [ ! -d "$OUT/$day" ] || [ "${REGENERATE:-0}" = 1 ]; then
      [ "${REGENERATE:-0}" = 1 ] && rm -rf "${OUT:?}/$day"
      python -m tools.synthetic_clouds.schedule tick $TICK_ARGS --date "$day" --force || { echo "[backfill] FAIL generate $day"; rc=1; break; }
    fi
    t1=$(date +%s)
    if ! python -m tools.synthetic_clouds.deliver --day "$day" --out "$OUT"; then
      # The artifact on disk may predate the current renderer: the delivery refuses a
      # stale GCP export (deliver/core.py). A failure can also be the transport (the
      # emulator stops answering). Either way, regenerate the day with the current code
      # and deliver it once more before giving up on the day.
      echo "[backfill] $day delivery failed (stale artifact or transport error): regenerating the day with the current code and delivering it once more"
      rm -rf "${OUT:?}/$day"
      python -m tools.synthetic_clouds.schedule tick $TICK_ARGS --date "$day" --force || { echo "[backfill] FAIL regenerate $day"; rc=1; break; }
      t1=$(date +%s)
      if ! python -m tools.synthetic_clouds.deliver --day "$day" --out "$OUT"; then
        echo "[backfill] FAIL deliver $day"; rc=1; break
      fi
    fi
    [ "$delivered" = 1 ] || echo "$day" >>"$LEDGER"
    [ -n "${SUBDIR:-}" ] && rm -rf "${OUT:?}/$day"
    t2=$(date +%s)
    echo "[backfill] $day gen=$((t1-t0))s deliver=$((t2-t1))s memavail_kb=${avail} $(df -k "$OUT" | awk 'NR==2 {print "out_free_kb=" $4}')"
  fi
  day=$(date -u -d "$day + 1 day" +%F)
done
echo "[backfill] done rc=${rc} elapsed=$(( $(date +%s) - start ))s min_memavail_kb=${min_kb}"
exit $rc