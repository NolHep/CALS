#!/usr/bin/env bash
# Start the bodycam map on http://127.0.0.1:8001
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m uvicorn --factory bodycam.app:create_app --host "${HOST:-127.0.0.1}" --port "${PORT:-8001}" "$@"
