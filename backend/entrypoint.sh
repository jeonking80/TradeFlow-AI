#!/usr/bin/env bash
set -euo pipefail

echo "[TradeFlow Backend] Running Alembic migrations..."
alembic upgrade head

APP_ENV_LOWER=$(printf '%s' "${APP_ENV:-development}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')
if [ "$APP_ENV_LOWER" != "production" ]; then
  echo "[TradeFlow Backend] Running idempotent database seed..."
  python -m app.seed
else
  echo "[TradeFlow Backend] Skipping automatic demo seed in production environment."
fi

echo "[TradeFlow Backend] Starting Uvicorn server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
