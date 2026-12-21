#!/bin/bash
# Lane 9: run the six frozen real-runtime tasks on k desktop containers at once, one container per slot.
# usage: scale.sh <slots> <replay|claude> <reps>
# Each slot runs run_real.py against its own container under /tmp/hcu-slot-<i>.lock. The batch wall
# time (container start-up included) is written to results/<mode>-k<slots>/batch.txt.
set -euo pipefail
k="$1"; mode="$2"; reps="$3"
repo="$(cd "$(dirname "$0")/../../.." && pwd)"
out="$repo/bench/lanes/lane9/results/$mode-k$k-reps$reps"
mkdir -p "$out"
cd "$repo"
for i in $(seq 1 "$k"); do
  docker rm -f "hcu-lane9-s$i" >/dev/null 2>&1 || true
  docker run -d --name "hcu-lane9-s$i" --shm-size=1g --memory=4g --cpus=3 hcu-real-desktop:arm64 >/dev/null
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
  lockf -k "/tmp/hcu-slot-$i.lock" uv run python bench/realrun/run_real.py --model "$mode" --reps "$reps" \
    --container "hcu-lane9-s$i" --machine mac-m5 --out "$out/slot$i" > "$out/slot$i.log" 2>&1 &
  pids+=($!)
done
rc=0
for p in "${pids[@]}"; do wait "$p" || rc=1; done
end=$(date +%s)
echo "slots=$k mode=$mode reps=$reps wall_s=$((end - start)) exit=$rc" > "$out/batch.txt"
for i in $(seq 1 "$k"); do docker rm -f "hcu-lane9-s$i" >/dev/null 2>&1 || true; done
cat "$out/batch.txt"
