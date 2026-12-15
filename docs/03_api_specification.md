# TradeFlow AI — API 명세서 (STEP 1)

> [!NOTE]
> 본 문서는 **초기 단계(STEP 1) 설계 기준서**입니다.
> 최종 구현 기준 수치 및 모듈 경로(총 32개 테이블, 11종 금지 Agent 도구, RAG 임계값 `0.70`, `backend/app/services/agent_service.py`·`agent_tools.py`, S1–S5 보안 하드닝)는 [`README.md`](../README.md)의 **초기 설계서(`docs/01~04`) 대비 최종 구현 변경 요약**을 참고하세요.

- 문서 버전: v1.1 (Canonical Alignment)
- 기준 문서: [`docs/00_proposal.md`](./00_proposal.md), [`docs/01_functional_and_state_spec.md`](./01_functional_and_state_spec.md), [`docs/02_database_design.md`](./02_database_design.md)
- 작성일: 2026-12-11
- 대상 서비스:
  - TradeFlow AI Backend (`FastAPI`, Port `8000`, Prefix `/api/v1`)
  - Mock ERP Service (`FastAPI`, Port `8001`, Prefix `/erp/v1`)
  - AI Agent Tool Interface (Internal Function Calling Schema, 12 Tools)

---

## 1. 아키텍처 경계 및 API 설계 원칙

TradeFlow AI는 **AI 추론**, **결정론적 비즈니스 로직**, **인증된 담당자 승인(Human-in-the-Loop)**의 경계를 API 레벨에서 엄격히 분리한다.

| 계층 | 담당 역할 | 실행 방식 | 비고 |
|---|---|---|---|
| **문서 추출 AI** | PDF/이미지에서 거래처·품목·수량·단가·인코텀즈 구조화 추출 | Gemini Structured Output (**`tools=[]` 도구 비활성화**) | 업로드 문서 원문을 `<untrusted_document_data>` 경계로 격리하여 Prompt Injection 차단 |
| **AI Agent** | 상황 판단, 사내 DB/ERP 조회, 초안 작성, 담당자 확인 요청 | 허용된 **12개 Tool**만 호출 (Read / Draft / Pause) | 승인·수주확정·발주·송장 생성·설정 변경 도구 미제공. 가격·수량·결제조건은 DB 강제 참조 |
| **결정론적 Python 서비스** | 재고 판정, 공급업체 비교, 마크업 판매단가 계산, 매출총이익률 판정, PDF 생성 | 순수 Python (`Decimal` 연산, DB 데이터 및 `system_settings` 기반) | AI는 `case_id`로 도구를 호출만 하며 원가·수량·계산식·마크업률을 임의 전달/변경 불가 |
| **Human-only REST API** | 거래처 승인, 공급업체 선정 확정, 견적 승인/반려, 수주 확정, PO/송장 생성, 설정 변경 | JWT 인증 + RBAC (`STAFF` / `MANAGER`) | Agent가 직접 호출 불가, 프론트엔드 사용자 액션으로만 실행 |

### 1.1 핵심 도메인 규약 (Canonical Conventions)

- **Primary Key 규약**: 모든 DB 엔티티 ID(`user_id`, `customer_id`, `product_id`, `document_id`, `case_id`, `case_item_id`, `clarification_id`, `srfq_id`, `supplier_quote_id`, `quotation_id`, `po_id`, `invoice_id`, `agent_run_id`, `email_draft_id`, `knowledge_doc_id`, `job_id`, `log_id`)는 `BIGSERIAL`에 대응하는 **정수(`integer`)**를 사용한다. 업무 문서번호(`case_no`, `srfq_no`, `quotation_no`, `po_no`, `invoice_no`, `erp_po_no`), 품목번호(`part_number`), 공급업체 코드(`erp_supplier_code`)는 별도 `string` 필드로 분리한다.
- **Idempotency-Key 규약**: ERP 발주 등록 헤더 `Idempotency-Key` 및 DB 컬럼 `idempotency_key`는 반드시 **RFC 4122 UUID** 문자열(예: `"6b1c9e40-8a12-4d3b-9f21-5e7a0c1b2d3e"`)을 사용한다.
- **Case Status (`case_status`)**: `RECEIVED`, `NEEDS_CLARIFICATION`, `WAITING_SUPPLIER_QUOTES`, `QUOTATION_PENDING_APPROVAL`, `APPROVED`, `ORDERED`, `INVOICED`, `CANCELLED`
- **User Role (`user_role`)**: `STAFF`, `MANAGER`
- **Document Type (`document_type`)**: `CUSTOMER_RFQ`, `SUPPLIER_QUOTE`, `KNOWLEDGE_DOC`
- **Trade Document Type (`trade_doc_type`)**: `SRFQ`, `QUOTATION`, `PO`, `COMMERCIAL_INVOICE`
- **Extraction Method (`extraction_method`)**: `PYMUPDF`, `TESSERACT_OCR`, `OPENPYXL`, `PLAIN_TEXT`
- **OCR Confidence Scale**: `0.00` ~ `100.00` 백분율(`NUMERIC(5,2)`). 텍스트 PDF(`PYMUPDF`)는 `"100.00"`, `ocr_confidence_threshold` (`"70.00"`) 미만은 `is_uncertain: true`로 표시한다.
- **Line Sourcing (`fulfillment_source`)**: `PENDING`, `INVENTORY`, `PROCUREMENT` (품목 단위 판정, 부분 출고 불가. `available_qty >= quantity`이면 `INVENTORY`, 부족하면 전량 `PROCUREMENT`, 발주서에는 `PROCUREMENT` 품목만 포함).
- **리드타임 단위**: 모든 API 및 Agent Tool에서 **일(`days`)** 단위를 표준으로 사용한다 (`lead_time_days`, `requested_delivery_days`, `inspection_shipping_buffer_days: 7`).
- **통화 및 정밀도**:
  - 단일 통화 `USD` 고정 (환율 계산 제외).
  - DB는 금액 `NUMERIC(12,2)`, 비율 `NUMERIC(5,2)` 저장.
  - JSON 응답에서 금액·비율은 소수점 둘째 자리 고정 문자열(`"3800.00"`, `"25.00"`)로 직렬화하며, 요청 바디는 문자열·숫자 모두 허용해 서버에서 `Decimal`로 파싱한다.
- **가격 계산 공식 및 마크업률 원천**:
  - 기본 마크업률은 오직 `system_settings['default_markup_rate']` (`25.00`)에서만 조회한다(`product_trade_meta`에는 마크업 컬럼을 두지 않음). 담당자가 견적 생성·수정 시 입력한 마크업률은 `quotations.applied_markup_rate`에 영구 저장된다.
  - `calculate_price` 도구는 오직 `{ "case_id": integer }`만 입력으로 받는다.
  - `unit_sell_price = round(unit_cost * (1 + markup_rate / 100), 2)`
  - `gross_margin_rate = round(((total_sell - total_cost) / total_sell) * 100, 2)` (기본 최저 기준 `min_gross_margin_rate = 15.00`)
  - `grand_total = total_sell + surcharge_amount`
  - `gross_margin_rate < min_gross_margin_rate`이면 `is_below_min_margin = true` 설정 → **`MANAGER` 승인 필수**.
- **인코텀즈 부대비용 규칙**:
  - `FOB` 기본. `CIF` 등 운임·보험료 발생 조건은 자동 계산하지 않고 `requires_manual_surcharge = true` 표시, 부대비용(`surcharge_amount`, `surcharge_note`)은 담당자가 수동 입력 후 `surcharge_confirmed = true`로 확정한다.

---

## 2. 공통 REST 규약

### 2.1 인증 및 권한 (Auth & RBAC)

- **TradeFlow Backend (`/api/v1/*`)**:
  - `POST /api/v1/auth/login` 및 `GET /api/v1/health`를 제외한 모든 엔드포인트는 JWT Bearer 인증 필수.
  - 헤더: `Authorization: Bearer <access_token>`
  - JWT Payload: `{"sub": "1", "email": "...", "role": "STAFF"|"MANAGER", "exp": <unix_ts>}`
- **역할 권한 요약**:
  - `STAFF`: 일반 업무(문서 업로드/OCR 검토, Case 관리, 공급업체 선정, 견적 초안 생성/수정, 정상 마진 견적 승인, 수주 확정, PO/송장 생성, 일반 상태 Case 종료, Agent 실행, RAG 질의, ERP 마스터 조회/동기화).
  - `MANAGER`: `STAFF` 권한 전체 + **신규 `DRAFT` 고객사 승인**, **최저 마진 미달(`is_below_min_margin = true`) 견적 예외 승인**, **`ORDERED` 상태이면서 `ERP_SYNCED` 발주서가 존재하는 Case 종료**, **지식 문서(`KNOWLEDGE_DOC`) 업로드 및 삭제**, **`system_settings` 변경**, **사용자 계정/역할 관리**.
- **Mock ERP Service (`/erp/v1/*`)**:
  - `GET /erp/v1/health` 제외 전 엔드포인트에 `X-ERP-API-Key: <ERP_API_KEY>` 헤더 필수.
  - `POST /erp/v1/purchase-orders`는 RFC 4122 UUID 형식의 `Idempotency-Key` 헤더 필수.

### 2.2 표준 에러 응답 포맷

모든 `4xx` / `5xx` 응답은 아래 JSON 스키마를 따른다.

```json
{
  "code": "INVALID_STATE_TRANSITION",
  "message": "현재 상태(QUOTATION_PENDING_APPROVAL)에서는 수주 확정을 수행할 수 없습니다.",
  "details": {
    "case_id": 1,
    "current_status": "QUOTATION_PENDING_APPROVAL",
    "requested_action": "CONFIRM_ORDER",
    "allowed_from_statuses": ["APPROVED"]
  },
  "request_id": "req_01JFDK9X7P4W2M1V8Q3N"
}
```

