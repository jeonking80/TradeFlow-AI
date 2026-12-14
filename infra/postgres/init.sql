-- TradeFlow AI PostgreSQL 16 Initialization Script
-- Default database "tradeflow" is created automatically via POSTGRES_DB=tradeflow.
-- Create the isolated "mock_erp" database alongside it.
CREATE DATABASE mock_erp;

-- Install required extensions in tradeflow DB
\connect tradeflow
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Install required extensions in mock_erp DB
\connect mock_erp
CREATE EXTENSION IF NOT EXISTS pgcrypto;
