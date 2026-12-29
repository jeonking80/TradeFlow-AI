# TradeFlow AI

**AI-assisted B2B Trade & Export Operations Automation Platform**

해외 선박 부품 B2B 영업 현장에서는 비정형 영문 견적 요청서(RFQ) 접수부터 재고·공급업체 단가 비교, 마진 검증, 견적서·발주서·상업송장 작성, 사내 규정 검색, ERP 발주 등록까지 반복적인 수작업으로 인한 리드타임 지연과 휴먼 에러가 빈번히 발생합니다. **TradeFlow AI**는 **AI 추론 계층(문서 추출·RAG·Agent)**, **결정론적 서버 계산 계층(Python `Decimal`)**, **권한 기반 사람 승인 계층(Human-in-the-Loop + RBAC)**을 엄격히 분리해 End-to-End 무역·수출 영업 업무를 안전하게 자동화한 풀스택 AI 업무 플랫폼입니다.

> 🎬 **시연 영상 (2분 59초 · 한국어 AI 해설 & 자막)**: [TradeFlow AI 시연 영상 보기 (Google Drive)](https://drive.google.com/file/d/1mzi9GklYZ433kotFdPNf3qRVenlJAI4m/view?usp=drivesdk) — 금액 계산·승인 잠금·모의 ERP 연동은 실제 실행 화면이며, AI 답변은 시연용으로 재현했습니다.

### 핵심 설계 3줄 요약

1. **AI 추론과 결정론적 계산 분리**: 문서 구조화 추출·사내 규정 RAG·Agent 판단은 `gemini-3.5-flash-lite` / `gemini-embedding-2`가 수행하고, 마크업·매출총이익률·공급업체 비교 금액은 Python `Decimal(ROUND_HALF_UP)` 서버 모듈만 계산해 LLM이 금액·마진 산출에 개입하지 못하도록 분리했습니다.
2. **승인 기반 AI 경계 통제 (12종 허용 vs 11종 차단 + 컨텍스트 가드)**: AI Agent는 조회·초안 도구 12종만 호출할 수 있으며, `case_id`가 연결되지 않은 실행은 범용 읽기 조회 도구 3종(지식 검색·고객사 조회·품목 검색 — `search_knowledge`, `search_customer`, `search_product`)만 허용하고 `check_inventory` 등 거래 건 전용/변경 도구 9종은 `BLOCKED`(`CASE_CONTEXT_REQUIRED`)로 차단합니다. 신규 거래처 승인·저마진 예외 승인·공급업체 최종 선정·수주 확정·ERP 발주 등록·이메일 발송 등 11종 핵심 결정은 `RBAC` 및 상태 머신(`is_agent` 가드)으로 권한이 검증된 사람 화면에서만 실행됩니다.
3. **운영 수준 보안 및 멱등 ERP 연동**: 외부 LLM 호출 전 **4종 정형 패턴(이메일·전화·계좌/IBAN·주민번호) 가역 치환 적용** (개인 이름·회사명·주소는 제외, `APP_ENV=production`에서는 비활성화 불가 강제), `RESTRICTED` 기밀 문서 색인 차단, RAG 질의 감사 로그, `APP_ENV=production` Fail-Fast 시크릿 가드, UUID `Idempotency-Key` 기반 모의 ERP 발주 장애 복구 재시도 및 거래별 결정론적 UUID 재고 예약/해제(`erp_inventory_reservations`, 수주 확정 시 재고 예약 오류 Fail-Closed)를 구현했습니다.

### 검증 현황 한눈에 보기

| 검증 영역 | 검증 결과 (실측 기준) | 증빙 / 스크립트 |
|---|---|---|
| **자동화 테스트** | Backend **186 passed** · Mock ERP **29 passed** (총 **215건** 자동 테스트, `0 failed`, `0 skipped`) | `backend/tests/`, `mock-erp/tests/` |
| **실제 Gemini 9단계 E2E & PII** | 4종 정형 PII 원문 유출 **0/6건** (`[EMAIL_1]`·`[PHONE_1~3]`·`[RRN_1]`·`[ACCOUNT_1]` 무손실 복원), 멀티턴 `thought_signature` 오류 0건, 실임베딩 RAG `0.8032` vs OOD `0.5606` (질의 임베딩 1회 수행 후 임계값 `0.70` 미만으로 생성 LLM 호출 `0`회) | [`docs/05_step9_qa_report.md`](docs/05_step9_qa_report.md) 6장 |
| **RAG 정량 평가 (Dev / Held-Out 분리)** | **Dev 세트**: 도메인 내 **8/8** PASS · 도메인 외 **5/5** REJECT (`T = 0.70` 산출) / **Held-Out 세트**: 한국어 패러프레이즈 **22/22** · 영문 **3/3** PASS · 도메인 외 **10/10** REJECT *(합계 30+3 도메인 내 / 15 도메인 외; 임계값 통과율과 Top-1 근거 문서 적중·인용 정확도 구분 측정, `gemini-embedding-2` 768d)* | [`scripts/tune_rag_threshold.py`](scripts/tune_rag_threshold.py) |
| **보안 · 운영 하드닝** | `scripts/scan_git_secrets.py` 정의 **6종 자격증명 규칙** 탐지 **0건**(`GOOGLE_API_KEY`, `GITHUB_CLASSIC_PAT`, `GITHUB_FINE_GRAINED_PAT`, `ANTHROPIC_API_KEY`, `SUPERMEMORY_API_KEY`, `PRIVATE_KEY_BLOCK`; 로컬 개발 기본값은 실 시크릿과 분리하며 `APP_ENV=production` 기동 시 차단), S1–S5 보안 정책, `APP_ENV=production` Fail-Fast 및 PII 마스킹 비활성화 `422` 차단, 프로덕션 번들 데모 자격증명 0건, `create_admin.py` CLI | [`scripts/scan_git_secrets.py`](scripts/scan_git_secrets.py), [`scripts/create_admin.py`](scripts/create_admin.py) |
| **원클릭 실행 · 아키텍처** | 4-컨테이너 Docker Compose(`frontend`, `backend`, `mock-erp`, `db`), PostgreSQL 16 + `pgvector` (**`tradeflow` 25 + `mock_erp` 7 = 총 32 테이블**, `erp_inventory_reservations` 포함), REST API 100개(Backend 84 + Mock ERP 16) | [`docker-compose.yml`](docker-compose.yml), [`docker-compose.prod.yml`](docker-compose.prod.yml) |

> [!NOTE]
> **가상 데이터 및 모의 ERP 고지**: 본 프로젝트에 포함된 모든 고객사·품목·공급업체·사내 규정 PDF 문서는 포트폴리오 및 시연용으로 제작된 **100% 가상 데이터**입니다. 또한 ERP 연동 기능은 독립 컨테이너로 분리된 **모의 ERP(`mock-erp`) 서비스**를 대상으로 멱등성·장애 복구 설계를 검증한 것이며, 실제 상용 ERP 구축 경험과 명확히 구분됩니다.

---

## 실행 화면 미리보기 (Screenshots Gallery)

실제 4-컨테이너 스택과 실 Gemini API가 연결된 실행 환경에서 캡처한 핵심 업무 화면입니다.

### 1. 대시보드 — 핵심 지표 · 월별 견적/수주 추이 · 즉시 조치 큐
![대시보드](docs/images/01_dashboard.png)

### 2. 거래 건 상세 워크스페이스 — 6단계 진행 바 · 5개 업무 탭
![거래 건 상세 워크스페이스](docs/images/02_case_workspace.png)

### 3. AI 업무처리 콘솔 — 실제 Gemini 도구 호출 타임라인 · 일시중지/재개
![AI 업무처리 콘솔](docs/images/03_agent_console.png)

### 4. AI 지식 검색 — 5종 사내 규정 벡터 색인 · 출처 인용 · 근거 미충족 시 생성 생략
![AI 지식 검색](docs/images/04_knowledge_rag.png)

### 5. 시스템 · ERP 연동 — 모의 ERP 상태 · 중복 방지 키 감사 로그 · 재시도
![시스템 · ERP 연동](docs/images/05_system_erp.png)

---

## Architecture Overview

TradeFlow AI는 **AI 추론 계층**, **결정론적 Python 비즈니스 로직(Decimal)**, **사람 승인(Human-in-the-Loop + RBAC)** 계층을 엄격히 분리한 4-컨테이너 아키텍처로 구성됩니다.

| Service | Stack | Port | Role |
|---|---|---|---|
| `frontend` | Next.js (App Router), TypeScript, Tailwind CSS | `3000` | 7-메뉴 운영 UI, 5-탭 거래 건 워크스페이스, Agent 콘솔 |
| `backend` | Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic | `8000` | REST API (`/api/v1/*`), 상태 머신, 결정론적 가격/비교 로직, AI Agent, OCR, RAG |
| `mock-erp` | Python 3.12, FastAPI, SQLAlchemy 2.0 | `8001` | 독립 Mock ERP (`/erp/v1/*`, API Key, 발주·재고 예약/해제 UUID `Idempotency-Key`, 장애 시뮬레이션) |
| `db` | PostgreSQL 16 (`pgvector/pgvector:pg16`) | `5432` | 물리적 이중 DB (`tradeflow` 25 테이블 + `pgvector`/`pg_trgm`, `mock_erp` 7 테이블 — `erp_inventory_reservations` 포함, 총 32 테이블) |

- **Agent 컨텍스트 격리 (`CASE_CONTEXT_REQUIRED`)**: `case_id`가 연결되지 않은 Agent 실행에서는 범용 읽기 조회 도구 3종(지식 검색·고객사 조회·품목 검색 — `search_knowledge`, `search_customer`, `search_product`)만 허용하며, `check_inventory` 등 거래 건 전용/변경 도구 9종은 `BLOCKED`(`CASE_CONTEXT_REQUIRED`)로 차단합니다.
- **수주 확정 Fail-Closed & 재고 예약/해제 멱등성**: 수주 확정 시 모의 ERP 재고 예약 오류가 발생하면 웹 서버가 수주를 확정하지 않으며(Fail-Closed), 재고 예약·해제에도 거래별 결정론적 UUID `Idempotency-Key`(`erp_inventory_reservations` 테이블)를 적용해 재시도 중복 예약 및 타 거래 예약 오차감을 방지합니다. *(단, 실 운영 분산 환경에서 네트워크 응답 유실로 발생할 수 있는 사후 대사(reconciliation) 배치는 향후 엔터프라이즈 확장 과제로 구분합니다.)*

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

- `GEMINI_API_KEY` 환경 변수가 설정된 경우 `reset_demo.py`는 시드 적재 직후 `scripts/index_sample_knowledge.py`를 자동 호출하여 `sample_data/knowledge/`의 사내 규정·지침·카탈로그 5종 PDF를 각 정식 카테고리로 자동 재색인합니다.
- `GEMINI_API_KEY`가 미설정되어 있거나 `--skip-knowledge-index` 옵션을 지정하면 RAG 재색인을 건너뛰고 안내 메시지를 출력합니다.

### Internal Knowledge (RAG) Indexing & Threshold Tuning

1. **사내 지식문서 5종 일괄 색인 (`scripts/index_sample_knowledge.py`)**

   `sample_data/knowledge/`의 5개 PDF를 각각의 정식 제목·카테고리(`SALES_POLICY`, `QUOTATION_GUIDE`, `PRODUCT_CATALOG`, `CUSTOMER_GUIDE`, `TRADE_MANUAL`)로 멱등하게 색인합니다(이미 색인된 파일은 건너뛰며, `--force` 지정 시 기존 문서를 삭제 후 재색인):

   ```bash
   # Docker 컨테이너 내부에서 실행
   docker compose exec backend python /app/scripts/index_sample_knowledge.py

   # 또는 호스트 Python에서 실행 (기존 색인 강제 갱신 시 --force 추가)
   GEMINI_API_KEY=... backend/.venv/bin/python scripts/index_sample_knowledge.py
   GEMINI_API_KEY=... backend/.venv/bin/python scripts/index_sample_knowledge.py --force
   ```

   - `GEMINI_API_KEY`가 미설정일 때 오류 대신 정상 종료(exit 0)가 필요하면 `--skip-if-no-key` 옵션을 사용할 수 있습니다.

2. **RAG 유사도 임계값 튜닝 및 Held-Out 평가 (`scripts/tune_rag_threshold.py`)**

   격리된 `tradeflow_test` PostgreSQL DB에 5종 PDF를 실 `gemini-embedding-2`(768d)로 색인한 뒤, **Dev 세트**(도메인 내 8문항 + 도메인 외 5문항)로 후보 임계값 `T = 0.70`을 산출하고 **Held-Out 평가 세트**(도메인 내 패러프레이즈 22문항 + 영문 3문항 + 도메인 외 10문항)에서 임계값 통과율·Top-1 근거 문서 적중률·도메인 외 거부율·양측 마진(`>= 0.05`, `separation_gap >= 0.10`)을 구분해 검증합니다. 런타임에서는 질의 임베딩 1회 수행 후 최고 유사도가 `0.70` 미만이면 근거 미충족으로 답변 생성을 생략(생성 LLM 호출 0회)합니다:

   ```bash
   GEMINI_API_KEY=... backend/.venv/bin/python scripts/tune_rag_threshold.py
   ```

---

## API & Document Extraction Notes

- `POST /api/v1/documents/upload`는 업로드 시점에 OCR 및 도구 비활성화(Tool-Disabled) Gemini 구조화 추출을 수행합니다. 업스트림 Gemini LLM 서비스 장애 또는 호출 실패 시 `503 LLM_UPSTREAM_ERROR`를 반환하며(`GEMINI_API_KEY` 미설정 시 `503 LLM_UNAVAILABLE`), 문서는 저장되지 않습니다.

---

## 운영 시 보안 정책 (Production Security Policy)

TradeFlow AI는 외부 LLM/임베딩 API 연동 환경에서 기업 민감정보(PII, 기밀 문서, API 키) 유출을 방지하고 감사 추적성을 확보하기 위해 아래 5단계 보안 정책(S1–S5)을 적용합니다.

### S1. 유료 티어(Paid-Tier) Gemini API 키 및 기업용 Vertex AI 전환 정책
- **유료 티어 키 필수**: 운영 환경에서는 Google AI Studio 무료 티어 키 사용을 금지하며, **유료(Paid-Tier) Gemini API 키** 사용을 원칙으로 합니다. Google AI Studio 유료 티어에서 처리되는 프롬프트·임베딩 데이터는 Google 모델 학습에 사용되지 않으나, Google 정책상 악용 탐지(abuse monitoring) 목적의 로그가 일정 기간 보관될 수 있습니다.
- **Vertex AI 엔터프라이즈 전환 권장**: 엄격한 무보관(Zero Data Retention), VPC Service Controls(VPC-SC), 데이터 주권 및 리전 상주(Data Residency) 요건이 필요한 프로덕션 환경에서는 Google Cloud **Vertex AI Gemini 엔드포인트**로 전환하여 서비스 계정(IAM) 기반 인증 및 기업용 감사 로그 연동을 적용하는 것을 권장합니다.

### S2. 외부 LLM/임베딩 전송 전 4종 정형 패턴 가역 PII 마스킹 (`llm_pii_masking_enabled`)
- **4종 정형 패턴 가역 치환 (`backend/app/services/pii_masking.py`)**: 외부 Gemini 호출 3개 지점(① 문서 구조화 추출 `extraction_service`, ② AI Agent 대화·도구 결과 `agent_service`, ③ RAG 문서 임베딩·질의 임베딩·근거 답변 생성 `rag_service`) 모두 전송 직전에 아래 4종 정형 패턴을 결정론적 플레이스홀더로 가역 치환합니다:
  - **이메일** (`[EMAIL_N]`)
  - **계좌번호 / IBAN** (`[ACCOUNT_N]`)
  - **전화 / 팩스번호** (`[PHONE_N]`, 국내·국제 번호 및 구분자 유무 포함)
  - **주민등록번호** (`[RRN_N]`)
- **마스킹 적용 범위 명시**: 4종 정형 패턴(이메일·전화·계좌/IBAN·주민번호) 가역 치환만 적용되며, **개인 이름·회사명·주소는 제외**됩니다.
- **무역 코드 오탐 방지**: HS 코드(`8413.60`), 부품번호(`HP-200`, `MP-900`), 날짜(`2026-12-14`), 문서번호(`RFQ-2026-001`), 금액(`3,800.00`) 등은 마스킹 대상에서 제외하여 업무 정확도를 보존합니다.
- **응답·도구 인자 자동 복원**: 외부 LLM은 치환된 토큰을 수신하며, 파싱된 추출 결과(`contact_email`), Agent 도구 실행 인자 및 요약 메시지, RAG 생성 답변은 내부 DB 저장·응답 직전에 원문으로 복원됩니다.
- **중앙 제어 및 운영 강제 (Fail-Closed)**: 개발 환경에서는 `system_settings.llm_pii_masking_enabled` (기본값 `true`, 환경변수 `LLM_PII_MASKING_ENABLED`)를 `MANAGER` 권한으로 제어할 수 있으나, **운영 환경(`APP_ENV=production`)에서는 `PATCH /api/v1/settings`로 `llm_pii_masking_enabled=false` 저장을 `422`로 거부하고 런타임에서도 마스킹을 강제(Fail-Closed)**합니다.

### S3. 사내 지식문서 기밀 등급 분류 및 `RESTRICTED` 색인 차단
- **3단계 기밀 등급 (`knowledge_documents.confidentiality_level`)**: 모든 RAG 지식문서는 `PUBLIC`, `INTERNAL`(기본값), `RESTRICTED` 중 하나의 기밀 등급을 부여받습니다.
- **기밀 문서 업로드 원천 차단**: `confidentiality_level=RESTRICTED`(기밀/대외비: 원가표, 기밀 계약서, 민감 개인정보 포함 문서 등)로 업로드 시 **디스크 저장 및 외부 임베딩 API 호출 전 단계에서 즉시 HTTP `422 RESTRICTED_DOCUMENT_BLOCKED`로 거부**하여 기밀 데이터의 외부 벡터화를 원천 차단합니다.

### S4. RAG 질의 감사 로그 (`rag_query_audit_logs`) 및 `MANAGER` 전용 조회
- **전수 감사 기록**: `POST /api/v1/knowledge/query`(`KNOWLEDGE_API`) 및 AI Agent `search_knowledge` 도구(`AGENT_TOOL`)의 모든 RAG 질의는 `rag_query_audit_logs` 테이블에 사용자 ID, 출처, 적용 임계값, 최고 유사도, 근거 충족 여부, 인용 문서 목록, PII 치환 건수와 함께 기록됩니다.
- **감사 로그 PII 비저장 원칙**: `llm_pii_masking_enabled` 설정 여부와 무관하게, `rag_query_audit_logs.masked_question`에는 항상 PII가 마스킹된 질의문만 저장합니다.
- **RBAC 통제**: `GET /api/v1/knowledge/audit-logs` 엔드포인트는 `MANAGER` 역할 전용(`require_manager`)으로 제한되며, `STAFF` 접근 시 `403 MANAGER_APPROVAL_REQUIRED`를 반환합니다.

### S5. API 키 순환(Key Rotation) 및 Git 이력 비밀정보 점검 절차
1. **정기 키 순환(90일 주기 또는 유출 의심 시 즉시)**:
   - Google AI Studio / GCP Console에서 신규 `GEMINI_API_KEY`를 발급하고 시크릿 매니저(또는 운영 `.env`)에 반영한 뒤 서비스를 무중단/재기동 교체합니다.
   - `JWT_SECRET_KEY` 및 `ERP_API_KEY` 역시 환경별 독립 고엔트로피 난수(최소 32바이트)로 분리 관리하며, 개발 기본값을 프로덕션에 절대 사용하지 않습니다.
   - 신규 키 정상 동작 확인 직후 기존 키를 즉시 폐기(Revoke)합니다.
2. **Git 커밋 및 이력 비밀정보 검증 체크리스트**:
   - `.env` 파일이 `.gitignore`에 포함되어 추적 대상에서 제외되어 있는지 확인합니다(`git status --ignored`).
   - 배포·PR 전 `scripts/scan_git_secrets.py`로 추적 파일 및 전체 Git 커밋 이력을 스캔합니다. 본 스캐너는 정의된 **6종 자격증명 규칙**(`GOOGLE_API_KEY`, `GITHUB_CLASSIC_PAT`, `GITHUB_FINE_GRAINED_PAT`, `ANTHROPIC_API_KEY`, `SUPERMEMORY_API_KEY`, `PRIVATE_KEY_BLOCK`) 기준 탐지 **0건**을 검증하며, 로컬 개발용 의도적 기본값은 실제 시크릿과 분리되어 `APP_ENV=production` 기동 시 Fail-Fast 가드로 차단됩니다:
     ```bash
     # 정의된 6종 자격증명 규칙 기반 추적 파일 및 전체 Git 이력 점검
     backend/.venv/bin/python scripts/scan_git_secrets.py
     ```
   - 코드, 테스트, 로그, 스크린샷 어디에도 실제 API 키 값을 하드코딩하거나 출력(echo/print/log)하지 않습니다.

---

## Production Deployment (운영 배포 가이드)

운영 환경 배포에는 개발용 `docker-compose.yml` 대신 보안 가드가 강제된 `docker-compose.prod.yml`을 사용합니다.

### 1. 프로덕션 기동 보안 가드 (`APP_ENV=production`)
- **Fail-Fast 시크릿·설정 검증**: `APP_ENV=production`으로 기동할 때 아래 위험 설정이 하나라도 감지되면 애플리케이션이 즉시 기동을 중단합니다:
  - 기본 개발 시크릿 또는 길이가 부족한 약한 `JWT_SECRET_KEY` / `ERP_API_KEY`
  - 개발 기본 DB 비밀번호(`tradeflow_dev_pw` 등)
  - `ERP_SIMULATION_ENABLED=true` (운영 환경 장애 주입 훅 활성화 금지)
  - 와일드카드 CORS 설정(`CORS_ORIGINS=*`)
- **PII 마스킹 운영 강제 (`Fail-Closed`)**: `APP_ENV=production`에서는 `PATCH /api/v1/settings`로 `llm_pii_masking_enabled=false` 저장 요청을 `422`로 거부하며, 런타임에서도 4종 정형 패턴 가역 PII 마스킹을 항상 강제합니다.
- **기본 데모 계정 자동 시드 차단**: `APP_ENV=production`에서는 기본 데모 계정(`staff@tradeflow.local`, `manager@tradeflow.local`)이 자동 생성되지 않습니다. 운영 초기 계정은 별도 프로비저닝 절차로 생성해야 합니다.

### 2. 주요 운영 플래그 기본값
- **`ERP_SIMULATION_ENABLED` (기본값 `false`)**: 보안 강화를 위해 기본값이 `false`로 변경되었습니다. 로컬 환경에서 모의 ERP 장애·재시도 복구 시연이 필요할 때만 아래와 같이 명시적으로 활성화하세요:
  ```bash
  ERP_SIMULATION_ENABLED=true docker compose up -d
  ```
- **`NEXT_PUBLIC_DEMO_QUICK_LOGIN` (빌드 타임 플래그)**: 로그인 화면의 데모 계정 빠른 입력 버튼 노출을 제어합니다. 프로덕션 빌드(`docker-compose.prod.yml` 및 Dockerfile 기본값)에서는 `false`로 비활성화되며, 로컬 개발(`docker-compose.yml`)에서만 `true`로 활성화됩니다.

### 3. 운영 배포 실행 예시 (`docker-compose.prod.yml`)
`docker-compose.prod.yml`은 PostgreSQL(`db`) 및 Mock ERP(`mock-erp`) 포트를 호스트 외부에 노출하지 않고 내부 Docker 네트워크(`tradeflow_net`)로만 격리하며, 필수 환경변수(`POSTGRES_PASSWORD`, `JWT_SECRET_KEY`, `ERP_API_KEY`, `GEMINI_API_KEY`, `CORS_ORIGINS`, `NEXT_PUBLIC_API_BASE_URL` 등)가 누락되면 Compose 기동 시점에 즉시 오류로 차단합니다.

```bash
# 1. 운영 환경변수 파일 작성 (고엔트로피 난수 키 및 운영 도메인 Origin 설정, Git 커밋 금지)
cp .env.example .env.prod
# .env.prod 내 POSTGRES_PASSWORD, JWT_SECRET_KEY, ERP_API_KEY, GEMINI_API_KEY, CORS_ORIGINS, NEXT_PUBLIC_API_BASE_URL 설정

# 2. 운영 스택 빌드 및 기동 (db·mock-erp 포트 외부 미노출, APP_ENV=production 적용)
docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --build

# 3. 운영 환경 첫 관리자(MANAGER) 계정 생성 (APP_ENV=production에서는 app.seed 자동 시드 차단)
docker compose --env-file .env.prod -f docker-compose.prod.yml exec backend \
  python /app/scripts/create_admin.py --email admin@company.com
```

- `scripts/create_admin.py`는 대화형 비밀번호 프롬프트(`getpass`) 또는 환경변수(`ADMIN_EMAIL`, `ADMIN_NAME`, `ADMIN_PASSWORD`) 입력을 지원하며, 최소 12자·대소문자·숫자·특수문자 조합 및 데모 비밀번호 차단 정책을 강제합니다.

---

## Documentation

- [00. 프로젝트 기획서 (`docs/00_proposal.md`)](docs/00_proposal.md)
- [01. 기능 및 상태 머신 설계서 (`docs/01_functional_and_state_spec.md`)](docs/01_functional_and_state_spec.md)
- [02. 데이터베이스 설계서 (`docs/02_database_design.md`)](docs/02_database_design.md)
- [03. API 명세서 (`docs/03_api_specification.md`)](docs/03_api_specification.md)
- [04. UI 및 시스템 아키텍처 설계서 (`docs/04_ui_and_architecture_spec.md`)](docs/04_ui_and_architecture_spec.md)
- [05. STEP 9 통합 테스트 및 보안 점검 결과서 (`docs/05_step9_qa_report.md`)](docs/05_step9_qa_report.md)
- [06. 운영·사용자 매뉴얼 (`docs/06_user_manual.md`)](docs/06_user_manual.md)
- [07. 3~5분 면접·포트폴리오 9단계 시연 리허설 가이드 (`docs/07_demo_rehearsal_guide.md`)](docs/07_demo_rehearsal_guide.md)
- [08. 최종 제출용 포트폴리오 요약서 및 이력서 키트 (`docs/08_portfolio_submission_kit.md`)](docs/08_portfolio_submission_kit.md)

### 초기 설계서(`docs/01~04`) 대비 최종 구현 변경 요약

`docs/01~04`는 초기 단계(STEP 1) 설계 기준서이며, 구현·실측 튜닝·보안 하드닝(STEP 7~10) 과정에서 반영된 최종 변경 사항은 아래와 같습니다.

| 항목 | 초기 설계서 (`docs/01~04`) | 최종 구현 기준 | 변경 사유 |
|---|---|---|---|
| **DB 테이블 수** | 총 30개 (`tradeflow` 24 + `mock_erp` 6) | 총 **32개** (`tradeflow` **25** + `mock_erp` **7**) | S4 RAG 감사 로그(`rag_query_audit_logs`) 및 H3 재고 예약 멱등성(`erp_inventory_reservations`) 테이블 추가 |
| **금지 Agent 도구 / 컨텍스트 가드** | 사람 전용 금지 작업 8개 명시 | 명시적 금지 도구 **11종** + `case_id` 미연결 시 범용 읽기 3종(`search_knowledge`, `search_customer`, `search_product`) 외 거래 건 전용/변경 도구 9종(`check_inventory` 등) `BLOCKED`(`CASE_CONTEXT_REQUIRED`) | 승인·반려·발주·ERP 연동·이메일 발송 등을 개별 금지 도구로 세분화하고 컨텍스트 누락 실행 차단 |
| **RAG 유사도 임계값** | 잠정값 `0.65` (STEP 7 실측 튜닝 예정) | 실측 확정 **`0.70`** (+ `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50`) | `scripts/tune_rag_threshold.py` Dev/Held-Out 실임베딩 평가로 마진 및 분리 간격 검증 |
| **Backend Agent 모듈 경로** | `backend/app/services/agent/{runner,registry,tools}.py` | `backend/app/services/agent_service.py`, `backend/app/services/agent_tools.py` | 모듈형 모놀리스 내 서비스 계층 평탄화 및 테스트·유지보수 단순화 |
| **보안·운영 하드닝 (S1–S5)** | 기본 JWT/RBAC 및 업로드 보안 중심 | S1–S5 정책 + `APP_ENV=production` Fail-Fast 및 PII 마스킹 `422` 강제 + `create_admin.py` + `docker-compose.prod.yml` | 외부 LLM 민감정보 보호, 기밀 문서 색인 차단, 운영 배포 안전성 강화 |
