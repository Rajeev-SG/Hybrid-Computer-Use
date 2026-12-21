#!/bin/bash
# Lane 9: run the six frozen real-runtime tasks on k desktop containers at once, one container per slot.
# usage: scale.sh <slots> <replay|claude> <reps>
#
# Environment (defaults are the mac-m5 arm64 shape):
#   MACHINE     label for the results and run_real.py (default mac-m5)
#   IMAGE       desktop image (default hcu-real-desktop:arm64)
#   DESK_CPUS   --cpus per container (default 3)
#   DESK_MEM    --memory per container (default 4g)
#   DOCKER_HOST, PATH: set these to reach a Docker other than the local one
#   RUN_TAG     suffix for the results directory, so repeated batches do not share one
#   SLOT_LOCK_PREFIX  slot lock file prefix (default /tmp/hcu-slot); use another prefix when two arms
#                     run on the same machine at once
#
# Each slot runs run_real.py against its own container under /tmp/hcu-slot-<i>.lock (lockf where it
# exists, bench/lanes/lane9/shlock-run.sh where it does not). The batch wall time, container start-up
# and desktop readiness excluded, is written to <out>/batch.txt.
set -euo pipefail
k="$1"; mode="$2"; reps="$3"
MACHINE="${MACHINE:-mac-m5}"
IMAGE="${IMAGE:-hcu-real-desktop:arm64}"
DESK_CPUS="${DESK_CPUS:-3}"
DESK_MEM="${DESK_MEM:-4g}"
repo="$(cd "$(dirname "$0")/../../.." && pwd)"
base="$repo/bench/lanes/lane9/results"
[ "$MACHINE" = "mac-m5" ] || base="$base/$MACHINE"
out="$base/$mode-k$k-reps$reps${RUN_TAG:+-$RUN_TAG}"
mkdir -p "$out"
cd "$repo"
if [ -x /usr/bin/lockf ]; then
  LOCK=(lockf -k)
else
  LOCK=("$repo/bench/lanes/lane9/shlock-run.sh")
fi
for i in $(seq 1 "$k"); do
  docker rm -f "hcu-lane9-s$i" >/dev/null 2>&1 || true
  docker run -d --name "hcu-lane9-s$i" --shm-size=1g --memory="$DESK_MEM" --cpus="$DESK_CPUS" "$IMAGE" >/dev/null
done
# A freshly started desktop can refuse the first captures while XFCE settles (the run_real warm-up is
# only three tries), so each slot starts its desktop and takes captures until one returns, before timing.
for i in $(seq 1 "$k"); do
  name="hcu-lane9-s$i"
  docker exec -u agent -e HOME=/home/agent "$name" /usr/local/bin/start_desktop.sh >/dev/null 2>&1 || true
  ready=0; t0=$(date +%s)
  while [ $(( $(date +%s) - t0 )) -lt 120 ]; do
    ready=$((ready + 1))
    if docker exec -u agent -e HOME=/home/agent "$name" bash -c "source /tmp/session.env; computer-use call GUI --args '{\"actions\":[{\"type\":\"screenshot\"}]}'" 2>/dev/null | grep -q screenshot_returned; then
      echo "$name ready_after_calls=$ready elapsed_s=$(( $(date +%s) - t0 ))" >> "$out/warmup.txt"
      continue 2
    fi
  done
  echo "$name never became ready within 120s" >&2; exit 1
done
start=$(date +%s)
pids=()
for i in $(seq 1 "$k"); do
  "${LOCK[@]}" "${SLOT_LOCK_PREFIX:-/tmp/hcu-slot}-$i.lock" uv run python bench/realrun/run_real.py --model "$mode" --reps "$reps" \
    --container "hcu-lane9-s$i" --machine "$MACHINE" --out "$out/slot$i" > "$out/slot$i.log" 2>&1 &
  pids+=($!)
done
rc=0
for p in "${pids[@]}"; do wait "$p" || rc=1; done
end=$(date +%s)
echo "machine=$MACHINE slots=$k mode=$mode reps=$reps cpus=$DESK_CPUS mem=$DESK_MEM wall_s=$((end - start)) exit=$rc" > "$out/batch.txt"
for i in $(seq 1 "$k"); do docker rm -f "hcu-lane9-s$i" >/dev/null 2>&1 || true; done
cat "$out/batch.txt"