| HTTP Status | 대표 `code` | 발생 조건 |
|---|---|---|
| `400 Bad Request` | `VALIDATION_ERROR`, `UNSUPPORTED_FILE_TYPE`, `INVALID_UUID` | 잘못된 파일 형식, UUID 형식 오류, 비즈니스 입력 오류 |
| `401 Unauthorized` | `UNAUTHORIZED`, `TOKEN_EXPIRED`, `INVALID_ERP_API_KEY` | 인증 누락 또는 만료 |
| `403 Forbidden` | `FORBIDDEN`, `MANAGER_APPROVAL_REQUIRED` | 역할 부족(마진 미달 승인, `DRAFT` 고객사 승인, `ERP_SYNCED` PO 보유 `ORDERED` 건 종료, 지식 문서 등록/삭제 등) |
| `404 Not Found` | `RESOURCE_NOT_FOUND` | 대상 ID 미존재 |
| `409 Conflict` | `INVALID_STATE_TRANSITION`, `DUPLICATE_DOCUMENT`, `NO_PROCUREMENT_ITEMS`, `IDEMPOTENCY_KEY_CONFLICT`, `SURCHARGE_NOT_CONFIRMED` | 허용되지 않은 상태 전이, 동일 파일 중복, 조달 품목 없는 PO 요청, CIF 부대비용 미확정 |
| `422 Unprocessable Entity` | `REQUEST_SCHEMA_ERROR` | Pydantic 스키마 검증 실패 |
| `502 Bad Gateway` / `503 Service Unavailable` | `ERP_UPSTREAM_ERROR`, `LLM_UPSTREAM_ERROR` | Mock ERP 또는 Gemini API 일시 오류 |

### 2.3 페이지네이션 및 정렬 규약

목록 조회 API 공통 쿼리 파라미터:
- `page` (int, default `1`, min `1`)
- `page_size` (int, default `20`, max `100`)
- `sort_by` (string, 엔드포인트별 허용 컬럼)
- `sort_dir` (`asc` | `desc`, default `desc`)

공통 목록 응답 구조:

```json
{
  "items": [],
  "total": 42,
  "page": 1,
  "page_size": 20,
  "total_pages": 3
}
```

### 2.4 거래 건 상태 전이 매트릭스 (`409 Conflict` 기준)

허용되지 않은 상태에서 액션 호출 시 반드시 `409 Conflict` (`code: "INVALID_STATE_TRANSITION"`)를 반환한다.

| 현재 상태 (`from`) | 허용 다음 상태 (`to`) | 트리거 주체 | 전이 조건 |
|---|---|---|---|
| `RECEIVED` | `NEEDS_CLARIFICATION` | Agent (`ask_user`) / System | 신규 거래처, 품목 불일치, 단가/공급업체 미등록, OCR 불확실 (`previous_status = 'RECEIVED'` 저장) |
| `RECEIVED` | `WAITING_SUPPLIER_QUOTES` | Agent / Staff | 1개 이상 품목 `fulfillment_source = 'PROCUREMENT'` → SRFQ 초안 작성 완료 |
| `RECEIVED` | `QUOTATION_PENDING_APPROVAL` | Agent / Staff | 전 품목 `fulfillment_source = 'INVENTORY'` → 견적 초안 생성 완료 |
| `WAITING_SUPPLIER_QUOTES` | `NEEDS_CLARIFICATION` | Agent (`ask_user`) / System | 공급업체 회신 원산지 불일치, 회신 OCR 불확실 (`previous_status = 'WAITING_SUPPLIER_QUOTES'` 저장) |
| `NEEDS_CLARIFICATION` | `RECEIVED` 또는 `WAITING_SUPPLIER_QUOTES` (`previous_status`) | Staff 응답 | 미해결 `pending_clarifications` 모두 해소 시 **반드시 `previous_status`로 복귀** (`NEEDS_CLARIFICATION -> QUOTATION_PENDING_APPROVAL` 직접 단축 전이 금지; 복귀 후 후속 단계 진행) |
| `WAITING_SUPPLIER_QUOTES` | `QUOTATION_PENDING_APPROVAL` | Staff 선정 + 견적 초안 생성 | 공급업체 회신 비교·선정 확정 후 견적 초안 생성 |
| `QUOTATION_PENDING_APPROVAL` | `APPROVED` | **Human Only** (`STAFF` / `MANAGER`) | 견적 승인 (`is_below_min_margin = true`일 때 `MANAGER` 필수) |
| `QUOTATION_PENDING_APPROVAL` | `QUOTATION_PENDING_APPROVAL` | **Human Only** | 견적 반려 후 `PATCH /quotations/{id}`로 신규 `version + 1` 생성(기존 행 `SUPERSEDED`) |
| `APPROVED` | `ORDERED` | **Human Only** (`STAFF` / `MANAGER`) | 고객 수주 확정 처리 |
| `ORDERED` | `INVOICED` | **Human Only** (`STAFF` / `MANAGER`) | 거래 조건 충족 후 상업송장 생성 완료 |
| `INVOICED` 이전 모든 상태 | `CANCELLED` | **Human Only** (`STAFF` / `MANAGER`) | 담당자 종료 처리(사유 필수). 단, `ORDERED` 상태이면서 `ERP_SYNCED` 발주서가 존재하면 **`MANAGER` 전용**. `INVOICED`/`CANCELLED`에서는 전이 불가 |

> **회신 기한 경과 처리 (단순화)**: `supplier_rfqs.due_date < CURRENT_DATE`이고 회신이 없는 경우 별도 백그라운드 스케줄러나 `NEEDS_CLARIFICATION` 전이를 수행하지 않는다. 거래 건은 `WAITING_SUPPLIER_QUOTES` 상태를 유지하며 `supplier_rfqs.status = 'OVERDUE'` 마킹 및 `email_drafts` (`draft_type = 'SUPPLIER_REMINDER'`) 초안만 생성한다.

---

## 3. TradeFlow AI Backend REST API 명세 (`/api/v1`)

### 3.1 인증 및 사용자 (`/api/v1/auth`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `POST` | `/api/v1/auth/login` | Public | 이메일/비밀번호 로그인, JWT Access Token 발급 |
| `POST` | `/api/v1/auth/logout` | Any Auth | 클라이언트 세션 종료 로깅 |
| `GET` | `/api/v1/auth/me` | Any Auth | 현재 로그인 사용자 정보 및 역할 조회 |
| `GET` | `/api/v1/auth/users` | `MANAGER` | 사용자 목록 조회 (`users`) |
| `POST` | `/api/v1/auth/users` | `MANAGER` | 신규 사용자 생성 |
| `PATCH` | `/api/v1/auth/users/{user_id}` | `MANAGER` | 사용자 역할(`STAFF`/`MANAGER`) 또는 활성 상태 변경 |

**예시: `POST /api/v1/auth/login`**
```json
// Request
{
  "email": "staff@tradeflow.local",
  "password": "demo-password-123"
}

// Response 200 OK
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 28800,
  "user": {
    "user_id": 1,
    "email": "staff@tradeflow.local",
    "full_name": "Kim Minsoo",
    "role": "STAFF",
    "is_active": true
  }
}
```

---

### 3.2 거래처(해외 고객사) 관리 (`/api/v1/customers`)

> Source of Truth: `TradeFlow AI DB` (`customers`). ERP로 전송하지 않는다.

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/customers` | Any Auth | 고객사 목록/검색 (`q`, `status`: `DRAFT`\|`ACTIVE`\|`INACTIVE`) |
| `POST` | `/api/v1/customers` | Any Auth | 고객사 신규 등록 |
| `GET` | `/api/v1/customers/{customer_id}` | Any Auth | 고객사 상세 및 연결된 거래 건 이력 요약 |
| `PATCH` | `/api/v1/customers/{customer_id}` | Any Auth | 고객사 정보 및 기본 결제조건 수정 |
| `POST` | `/api/v1/customers/{customer_id}/approve` | **`MANAGER`** | **Human Only (`MANAGER` 전용)**: Agent가 생성한 `DRAFT` 고객사를 `ACTIVE`로 승인 (`STAFF` 요청 시 `403 MANAGER_APPROVAL_REQUIRED`) |

**예시: `POST /api/v1/customers/5/approve`**
```json
// Request
{
  "default_payment_terms": "30% Advance, 70% Prior to Shipment",
  "notes": "신규 거래처 등록 지침에 따라 선금 30% 조건 적용 승인"
}

// Response 200 OK
{
  "customer_id": 5,
  "company_name": "Nordic Shipyards AS",
  "country": "Norway",
  "contact_email": "procurement@nordicshipyards.example",
  "status": "ACTIVE",
  "default_payment_terms": "30% Advance, 70% Prior to Shipment",
  "approved_by": 2,
  "approved_role": "MANAGER",
  "approved_at": "2026-12-11T09:15:00Z"
}
```

---

### 3.3 품목 및 무역 메타 관리 (`/api/v1/products`)

> 품목 기본정보(`products_cache`: `part_number`, `name`, `unit`, `category`)·재고·공급업체 원본은 `Mock ERP`, HS 코드·원산지(`product_trade_meta`) 원본은 `TradeFlow AI DB`.

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/products` | Any Auth | 동기화된 품목 목록 + 무역 메타(`hs_code`, `origin_country`) + 최신 캐시 정보 조회 (`q`, `part_number`) |
| `GET` | `/api/v1/products/{product_id}` | Any Auth | 품목 상세 + 무역 메타 + 등록 공급업체 목록 |
| `PATCH` | `/api/v1/products/{product_id}/trade-meta` | Any Auth | TradeFlow DB 전용 무역 항목(`hs_code`, `origin_country`) 수정 (`unit`은 Mock ERP 원본이므로 수정 불가) |
| `GET` | `/api/v1/products/{product_id}/inventory` | Any Auth | Mock ERP `/erp/v1/inventory/{part_number}` 실시간 조회 프록시 |
| `GET` | `/api/v1/products/{product_id}/suppliers` | Any Auth | 해당 품목의 등록 공급업체 및 최근 구매단가 이력 조회 |

