# TradeFlow AI — 데이터베이스 설계서 (Database Design Specification)

> [!NOTE]
> 본 문서는 **초기 단계(STEP 1) 설계 기준서**입니다.
> 최종 구현 기준 수치 및 모듈 경로(총 32개 테이블, 11종 금지 Agent 도구, RAG 임계값 `0.70`, `backend/app/services/agent_service.py`·`agent_tools.py`, S1–S5 보안 하드닝)는 [`README.md`](../README.md)의 **초기 설계서(`docs/01~04`) 대비 최종 구현 변경 요약**을 참고하세요.

- **문서 번호**: `SPEC-02`
- **버전**: `1.0.0` (STEP 1 확정본)
- **작성일**: 2026-12-11
- **기준 문서**: `docs/00_proposal.md`, `docs/01_functional_and_state_spec.md`
- **DBMS**: PostgreSQL 16 (`pgvector/pgvector:pg16` Docker 이미지)

> 본 문서는 TradeFlow AI(`tradeflow` DB)와 모의 ERP(`mock_erp` DB)의 물리적 분리 구조, 데이터 원본(Source of Truth) 소유권, ERD, 전체 30개 테이블(`tradeflow` 24개 + `mock_erp` 6개)의 DDL 및 인덱스 전략, 가상 시연 시드 데이터 계획을 정의한다.

---

## 1. PostgreSQL 아키텍처 및 데이터베이스 분리

단일 PostgreSQL 16 인스턴스 내부에 **2개의 독립된 데이터베이스**를 구성하여, 상용 ERP 분리 환경을 논리적·물리적으로 재현한다.

| 데이터베이스 | 스키마 | 접속 주체 | 설치 확장 모듈 | 역할 |
|---|---|---|---|---|
| `tradeflow` | `public` | TradeFlow AI Backend (`tradeflow_app` 계정) | `vector` (`pgvector`), `pg_trgm`, `pgcrypto` | 고객사, 무역 메타데이터, 거래 건, 문서/OCR, 견적/발주/인보이스, AI Agent, RAG, 자동화 |
| `mock_erp` | `public` | Mock ERP Service (`mock_erp_app` 계정) | `pgcrypto` | 품목 마스터, 공급업체 마스터, 품목-공급업체 매핑, 가용재고, 구매단가 이력, ERP 발주 원장 |

> **접속 격리 규칙**: TradeFlow AI 백엔드는 `mock_erp` DB에 직접 SQL 연결하지 않으며, 오직 Mock ERP REST API (`HTTP/JSON`, API Key 인증)를 통해서만 데이터를 조회·등록한다.

```sql
-- 인스턴스 초기화 (postgres 슈퍼유저)
CREATE DATABASE tradeflow;
CREATE DATABASE mock_erp;

-- tradeflow DB 확장 설치
\c tradeflow
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- mock_erp DB 확장 설치
\c mock_erp
CREATE EXTENSION IF NOT EXISTS pgcrypto;
```

### 공통 컬럼 및 타입 규약
- **Primary Key**: `BIGSERIAL PRIMARY KEY` (내부 참조 효율 및 REST 경로 가독성 확보).
- **금액 (USD 단일 통화)**: `NUMERIC(12,2)` (부동소수점 금지, `currency CHAR(3) DEFAULT 'USD' CHECK (currency = 'USD')`).
- **비율 (마크업률·매출총이익률·신뢰도)**: `NUMERIC(5,2)`.
- **타임스탬프**: `TIMESTAMPTZ NOT NULL DEFAULT NOW()` (UTC 저장, 프론트엔드에서 KST 변환 표시).
- **파일 해시 (중복 방지)**: `CHAR(64)` (소문자 SHA-256 hex).
- **멱등성 키**: `UUID` (발주 등록 재시도 중복 차단).

---

## 2. Source of Truth (SoT) 데이터 소유권 매트릭스

`00_proposal.md` Section 4.6의 원본 원칙을 테이블 단위로 매핑한다.

| 데이터 도메인 | 원본 (SoT) | 원본 테이블 | 다른 시스템에서의 사용 방식 | 동기화 / 연동 방향 |
|---|---|---|---|---|
| 가용재고 | **Mock ERP** | `mock_erp.erp_inventory` | TradeFlow AI는 실시간 조회만 수행 (`rfq_case_items.erp_available_qty`에 판정 시점 스냅샷만 기록) | `Mock ERP -> TradeFlow AI` (Read API) |
| 구매단가 이력 | **Mock ERP** | `mock_erp.erp_purchase_price_history` | TradeFlow AI는 조회만 수행. ① 공급업체 선정 확정 시 `POST /erp/v1/purchase-prices`로 선행 기록(`source_po_id = NULL`, `00_proposal.md` L384) ② 발주 등록 시 `POST /erp/v1/purchase-orders`에서 `source_po_id = erp_po.id`와 연계 적재 | `TradeFlow AI <-> Mock ERP` (REST API) |
| 발주 원장 | **Mock ERP** | `mock_erp.erp_purchase_orders` | TradeFlow AI `purchase_orders`에서 생성 후 `Idempotency-Key`와 함께 `POST /erp/v1/purchase-orders`로 등록 | `TradeFlow AI -> Mock ERP` (Idempotent POST) |
| 품목 기본정보 | **Mock ERP** | `mock_erp.erp_products` | `tradeflow.products_cache`로 주기/수동 동기화하여 퍼지 검색 및 UI 조회에 사용 | `Mock ERP -> TradeFlow AI` (Sync Pull) |
| 품목별 등록 공급업체 | **Mock ERP** | `mock_erp.erp_suppliers`, `mock_erp.erp_product_suppliers` | `tradeflow.products_cache.suppliers_json`에 조회용 캐시 저장, 상세 조회는 ERP API | `Mock ERP -> TradeFlow AI` (Sync Pull / Read API) |
| 해외 고객사 정보 | **TradeFlow AI DB** | `tradeflow.customers` | **ERP로 전송하지 않음** (신규 거래처 초안 및 관리자 승인 포함) | TradeFlow AI 내부 전용 |
| HS 코드, 원산지, 마크업·마진 정책 | **TradeFlow AI DB** | `tradeflow.product_trade_meta` (HS·원산지), `tradeflow.system_settings` (기본 마크업·최저 마진), `tradeflow.quotations.applied_markup_rate` (견적별 적용 마크업) | **ERP로 전송하지 않음** | TradeFlow AI 내부 전용 |
| 거래 건, 문서/OCR, 공급업체 회신 비교, 견적·승인, 인보이스, 이메일 초안, AI 실행 이력, RAG | **TradeFlow AI DB** | `rfq_cases`, `documents`, `supplier_*`, `quotations`, `commercial_invoices`, `email_drafts`, `agent_*`, `pending_clarifications`, `knowledge_*`, `erp_sync_logs`, `automation_jobs` | **ERP로 전송하지 않음** | TradeFlow AI 내부 전용 |

---

## 3. Entity-Relationship Diagrams (ERD)

### 3.1 `tradeflow` DB — 핵심 거래 및 문서 도메인

```mermaid
erDiagram
    users ||--o{ rfq_cases : "assigns_or_acts"
    customers ||--o{ rfq_cases : "requests"
    products_cache ||--o| product_trade_meta : "has_trade_meta"
    products_cache ||--o{ rfq_case_items : "matched_to"

    rfq_cases ||--o{ rfq_case_items : "contains"
    rfq_cases ||--o{ documents : "attaches"
    rfq_cases ||--o{ supplier_rfqs : "issues"
    rfq_cases ||--o{ supplier_quotes : "receives"
    rfq_cases ||--o{ quotations : "generates"
    rfq_cases ||--o{ purchase_orders : "orders"
    rfq_cases ||--o{ commercial_invoices : "invoices"

    supplier_rfqs ||--o{ supplier_quotes : "answered_by"
    documents ||--o{ supplier_quotes : "parsed_from"
    supplier_quotes ||--o{ supplier_quote_items : "contains"
    rfq_case_items ||--o{ supplier_quote_items : "quoted_for"

    quotations ||--o{ quotation_items : "contains"
    quotations ||--o{ purchase_orders : "triggers"
    quotations ||--o{ commercial_invoices : "billed_as"
    purchase_orders ||--o{ purchase_order_items : "contains"
```

