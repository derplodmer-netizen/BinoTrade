#!/bin/sh
# ROLE=api (default): migrations + API (+ embedded executor unless RUN_WORKER_IN_API=false)
# ROLE=worker: executor only (Railway "worker" service)
set -e
if [ "${ROLE:-api}" = "worker" ]; then
  exec python -m app.workers.runner
fi
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips='*' --no-server-header