**예시: `GET /api/v1/products/1` (Response 200 OK)**
```json
{
  "product_id": 1,
  "part_number": "HP-200",
  "name": "Hydraulic Pump HP-200",
  "category": "Hydraulic System",
  "unit": "EA",
  "hs_code": "8413.60",
  "origin_country": "Japan",
  "erp_synced_at": "2026-12-11T08:00:00Z",
  "realtime_inventory": {
    "on_hand_qty": 0,
    "reserved_qty": 0,
    "available_qty": 0,
    "avg_purchase_price": null
  },
  "registered_suppliers": [
    {
      "erp_supplier_code": "SUP-001",
      "supplier_name": "Demo Parts Supplier",
      "lead_time_days": 21,
      "last_purchase_price": "200.00"
    },
    {
      "erp_supplier_code": "SUP-002",
      "supplier_name": "Sample Marine Supply",
      "lead_time_days": 35,
      "last_purchase_price": "205.00"
    }
  ]
}
```

---

### 3.4 문서 업로드 및 OCR/AI 분석 (`/api/v1/documents`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `POST` | `/api/v1/documents/upload` | Any Auth | PDF/이미지/엑셀 업로드 (`multipart/form-data`), SHA-256 중복 검사, 텍스트 추출(`PYMUPDF`/`OPENPYXL`/`PLAIN_TEXT`) 또는 OCR(`TESSERACT_OCR`), Gemini Structured Output(`tools=[]`) 자동 분석 |
| `GET` | `/api/v1/documents` | Any Auth | 업로드 문서 목록 조회 (`document_type`, `case_id`, `review_status`) |
| `GET` | `/api/v1/documents/{document_id}` | Any Auth | 문서 메타, 원문 텍스트, 구조화 추출 JSON, 불확실 필드(`uncertain_fields`), `ocr_confidence`(`0.00`~`100.00`) 조회 |
| `POST` | `/api/v1/documents/{document_id}/analyze` | Any Auth | OCR 및 LLM 구조화 추출 재실행 (`tools=[]`) |
| `PATCH` | `/api/v1/documents/{document_id}/review` | Any Auth | **Human Review**: 담당자가 추출값 수정·확정. `CUSTOMER_RFQ`는 `rfq_cases`/`rfq_case_items` 생성 또는 갱신, `SUPPLIER_QUOTE`는 `supplier_quotes`/`supplier_quote_items` 저장 |
| `GET` | `/api/v1/documents/{document_id}/download` | Any Auth | 원본 파일 스트리밍 다운로드 |

**예시: `POST /api/v1/documents/upload`**
- Request: `multipart/form-data`
  - `file`: `RFQ-2026-001.pdf` (PDF, PNG, JPG, XLSX, 최대 20MB)
  - `document_type`: `CUSTOMER_RFQ` | `SUPPLIER_QUOTE`
  - `case_id` (integer, optional; `SUPPLIER_QUOTE`일 때 필수)
  - `erp_supplier_code` (string, optional; `SUPPLIER_QUOTE`일 때 권장)
  - `auto_create_case` (bool, default `true`, `CUSTOMER_RFQ` 전용)

```json
// Response 201 Created
{
  "document_id": 10,
  "file_name": "RFQ-2026-001.pdf",
  "file_hash_sha256": "e3b0c44298fc1c149afbf4c8996fb924...",
  "document_type": "CUSTOMER_RFQ",
  "extraction_method": "PYMUPDF",
  "ocr_confidence": "100.00",
  "is_uncertain": false,
  "review_status": "PENDING_REVIEW",
  "case_id": 1,
  "case_no": "CASE-2026-001",
  "extracted_data": {
    "customer_name": "Ocean Marine Engineering",
    "incoterms": "FOB Busan",
    "port_of_discharge": "Singapore",
    "requested_delivery_text": "within 6 weeks after order",
    "requested_delivery_days": 42,
    "requires_manual_surcharge": false,
    "items": [
      {
        "line_no": 1,
        "raw_description": "Hydraulic Pump HP-200",
        "extracted_part_number": "HP-200",
        "quantity": 10,
        "unit": "EA"
      },
      {
        "line_no": 2,
        "raw_description": "Ball Valve BV-150",
        "extracted_part_number": "BV-150",
        "quantity": 20,
        "unit": "EA"
      }
    ]
  },
  "uncertain_fields": [],
  "missing_fields": ["contact_email"],
  "injection_warning": false
}
```

**예시: `PATCH /api/v1/documents/10/review`**
```json
// Request
{
  "confirmed_data": {
    "customer_name": "Ocean Marine Engineering",
    "incoterms": "FOB Busan",
    "port_of_discharge": "Singapore",
    "requested_delivery_days": 42,
    "items": [
      { "line_no": 1, "extracted_part_number": "HP-200", "raw_description": "Hydraulic Pump HP-200", "quantity": 10, "unit": "EA" },
      { "line_no": 2, "extracted_part_number": "BV-150", "raw_description": "Ball Valve BV-150", "quantity": 20, "unit": "EA" }
    ]
  },
  "review_notes": "품목 및 수량 원본과 일치 확인"
}

// Response 200 OK
{
  "document_id": 10,
  "review_status": "CONFIRMED",
  "case_id": 1,
  "case_no": "CASE-2026-001",
  "case_status": "RECEIVED",
  "reviewed_by": 1,
  "reviewed_at": "2026-12-11T09:05:00Z"
}
```

---

### 3.5 거래 건(Case) 워크플로우 및 공급업체 견적 (`/api/v1/cases`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/cases` | Any Auth | 거래 건 목록 조회 (`status`, `customer_id`, `q`, `page`, `page_size`) |
| `POST` | `/api/v1/cases` | Any Auth | 거래 건 수동 생성 |
| `GET` | `/api/v1/cases/{case_id}` | Any Auth | 거래 건 상세 통합 뷰 (품목, 재고 판정, 미해결 확인 요청, SRFQ, 공급업체 회신, 견적서, 발주서, 송장, 최신 Agent 실행) |
| `PATCH` | `/api/v1/cases/{case_id}` | Any Auth | 거래 조건(인코텀즈, `surcharge_amount`, `surcharge_note`, `surcharge_confirmed`, 도착항, `requested_delivery_days` 등) 수정 |
| `POST` | `/api/v1/cases/{case_id}/clarifications/{clarification_id}/answer` | Any Auth | **Human Input**: 담당자 확인 응답 제출 (유사 품목 선택, 공급업체 지정 등). 미해결 항목 0건 시 `previous_status`로 복귀 + 선택적 Agent 재개 |
| `POST` | `/api/v1/cases/{case_id}/supplier-rfqs` | Any Auth | 재고 부족(`PROCUREMENT`) 품목 대상 공급업체 견적 요청서(SRFQ) 초안 생성 (`SRFQ-2026-XXX`) |
| `PATCH` | `/api/v1/cases/{case_id}/supplier-rfqs/{srfq_id}` | Any Auth | **Human Input**: SRFQ 상태를 `SENT_CONFIRMED`로 마킹하거나 회신 기한(`due_date`) 수정 |
| `GET` | `/api/v1/cases/{case_id}/supplier-rfqs/{srfq_id}/pdf` | Any Auth | 영문 공급업체 견적 요청서 PDF 다운로드 |
| `GET` | `/api/v1/cases/{case_id}/supplier-quotes` | Any Auth | 해당 건에 업로드된 공급업체 회신 목록 및 원산지 불일치 경고(`origin_mismatch_flag`) 조회 |
| `POST` | `/api/v1/cases/{case_id}/supplier-quotes/compare` | Any Auth | **Deterministic Logic**: 회신 단가·총액·납기(`lead_time_days`)·원산지 불일치 비교 결과 산출 |
| `POST` | `/api/v1/cases/{case_id}/supplier-quotes/select` | Any Auth | **Human Only**: 최종 공급업체 선정 확정 (`selection_mode`: `SINGLE` 기본, `SPLIT` 선택 시 품목별 분할 허용) |
| `POST` | `/api/v1/cases/{case_id}/confirm-order` | Any Auth | **Human Only**: `APPROVED` → `ORDERED` 수주 확정 |
| `POST` | `/api/v1/cases/{case_id}/cancel` | `STAFF` / **`MANAGER`** | **Human Only**: `INVOICED` 이전 상태에서 `CANCELLED` 전이 (사유 필수). 단, `status == 'ORDERED'`이고 `ERP_SYNCED` 발주서가 존재하면 **`MANAGER` 전용** (`STAFF` 요청 시 `403 MANAGER_APPROVAL_REQUIRED`) |
| `GET` | `/api/v1/cases/{case_id}/email-drafts` | Any Auth | 해당 거래 건의 영문 이메일 초안(`email_drafts`) 목록 조회 (실제 발송 제외) |
| `POST` | `/api/v1/cases/{case_id}/email-drafts` | Any Auth | 상황별 영문 이메일 초안 생성 (`draft_type`: `SUPPLIER_RFQ` \| `SUPPLIER_REMINDER` \| `CUSTOMER_QUOTATION_REPLY` \| `CLARIFICATION_REQUEST`) |

**예시: `PATCH /api/v1/cases/1/supplier-rfqs/1`**
```json
// Request
{
  "status": "SENT_CONFIRMED",
  "due_date": "2026-12-16"
}

// Response 200 OK
{
  "srfq_id": 1,
  "srfq_no": "SRFQ-2026-001",
  "case_id": 1,
  "erp_supplier_code": "SUP-001",
  "status": "SENT_CONFIRMED",
  "due_date": "2026-12-16",
  "sent_confirmed_by": 1,
  "sent_confirmed_at": "2026-12-11T09:20:00Z"
}
```

**예시: `POST /api/v1/cases/1/clarifications/1/answer`**
```json
// Request (품목 불일치 해소 예시)
{
  "resolution_type": "SELECT_PRODUCT_MATCH",
  "answer_payload": {
    "case_item_id": 1,
    "selected_product_id": 1,
    "selected_part_number": "HP-200"
  },
  "comment": "고객이 표기한 HP200A는 당사 HP-200과 동일 품목",
  "auto_resume_agent": true
}

// Response 200 OK
{
  "clarification_id": 1,
  "status": "RESOLVED",
  "resolved_by": 1,
  "restored_status": "RECEIVED",
  "case_status": "WAITING_SUPPLIER_QUOTES",
  "resumed_agent_run_id": 2
}
```

