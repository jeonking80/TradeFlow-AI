#!/usr/bin/env bash
set -euo pipefail

echo "[TradeFlow Backend] Running Alembic migrations..."
alembic upgrade head

echo "[TradeFlow Backend] Running idempotent database seed..."
python -m app.seed

echo "[TradeFlow Backend] Starting Uvicorn server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
