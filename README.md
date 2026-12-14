# TradeFlow AI

**AI-assisted Marine Spare Parts Export Trade Operations Platform**
가상 선박 부품 무역기업의 해외 견적 요청(RFQ) 접수부터 재고 판정, 공급업체 조달 비교, 견적서·발주서·상업송장 자동화, RAG 사내 지식검색, Mock ERP 연동까지 End-to-End로 지원하는 AI 업무 플랫폼입니다.

---

## Architecture Overview

TradeFlow AI는 **AI 추론 계층**, **결정론적 Python 비즈니스 로직(Decimal)**, **사람 승인(Human-in-the-Loop + RBAC)** 계층을 엄격히 분리한 4-컨테이너 아키텍처로 구성됩니다.

| Service | Stack | Port | Role |
|---|---|---|---|
| `frontend` | Next.js (App Router), TypeScript, Tailwind CSS | `3000` | 7-메뉴 운영 UI, 5-탭 거래 건 워크스페이스, Agent 콘솔 |
| `backend` | Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic | `8000` | REST API (`/api/v1/*`), 상태 머신, 결정론적 가격/비교 로직, AI Agent, OCR, RAG |
| `mock-erp` | Python 3.12, FastAPI, SQLAlchemy 2.0 | `8001` | 독립 Mock ERP (`/erp/v1/*`, API Key, UUID `Idempotency-Key`, 장애 시뮬레이션) |
| `db` | PostgreSQL 16 (`pgvector/pgvector:pg16`) | `5432` | 물리적 이중 DB (`tradeflow` 24 테이블 + `pgvector`/`pg_trgm`, `mock_erp` 6 테이블) |

---

## Quickstart

### 1. Environment Configuration (Optional for Local Dev)

기본 개발 환경 변수가 `docker-compose.yml`에 안전하게 기본값으로 설정되어 있어 별도 수정 없이 바로 실행할 수 있습니다. Gemini API 키 등을 지정하려면 `.env.example`을 복사해 `.env`를 생성하세요.

```bash
cp .env.example .env
```

### 2. Start All Services

```bash
docker compose up -d --build
```

기동 후 아래 URL에서 각 서비스를 확인할 수 있습니다:
- **Frontend UI**: http://localhost:3000
- **Backend API Docs (Swagger)**: http://localhost:8000/docs
- **Backend Healthcheck**: http://localhost:8000/api/v1/health
- **Mock ERP Healthcheck**: http://localhost:8001/erp/v1/health

---

## Demo Accounts

초기 시드(`python -m app.seed`)로 아래 2개 데모 계정이 자동 생성됩니다:

| Role | Email | Password (Local Dev) | Name | Permissions |
|---|---|---|---|---|
| `STAFF` | `staff@tradeflow.local` | `Staff1234!` | Kim Minsoo | 일반 무역 업무, 정상 마진 견적 승인, Agent 실행, RAG 질의 |
| `MANAGER` | `manager@tradeflow.local` | `Manager1234!` | Park Jihoon | `STAFF` 전체 + 신규 거래처 승인, 저마진 예외 승인, 지식문서/설정/사용자 관리 |

### Reset Demo Data

`tradeflow` / `mock_erp` 양쪽 DB의 테이블과 문서 번호 시퀀스(`seq_case_no`, `seq_srfq_no`, `seq_quo_no`, `seq_po_no`, `seq_inv_no`, `seq_erp_po_no`)를 초기화하고 초기 시드를 재적재하려면 아래 명령 중 하나를 실행합니다:

```bash
# Docker 컨테이너 내부에서 실행
docker compose exec backend python /app/scripts/reset_demo.py

# 또는 호스트 Python(localhost:5432)에서 실행
backend/.venv/bin/python scripts/reset_demo.py
```

---

## API & Document Extraction Notes

- `POST /api/v1/documents/upload`는 업로드 시점에 OCR 및 도구 비활성화(Tool-Disabled) Gemini 구조화 추출을 수행합니다. 업스트림 Gemini LLM 서비스 장애 또는 호출 실패 시 `503 LLM_UPSTREAM_ERROR`를 반환하며(`GEMINI_API_KEY` 미설정 시 `503 LLM_UNAVAILABLE`), 문서는 저장되지 않습니다.

---

## Documentation

- [00. 프로젝트 기획서 (`docs/00_proposal.md`)](docs/00_proposal.md)
- [01. 기능 및 상태 머신 설계서 (`docs/01_functional_and_state_spec.md`)](docs/01_functional_and_state_spec.md)
- [02. 데이터베이스 설계서 (`docs/02_database_design.md`)](docs/02_database_design.md)
- [03. API 명세서 (`docs/03_api_specification.md`)](docs/03_api_specification.md)
- [04. UI 및 시스템 아키텍처 설계서 (`docs/04_ui_and_architecture_spec.md`)](docs/04_ui_and_architecture_spec.md)