**예시: `POST /api/v1/cases/1/supplier-quotes/compare` (Response 200 OK)**
```json
{
  "case_id": 1,
  "comparison_rule": "LOWEST_TOTAL_THEN_SHORTEST_LEAD_TIME",
  "recommended_supplier_quote_id": 1,
  "recommended_erp_supplier_code": "SUP-001",
  "recommended_supplier_name": "Demo Parts Supplier",
  "quotes": [
    {
      "supplier_quote_id": 1,
      "erp_supplier_code": "SUP-001",
      "supplier_name": "Demo Parts Supplier",
      "total_cost": "3040.00",
      "lead_time_days": 21,
      "rank": 1,
      "is_recommended": true,
      "origin_mismatches": [],
      "items": [
        { "part_number": "HP-200", "quantity": 10, "unit_price": "200.00", "line_total": "2000.00", "quoted_origin": "Japan", "origin_mismatch_flag": false },
        { "part_number": "BV-150", "quantity": 20, "unit_price": "52.00", "line_total": "1040.00", "quoted_origin": "Republic of Korea", "origin_mismatch_flag": false }
      ]
    },
    {
      "supplier_quote_id": 2,
      "erp_supplier_code": "SUP-002",
      "supplier_name": "Sample Marine Supply",
      "total_cost": "3050.00",
      "lead_time_days": 35,
      "rank": 2,
      "is_recommended": false,
      "origin_mismatches": [
        { "part_number": "HP-200", "master_origin": "Japan", "quoted_origin": "Germany" }
      ],
      "items": [
        { "part_number": "HP-200", "quantity": 10, "unit_price": "205.00", "line_total": "2050.00", "quoted_origin": "Germany", "origin_mismatch_flag": true },
        { "part_number": "BV-150", "quantity": 20, "unit_price": "50.00", "line_total": "1000.00", "quoted_origin": "Republic of Korea", "origin_mismatch_flag": false }
      ]
    }
  ]
}
```

**예시: `POST /api/v1/cases/1/supplier-quotes/select`**
```json
// Request (기본: 단일 공급업체 선정)
{
  "selection_mode": "SINGLE",
  "supplier_quote_id": 1,
  "selection_reason": "총액 최저(3,040.00 USD) 및 납기 최단(21일)"
}

// Response 200 OK
{
  "case_id": 1,
  "selection_mode": "SINGLE",
  "selected_erp_supplier_code": "SUP-001",
  "selected_total_cost": "3040.00",
  "purchase_price_recorded_to_erp": true,
  "ready_for_quotation": true
}
```

---

### 3.6 견적서 관리 및 승인 (`/api/v1/quotations`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/quotations` | Any Auth | 견적서 목록 조회 (`case_id`, `status`, `is_below_min_margin`) |
| `POST` | `/api/v1/quotations` | Any Auth | 확정 원가(`INVENTORY` 평균단가 / `PROCUREMENT` 선정 공급업체 단가) 기반 결정론적 마크업 계산 후 견적 초안 생성(`QUO-2026-XXX`, `version: 1`, `status: "PENDING_APPROVAL"`). `markup_rate` 생략 시 `system_settings['default_markup_rate']` 적용, 사용자 지정 시 `quotations.applied_markup_rate`에 영구 저장. Case → `QUOTATION_PENDING_APPROVAL` |
| `GET` | `/api/v1/quotations/{quotation_id}` | Any Auth | 견적서 상세(품목별 HS 코드·원산지·원가·마크업·판매단가·부대비용·총액·마진율 포함) |
| `PATCH` | `/api/v1/quotations/{quotation_id}` | Any Auth | **버전 생성 수정(Immutable Versioning)**: 승인 전(`DRAFT`/`PENDING_APPROVAL`/`REJECTED`) 견적을 수정(마크업률→신규 행 `applied_markup_rate` 저장, CIF 부대비용, 결제조건, 납기)하면 **기존 견적 행의 `status`를 `SUPERSEDED`로 갱신하고 `version + 1` 신규 행을 생성**하여 결정론적 재계산 결과를 반환한다 |
| `POST` | `/api/v1/quotations/{quotation_id}/approve` | `STAFF` / **`MANAGER`** | **Human Only**: 견적 승인 (`is_below_min_margin = true`인 경우 `MANAGER`만 허용, `STAFF` 요청 시 `403 MANAGER_APPROVAL_REQUIRED`). `requires_manual_surcharge = true`인데 `surcharge_confirmed = false`이면 `409 SURCHARGE_NOT_CONFIRMED`. 성공 시 `status = "APPROVED"`, Case → `APPROVED` |
| `POST` | `/api/v1/quotations/{quotation_id}/reject` | Any Auth | **Human Only**: 견적 반려 (`status = "REJECTED"`). `cancel_case: true` 전달 시 Case → `CANCELLED`, `false`이면 `QUOTATION_PENDING_APPROVAL` 유지(담당자가 `PATCH`로 `version + 1` 생성) |
| `GET` | `/api/v1/quotations/{quotation_id}/pdf` | Any Auth | ReportLab 생성 영문 견적서 PDF 다운로드 (`application/pdf`) |

**예시: `POST /api/v1/quotations`**
```json
// Request
{
  "case_id": 1,
  "markup_rate": "25.00",
  "incoterms": "FOB Busan",
  "port_of_loading": "Busan, Republic of Korea",
  "port_of_discharge": "Singapore",
  "surcharge_amount": "0.00",
  "surcharge_note": null,
  "surcharge_confirmed": true,
  "payment_terms": "T/T 30 days",
  "validity_days": 30
}

// Response 201 Created
{
  "quotation_id": 1,
  "quotation_no": "QUO-2026-001",
  "case_id": 1,
  "version": 1,
  "status": "PENDING_APPROVAL",
  "currency": "USD",
  "incoterms": "FOB Busan",
  "port_of_loading": "Busan, Republic of Korea",
  "port_of_discharge": "Singapore",
  "requires_manual_surcharge": false,
  "surcharge_amount": "0.00",
  "surcharge_note": null,
  "surcharge_confirmed": true,
  "delivery_lead_time_days": 28,
  "delivery_lead_time_text": "28 days after order (supplier 21d + inspection/shipping 7d)",
  "payment_terms": "T/T 30 days",
  "validity_days": 30,
  "markup_rate": "25.00",
  "total_cost": "3040.00",
  "total_sell": "3800.00",
  "grand_total": "3800.00",
  "gross_profit": "760.00",
  "gross_margin_rate": "20.00",
  "min_gross_margin_rate": "15.00",
  "is_below_min_margin": false,
  "required_approver_role": "STAFF",
  "items": [
    {
      "part_number": "HP-200",
      "product_name": "Hydraulic Pump HP-200",
      "hs_code": "8413.60",
      "origin_country": "Japan",
      "fulfillment_source": "PROCUREMENT",
      "quantity": 10,
      "unit_cost": "200.00",
      "unit_sell_price": "250.00",
      "line_total": "2500.00"
    },
    {
      "part_number": "BV-150",
      "product_name": "Ball Valve BV-150",
      "hs_code": "8481.80",
      "origin_country": "Republic of Korea",
      "fulfillment_source": "PROCUREMENT",
      "quantity": 20,
      "unit_cost": "52.00",
      "unit_sell_price": "65.00",
      "line_total": "1300.00"
    }
  ]
}
```

**예시: `POST /api/v1/quotations/1/approve`**
```json
// Request
{
  "approval_comment": "단가, 마진(20.00%), 납기 조건 적정하여 승인",
  "generate_reply_email_draft": true
}

// Response 200 OK
{
  "quotation_id": 1,
  "quotation_no": "QUO-2026-001",
  "version": 1,
  "status": "APPROVED",
  "approved_by": 1,
  "approved_role": "STAFF",
  "approved_at": "2026-12-11T10:00:00Z",
  "case_status": "APPROVED",
  "reply_email_draft_id": 1
}
```

---

### 3.7 발주서 관리 (`/api/v1/purchase-orders`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/purchase-orders` | Any Auth | 발주서 목록 조회 (`case_id`, `status`: `CREATED`\|`ERP_SYNC_PENDING`\|`ERP_SYNCED`\|`ERP_SYNC_FAILED`\|`CANCELLED`) |
| `POST` | `/api/v1/purchase-orders` | Any Auth | **Human Only**: `case_status == ORDERED` 필수. `fulfillment_source == 'PROCUREMENT'` 품목만 발주서 생성(`PO-2026-XXX`) + RFC 4122 UUID `idempotency_key` 발급 + Mock ERP 자동 등록 시도 |
| `GET` | `/api/v1/purchase-orders/{po_id}` | Any Auth | 발주서 상세 및 ERP 연동 상태/재시도 이력 조회 |
| `POST` | `/api/v1/purchase-orders/{po_id}/sync-erp` | Any Auth | `ERP_SYNC_FAILED` / `ERP_SYNC_PENDING` 건 수동 재시도 (기존 UUID `idempotency_key` 재사용) |
| `GET` | `/api/v1/purchase-orders/{po_id}/pdf` | Any Auth | ReportLab 생성 영문 발주서 PDF 다운로드 (`PO-2026-001.pdf`) |

**예시: `POST /api/v1/purchase-orders`**
```json
// Request
{
  "case_id": 1,
  "expected_delivery_date": "2027-01-01",
  "notes": "검수용 성적서 동봉 요청"
}

// Response 201 Created
{
  "po_id": 1,
  "po_no": "PO-2026-001",
  "case_id": 1,
  "erp_supplier_code": "SUP-001",
  "supplier_name": "Demo Parts Supplier",
  "currency": "USD",
  "total_amount": "3040.00",
  "idempotency_key": "6b1c9e40-8a12-4d3b-9f21-5e7a0c1b2d3e",
  "status": "ERP_SYNCED",
  "erp_po_no": "ERP-PO-2026-0001",
  "excluded_inventory_item_count": 0,
  "items": [
    { "part_number": "HP-200", "product_name": "Hydraulic Pump HP-200", "quantity": 10, "unit_cost": "200.00", "line_total": "2000.00" },
    { "part_number": "BV-150", "product_name": "Ball Valve BV-150", "quantity": 20, "unit_cost": "52.00", "line_total": "1040.00" }
  ]
}
```
> 전 품목이 `fulfillment_source = 'INVENTORY'`인 거래 건에 PO 생성을 요청하면 `409 Conflict` (`code: "NO_PROCUREMENT_ITEMS"`)를 반환한다.

