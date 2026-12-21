"""Lane 5 runner: bench/realrun/run_real.py with base.md plus one selected interaction guide.

usage: uv run python bench/lanes/lane5/run_guide.py --guide <path to guide> [run_real.py options]

The system prompt is the product base policy, then the guide, then the runner's
TASK_COMPLETE line. The guide path is the only input that differs between the
before and after batches. The summary is written under --out (default
bench/lanes/lane5/results).
"""

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "bench" / "realrun"))

import run_real  # noqa: E402

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--guide", required=True)
known, rest = parser.parse_known_args()

guide = Path(known.guide).read_text(encoding="utf-8").rstrip()
base = (REPO / "instructions" / "base.md").read_text(encoding="utf-8").rstrip()
run_real.SYSTEM_PROMPT = (
    base + "\n\n" + guide + "\n\n"
    "This run exposes only the AX and GUI tools (no shell). When the task is done, "
    "end with TASK_COMPLETE.\n"
)

if "--out" not in rest:
    rest += ["--out", str(Path(__file__).resolve().parent / "results")]
sys.argv = [sys.argv[0]] + rest
raise SystemExit(run_real.main())
