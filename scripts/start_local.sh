#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

python="${PYTHON:-$root/.venv/bin/python}"
if [ ! -x "$python" ]; then
  echo "Create and populate .venv first (see README.md setup steps)." >&2
  exit 2
fi

if [ "${1:-}" != "--skip-init" ]; then
  "$python" -m lifeops.cli init-demo
fi

mkdir -p runtime
nohup "$python" -m uvicorn sandbox.api:app --host 127.0.0.1 --port 8001 >runtime/sandbox.log 2>&1 &
echo $! >runtime/sandbox.pid
nohup "$python" -m uvicorn lifeops.api:app --host 127.0.0.1 --port 8000 >runtime/backend.log 2>&1 &
echo $! >runtime/backend.pid

echo "Sandbox PID: $(cat runtime/sandbox.pid) (http://127.0.0.1:8001/health)"
echo "Backend PID: $(cat runtime/backend.pid) (http://127.0.0.1:8000/health)"
echo "Operator view: http://127.0.0.1:8000/ui"
echo "Read OPERATOR_TOKEN from gitignored .env and paste it into the dashboard; it is never printed here."