---

### 3.8 상업송장 관리 (`/api/v1/invoices`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/invoices` | Any Auth | 상업송장 목록 조회 (`case_id`) |
| `POST` | `/api/v1/invoices` | Any Auth | **Human Only**: `case_status == ORDERED` 필수. 거래 조건(선적일·인코텀즈·결제조건·HS코드·원산지) 검증 후 상업송장 생성(`INV-2026-XXX`) 및 Case → `INVOICED` 전이 |
| `GET` | `/api/v1/invoices/{invoice_id}` | Any Auth | 상업송장 상세 조회 |
| `GET` | `/api/v1/invoices/{invoice_id}/pdf` | Any Auth | ReportLab 생성 영문 상업송장 PDF 다운로드 (`INV-2026-001.pdf`) |

**예시: `POST /api/v1/invoices`**
```json
// Request
{
  "case_id": 1,
  "shipment_date": "2027-01-08",
  "vessel_or_flight": "MV BUSAN EXPRESS",
  "payment_terms": "T/T 30 days"
}

// Response 201 Created
{
  "invoice_id": 1,
  "invoice_no": "INV-2026-001",
  "case_id": 1,
  "quotation_id": 1,
  "quotation_no": "QUO-2026-001",
  "currency": "USD",
  "incoterms": "FOB Busan",
  "port_of_loading": "Busan, Republic of Korea",
  "port_of_discharge": "Singapore",
  "shipment_date": "2027-01-08",
  "payment_terms": "T/T 30 days",
  "surcharge_amount": "0.00",
  "total_sell": "3800.00",
  "grand_total": "3800.00",
  "case_status": "INVOICED",
  "items": [
    { "part_number": "HP-200", "hs_code": "8413.60", "origin_country": "Japan", "quantity": 10, "unit_sell_price": "250.00", "line_total": "2500.00" },
    { "part_number": "BV-150", "hs_code": "8481.80", "origin_country": "Republic of Korea", "quantity": 20, "unit_sell_price": "65.00", "line_total": "1300.00" }
  ]
}
```

---

### 3.9 AI Agent 실행 및 이력 (`/api/v1/agent`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `POST` | `/api/v1/agent/runs` | Any Auth | 자연어 요청 또는 특정 `case_id`로 신규 `agent_runs` 실행 시작. 확인/회신 대기 시 `PAUSED`(`NEEDS_CLARIFICATION`/`WAITING_SUPPLIER_QUOTES`), 견적 초안 생성·일반 응답 완료 시 `COMPLETED`(`QUOTATION_CREATED`/`COMPLETED`), `max_steps(12)` 도달·오류 시 `FAILED`(`MAX_STEPS_REACHED`/`ERROR`) |
| `POST` | `/api/v1/agent/runs/{agent_run_id}/resume` | Any Auth | **Alias 엔드포인트**: 담당자 확인 응답 완료 또는 공급업체 회신 업로드 이후 현재 DB 상태를 읽어 후속 단계를 재개한다. 기존 `agent_runs` 행을 수정하지 않고 **항상 `resumed_from_run_id = agent_run_id`로 연결된 신규 `agent_runs` 행을 생성**하여 반환한다 |
| `GET` | `/api/v1/agent/runs` | Any Auth | Agent 실행 이력 목록 (`case_id`, `run_status`: `RUNNING`\|`PAUSED`\|`COMPLETED`\|`FAILED`, `resumed_from_run_id` 포함) |
| `GET` | `/api/v1/agent/runs/{agent_run_id}` | Any Auth | 실행 상세 및 단계별 `agent_tool_calls` 입출력 로그 조회 |

**예시: `POST /api/v1/agent/runs`**
```json
// Request
{
  "case_id": 1,
  "user_prompt": "Ocean Marine에서 요청한 견적서를 분석하고 재고와 공급업체 단가를 확인해서 영문 견적서를 만들어 줘."
}

// Response 200 OK (공급업체 견적 요청서 초안 생성 후 일시정지 예시)
{
  "agent_run_id": 1,
  "resumed_from_run_id": null,
  "case_id": 1,
  "run_status": "PAUSED",
  "stop_reason": "WAITING_SUPPLIER_QUOTES",
  "case_status_before": "RECEIVED",
  "case_status_after": "WAITING_SUPPLIER_QUOTES",
  "assistant_summary": "Ocean Marine Engineering은 기존 거래처로 확인되었습니다. HP-200(요청 10개, 가용재고 0개) 및 BV-150(요청 20개, 가용재고 0개) 모두 재고가 부족하여 등록 공급업체 2곳(Demo Parts Supplier, Sample Marine Supply)에 대한 영문 견적 요청서 초안(SRFQ-2026-001, SRFQ-2026-002)을 생성했습니다. 회신 문서를 업로드해 주시면 단가 비교를 이어서 진행하겠습니다.",
  "pending_clarification": null,
  "tool_calls": [
    { "step_no": 1, "tool_name": "search_customer", "duration_ms": 18, "status": "SUCCESS" },
    { "step_no": 2, "tool_name": "search_product", "duration_ms": 24, "status": "SUCCESS" },
    { "step_no": 3, "tool_name": "check_inventory", "duration_ms": 62, "status": "SUCCESS" },
    { "step_no": 4, "tool_name": "request_supplier_quote", "duration_ms": 145, "status": "SUCCESS" }
  ]
}
```

**예시: `POST /api/v1/agent/runs/1/resume` (신규 `agent_runs` 행 생성 + 견적 초안 완료 예시)**
```json
// Response 200 OK
{
  "agent_run_id": 2,
  "resumed_from_run_id": 1,
  "case_id": 1,
  "run_status": "COMPLETED",
  "stop_reason": "QUOTATION_CREATED",
  "case_status_before": "WAITING_SUPPLIER_QUOTES",
  "case_status_after": "QUOTATION_PENDING_APPROVAL",
  "assistant_summary": "선정된 공급업체 원가를 기준으로 영문 견적서 초안(QUO-2026-001, 총액 $3,800.00, 매출총이익률 20.00%)을 생성했습니다. 검토 후 승인해 주세요.",
  "pending_clarification": null,
  "tool_calls": [
    { "step_no": 1, "tool_name": "calculate_price", "duration_ms": 12, "status": "SUCCESS" },
    { "step_no": 2, "tool_name": "create_quotation", "duration_ms": 98, "status": "SUCCESS" }
  ]
}
```

---

### 3.10 RAG 사내 지식검색 (`/api/v1/knowledge`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `POST` | `/api/v1/knowledge/documents` | **`MANAGER`** | 사내 규정/카탈로그 PDF 업로드 → 페이지별 분할 → `gemini-embedding-2` 임베딩 생성(768d, 자동 정규화) → `knowledge_chunks` (`pgvector`) 저장 |
| `GET` | `/api/v1/knowledge/documents` | Any Auth | 등록된 지식 문서 목록 및 청크 수/인덱싱 상태 조회 |
| `DELETE` | `/api/v1/knowledge/documents/{knowledge_doc_id}` | **`MANAGER`** | 지식 문서 및 벡터 청크 삭제 |
| `POST` | `/api/v1/knowledge/query` | Any Auth | 자연어 질의응답. `rag_similarity_threshold` 미달 시 환각 차단 응답 반환, 근거 충족 시 문서명·페이지 인용 반환 |

**예시: `POST /api/v1/knowledge/query`**
```json
// Request
{
  "question": "해외 신규 거래처의 결제 조건은 어떻게 설정해야 해?",
  "top_k": 5
}

// Response 200 OK
{
  "answer": "등록된 해외영업 업무규정에 따르면 신규 거래처의 기본 결제 조건은 선금 30%, 출하 전 잔금 70%(30% Advance, 70% Prior to Shipment)입니다. 예외적인 외상 거래는 부서장(MANAGER) 승인이 필요합니다.",
  "has_sufficient_evidence": true,
  "citations": [
    {
      "knowledge_doc_id": 1,
      "document_name": "해외영업_업무규정.pdf",
      "page_number": 3,
      "similarity_score": 0.89,
      "excerpt": "제4조(신규 해외거래처 결제조건) 신규 거래처 최초 2건까지는 선금 30%, 선적 전 잔금 70%(30% Advance, 70% Prior to Shipment)를 원칙으로 한다..."
    },
    {
      "knowledge_doc_id": 4,
      "document_name": "거래처_관리지침.pdf",
      "page_number": 7,
      "similarity_score": 0.83,
      "excerpt": "외상 거래(T/T 30일 등) 예외 적용 시 부서장의 사전 승인이 필요하다..."
    }
  ]
}
```
> 근거 문서가 임계값(`rag_similarity_threshold`, 기본 `"0.65"` — 잠정값, STEP 7에서 샘플 5종 문서로 실측 튜닝) 미만이면 `has_sufficient_evidence: false`, `citations: []`, `answer: "등록된 사내 문서에서 관련 근거를 찾을 수 없습니다."`를 반환한다.

---

### 3.11 ERP 연동 및 동기화 (`/api/v1/erp`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/erp/health` | Any Auth | Mock ERP 서버 연결 상태 및 응답 지연시간 확인 |
| `POST` | `/api/v1/erp/sync/master` | Any Auth | Mock ERP의 품목·공급업체·품목-공급업체 매핑을 `products_cache`로 동기화 및 `erp_sync_logs` (`PRODUCTS_SYNC`, `SUPPLIERS_SYNC`) 기록 |
| `GET` | `/api/v1/erp/sync-logs` | Any Auth | ERP 동기화 및 PO 등록 이력 조회 (`sync_type`: `PRODUCTS_SYNC`\|`SUPPLIERS_SYNC`\|`INVENTORY_CHECK`\|`PO_REGISTER`\|`PRICE_HISTORY_UPDATE`, `status`: `SUCCESS`\|`FAILED`\|`RETRYING`) |
| `POST` | `/api/v1/erp/sync-logs/{log_id}/retry` | Any Auth | 실패한 동기화/PO 등록 건 재시도 (PO는 동일 UUID `idempotency_key` 유지) |

