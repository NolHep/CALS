#!/usr/bin/env bash
# Start the bodycam map on http://127.0.0.1:8001
set -euo pipefail
cd "$(dirname "$0")"
# No log of requests: their addresses hold what people searched for and where they are.
exec python3 -m uvicorn --factory bodycam.app:create_app --no-access-log --host "${HOST:-127.0.0.1}" --port "${PORT:-8001}" "$@"
