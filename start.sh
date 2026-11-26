#!/usr/bin/env bash
set -euo pipefail
task_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ -x "$task_dir/.venv/bin/python" ]]; then
  task_python="$task_dir/.venv/bin/python"
elif [[ -x "$task_dir/../../work/bot-env/bin/python" ]]; then
  task_python="$task_dir/../../work/bot-env/bin/python"
else
  task_python=python3
fi
cd -- "$task_dir"
exec "$task_python" helper.py "$@"