---

### 3.12 RPA 및 자동화 인박스 (`/api/v1/automation`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `POST` | `/api/v1/automation/inbox/drop` | Any Auth | **Web Dropzone Simulator** (배포 환경 시연용): 파일 투입(`multipart/form-data`, `inbox_type`: `CUSTOMER_RFQ` \| `SUPPLIER_QUOTE`, `case_id?`). SHA-256 중복이면 `SKIPPED_DUPLICATE`, 신규면 `automation_jobs` 생성 후 OCR → Agent 자동 파이프라인 실행 |
| `POST` | `/api/v1/automation/scan-inbox` | Any Auth | 로컬 지정 감시 폴더(`/storage/inbox`) 수동 스캔 트리거 |
| `GET` | `/api/v1/automation/jobs` | Any Auth | 자동화 실행 이력 목록 (`status`: `QUEUED`\|`RUNNING`\|`SUCCEEDED`\|`SKIPPED_DUPLICATE`\|`FAILED`) |
| `GET` | `/api/v1/automation/jobs/{job_id}` | Any Auth | 자동화 작업 단계별 실행 결과 및 오류 상세 조회 |
| `POST` | `/api/v1/automation/jobs/{job_id}/retry` | Any Auth | 실패한 자동화 작업 재실행 |
| `GET` | `/api/v1/automation/rules` | Any Auth | 자동화 감시 규칙 및 중복 차단 정책 조회 |
| `PATCH` | `/api/v1/automation/rules` | `MANAGER` | 자동화 감시 활성화 여부/기본 동작 설정 |

**예시: `POST /api/v1/automation/inbox/drop` (중복 파일 투입 시 Response 200 OK)**
```json
{
  "job_id": 14,
  "file_name": "RFQ-2026-001.pdf",
  "file_hash_sha256": "e3b0c44298fc1c149afbf4c8996fb924...",
  "status": "SKIPPED_DUPLICATE",
  "existing_document_id": 10,
  "existing_case_id": 1,
  "message": "동일한 해시의 문서가 이미 처리되어 중복 실행을 건너뛰었습니다."
}
```

---

### 3.13 데이터 분석 및 대시보드 (`/api/v1/analytics`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/analytics/summary` | Any Auth | 대시보드 핵심 KPI (신규 견적 요청, 승인 대기, 자동 처리 완료, 수주 금액, 수주율, 평균 매출총이익률, 평균 처리시간) |
| `GET` | `/api/v1/analytics/monthly-trends` | Any Auth | 월별 견적·수주·미수주 건수 및 금액 시계열 (`months=6`) |
| `GET` | `/api/v1/analytics/agent-performance` | Any Auth | Agent 실행 건수, 확인 요청 사유별 분포, 도구별 성공률/평균 응답시간 |

**예시: `GET /api/v1/analytics/summary` (Response 200 OK)**
```json
{
  "period": "ALL_TIME",
  "new_rfq_count": 28,
  "pending_approval_count": 5,
  "needs_clarification_count": 2,
  "auto_processed_count": 124,
  "ordered_or_invoiced_amount": "62400.00",
  "win_rate_percent": "64.29",
  "avg_gross_margin_rate": "20.45",
  "recent_activities": [
    {
      "case_id": 1,
      "case_no": "CASE-2026-001",
      "title": "Ocean Marine Engineering — HP-200 외 1건",
      "case_status": "QUOTATION_PENDING_APPROVAL",
      "updated_at": "2026-12-11T10:12:00Z"
    }
  ]
}
```

---

### 3.14 환경설정 (`/api/v1/settings`)

| Method | Path | Role | 설명 |
|---|---|---|---|
| `GET` | `/api/v1/settings` | Any Auth | 표준 12개 정책/AI 운영 설정값 조회 (`system_settings`) |
| `PATCH` | `/api/v1/settings` | **`MANAGER`** | 운영 설정값 수정 (AI는 읽기 전용) |

**예시: `GET /api/v1/settings` (Response 200 OK — Canonical 12 Keys)**
```json
{
  "default_markup_rate": "25.00",
  "min_gross_margin_rate": "15.00",
  "quotation_validity_days": 30,
  "inspection_shipping_buffer_days": 7,
  "supplier_quote_due_days": 5,
  "ocr_confidence_threshold": "70.00",
  "rag_similarity_threshold": "0.65",
  "rag_top_k": 5,
  "agent_max_steps": 12,
  "new_customer_default_payment_terms": "30% Advance, 70% Prior to Shipment",
  "supplier_comparison_policy": "LOWEST_TOTAL_THEN_SHORTEST_LEAD_TIME",
  "gemini_model": "gemini-3.5-flash-lite"
}
```

---

## 4. Mock ERP REST API 명세 (`/erp/v1`, Port `8001`)

Mock ERP는 별도 FastAPI 컨테이너 및 독립 DB(`mock_erp`)로 구동되며, 실제 상용 ERP 연동과 명확히 구분되는 포트폴리오용 연동 대상 시스템이다.

- **공통 인증 헤더**: `X-ERP-API-Key: <ERP_API_KEY>` (누락/불일치 시 `401 Unauthorized`)
- **원본 데이터 범위**: `erp_products`, `erp_suppliers`, `erp_product_suppliers`, `erp_inventory`, `erp_purchase_price_history`, `erp_purchase_orders`

### 4.1 STEP 3 범위 — 조회(Read) API

STEP 3에서 우선 스캐폴딩하여 STEP 5(견적/발주) 및 STEP 6(AI Agent)이 실제 HTTP로 Mock ERP를 조회할 수 있도록 한다.

| Method | Path | 설명 |
|---|---|---|
| `GET` | `/erp/v1/health` | Mock ERP 헬스체크 (인증 제외) |
| `GET` | `/erp/v1/products` | 품목 마스터 목록 조회 (`part_number`, `q`, `updated_since`) |
| `GET` | `/erp/v1/products/{part_number}` | 단건 품목 기본정보 조회 |
| `GET` | `/erp/v1/inventory` | 복수 품목 가용재고 일괄 조회 (`?part_numbers=HP-200,BV-150`) |
| `GET` | `/erp/v1/inventory/{part_number}` | 단건 품목 가용재고 및 평균 구매단가 조회 |
| `GET` | `/erp/v1/suppliers` | 공급업체 목록 조회 (옵션: `?part_number=HP-200`으로 품목별 등록 공급업체 필터) |
| `GET` | `/erp/v1/purchase-prices` | 구매단가 이력 조회 (`?part_number=HP-200&erp_supplier_code=SUP-001`) |

**예시: `GET /erp/v1/inventory?part_numbers=HP-200,BV-150` (Response 200 OK)**
```json
{
  "items": [
    {
      "part_number": "HP-200",
      "on_hand_qty": 0,
      "reserved_qty": 0,
      "available_qty": 0,
      "avg_purchase_price": null,
      "updated_at": "2026-12-11T00:00:00Z"
    },
    {
      "part_number": "BV-150",
      "on_hand_qty": 0,
      "reserved_qty": 0,
      "available_qty": 0,
      "avg_purchase_price": null,
      "updated_at": "2026-12-11T00:00:00Z"
    }
  ]
}
```

### 4.2 STEP 8 범위 — 쓰기(Write), 멱등성(Idempotency) 및 장애 시뮬레이션 API

| Method | Path | 필수 헤더 | 설명 |
|---|---|---|---|
| `POST` | `/erp/v1/purchase-orders` | `X-ERP-API-Key`, **`Idempotency-Key` (RFC 4122 UUID)** | 발주 원장(`erp_purchase_orders`) 등록. `UNIQUE(idempotency_key)`로 중복 등록 원천 차단 |
| `GET` | `/erp/v1/purchase-orders` | `X-ERP-API-Key` | ERP 발주 원장 목록 조회 (`external_po_no`, `erp_supplier_code`) |
| `GET` | `/erp/v1/purchase-orders/{erp_po_no}` | `X-ERP-API-Key` | ERP 발주 원장 단건 조회 |
| `POST` | `/erp/v1/purchase-prices` | `X-ERP-API-Key` | 선정된 공급업체 단가를 `erp_purchase_price_history`에 저장하여 다음 견적에서 재사용 |
| `POST` | `/erp/v1/admin/fault-injection` | `X-ERP-API-Key` | 회복탄력성(재시도/멱등성) 검증용 장애 주입 설정 (`ERP_SIMULATION_ENABLED=true`일 때만 활성) |

**예시: `POST /erp/v1/purchase-orders`**
- Headers:
  - `X-ERP-API-Key: <ERP_API_KEY>`
  - `Idempotency-Key: 6b1c9e40-8a12-4d3b-9f21-5e7a0c1b2d3e`
```json
// Request
{
  "external_po_no": "PO-2026-001",
  "erp_supplier_code": "SUP-001",
  "currency": "USD",
  "total_amount": "3040.00",
  "expected_delivery_date": "2027-01-01",
  "items": [
    { "part_number": "HP-200", "quantity": 10, "unit_cost": "200.00" },
    { "part_number": "BV-150", "quantity": 20, "unit_cost": "52.00" }
  ]
}

// Response 201 Created (최초 등록)
{
  "erp_po_no": "ERP-PO-2026-0001",
  "external_po_no": "PO-2026-001",
  "idempotency_key": "6b1c9e40-8a12-4d3b-9f21-5e7a0c1b2d3e",
  "status": "REGISTERED",
  "idempotent_replay": false,
  "registered_at": "2026-12-11T10:30:00Z"
}
```
- **멱등성 처리 규칙**:
  - `Idempotency-Key`가 유효한 RFC 4122 UUID가 아니면 `400 Bad Request` (`code: "INVALID_UUID"`).
  - 동일한 `Idempotency-Key` + 동일한 요청 payload 해시 재수신 시: 새 레코드를 생성하지 않고 기존 레코드와 `idempotent_replay: true`를 `200 OK`로 반환한다.
  - 동일한 `Idempotency-Key` + 다른 요청 payload 해시 수신 시: `409 Conflict` (`code: "IDEMPOTENCY_KEY_CONFLICT"`) 반환.

