#!/bin/bash
# Run a command under a lock file without lockf (macOS 12 has shlock, not lockf). Fails at once when
# another live process holds the lock, so two slots never share one lock and nothing polls. A lock
# left by a dead process is taken over by shlock, so the file never needs removing.
# usage: shlock-run.sh <lockfile> <command...>
set -euo pipefail
lock="$1"; shift
shlock -f "$lock" -p $$ || { echo "lock held: $lock" >&2; exit 75; }
exec "$@"
