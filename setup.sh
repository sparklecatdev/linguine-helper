#!/usr/bin/env bash
set -euo pipefail
task_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python3 -m venv --system-site-packages "$task_dir/.venv"
"$task_dir/.venv/bin/python" -m pip install -r "$task_dir/requirements.txt"
printf 'Ready. Open start.sh to launch Linguine Helper.\n'