**장애/재시도 시뮬레이션 훅 (`ERP_SIMULATION_ENABLED=true` 전용)**:
- 방법 A (요청 헤더): `X-ERP-Simulate-Failure: 503` 또는 `timeout` (3초 지연 후 504)
- 방법 B (상태성 주입 엔드포인트): `POST /erp/v1/admin/fault-injection`
```json
// Request: 다음 PO 등록 요청 1회만 503 오류 발생
{
  "target_endpoint": "POST /erp/v1/purchase-orders",
  "fail_next_n": 1,
  "status_code": 503
}
```
> TradeFlow Backend는 `503`/`timeout` 수신 시 `erp_sync_logs`에 `FAILED`로 기록하고, 지수 백오프 재시도 또는 담당자 수동 재시도 시 **동일한 UUID `Idempotency-Key`**를 재전송하여 중복 발주 없이 복구됨을 입증한다.

---

## 5. AI Agent 12개 도구(Tool) 스키마 및 안전 경계 명세

### 5.1 도구 분류 및 안전 경계

| # | Tool Name | 분류 | DB/외부 부작용 | 비고 |
|---|---|---|---|---|
| 1 | `analyze_document` | Structured Extraction Wrapper | 추출 결과 저장 | 내부적으로 Gemini `tools=[]` 호출 (`<untrusted_document_data>` 격리) |
| 2 | `search_customer` | Read-Only | 없음 | `customers` 조회 |
| 3 | `create_customer_draft` | Draft-Only | `customers(status='DRAFT')` 생성 | 실제 활성화는 `MANAGER` 승인 API 필요 |
| 4 | `search_product` | Read-Only | 없음 | 정확 일치 + pg_trgm 유사도 후보 반환 |
| 5 | `check_inventory` | Read-Only | `rfq_case_items.fulfillment_source` 갱신 | Mock ERP `/erp/v1/inventory` 호출 + 품목별 재고 판정(`INVENTORY` vs `PROCUREMENT`) |
| 6 | `request_supplier_quote` | Draft-Only | `supplier_rfqs` 초안 생성, Case → `WAITING_SUPPLIER_QUOTES` | `case_item_ids`를 DB `PROCUREMENT` 품목과 대조 검증하고 **DB `quantity`만 사용** (LLM 수량 입력 금지) |
| 7 | `compare_supplier_quotes` | Deterministic Logic | 비교 결과 저장 | 순수 Python 비교(총액·`lead_time_days`·`origin_mismatch_flag`), 선정 확정은 불가 |
| 8 | `calculate_price` | Deterministic Logic | 없음 (순수 계산) | **입력은 `{ "case_id": integer }`만 허용**. 모든 원가·수량·부대비용·마크업률은 PostgreSQL에서 직접 조회 |
| 9 | `create_quotation` | Draft-Only | `quotations(status='PENDING_APPROVAL')` 초안 생성, Case → `QUOTATION_PENDING_APPROVAL` | DB의 `customers.default_payment_terms`, `rfq_cases.incoterms`, 부대비용 및 `calculate_price` 결과를 강제 적용 (Agent 임의 변경 금지) |
| 10 | `search_knowledge` | Read-Only | 없음 | `knowledge_chunks` pgvector RAG 검색 (`top_k` 기본 `5`) |
| 11 | `ask_user` | Human Pause | `pending_clarifications` 생성, `previous_status` 저장, Case → `NEEDS_CLARIFICATION` | **호출 즉시 Agent 루프 종료(Stop)** |
| 12 | `draft_email` | Draft-Only | `email_drafts` 영문 초안 저장 | 발송 기능 없음 |

> **명시적 금지 (Agent Tool 제외 목록)**:
> 다음 8개 상태 변경·확정 작업은 **절대 Agent Tool로 등록하지 않으며**, 오직 인증된 Human REST API로만 실행할 수 있다.
> 1. 고객사 초안 승인 (`POST /api/v1/customers/{id}/approve`, `MANAGER` 전용)
> 2. 공급업체 최종 선정 확정 (`POST /api/v1/cases/{id}/supplier-quotes/select`)
> 3. 견적서 승인 / 반려 (`POST /api/v1/quotations/{id}/approve`, `/reject`)
> 4. 수주 확정 (`POST /api/v1/cases/{id}/confirm-order`)
> 5. 발주서 생성 및 ERP 등록 (`POST /api/v1/purchase-orders`, `/sync-erp`)
> 6. 상업송장 생성 (`POST /api/v1/invoices`)
> 7. 거래 건 종료 (`POST /api/v1/cases/{id}/cancel`)
> 8. 마크업률·최저 마진율 등 정책 설정 변경 (`PATCH /api/v1/settings`)

### 5.2 Agent 실행 가드레일

- **최대 스텝 제한**: 1회 실행(`run`)당 `agent_max_steps = 12`. 초과 시 **`run_status = "FAILED"`, `stop_reason = "MAX_STEPS_REACHED"`**로 안전 종료.
- **Allowlist 검증**: 등록된 12개 이름 외 함수 호출 시 즉시 거부하고 `agent_tool_calls.status = "BLOCKED"` 기록.
- **종료 및 일시정지 규칙 (`run_status` / `stop_reason`)**:
  1. `ask_user` 호출 완료 → **`run_status = "PAUSED"`**, `stop_reason = "NEEDS_CLARIFICATION"`
  2. `request_supplier_quote`로 부족 품목 SRFQ 초안 생성 완료 → **`run_status = "PAUSED"`**, `stop_reason = "WAITING_SUPPLIER_QUOTES"`
  3. `create_quotation`으로 견적 초안 생성 완료 → **`run_status = "COMPLETED"`**, `stop_reason = "QUOTATION_CREATED"` (일반 질의 응답 완료 시 `run_status = "COMPLETED"`, `stop_reason = "COMPLETED"`)
  4. 최대 스텝(`12`) 도달 또는 처리 불가 오류 → **`run_status = "FAILED"`**, `stop_reason = "MAX_STEPS_REACHED"` (또는 `"ERROR"`)
- **재개 원칙**: 재개(`POST /api/v1/agent/runs/{agent_run_id}/resume` 또는 `clarifications/.../answer`의 `auto_resume_agent`)는 기존 `agent_runs` 행을 수정하지 않고 **항상 `resumed_from_run_id`로 직전 실행을 참조하는 신규 `agent_runs` 행을 생성**한다. Agent는 이전 대화 히스토리에 의존하지 않고, 실행 시마다 `rfq_cases`, `rfq_case_items`, `pending_clarifications`, `supplier_quotes`, `quotations`의 **현재 DB 스냅샷**을 컨텍스트로 주입받아 이어서 실행한다.

### 5.3 12개 Agent Tool JSON 입출력 스키마

#### 1) `analyze_document`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "document_id": { "type": "integer", "description": "분석할 업로드 문서 ID (BIGSERIAL)" }
  },
  "required": ["document_id"],
  "additionalProperties": false
}

// Output Schema
{
  "document_id": 10,
  "document_type": "CUSTOMER_RFQ",
  "extraction_method": "PYMUPDF",
  "ocr_confidence": "100.00",
  "is_uncertain": false,
  "extracted_data": {
    "customer_name": "Ocean Marine Engineering",
    "incoterms": "FOB Busan",
    "port_of_discharge": "Singapore",
    "requested_delivery_days": 42,
    "requires_manual_surcharge": false,
    "items": [
      { "raw_description": "Hydraulic Pump HP-200", "extracted_part_number": "HP-200", "quantity": 10, "unit": "EA" }
    ]
  },
  "uncertain_fields": [],
  "missing_fields": [],
  "injection_warning": false
}
```

#### 2) `search_customer`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "query": { "type": "string", "description": "거래처명 또는 영문 키워드" }
  },
  "required": ["query"],
  "additionalProperties": false
}

// Output Schema
{
  "found": true,
  "exact_match": {
    "customer_id": 1,
    "company_name": "Ocean Marine Engineering",
    "country": "Singapore",
    "status": "ACTIVE",
    "default_payment_terms": "T/T 30 days"
  },
  "candidates": []
}
```

#### 3) `create_customer_draft`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "company_name": { "type": "string" },
    "country": { "type": "string" },
    "contact_email": { "type": "string" },
    "source_case_id": { "type": "integer" }
  },
  "required": ["company_name", "source_case_id"],
  "additionalProperties": false
}
// 주의: default_payment_terms는 LLM이 임의 생성하지 않고 서버가 system_settings.new_customer_default_payment_terms를 자동 적용한다.

// Output Schema
{
  "customer_id": 5,
  "company_name": "Nordic Shipyards AS",
  "status": "DRAFT",
  "default_payment_terms": "30% Advance, 70% Prior to Shipment",
  "requires_manager_approval": true
}
```

#### 4) `search_product`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "query": { "type": "string", "description": "요청 품목명 또는 part_number" },
    "top_k": { "type": "integer", "default": 5, "minimum": 1, "maximum": 10 }
  },
  "required": ["query"],
  "additionalProperties": false
}

// Output Schema
{
  "exact_match": false,
  "candidates": [
    {
      "product_id": 1,
      "part_number": "HP-200",
      "name": "Hydraulic Pump HP-200",
      "hs_code": "8413.60",
      "origin_country": "Japan",
      "similarity_score": 0.87,
      "registered_supplier_count": 2
    },
    {
      "product_id": 6,
      "part_number": "HP-200A-KIT",
      "name": "Hydraulic Pump HP-200A Repair Kit",
      "hs_code": "8413.91",
      "origin_country": "Japan",
      "similarity_score": 0.74,
      "registered_supplier_count": 1
    }
  ]
}
```