### 3.2 `tradeflow` DB — AI Agent, RAG 및 운영 도메인

```mermaid
erDiagram
    users ||--o{ agent_runs : "triggers"
    rfq_cases ||--o{ agent_runs : "executes_for"
    agent_runs |o--o{ agent_runs : "resumed_from"
    agent_runs ||--o{ agent_tool_calls : "logs"
    rfq_cases ||--o{ pending_clarifications : "pauses_on"
    agent_runs ||--o{ pending_clarifications : "creates"
    rfq_case_items ||--o{ pending_clarifications : "targets"
    rfq_cases ||--o{ email_drafts : "drafts_email"
    agent_runs ||--o{ email_drafts : "generates"
    users ||--o{ email_drafts : "authors"

    documents ||--o| knowledge_documents : "source_file"
    knowledge_documents ||--o{ knowledge_chunks : "splits_into"

    users ||--o{ erp_sync_logs : "triggers"
    documents ||--o{ automation_jobs : "ingests"
    rfq_cases ||--o{ automation_jobs : "creates_or_updates"
    users ||--o{ system_settings : "updates"
```

### 3.3 `mock_erp` DB — 모의 ERP 도메인

```mermaid
erDiagram
    erp_products ||--|| erp_inventory : "tracks_stock"
    erp_products ||--o{ erp_product_suppliers : "supplied_by"
    erp_suppliers ||--o{ erp_product_suppliers : "supplies"
    erp_products ||--o{ erp_purchase_price_history : "records_price"
    erp_suppliers ||--o{ erp_purchase_price_history : "quoted_by"
    erp_suppliers ||--o{ erp_purchase_orders : "receives_po"
    erp_purchase_orders ||--o{ erp_purchase_price_history : "generates_history"
```

---

## 4. `tradeflow` DB 스키마 상세 (24개 테이블)

### 4.1 PostgreSQL Canonical Enums 및 채번 시퀀스

```sql
CREATE TYPE user_role AS ENUM ('STAFF', 'MANAGER');

CREATE TYPE case_status AS ENUM (
    'RECEIVED',
    'NEEDS_CLARIFICATION',
    'WAITING_SUPPLIER_QUOTES',
    'QUOTATION_PENDING_APPROVAL',
    'APPROVED',
    'ORDERED',
    'INVOICED',
    'CANCELLED'
);

CREATE TYPE document_type AS ENUM (
    'CUSTOMER_RFQ',
    'SUPPLIER_QUOTE',
    'KNOWLEDGE_DOC'
);

CREATE TYPE trade_doc_type AS ENUM (
    'SRFQ',
    'QUOTATION',
    'PO',
    'COMMERCIAL_INVOICE'
);

-- 동시성 안전한 문서번호 채번 시퀀스 (애플리케이션에서 'QUO-' || YYYY || '-' || LPAD(nextval::text, 3, '0') 조합)
CREATE SEQUENCE seq_case_no START 1;
CREATE SEQUENCE seq_srfq_no START 1;
CREATE SEQUENCE seq_quo_no START 1;
CREATE SEQUENCE seq_po_no START 1;
CREATE SEQUENCE seq_inv_no START 1;
```

### 4.2 기초 마스터 및 인증 테이블 (4개)

#### 1) `users` — 시스템 사용자
```sql
CREATE TABLE users (
    id              BIGSERIAL PRIMARY KEY,
    email           VARCHAR(255) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    full_name       VARCHAR(100) NOT NULL,
    role            user_role NOT NULL DEFAULT 'STAFF',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    last_login_at   TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

#### 2) `customers` — 해외 고객사 (SoT: TradeFlow AI)
```sql
CREATE TABLE customers (
    id                      BIGSERIAL PRIMARY KEY,
    company_name            VARCHAR(200) NOT NULL,
    country                 VARCHAR(100),
    contact_name            VARCHAR(100),
    contact_email           VARCHAR(255),
    phone                   VARCHAR(50),
    default_incoterms       VARCHAR(50) NOT NULL DEFAULT 'FOB Busan',
    default_payment_terms   VARCHAR(150) NOT NULL DEFAULT 'T/T 30 days',
    status                  VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
                            CHECK (status IN ('DRAFT', 'ACTIVE', 'INACTIVE')),
    is_new_customer         BOOLEAN NOT NULL DEFAULT FALSE,
    approved_by             BIGINT REFERENCES users(id),
    approved_at             TIMESTAMPTZ,
    notes                   TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uq_customers_company_name_lower ON customers (LOWER(company_name));
CREATE INDEX idx_customers_company_name_trgm ON customers USING gin (company_name gin_trgm_ops);
```

#### 3) `products_cache` — Mock ERP 품목/공급업체 동기화 캐시
```sql
CREATE TABLE products_cache (
    id              BIGSERIAL PRIMARY KEY,
    erp_product_id  BIGINT NOT NULL UNIQUE,
    part_number     VARCHAR(100) NOT NULL UNIQUE,
    product_name    VARCHAR(255) NOT NULL,
    category        VARCHAR(80),
    specification   TEXT,
    manufacturer    VARCHAR(150),
    unit            VARCHAR(20) NOT NULL DEFAULT 'EA',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    suppliers_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    synced_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_products_cache_part_number_trgm ON products_cache USING gin (part_number gin_trgm_ops);
CREATE INDEX idx_products_cache_product_name_trgm ON products_cache USING gin (product_name gin_trgm_ops);
```

#### 4) `product_trade_meta` — 품목별 무역 메타데이터 (SoT: TradeFlow AI)
```sql
CREATE TABLE product_trade_meta (
    id                  BIGSERIAL PRIMARY KEY,
    product_cache_id    BIGINT NOT NULL UNIQUE REFERENCES products_cache(id) ON DELETE CASCADE,
    hs_code             VARCHAR(20) NOT NULL,
    origin_country      VARCHAR(100) NOT NULL,
    notes               TEXT,
    updated_by          BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```
> **마크업률 원천 단일화**: 기본 마크업률은 품목별로 관리하지 않고 오직 `system_settings['default_markup_rate']`에서 조회한다. 담당자가 견적 작성/수정 시 조정한 마크업률은 `quotations.applied_markup_rate`에 저장한다.

---

### 4.3 거래 건 및 문서 분석 테이블 (3개)

#### 5) `rfq_cases` — 거래 건 (견적 요청 1건 단위 상태 관리)
```sql
CREATE TABLE rfq_cases (
    id                          BIGSERIAL PRIMARY KEY,
    case_no                     VARCHAR(32) NOT NULL UNIQUE,
    customer_id                 BIGINT REFERENCES customers(id),
    raw_customer_name           VARCHAR(200),
    source_document_id          BIGINT,  -- FK는 documents 생성 후 ALTER TABLE로 추가
    status                      case_status NOT NULL DEFAULT 'RECEIVED',
    previous_status             case_status,
    incoterms                   VARCHAR(50) NOT NULL DEFAULT 'FOB Busan',
    port_of_loading             VARCHAR(100) NOT NULL DEFAULT 'Busan, Republic of Korea',
    port_of_discharge           VARCHAR(100),
    requested_delivery_text     VARCHAR(200),
    requested_delivery_days     INTEGER CHECK (requested_delivery_days IS NULL OR requested_delivery_days > 0),
    requires_manual_surcharge   BOOLEAN NOT NULL DEFAULT FALSE,
    surcharge_amount            NUMERIC(12,2) NOT NULL DEFAULT 0.00 CHECK (surcharge_amount >= 0),
    surcharge_note              TEXT,
    surcharge_confirmed         BOOLEAN NOT NULL DEFAULT FALSE,
    selection_mode              VARCHAR(20) NOT NULL DEFAULT 'SINGLE'
                                CHECK (selection_mode IN ('SINGLE', 'SPLIT')),
    selected_supplier_id        BIGINT,  -- SINGLE 모드 확정 ERP supplier_id
    assigned_to                 BIGINT REFERENCES users(id),
    ordered_by                  BIGINT REFERENCES users(id),
    ordered_at                  TIMESTAMPTZ,
    cancel_reason               TEXT,
    cancelled_by                BIGINT REFERENCES users(id),
    cancelled_at                TIMESTAMPTZ,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_rfq_cases_status ON rfq_cases (status);
CREATE INDEX idx_rfq_cases_customer_id ON rfq_cases (customer_id);
CREATE INDEX idx_rfq_cases_created_at ON rfq_cases (created_at DESC);
```

#### 6) `rfq_case_items` — 거래 건 품목 라인아이템 (라인별 재고/조달 판정 단위)
```sql
CREATE TABLE rfq_case_items (
    id                      BIGSERIAL PRIMARY KEY,
    case_id                 BIGINT NOT NULL REFERENCES rfq_cases(id) ON DELETE CASCADE,
    line_no                 INTEGER NOT NULL CHECK (line_no >= 1),
    raw_product_name        VARCHAR(255) NOT NULL,
    raw_part_number         VARCHAR(100),
    product_cache_id        BIGINT REFERENCES products_cache(id),
    quantity                INTEGER NOT NULL CHECK (quantity > 0),
    unit                    VARCHAR(20) NOT NULL DEFAULT 'EA',
    erp_available_qty       INTEGER CHECK (erp_available_qty IS NULL OR erp_available_qty >= 0),
    fulfillment_source      VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                            CHECK (fulfillment_source IN ('PENDING', 'INVENTORY', 'PROCUREMENT')),
    confirmed_unit_cost     NUMERIC(12,2) CHECK (confirmed_unit_cost IS NULL OR confirmed_unit_cost >= 0),
    selected_supplier_id    BIGINT,
    selected_quote_item_id  BIGINT,  -- FK는 supplier_quote_items 생성 후 ALTER TABLE로 추가
    match_confidence        NUMERIC(5,2),
    is_uncertain            BOOLEAN NOT NULL DEFAULT FALSE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (case_id, line_no)
);

CREATE INDEX idx_rfq_case_items_case_id ON rfq_case_items (case_id);
CREATE INDEX idx_rfq_case_items_product_cache_id ON rfq_case_items (product_cache_id);
```

#### 7) `documents` — 업로드 문서 및 OCR/LLM 추출 결과
```sql
CREATE TABLE documents (
    id                  BIGSERIAL PRIMARY KEY,
    case_id             BIGINT REFERENCES rfq_cases(id) ON DELETE SET NULL,
    document_type       document_type NOT NULL,
    original_filename   VARCHAR(255) NOT NULL,
    storage_path        VARCHAR(500) NOT NULL,
    mime_type           VARCHAR(100) NOT NULL,
    file_size_bytes     BIGINT NOT NULL CHECK (file_size_bytes > 0),
    file_sha256         CHAR(64) NOT NULL UNIQUE,
    extraction_method   VARCHAR(20)
                        CHECK (extraction_method IN ('PYMUPDF', 'TESSERACT_OCR', 'OPENPYXL', 'PLAIN_TEXT')),
    raw_text            TEXT,
    ocr_confidence      NUMERIC(5,2) CHECK (ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 100)),
    is_uncertain        BOOLEAN NOT NULL DEFAULT FALSE,
    extracted_json      JSONB,
    uncertain_fields    JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_fields      JSONB NOT NULL DEFAULT '[]'::jsonb,
    injection_warning   BOOLEAN NOT NULL DEFAULT FALSE,
    review_status       VARCHAR(20) NOT NULL DEFAULT 'PENDING_REVIEW'
                        CHECK (review_status IN ('PENDING_REVIEW', 'CONFIRMED')),
    reviewed_by         BIGINT REFERENCES users(id),
    reviewed_at         TIMESTAMPTZ,
    uploaded_by         BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_documents_case_id ON documents (case_id);
CREATE INDEX idx_documents_type ON documents (document_type);

-- 순환 FK 연결
ALTER TABLE rfq_cases
    ADD CONSTRAINT fk_rfq_cases_source_document
    FOREIGN KEY (source_document_id) REFERENCES documents(id) ON DELETE SET NULL;
```

---

### 4.4 공급업체 조달 및 회신 비교 테이블 (3개)

#### 8) `supplier_rfqs` — 공급업체 견적 요청서 (`SRFQ`)
```sql
CREATE TABLE supplier_rfqs (
    id                  BIGSERIAL PRIMARY KEY,
    srfq_no             VARCHAR(32) NOT NULL UNIQUE,
    case_id             BIGINT NOT NULL REFERENCES rfq_cases(id) ON DELETE CASCADE,
    erp_supplier_id     BIGINT NOT NULL,
    erp_supplier_code   VARCHAR(50),
    supplier_name       VARCHAR(200) NOT NULL,
    supplier_email      VARCHAR(255),
    status              VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
                        CHECK (status IN ('DRAFT', 'SENT_CONFIRMED', 'QUOTED', 'OVERDUE', 'CANCELLED')),
    items_snapshot_json JSONB NOT NULL,
    due_date            DATE,
    email_subject       VARCHAR(255),
    email_body_draft    TEXT,
    pdf_storage_path    VARCHAR(500),
    reminder_draft      TEXT,
    created_by          BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_supplier_rfqs_case_id ON supplier_rfqs (case_id);
CREATE INDEX idx_supplier_rfqs_status_due ON supplier_rfqs (status, due_date);
```
> **기한 경과 처리 규칙**: `due_date < CURRENT_DATE`이고 연결된 `supplier_quotes`가 없는 경우 백그라운드 스케줄러나 `rfq_cases` 상태 전이(`NEEDS_CLARIFICATION`) 없이 `rfq_cases.status = 'WAITING_SUPPLIER_QUOTES'`를 유지하고, `supplier_rfqs.status = 'OVERDUE'` 마킹 및 `email_drafts`(`draft_type = 'SUPPLIER_REMINDER'`)만 생성한다.

#### 9) `supplier_quotes` — 공급업체 회신 견적 헤더 및 비교 결과
```sql
CREATE TABLE supplier_quotes (
    id                  BIGSERIAL PRIMARY KEY,
    case_id             BIGINT NOT NULL REFERENCES rfq_cases(id) ON DELETE CASCADE,
    supplier_rfq_id     BIGINT REFERENCES supplier_rfqs(id) ON DELETE SET NULL,
    document_id         BIGINT REFERENCES documents(id) ON DELETE SET NULL,
    erp_supplier_id     BIGINT NOT NULL,
    erp_supplier_code   VARCHAR(50),
    supplier_name       VARCHAR(200) NOT NULL,
    currency            CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    total_amount        NUMERIC(12,2) NOT NULL CHECK (total_amount >= 0),
    lead_time_days      INTEGER CHECK (lead_time_days IS NULL OR lead_time_days > 0),
    lead_time_text      VARCHAR(100),
    valid_until         DATE,
    is_complete_quote   BOOLEAN NOT NULL DEFAULT TRUE,
    comparison_rank     INTEGER,
    is_recommended      BOOLEAN NOT NULL DEFAULT FALSE,
    is_selected         BOOLEAN NOT NULL DEFAULT FALSE,
    has_origin_mismatch BOOLEAN NOT NULL DEFAULT FALSE,
    received_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    selected_by         BIGINT REFERENCES users(id),
    selected_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_supplier_quotes_case_id ON supplier_quotes (case_id);
CREATE INDEX idx_supplier_quotes_rank ON supplier_quotes (case_id, comparison_rank);
```

#### 10) `supplier_quote_items` — 공급업체 회신 품목별 단가·원산지
```sql
CREATE TABLE supplier_quote_items (
    id                      BIGSERIAL PRIMARY KEY,
    supplier_quote_id       BIGINT NOT NULL REFERENCES supplier_quotes(id) ON DELETE CASCADE,
    case_item_id            BIGINT NOT NULL REFERENCES rfq_case_items(id) ON DELETE CASCADE,
    product_cache_id        BIGINT REFERENCES products_cache(id),
    quantity                INTEGER NOT NULL CHECK (quantity > 0),
    unit_price              NUMERIC(12,2) NOT NULL CHECK (unit_price >= 0),
    line_total              NUMERIC(12,2) NOT NULL CHECK (line_total >= 0),
    quoted_origin           VARCHAR(100),
    origin_mismatch_flag    BOOLEAN NOT NULL DEFAULT FALSE,
    lead_time_days          INTEGER,
    notes                   TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (supplier_quote_id, case_item_id)
);

CREATE INDEX idx_supplier_quote_items_quote_id ON supplier_quote_items (supplier_quote_id);

-- rfq_case_items 지연 FK 연결
ALTER TABLE rfq_case_items
    ADD CONSTRAINT fk_rfq_case_items_selected_quote_item
    FOREIGN KEY (selected_quote_item_id) REFERENCES supplier_quote_items(id) ON DELETE SET NULL;
```

---

### 4.5 견적서·발주서·상업송장 테이블 (5개)

#### 11) `quotations` — 고객 견적서 (`QUOTATION`)
```sql
CREATE TABLE quotations (
    id                          BIGSERIAL PRIMARY KEY,
    quotation_no                VARCHAR(32) NOT NULL UNIQUE,
    case_id                     BIGINT NOT NULL REFERENCES rfq_cases(id) ON DELETE CASCADE,
    version                     INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    status                      VARCHAR(30) NOT NULL DEFAULT 'PENDING_APPROVAL'
                                CHECK (status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'SUPERSEDED')),
    currency                    CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    incoterms                   VARCHAR(50) NOT NULL DEFAULT 'FOB Busan',
    port_of_loading             VARCHAR(100) NOT NULL DEFAULT 'Busan, Republic of Korea',
    port_of_discharge           VARCHAR(100),
    delivery_terms              VARCHAR(150),
    payment_terms               VARCHAR(150) NOT NULL DEFAULT 'T/T 30 days',
    valid_until                 DATE NOT NULL,
    applied_markup_rate         NUMERIC(5,2) NOT NULL CHECK (applied_markup_rate >= 0),
    total_cost                  NUMERIC(12,2) NOT NULL CHECK (total_cost >= 0),
    total_sell                  NUMERIC(12,2) NOT NULL CHECK (total_sell > 0),
    surcharge_amount            NUMERIC(12,2) NOT NULL DEFAULT 0.00 CHECK (surcharge_amount >= 0),
    surcharge_note              VARCHAR(255),
    grand_total                 NUMERIC(12,2) NOT NULL,
    gross_profit                NUMERIC(12,2) NOT NULL,
    gross_margin_rate           NUMERIC(5,2) NOT NULL,
    min_gross_margin_threshold  NUMERIC(5,2) NOT NULL DEFAULT 15.00,
    is_below_min_margin         BOOLEAN NOT NULL DEFAULT FALSE,
    requires_manual_surcharge   BOOLEAN NOT NULL DEFAULT FALSE,
    surcharge_confirmed         BOOLEAN NOT NULL DEFAULT FALSE,
    pdf_storage_path            VARCHAR(500),
    email_reply_draft           TEXT,
    approved_by                 BIGINT REFERENCES users(id),
    approved_at                 TIMESTAMPTZ,
    approval_comment            TEXT,
    created_by                  BIGINT REFERENCES users(id),
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (grand_total = total_sell + surcharge_amount),
    UNIQUE (case_id, version)
);

CREATE INDEX idx_quotations_case_id ON quotations (case_id);
CREATE INDEX idx_quotations_status ON quotations (status);
```

#### 12) `quotation_items` — 고객 견적서 품목 명세
```sql
CREATE TABLE quotation_items (
    id                      BIGSERIAL PRIMARY KEY,
    quotation_id            BIGINT NOT NULL REFERENCES quotations(id) ON DELETE CASCADE,
    case_item_id            BIGINT NOT NULL REFERENCES rfq_case_items(id),
    product_cache_id        BIGINT NOT NULL REFERENCES products_cache(id),
    line_no                 INTEGER NOT NULL CHECK (line_no >= 1),
    part_number             VARCHAR(100) NOT NULL,
    product_name            VARCHAR(255) NOT NULL,
    hs_code                 VARCHAR(20) NOT NULL,
    origin_country          VARCHAR(100) NOT NULL,
    fulfillment_source      VARCHAR(20) NOT NULL CHECK (fulfillment_source IN ('INVENTORY', 'PROCUREMENT')),
    quantity                INTEGER NOT NULL CHECK (quantity > 0),
    unit                    VARCHAR(20) NOT NULL DEFAULT 'EA',
    unit_cost               NUMERIC(12,2) NOT NULL CHECK (unit_cost >= 0),
    markup_rate             NUMERIC(5,2) NOT NULL CHECK (markup_rate >= 0),
    unit_sell_price         NUMERIC(12,2) NOT NULL CHECK (unit_sell_price > 0),
    line_cost               NUMERIC(12,2) NOT NULL CHECK (line_cost >= 0),
    line_sell               NUMERIC(12,2) NOT NULL CHECK (line_sell > 0),
    origin_mismatch_flag    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (quotation_id, line_no)
);

CREATE INDEX idx_quotation_items_quotation_id ON quotation_items (quotation_id);
```

#### 13) `purchase_orders` — 발주서 (`PO`, 조달 품목 전용 + ERP 멱등성 키)
```sql
CREATE TABLE purchase_orders (
    id                  BIGSERIAL PRIMARY KEY,
    po_no               VARCHAR(32) NOT NULL UNIQUE,
    case_id             BIGINT NOT NULL REFERENCES rfq_cases(id),
    quotation_id        BIGINT NOT NULL REFERENCES quotations(id),
    erp_supplier_id         BIGINT NOT NULL,
    erp_supplier_code       VARCHAR(50),
    supplier_name           VARCHAR(200) NOT NULL,
    currency                CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    total_amount            NUMERIC(12,2) NOT NULL CHECK (total_amount >= 0),
    delivery_terms          VARCHAR(150),
    expected_delivery_date  DATE,
    payment_terms           VARCHAR(150),
    notes                   TEXT,
    status                  VARCHAR(30) NOT NULL DEFAULT 'CREATED'
                            CHECK (status IN ('CREATED', 'ERP_SYNC_PENDING', 'ERP_SYNCED', 'ERP_SYNC_FAILED', 'CANCELLED')),
    idempotency_key         UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    erp_po_id               BIGINT,
    erp_po_no               VARCHAR(32),
    erp_synced_at           TIMESTAMPTZ,
    pdf_storage_path        VARCHAR(500),
    created_by              BIGINT NOT NULL REFERENCES users(id),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_purchase_orders_case_id ON purchase_orders (case_id);
CREATE INDEX idx_purchase_orders_status ON purchase_orders (status);
CREATE UNIQUE INDEX uq_purchase_orders_case_supplier_active
    ON purchase_orders (case_id, erp_supplier_id)
    WHERE status != 'CANCELLED';
```

#### 14) `purchase_order_items` — 발주서 품목 (`PROCUREMENT` 품목만 저장)
```sql
CREATE TABLE purchase_order_items (
    id                  BIGSERIAL PRIMARY KEY,
    purchase_order_id   BIGINT NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    case_item_id        BIGINT NOT NULL REFERENCES rfq_case_items(id),
    product_cache_id    BIGINT NOT NULL REFERENCES products_cache(id),
    erp_product_id      BIGINT NOT NULL,
    line_no             INTEGER NOT NULL CHECK (line_no >= 1),
    part_number         VARCHAR(100) NOT NULL,
    product_name        VARCHAR(255) NOT NULL,
    quantity            INTEGER NOT NULL CHECK (quantity > 0),
    unit                VARCHAR(20) NOT NULL DEFAULT 'EA',
    unit_cost           NUMERIC(12,2) NOT NULL CHECK (unit_cost >= 0),
    line_total          NUMERIC(12,2) NOT NULL CHECK (line_total >= 0),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (purchase_order_id, line_no)
);

CREATE INDEX idx_purchase_order_items_po_id ON purchase_order_items (purchase_order_id);
```

#### 15) `commercial_invoices` — 상업송장 (`COMMERCIAL_INVOICE`)
```sql
CREATE TABLE commercial_invoices (
    id                  BIGSERIAL PRIMARY KEY,
    invoice_no          VARCHAR(32) NOT NULL UNIQUE,
    case_id             BIGINT NOT NULL REFERENCES rfq_cases(id),
    quotation_id        BIGINT NOT NULL REFERENCES quotations(id),
    customer_id         BIGINT NOT NULL REFERENCES customers(id),
    currency            CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    incoterms           VARCHAR(50) NOT NULL,
    port_of_loading     VARCHAR(100) NOT NULL,
    port_of_discharge   VARCHAR(100) NOT NULL,
    shipment_date       DATE NOT NULL,
    vessel_or_flight    VARCHAR(120),
    payment_terms       VARCHAR(150) NOT NULL,
    subtotal_amount     NUMERIC(12,2) NOT NULL CHECK (subtotal_amount > 0),
    surcharge_amount    NUMERIC(12,2) NOT NULL DEFAULT 0.00 CHECK (surcharge_amount >= 0),
    total_amount        NUMERIC(12,2) NOT NULL,
    items_snapshot_json JSONB NOT NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'ISSUED'
                        CHECK (status IN ('ISSUED', 'VOID')),
    pdf_storage_path    VARCHAR(500),
    issued_by           BIGINT NOT NULL REFERENCES users(id),
    issued_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (total_amount = subtotal_amount + surcharge_amount)
);

CREATE INDEX idx_commercial_invoices_case_id ON commercial_invoices (case_id);
CREATE INDEX idx_commercial_invoices_issued_at ON commercial_invoices (issued_at DESC);
CREATE UNIQUE INDEX uq_commercial_invoices_case_active
    ON commercial_invoices (case_id)
    WHERE status != 'VOID';
```

---

### 4.6 AI Agent 실행 이력, 확인 요청 및 이메일 초안 테이블 (4개)

#### 16) `agent_runs` — AI Agent 실행 세션
```sql
CREATE TABLE agent_runs (
    id                  BIGSERIAL PRIMARY KEY,
    case_id             BIGINT REFERENCES rfq_cases(id) ON DELETE CASCADE,
    resumed_from_run_id BIGINT NULL REFERENCES agent_runs(id) ON DELETE SET NULL,
    triggered_by        BIGINT REFERENCES users(id),
    trigger_source      VARCHAR(30) NOT NULL
                        CHECK (trigger_source IN ('USER_CHAT', 'DOCUMENT_UPLOAD', 'CLARIFICATION_RESUME', 'SUPPLIER_QUOTE_UPLOAD', 'FOLDER_AUTOMATION')),
    user_prompt         TEXT,
    start_case_status   case_status,
    end_case_status     case_status,
    run_status          VARCHAR(20) NOT NULL DEFAULT 'RUNNING'
                        CHECK (run_status IN ('RUNNING', 'PAUSED', 'COMPLETED', 'FAILED')),
    stop_reason         VARCHAR(40)
                        CHECK (stop_reason IS NULL OR stop_reason IN (
                            'NEEDS_CLARIFICATION',
                            'WAITING_SUPPLIER_QUOTES',
                            'QUOTATION_CREATED',
                            'COMPLETED',
                            'MAX_STEPS_REACHED',
                            'ERROR'
                        )),
    summary_message     TEXT,
    error_message       TEXT,
    step_count          INTEGER NOT NULL DEFAULT 0,
    llm_model           VARCHAR(100),
    total_tokens        INTEGER NOT NULL DEFAULT 0,
    started_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at         TIMESTAMPTZ
);

CREATE INDEX idx_agent_runs_case_id ON agent_runs (case_id, started_at DESC);
CREATE INDEX idx_agent_runs_status ON agent_runs (run_status);
CREATE INDEX idx_agent_runs_resumed_from ON agent_runs (resumed_from_run_id);
```
> **종료 및 재개 규칙**:
> - `PAUSED`: 담당자 확인 대기(`NEEDS_CLARIFICATION`) 또는 공급업체 회신 대기(`WAITING_SUPPLIER_QUOTES`).
> - `COMPLETED`: 견적 초안 생성 완료(`QUOTATION_CREATED`) 또는 일반 작업 완료(`COMPLETED`).
> - `FAILED`: 최대 스텝(`12`) 도달(`MAX_STEPS_REACHED`) 또는 오류(`ERROR`).
> - 재개(Resume) 시 기존 `agent_runs` 행을 수정하지 않고 **항상 신규 `agent_runs` 행을 생성**하여 `resumed_from_run_id`로 직전 실행과 연결한다.

#### 17) `agent_tool_calls` — AI Agent 도구 호출 감사 로그 (12종 Allowlist 제약 + 차단 감사 허용)
```sql
CREATE TABLE agent_tool_calls (
    id                  BIGSERIAL PRIMARY KEY,
    agent_run_id        BIGINT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    step_no             INTEGER NOT NULL CHECK (step_no >= 1),
    tool_name           VARCHAR(64) NOT NULL,
    input_args_json     JSONB NOT NULL,
    output_result_json  JSONB,
    status              VARCHAR(20) NOT NULL CHECK (status IN ('SUCCESS', 'FAILED', 'BLOCKED')),
    error_message       TEXT,
    duration_ms         INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (
        status = 'BLOCKED'
        OR tool_name IN (
            'analyze_document',
            'search_customer',
            'create_customer_draft',
            'search_product',
            'check_inventory',
            'request_supplier_quote',
            'compare_supplier_quotes',
            'calculate_price',
            'create_quotation',
            'search_knowledge',
            'ask_user',
            'draft_email'
        )
    )
);

CREATE INDEX idx_agent_tool_calls_run_id ON agent_tool_calls (agent_run_id, step_no);
```

#### 18) `pending_clarifications` — 담당자 확인 요청 큐
```sql
CREATE TABLE pending_clarifications (
    id                  BIGSERIAL PRIMARY KEY,
    case_id             BIGINT NOT NULL REFERENCES rfq_cases(id) ON DELETE CASCADE,
    agent_run_id        BIGINT REFERENCES agent_runs(id) ON DELETE SET NULL,
    clarification_type  VARCHAR(40) NOT NULL
                        CHECK (clarification_type IN (
                            'NEW_CUSTOMER',
                            'PRODUCT_MISMATCH',
                            'UNREGISTERED_PRICE_OR_SUPPLIER',
                            'ORIGIN_MISMATCH',
                            'INCOTERMS_SURCHARGE',
                            'OCR_UNCERTAIN',
                            'OTHER'
                        )),
    target_case_item_id BIGINT REFERENCES rfq_case_items(id) ON DELETE CASCADE,
    question_text       TEXT NOT NULL,
    options_json        JSONB NOT NULL DEFAULT '[]'::jsonb,
    status              VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'RESOLVED', 'DISMISSED')),
    response_json       JSONB,
    resolved_by         BIGINT REFERENCES users(id),
    resolved_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_pending_clarifications_case_status ON pending_clarifications (case_id, status);
```

#### 19) `email_drafts` — 영문 이메일 초안 저장소 (실제 발송 제외)
```sql
CREATE TABLE email_drafts (
    id                      BIGSERIAL PRIMARY KEY,
    case_id                 BIGINT NOT NULL REFERENCES rfq_cases(id) ON DELETE CASCADE,
    draft_type              VARCHAR(32) NOT NULL
                            CHECK (draft_type IN (
                                'SUPPLIER_RFQ',
                                'SUPPLIER_REMINDER',
                                'CUSTOMER_QUOTATION_REPLY',
                                'CLARIFICATION_REQUEST'
                            )),
    recipient_name          VARCHAR(200),
    recipient_email         VARCHAR(255),
    subject                 VARCHAR(300) NOT NULL,
    body                    TEXT NOT NULL,
    created_by_agent_run_id BIGINT REFERENCES agent_runs(id) ON DELETE SET NULL,
    created_by_user_id      BIGINT REFERENCES users(id),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_email_drafts_case_created ON email_drafts (case_id, created_at DESC);
```

---

### 4.7 RAG 지식검색, ERP 로그, 자동화 및 설정 테이블 (5개)

#### 20) `knowledge_documents` — 사내 지식 문서 메타데이터
```sql
CREATE TABLE knowledge_documents (
    id                  BIGSERIAL PRIMARY KEY,
    document_id         BIGINT REFERENCES documents(id) ON DELETE SET NULL,
    title               VARCHAR(255) NOT NULL,
    category            VARCHAR(50) NOT NULL
                        CHECK (category IN ('SALES_POLICY', 'QUOTATION_GUIDE', 'PRODUCT_CATALOG', 'CUSTOMER_GUIDE', 'TRADE_MANUAL', 'OTHER')),
    original_filename   VARCHAR(255) NOT NULL,
    storage_path        VARCHAR(500) NOT NULL,
    file_sha256         CHAR(64) NOT NULL UNIQUE,
    page_count          INTEGER CHECK (page_count IS NULL OR page_count >= 1),
    chunk_count         INTEGER NOT NULL DEFAULT 0,
    index_status        VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                        CHECK (index_status IN ('PENDING', 'INDEXED', 'FAILED')),
    error_message       TEXT,
    uploaded_by         BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

#### 21) `knowledge_chunks` — 페이지 단위 RAG 벡터 청크 (`pgvector`)
```sql
CREATE TABLE knowledge_chunks (
    id                      BIGSERIAL PRIMARY KEY,
    knowledge_document_id   BIGINT NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
    page_number             INTEGER NOT NULL CHECK (page_number >= 1),
    chunk_index             INTEGER NOT NULL DEFAULT 0 CHECK (chunk_index >= 0),
    content                 TEXT NOT NULL,
    token_count             INTEGER,
    embedding               vector(768) NOT NULL,
    metadata_json           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (knowledge_document_id, page_number, chunk_index)
);

CREATE INDEX idx_knowledge_chunks_doc_page ON knowledge_chunks (knowledge_document_id, page_number);

-- HNSW 코사인 유사도 인덱스 (소규모~중규모 데이터셋에서 학습/재빌드 없이 높은 재현율 제공)
CREATE INDEX idx_knowledge_chunks_embedding_hnsw
    ON knowledge_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
```

> **임베딩 모델 및 벡터 인덱스 선정 사유 (HNSW vs IVFFlat)**:
> 임베딩은 **`gemini-embedding-2`** (`output_dimensionality = 768`, 자동 정규화)를 사용하여 `vector(768)` 컬럼에 저장한다. 초기 사내 문서 5~50종(수백~수천 청크) 환경에서는 IVFFlat이 사전 `lists` 클러스터링 학습과 충분한 행 수를 요구하는 반면, **HNSW (`vector_cosine_ops`)** 는 빈 테이블에서 바로 생성 가능하며 동적 삽입 시 재빌드가 필요 없다. 향후 10만 청크 이상 대용량 확장 시 메모리 절감이 필요하면 IVFFlat(`lists = sqrt(N)`)으로 전환할 수 있다.

#### 22) `erp_sync_logs` — Mock ERP 연동 및 재시도 감사 로그
```sql
CREATE TABLE erp_sync_logs (
    id                  BIGSERIAL PRIMARY KEY,
    sync_type           VARCHAR(40) NOT NULL
                        CHECK (sync_type IN ('PRODUCTS_SYNC', 'SUPPLIERS_SYNC', 'INVENTORY_CHECK', 'PO_REGISTER', 'PRICE_HISTORY_UPDATE')),
    direction           VARCHAR(10) NOT NULL CHECK (direction IN ('PULL', 'PUSH')),
    entity_type         VARCHAR(40),
    entity_id           BIGINT,
    idempotency_key     UUID,
    request_payload     JSONB,
    response_payload    JSONB,
    http_status         INTEGER,
    status              VARCHAR(20) NOT NULL CHECK (status IN ('SUCCESS', 'FAILED', 'RETRYING')),
    retry_count         INTEGER NOT NULL DEFAULT 0,
    error_message       TEXT,
    duration_ms         INTEGER,
    triggered_by        BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_erp_sync_logs_type_created ON erp_sync_logs (sync_type, created_at DESC);
CREATE INDEX idx_erp_sync_logs_status ON erp_sync_logs (status);
CREATE INDEX idx_erp_sync_logs_idempotency ON erp_sync_logs (idempotency_key);
```

#### 23) `automation_jobs` — 폴더 감시 RPA 및 반복 자동화 실행 이력
```sql
CREATE TABLE automation_jobs (
    id                  BIGSERIAL PRIMARY KEY,
    job_type            VARCHAR(40) NOT NULL
                        CHECK (job_type IN ('WATCH_CUSTOMER_RFQ', 'WATCH_SUPPLIER_QUOTE', 'ERP_SCHEDULED_SYNC', 'PLAYWRIGHT_ERP_CHECK')),
    watched_file_path   VARCHAR(500),
    file_sha256         CHAR(64),
    document_id         BIGINT REFERENCES documents(id) ON DELETE SET NULL,
    case_id             BIGINT REFERENCES rfq_cases(id) ON DELETE SET NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'QUEUED'
                        CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'SKIPPED_DUPLICATE', 'FAILED')),
    attempt_count       INTEGER NOT NULL DEFAULT 1,
    result_summary      TEXT,
    error_message       TEXT,
    started_at          TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 동일 파일 SHA-256의 중복 자동화 실행 방지 (성공/진행 중인 잡 존재 시 중복 삽입 차단)
CREATE UNIQUE INDEX uq_automation_jobs_active_hash
    ON automation_jobs (job_type, file_sha256)
    WHERE file_sha256 IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'SUCCEEDED');

CREATE INDEX idx_automation_jobs_status_created ON automation_jobs (status, created_at DESC);
```

#### 24) `system_settings` — 중앙 정책 및 AI 설정값
```sql
CREATE TABLE system_settings (
    key         VARCHAR(100) PRIMARY KEY,
    value_json  JSONB NOT NULL,
    description TEXT,
    updated_by  BIGINT REFERENCES users(id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

---

## 5. `mock_erp` DB 스키마 상세 (6개 테이블)

`mock_erp` 데이터베이스는 Mock ERP FastAPI 서비스 전용이며, `tradeflow` DB와 독립적으로 마이그레이션·운영된다.

```sql
\c mock_erp
CREATE SEQUENCE seq_erp_po_no START 1;
```

#### 1) `erp_products` — ERP 품목 원장
```sql
CREATE TABLE erp_products (
    id              BIGSERIAL PRIMARY KEY,
    part_number     VARCHAR(100) NOT NULL UNIQUE,
    product_name    VARCHAR(255) NOT NULL,
    category        VARCHAR(80),
    specification   TEXT,
    manufacturer    VARCHAR(150),
    unit            VARCHAR(20) NOT NULL DEFAULT 'EA',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

#### 2) `erp_suppliers` — ERP 공급업체 원장
```sql
CREATE TABLE erp_suppliers (
    id                      BIGSERIAL PRIMARY KEY,
    supplier_code           VARCHAR(50) NOT NULL UNIQUE,
    supplier_name           VARCHAR(200) NOT NULL,
    country                 VARCHAR(100),
    contact_name            VARCHAR(100),
    contact_email           VARCHAR(255),
    phone                   VARCHAR(50),
    default_lead_time_days  INTEGER NOT NULL DEFAULT 21 CHECK (default_lead_time_days > 0),
    payment_terms           VARCHAR(150) NOT NULL DEFAULT 'T/T 30 days',
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

#### 3) `erp_product_suppliers` — 품목별 등록 공급업체 매핑
```sql
CREATE TABLE erp_product_suppliers (
    id                      BIGSERIAL PRIMARY KEY,
    product_id              BIGINT NOT NULL REFERENCES erp_products(id) ON DELETE CASCADE,
    supplier_id             BIGINT NOT NULL REFERENCES erp_suppliers(id) ON DELETE CASCADE,
    supplier_part_number    VARCHAR(100),
    last_unit_price         NUMERIC(12,2) CHECK (last_unit_price IS NULL OR last_unit_price >= 0),
    currency                CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    lead_time_days          INTEGER CHECK (lead_time_days IS NULL OR lead_time_days > 0),
    is_preferred            BOOLEAN NOT NULL DEFAULT FALSE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (product_id, supplier_id)
);

CREATE INDEX idx_erp_product_suppliers_product ON erp_product_suppliers (product_id);
CREATE INDEX idx_erp_product_suppliers_supplier ON erp_product_suppliers (supplier_id);
```

#### 4) `erp_inventory` — ERP 가용재고 원장 (SoT: Mock ERP)
```sql
CREATE TABLE erp_inventory (
    id                  BIGSERIAL PRIMARY KEY,
    product_id          BIGINT NOT NULL UNIQUE REFERENCES erp_products(id) ON DELETE CASCADE,
    warehouse_code      VARCHAR(50) NOT NULL DEFAULT 'BUSAN-MAIN',
    on_hand_qty         INTEGER NOT NULL DEFAULT 0 CHECK (on_hand_qty >= 0),
    reserved_qty        INTEGER NOT NULL DEFAULT 0 CHECK (reserved_qty >= 0),
    available_qty       INTEGER GENERATED ALWAYS AS (on_hand_qty - reserved_qty) STORED,
    avg_purchase_price  NUMERIC(12,2) CHECK (avg_purchase_price IS NULL OR avg_purchase_price >= 0),
    currency            CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (on_hand_qty >= reserved_qty)
);
```

#### 5) `erp_purchase_orders` — ERP 발주 원장 (`UNIQUE(idempotency_key)` 멱등성 보장)
```sql
CREATE TABLE erp_purchase_orders (
    id                  BIGSERIAL PRIMARY KEY,
    erp_po_no               VARCHAR(32) NOT NULL UNIQUE,
    external_po_no          VARCHAR(32) NOT NULL,
    idempotency_key         UUID NOT NULL UNIQUE,
    request_payload_hash    CHAR(64) NOT NULL,
    supplier_id             BIGINT NOT NULL REFERENCES erp_suppliers(id),
    currency                CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    total_amount            NUMERIC(12,2) NOT NULL CHECK (total_amount >= 0),
    expected_delivery_date  DATE,
    items_json              JSONB NOT NULL,
    status                  VARCHAR(20) NOT NULL DEFAULT 'REGISTERED'
                            CHECK (status IN ('REGISTERED', 'CONFIRMED', 'RECEIVED', 'CANCELLED')),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_erp_purchase_orders_supplier ON erp_purchase_orders (supplier_id);
CREATE INDEX idx_erp_purchase_orders_external_po ON erp_purchase_orders (external_po_no);
```

#### 6) `erp_purchase_price_history` — ERP 구매단가 이력 (SoT: Mock ERP)
```sql
CREATE TABLE erp_purchase_price_history (
    id              BIGSERIAL PRIMARY KEY,
    product_id      BIGINT NOT NULL REFERENCES erp_products(id) ON DELETE CASCADE,
    supplier_id     BIGINT NOT NULL REFERENCES erp_suppliers(id) ON DELETE CASCADE,
    unit_price      NUMERIC(12,2) NOT NULL CHECK (unit_price > 0),
    currency        CHAR(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    source_po_id    BIGINT REFERENCES erp_purchase_orders(id) ON DELETE SET NULL,
    effective_date  DATE NOT NULL DEFAULT CURRENT_DATE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_erp_price_history_prod_date ON erp_purchase_price_history (product_id, effective_date DESC);
```

---

## 6. 인덱스, 멱등성 및 중복 방지 전략 요약

| 메커니즘 | 대상 테이블 / 인덱스 | 동작 방식 |
|---|---|---|
| **벡터 유사도 검색 (RAG)** | `knowledge_chunks (embedding)` — `HNSW (vector_cosine_ops)` | `gemini-embedding-2` (768d, 자동 정규화) 코사인 거리 `<=>` 연산 가속, `similarity = 1 - (embedding <=> $1)` >= `0.65` (잠정값, STEP 7 실측 튜닝) 필터 |
| **품목/거래처 퍼지 검색** | `products_cache(part_number, product_name)`, `customers(company_name)` — `GIN (gin_trgm_ops)` | `"Hydraulic Pump HP200A"` 같은 오타·변형 품명 입력 시 유사도(`similarity()`) 상위 후보 고속 조회 |
| **ERP 발주 멱등성** | `erp_purchase_orders (idempotency_key UNIQUE, request_payload_hash)`, `purchase_orders (idempotency_key UNIQUE)` | 동일 `Idempotency-Key` 재시도 시 `request_payload_hash` 일치하면 기존 ERP PO 반환(이중 발주 차단), 페이로드 불일치 시 `409 Conflict` |
| **활성 PO·인보이스 단일성** | `uq_purchase_orders_case_supplier_active`, `uq_commercial_invoices_case_active` | 동일 거래 건·공급업체의 중복 활성 PO(`status != 'CANCELLED'`) 및 동일 거래 건의 중복 활성 인보이스(`status != 'VOID'`) 차단 |
| **문서 파일 중복 방지** | `documents (file_sha256 UNIQUE)`, `knowledge_documents (file_sha256 UNIQUE)` | 업로드/감시 시 SHA-256 계산 -> 이미 존재하면 신규 저장 대신 기존 문서 ID 반환 또는 `SKIPPED_DUPLICATE` 기록 |
| **자동화 잡 중복 방지** | `automation_jobs` 부분 유니크 인덱스 `(job_type, file_sha256)` | 실패(`FAILED`)한 잡은 재시도 허용하되, `QUEUED`/`RUNNING`/`SUCCEEDED` 상태의 동일 파일 중복 실행 차단 |
| **문서번호 채번 정합성** | PostgreSQL `SEQUENCE` (`seq_quo_no`, `seq_po_no` 등) + `UNIQUE` | 동시 요청에서도 번호 충돌 없는 원자적 채번 (`QUO-2026-001`) |

---

## 7. 가상 데모 시나리오용 초기 시드 데이터 (Seed Data Plan)

`00_proposal.md`의 가상 시연 흐름(기본 조달, 재고 충족 단축, 혼합 조달, 5대 Agent 분기, CIF 수동 부대비용, RAG 질의)을 즉시 검증할 수 있도록 아래 시드 데이터를 제공한다. (모두 가상 데이터이며 실제 기업·거래처 정보를 포함하지 않음)

### 7.1 `tradeflow.users` (2명)

| `email` | `full_name` | `role` | 용도 |
|---|---|---|---|
| `staff@tradeflow.local` | 김민수 (해외영업 담당) | `STAFF` | 일반 업무 처리, 정상 마진 견적 승인, 저마진 승인 `403` 차단 검증 |
| `manager@tradeflow.local` | 박지현 (해외영업 팀장) | `MANAGER` | 신규 거래처 승인, 저마진 예외 승인, 환경설정·지식문서 관리 |

*(시드 스크립트는 개발/데모용 비밀번호를 `bcrypt`/`argon2`로 해싱하여 삽입하며, 비밀번호 원문은 코드/문서에 하드코딩하지 않고 환경변수 또는 로컬 dev seed 기본값으로 주입한다.)*

### 7.2 `tradeflow.customers` (2개사)

| `company_name` | `country` | `default_incoterms` | `default_payment_terms` | `status` | 시연 용도 |
|---|---|---|---|---|---|
| `Ocean Marine Engineering` | Singapore | `FOB Busan` | `T/T 30 days` | `ACTIVE` | `00_proposal.md` 핵심 시연 거래처 (`RFQ-2026-001.pdf`) |
| `Pacific Vessel Services` | Malaysia | `CIF Port Klang` | `T/T 30 days` | `ACTIVE` | 비-FOB(`CIF`) 수동 부대비용 플래그 검증용 |

*(신규 거래처 분기 시연은 미등록 회사명 예: `Nordic Shipyards AS`가 포함된 RFQ 업로드로 검증한다.)*

### 7.3 `mock_erp` 품목·재고·공급업체 및 `tradeflow.product_trade_meta`

#### 품목 및 재고 (`erp_products` + `erp_inventory` + `product_trade_meta`)

| `part_number` | `product_name` | `manufacturer` | `on_hand` / `reserved` / **`available_qty`** | `avg_purchase_price` (USD) | `hs_code` | `origin_country` | 시연 시나리오 |
|---|---|---|---:|---:|---|---|---|
| `HP-200` | `Hydraulic Pump HP-200` | Kagawa Marine Machinery | `0 / 0 / 0` | `NULL` | `8413.60` | `Japan` | 기본 시연: 재고 부족 -> 전량 공급업체 조달 |
| `BV-150` | `Ball Valve BV-150` | Hanbit Valve Co. | `0 / 0 / 0` | `NULL` | `8481.80` | `Republic of Korea` | 기본 시연: 재고 부족 -> 전량 공급업체 조달 |
| `HP-200A-KIT` | `Hydraulic Pump HP-200A Repair Kit` | Kagawa Marine Machinery | `50 / 0 / 50` | `80.00` | `8413.91` | `Japan` | ① 품목 불일치(`"HP200A"`) 유사 후보 ② 재고 충족 단축 경로(`RECEIVED -> QUOTATION_PENDING_APPROVAL`) |
| `SG-300` | `Shaft Seal Gasket SG-300` | Busan Marine Seal | `100 / 0 / 100` | `18.00` | `8484.20` | `Republic of Korea` | 혼합 조달 시연 (`HP-200` 조달 + `SG-300` 재고 -> PO는 `HP-200`만 포함) |
| `MP-900` | `Marine Pressure Sensor MP-900` | Rhine Marine Instruments | `0 / 0 / 0` | `NULL` | `9026.20` | `Germany` | 분기 시나리오 3 ("단가 미등록": 공급업체/구매이력 0건) |

#### 공급업체 (`erp_suppliers`) 및 품목 매핑 (`erp_product_suppliers`)

| `supplier_code` | `supplier_name` | `country` | `default_lead_time_days` | 등록 품목 및 과거 참고 단가 (USD) | 시연 회신 비교 값 (`00_proposal.md`) |
|---|---|---|---:|---|---|
| `SUP-001` | `Demo Parts Supplier` | Republic of Korea | `21` (3주) | `HP-200` (`$200.00`), `BV-150` (`$52.00`), `SG-300` (`$18.00`) | HP-200 `$200`, BV-150 `$52`, 총 `$3,040`, 납기 3주 (**추천 1순위**) |
| `SUP-002` | `Sample Marine Supply` | Republic of Korea | `35` (5주) | `HP-200` (`$205.00`), `BV-150` (`$50.00`), `HP-200A-KIT` (`$82.00`) | HP-200 `$205`, BV-150 `$50`, 총 `$3,050`, 납기 5주 (2순위) |

### 7.4 `tradeflow.knowledge_documents` (사내 가상 규정 문서 5종)

시드 단계에서 5종 PDF 파일을 생성(ReportLab)하여 저장소에 배치하고 페이지 단위 청킹 + 임베딩을 완료한다.

| # | `original_filename` | `category` | 핵심 수록 내용 (RAG 인용 검증용) |
|---:|---|---|---|
| 1 | `해외영업_업무규정.pdf` | `SALES_POLICY` | 3페이지: 신규 거래처 기본 결제 조건(선금 30%, 출하 전 잔금 70%), 예외 외상 거래 시 부서장(`MANAGER`) 승인 필수 |
| 2 | `견적서_작성_지침.pdf` | `QUOTATION_GUIDE` | 기본 마크업률 25.00%(구매단가 기준), 최저 매출총이익률 15.00%(판매가 기준), 미달 시 팀장 예외 승인, FOB 기본 및 CIF 부대비용 수동 확인 |
| 3 | `품목_카탈로그.pdf` | `PRODUCT_CATALOG` | `HP-200`, `BV-150`, `HP-200A-KIT`, `SG-300`, `MP-900`의 규격·부품번호·제조사 정보 (단가 미등록 `MP-900`의 제조사 `Rhine Marine Instruments` 포함) |
| 4 | `거래처_관리지침.pdf` | `CUSTOMER_GUIDE` | 7페이지: 신규 거래처 등록 초안 작성 절차, 사업자/신용 확인 항목 및 관리자 최종 승인 기준 |
| 5 | `무역업무_매뉴얼.pdf` | `TRADE_MANUAL` | SRFQ 발송·회신 비교·PO 발주·검수/선적 버퍼(1주)·상업송장(HS 코드·원산지·선적일) 발행 절차 |

### 7.5 `tradeflow.system_settings` 기본 시드값 (12개 Canonical 키)

```sql
INSERT INTO system_settings (key, value_json, description) VALUES
('default_markup_rate',                '25.00',                                   '기본 마크업률 (구매단가 대비 %, NUMERIC(5,2))'),
('min_gross_margin_rate',              '15.00',                                   '최저 매출총이익률 (판매가 대비 %, 미만 시 MANAGER 예외 승인)'),
('quotation_validity_days',            '30',                                      '견적서 기본 유효기간 (일)'),
('inspection_shipping_buffer_days',    '7',                                       '공급업체 납기 + 검수·선적 준비 버퍼 (일)'),
('supplier_quote_due_days',            '5',                                       '공급업체 견적 회신 기본 기한 (영업일 기준 일수)'),
('ocr_confidence_threshold',           '70.00',                                   'OCR 신뢰도 경고 임계치 (%)'),
('rag_similarity_threshold',           '0.65',                                    'RAG 코사인 유사도 최소 근거 임계치 (잠정값, STEP 7 샘플 5종 실측 튜닝)'),
('rag_top_k',                          '5',                                       'RAG 최대 검색 청크 수'),
('agent_max_steps',                    '12',                                      'AI Agent 단일 실행 최대 도구 호출 스텝 수'),
('new_customer_default_payment_terms', '"30% Advance, 70% Prior to Shipment"',    '신규 거래처 기본 결제 조건'),
('supplier_comparison_policy',         '"TOTAL_COST_ASC_THEN_LEAD_TIME_ASC"',     '공급업체 견적 비교 정렬 정책 (총액 최저 -> 납기 최단)'),
('gemini_model',                       '"gemini-3.5-flash-lite"',                 '기본 Gemini LLM 모델 식별자');
```