#### 5) `check_inventory`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer", "description": "재고 판정 대상 거래 건 ID (서버가 DB rfq_case_items를 직접 읽어 Mock ERP 조회)" }
  },
  "required": ["case_id"],
  "additionalProperties": false
}

// Output Schema (품목 단위 판정, 부분 출고 불가 적용)
{
  "case_id": 1,
  "all_from_inventory": false,
  "results": [
    {
      "case_item_id": 1,
      "part_number": "HP-200",
      "requested_qty": 10,
      "available_qty": 0,
      "fulfillment_source": "PROCUREMENT",
      "procurement_qty": 10,
      "avg_purchase_price": null,
      "registered_suppliers": [
        { "erp_supplier_code": "SUP-001", "supplier_name": "Demo Parts Supplier" },
        { "erp_supplier_code": "SUP-002", "supplier_name": "Sample Marine Supply" }
      ],
      "has_registered_supplier": true
    }
  ]
}
```

#### 6) `request_supplier_quote`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer" },
    "erp_supplier_codes": {
      "type": "array",
      "items": { "type": "string" },
      "minItems": 1
    },
    "case_item_ids": {
      "type": "array",
      "items": { "type": "integer" },
      "minItems": 1,
      "description": "DB rfq_case_items 중 fulfillment_source = 'PROCUREMENT'인 행 ID만 허용"
    }
  },
  "required": ["case_id", "erp_supplier_codes", "case_item_ids"],
  "additionalProperties": false
}
// 가드레일: 서버는 case_item_ids가 해당 case_id 소속이며 fulfillment_source == 'PROCUREMENT'인지 검증하고,
// 수량(quantity)은 LLM 인자를 받지 않고 DB rfq_case_items.quantity를 그대로 사용한다. 회신 기한은 system_settings.supplier_quote_due_days를 적용한다.

// Output Schema
{
  "created_srfqs": [
    {
      "srfq_id": 1,
      "srfq_no": "SRFQ-2026-001",
      "erp_supplier_code": "SUP-001",
      "supplier_name": "Demo Parts Supplier",
      "status": "DRAFT",
      "due_date": "2026-12-16",
      "pdf_url": "/api/v1/cases/1/supplier-rfqs/1/pdf"
    }
  ],
  "case_status": "WAITING_SUPPLIER_QUOTES",
  "stop_reason": "WAITING_SUPPLIER_QUOTES",
  "should_pause_run": true
}
```

#### 7) `compare_supplier_quotes` (Deterministic Python Logic)
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer" }
  },
  "required": ["case_id"],
  "additionalProperties": false
}

// Output Schema
{
  "case_id": 1,
  "quote_count": 2,
  "comparison_rule": "LOWEST_TOTAL_THEN_SHORTEST_LEAD_TIME",
  "recommended_supplier_quote_id": 1,
  "recommended_erp_supplier_code": "SUP-001",
  "recommended_supplier_name": "Demo Parts Supplier",
  "recommended_total_cost": "3040.00",
  "recommended_lead_time_days": 21,
  "has_origin_mismatch": false,
  "requires_human_selection": true,
  "ranked_quotes": [
    { "rank": 1, "supplier_quote_id": 1, "supplier_name": "Demo Parts Supplier", "total_cost": "3040.00", "lead_time_days": 21 },
    { "rank": 2, "supplier_quote_id": 2, "supplier_name": "Sample Marine Supply", "total_cost": "3050.00", "lead_time_days": 35 }
  ]
}
```

#### 8) `calculate_price` (Deterministic Python Logic — Strict DB-Backed Guardrail)
```json
// Input Schema (STRICT: case_id 정수 1개만 허용)
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer", "description": "가격 계산 대상 거래 건 ID" }
  },
  "required": ["case_id"],
  "additionalProperties": false
}
// 가드레일: 서버가 PostgreSQL에서 확정된 unit_cost(INVENTORY 평균단가 / PROCUREMENT 선정 공급업체 단가),
// quantity, fulfillment_source, incoterms, requires_manual_surcharge, surcharge_amount, surcharge_confirmed,
// system_settings(default_markup_rate, min_gross_margin_rate)를 직접 조회하여 Decimal 연산한다.
// 기본 마크업률은 오직 system_settings['default_markup_rate']에서만 조회하며, 사용자 조정 마크업률은 quotations.applied_markup_rate에 저장된다.
// LLM은 단가·수량·마크업률·부대비용 중 어떠한 값도 인자로 주입할 수 없다.

// Output Schema
{
  "case_id": 1,
  "currency": "USD",
  "applied_markup_rate": "25.00",
  "min_gross_margin_rate": "15.00",
  "incoterms": "FOB Busan",
  "requires_manual_surcharge": false,
  "surcharge_amount": "0.00",
  "surcharge_confirmed": true,
  "total_cost": "3040.00",
  "total_sell": "3800.00",
  "grand_total": "3800.00",
  "gross_profit": "760.00",
  "gross_margin_rate": "20.00",
  "is_below_min_margin": false,
  "required_approver_role": "STAFF",
  "calculated_items": [
    { "case_item_id": 1, "part_number": "HP-200", "fulfillment_source": "PROCUREMENT", "quantity": 10, "unit_cost": "200.00", "unit_sell_price": "250.00", "line_total": "2500.00" },
    { "case_item_id": 2, "part_number": "BV-150", "fulfillment_source": "PROCUREMENT", "quantity": 20, "unit_cost": "52.00", "unit_sell_price": "65.00", "line_total": "1300.00" }
  ]
}
```

#### 9) `create_quotation`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer" },
    "notes": { "type": "string", "description": "견적서 비고란에 기재할 보조 메모 (선택)" }
  },
  "required": ["case_id"],
  "additionalProperties": false
}
// 가드레일: 서버가 DB의 customers.default_payment_terms, rfq_cases.incoterms,
// requires_manual_surcharge, surcharge_amount, surcharge_confirmed 및 calculate_price 결과를 강제 적용한다.
// Agent는 결제조건·인코텀즈·부대비용·단가·마크업률을 임의로 덮어쓸 수 없다.
// requires_manual_surcharge == true 이고 surcharge_confirmed == false 이면 생성을 거부하고 ask_user(INCOTERMS_SURCHARGE) 유도를 반환한다.

// Output Schema
{
  "quotation_id": 1,
  "quotation_no": "QUO-2026-001",
  "version": 1,
  "status": "PENDING_APPROVAL",
  "total_sell": "3800.00",
  "surcharge_amount": "0.00",
  "grand_total": "3800.00",
  "gross_margin_rate": "20.00",
  "is_below_min_margin": false,
  "required_approver_role": "STAFF",
  "case_status": "QUOTATION_PENDING_APPROVAL",
  "pdf_url": "/api/v1/quotations/1/pdf",
  "run_status": "COMPLETED",
  "stop_reason": "QUOTATION_CREATED",
  "should_stop_run": true
}
```

#### 10) `search_knowledge`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "query": { "type": "string", "description": "사내 규정, 카탈로그, 지침 검색 질의" },
    "top_k": { "type": "integer", "default": 5, "minimum": 1, "maximum": 10 }
  },
  "required": ["query"],
  "additionalProperties": false
}

// Output Schema
{
  "has_sufficient_evidence": true,
  "matches": [
    {
      "knowledge_doc_id": 1,
      "document_name": "해외영업_업무규정.pdf",
      "page_number": 3,
      "similarity_score": 0.89,
      "excerpt": "신규 거래처의 기본 결제 조건은 선금 30%, 출하 전 잔금 70%(30% Advance, 70% Prior to Shipment)입니다."
    }
  ]
}
```

#### 11) `ask_user` (Human Pause Tool)
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer" },
    "clarification_type": {
      "type": "string",
      "enum": [
        "NEW_CUSTOMER",
        "PRODUCT_MISMATCH",
        "UNREGISTERED_PRICE_OR_SUPPLIER",
        "ORIGIN_MISMATCH",
        "INCOTERMS_SURCHARGE",
        "OCR_UNCERTAIN",
        "OTHER"
      ]
    },
    "question": { "type": "string", "description": "담당자에게 보여줄 명확한 확인 요청 질문" },
    "options": {
      "type": "array",
      "description": "선택 가능한 후보(유사 품목, 추천 공급업체 등)",
      "items": {
        "type": "object",
        "properties": {
          "option_key": { "type": "string" },
          "label": { "type": "string" },
          "metadata": { "type": "object" }
        },
        "required": ["option_key", "label"]
      }
    }
  },
  "required": ["case_id", "clarification_type", "question"],
  "additionalProperties": false
}

// Output Schema
{
  "clarification_id": 1,
  "previous_status": "RECEIVED",
  "case_status": "NEEDS_CLARIFICATION",
  "stop_reason": "NEEDS_CLARIFICATION",
  "should_pause_run": true
}
```

#### 12) `draft_email`
```json
// Input Schema
{
  "type": "object",
  "properties": {
    "case_id": { "type": "integer" },
    "draft_type": {
      "type": "string",
      "enum": [
        "SUPPLIER_RFQ",
        "SUPPLIER_REMINDER",
        "CUSTOMER_QUOTATION_REPLY",
        "CLARIFICATION_REQUEST"
      ]
    },
    "recipient_name": { "type": "string" },
    "recipient_email": { "type": "string" },
    "reference_doc_no": { "type": "string" },
    "key_points": {
      "type": "array",
      "items": { "type": "string" }
    }
  },
  "required": ["case_id", "draft_type", "recipient_name"],
  "additionalProperties": false
}

// Output Schema
{
  "email_draft_id": 1,
  "draft_type": "CUSTOMER_QUOTATION_REPLY",
  "subject": "Quotation QUO-2026-001 — Marine Spare Parts (FOB Busan)",
  "body_text": "Dear Ocean Marine Engineering Team,\n\nThank you for your inquiry...",
  "status": "DRAFT_ONLY",
  "external_send_supported": false
}
```
