# TradeFlow AI — STEP 9 통합 테스트 및 보안 점검 결과서

- **문서 유형**: STEP 9 품질 검증(QA) 및 보안 점검 결과서
- **작성일**: 2026-12-15
- **대상 시스템**: TradeFlow AI (가상 선박 부품 무역기업 해외영업·무역업무 자동화 플랫폼)
- **기준 기획서**: [`docs/00_proposal.md`](00_proposal.md) 8장 품질 검증 기준 (11개 항목) 및 보안 강화 정책(S1–S5)
- **검증 판정**: **PASS** (전체 11개 품질 검증 항목, S1–S5 보안 통제, STEP 8 검수 피드백 5건 + 권장 3건 모두 통과)

> 본 결과서는 실제 상용 ERP나 실거래 데이터가 아닌 가상 선박 부품 무역 데이터와 격리된 PostgreSQL 16 테스트 DB(`tradeflow_test`), 인프로세스/독립 Mock ERP, Zero-API-Key 스크립트 드라이버를 기반으로 수행한 재현 가능한 자동화 검증 기록입니다.

---

## 1. 검증 환경 및 실행 명령어

### 1.1 검증 구성 요소

| 구성 요소 | 상세 사양 | 비고 |
|---|---|---|
| **오케스트레이션** | 4-컨테이너 Docker Compose (`frontend`, `backend`, `mock-erp`, `db`) | `docker-compose.yml` 기준 로컬 통합 기동 |
| **백엔드 런타임** | Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, Alembic | STEP 9 기준 `backend` 139 passed (0 failed, 0 skipped) — STEP 10·보안 하드닝 이후 전체 `backend/tests` 회귀 스위트로 확장(최신 집계는 `README.md` 검증 현황표 참조) |
| **모의 ERP 서비스** | 독립 FastAPI 서비스 (`mock-erp`, 포트 `8001`) | STEP 9 기준 `mock-erp` 25 passed (0 failed, 0 skipped) — STEP 10·멱등 예약 하드닝 이후 전체 `mock-erp/tests` 회귀 스위트로 확장(최신 집계는 `README.md` 검증 현황표 참조) |
| **데이터베이스** | PostgreSQL 16 (`pgvector/pgvector:pg16`) | `tradeflow`(개발 DB 100% 보존), `tradeflow_test`(격리 테스트 DB, 25개 앱 테이블), `mock_erp`(7개 테이블 — `erp_inventory_reservations` 포함, 총 32개 테이블) |
| **오프라인/결정론 검증** | `GEMINI_API_KEY=""`, `REQUIRE_PG_TESTS=1` | 외부 유료 API 호출 없이 전체 8-상태 E2E 및 실 PostgreSQL 16 스키마/벡터/인덱스 검증 |

### 1.2 재현 실행 명령어

```bash
# 1. STEP 9 통합 E2E + 보안/RBAC + 실 PostgreSQL 16(tradeflow_test) 테스트
GEMINI_API_KEY="" REQUIRE_PG_TESTS=1 backend/.venv/bin/pytest -v \
  backend/tests/test_step9_e2e_regression.py \
  backend/tests/test_postgres_step9_e2e.py

# 2. S2~S4 보안 강화 단위·통합 회귀 테스트
GEMINI_API_KEY="" backend/.venv/bin/pytest -v \
  backend/tests/test_step9_security_hardening.py

# 3. Mock ERP 독립 서비스 쓰기/멱등성/장애주입 테스트
mock-erp/.venv/bin/pytest -v mock-erp/tests

# 4. 정적 코드 품질 검사 (Ruff)
backend/.venv/bin/ruff check backend mock-erp scripts

# 5. Alembic 스키마 무결성 검증 (0002_security_hardening, 25개 테이블)
TRADEFLOW_DB_URL="postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow_test" \
  backend/.venv/bin/alembic -c backend/alembic.ini check

# 6. S5 작업 트리 및 전체 Git 커밋 이력 비밀정보 전수 감사
backend/.venv/bin/python scripts/scan_git_secrets.py
```

---

## 2. 기획서 8장 품질 검증 기준 11개 항목 1:1 매핑표

[`docs/00_proposal.md`](00_proposal.md) 8장에서 정의한 11개 품질 검증 기준과 STEP 9 자동화 검증 결과의 1:1 대응 현황입니다.

| # | 검증 항목 | 통과 기준 (`00_proposal.md` 8장) | 검증 테스트 / 엔드포인트 | 상태 |
|---:|---|---|---|:---:|
| 1 | **문서 분석** | 거래처·품목·수량 정확성 확인 | `POST /api/v1/documents/upload`, `PATCH /api/v1/documents/{id}/review`, `test_step4_documents.py`, `test_step9_full_8_state_e2e_lifecycle` | **PASS** |
| 2 | **OCR** | 인식 실패 및 불확실한 데이터 표시 | PyMuPDF 텍스트 레이어 추출 + Tesseract 스캔 OCR 신뢰도(`ocr_confidence`, `is_uncertain`, `uncertain_fields`, `missing_fields`), `test_step4_documents.py`, `test_step8_automation_analytics.py` | **PASS** |
| 3 | **AI Agent** | 허용된 도구와 업무 범위 내 실행, 분기 상황별 올바른 도구 선택 및 담당자 확인 요청 | 12개 화이트리스트 도구 및 11개 금지 도구(`BLOCKED`), `case_id` 미연결 실행 시 범용 읽기 조회 도구 3종(지식 검색·고객사 조회·품목 검색 — `search_knowledge`, `search_customer`, `search_product`)만 허용 및 `check_inventory` 등 거래 건 전용/변경 도구 9종 `BLOCKED`(`CASE_CONTEXT_REQUIRED`), `PRODUCT_MISMATCH` Pause → Human Answer → 불변 Resume(`resumed_from_run_id`), `test_step6_agent.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_step9_cors_upload_security_and_illegal_transitions` | **PASS** |
| 4 | **공급업체 견적 비교** | 회신 단가·납기 추출 정확성, 비교 기준에 따른 선정 결과 일치 | 2개 공급업체 회신(`Demo Parts Supplier` `$3,040 / 21d` vs `Sample Marine Supply` `$3,050 / 35d`) 결정론적 1위 추천 및 사람 확정(`POST /cases/{id}/supplier-quotes/compare`, `/select`), `test_step5_trade_workflow.py`, `test_step9_full_8_state_e2e_lifecycle` | **PASS** |
| 5 | **거래 건 상태** | 대기 후 재개 시 이전 단계 결과 유지, 허용되지 않은 상태 전환 차단 | 8-상태 전이(`RECEIVED`→`NEEDS_CLARIFICATION`→`RECEIVED`→`WAITING_SUPPLIER_QUOTES`→`QUOTATION_PENDING_APPROVAL`→`APPROVED`→`ORDERED`→`INVOICED`), 불법 전이 6종 + 종료 상태 변조 모두 `409`, `test_state_machine.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_step9_cors_upload_security_and_illegal_transitions` | **PASS** |
| 6 | **견적서** | 수량·단가·마크업·합계 계산 정확성, 무역 항목(인코텀즈·납기·원산지·HS 코드) 누락 여부 | `Decimal` 결정론 산출(`3,040.00`→`3,800.00`, 매출총이익 `760.00`, 매출총이익률 `20.00%`), PyMuPDF로 견적서·상업송장 PDF 내 HS 코드(`8413.60`/`8481.80`)·원산지·`FOB Busan`·`3,800.00` 및 내부 납기 문구(`supplier 21d`) 미노출 검증, `test_step5_trade_workflow.py`, `test_step9_full_8_state_e2e_lifecycle` | **PASS** |
| 7 | **RAG** | 답변 근거 표시 및 근거 없는 답변 방지 | `pgvector` 코사인 유사도 검색·출처(문서명/페이지) 표시, 근거 미충족 시 답변 생성 생략(질의 임베딩 1회 수행 후 임계값 `0.70` 미만이면 생성 LLM 호출 0회) 및 `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50` 하한선 적용, `test_step7_rag.py`, `test_postgres_step7.py`, `test_postgres_step9_e2e.py` | **PASS** |
| 8 | **ERP** | 연동 실패 및 중복 처리 검증 | Mock ERP `503` 장애 주입 → `ERP_SYNC_FAILED` → 동일 UUID `idempotency_key` 재시도(`POST /erp/sync-logs/{id}/retry`) → `ERP_SYNCED`(`ERP-PO-2026-0001`) → 재전송 `idempotent_replay=true`(PO 1건·품목별 구매단가 이력 1건 유지), `external_po_no` 중복 `409`, 수주 확정 시 재고 예약 장애 Fail-Closed `503 ERP_UNAVAILABLE` 및 거래별 결정론적 UUID `Idempotency-Key` 재고 예약·해제(`erp_inventory_reservations`, 실 운영 분산 환경 네트워크 응답 유실 사후 대사 배치는 확장 과제), `test_step8_erp_sync.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_postgres_step9_e2e.py`, `mock-erp/tests/test_erp_write_api.py` | **PASS** |
| 9 | **업무 자동화** | 동일 문서 중복 처리 방지 | Web Dropzone(`POST /automation/inbox/drop`) 1차 `201 SUCCEEDED` + 2차 동일 파일 `200 SKIPPED_DUPLICATE`, 실 PostgreSQL 부분 유니크 인덱스 `uq_automation_jobs_active_hash` 검증, `test_step8_automation_analytics.py`, `test_postgres_step8.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_postgres_step9_e2e.py` | **PASS** |
| 10 | **보안** | API 키 보호 및 사용자 권한 검증 | 비인증 전 API 그룹 `401`, `MANAGER` 전용 10개 엔드포인트 `STAFF` `403`, CORS Origin 제한, 3개 업로드 경로 확장자(`422`)·경로 탐색 살균·용량(`413 FILE_TOO_LARGE`) 차단, S1~S5 보안 강화 및 Git 이력 시크릿 0건, `test_auth_rbac.py`, `test_step9_security_hardening.py`, `test_step9_auth_and_manager_rbac_matrix`, `test_step9_cors_upload_security_and_illegal_transitions`, `scripts/scan_git_secrets.py` | **PASS** |
| 11 | **승인** | 승인 없이 외부 발송 및 거래 확정 금지 | 이메일은 초안 생성만 수행(자동 발송 기능 없음), AI Agent의 사람 전용 11개 도구(`approve_quotation`, `select_supplier`, `confirm_order`, `send_email` 등) 호출 즉시 `BLOCKED` 및 DB 변조 0건, 저마진 견적·ERP 동기화 수주 취소는 `MANAGER` 승인 필수, `test_step6_agent.py`, `test_step9_auth_and_manager_rbac_matrix`, `test_step9_cors_upload_security_and_illegal_transitions` | **PASS** |

---

## 3. 보안 강화 S1~S5 및 권한·인젝션 방어 점검표

### 3.1 외부 LLM/임베딩 보안 강화 정책 (S1–S5)

| 항목 | 통제 내용 | 구현 위치 / 검증 수단 | 결과 |
|---|---|---|:---:|
| **S1. 유료 티어 / Vertex AI 정책** | 운영 환경 무료 티어 키 금지(학습 배제 보장 유료 티어 Gemini API 키 또는 엔터프라이즈 Vertex AI 전환 가이드 명문화) | `README.md` 운영 보안 정책 S1 | **PASS** |
| **S2. 4종 정형 패턴 가역 PII 마스킹** | 외부 Gemini 호출 3개 경로(① `extraction_service`, ② `agent_service`, ③ `rag_service`) 전송 직전 4종 정형 패턴(이메일 `[EMAIL_N]`·계좌/IBAN `[ACCOUNT_N]`·전화번호 `[PHONE_N]`·주민번호 `[RRN_N]`) 가역 치환 및 수신 후 복원(개인 이름·회사명·주소 제외, HS 코드·부품번호·날짜·금액 오탐 0건). 운영 환경(`APP_ENV=production`)에서는 `PATCH /api/v1/settings`로 `llm_pii_masking_enabled=false` 저장을 `422`로 거부하고 런타임에서도 마스킹 강제(Fail-Closed) | `backend/app/services/pii_masking.py`, `test_step9_security_hardening.py`, `test_postgres_step9_e2e.py` | **PASS** |
| **S3. 기밀 문서 색인 차단** | `knowledge_documents.confidentiality_level` (`PUBLIC` / `INTERNAL` / `RESTRICTED`) 도입, `RESTRICTED` 업로드 시 디스크 저장·DB 적재·외부 임베딩 호출 전 즉시 `422 RESTRICTED_DOCUMENT_BLOCKED` 거부 | `0002_security_hardening.py`, `rag_service.py`, `test_step9_security_hardening.py`, `test_postgres_step9_e2e.py` | **PASS** |
| **S4. RAG 질의 감사 로그** | `KNOWLEDGE_API` 및 `AGENT_TOOL` 모든 RAG 질의를 `rag_query_audit_logs`에 기록(`masked_question`은 설정과 무관하게 항상 PII 마스킹 저장), 조회 API(`GET /api/v1/knowledge/audit-logs`)는 `MANAGER` 전용(`STAFF` `403`) | `0002_security_hardening.py`, `routers/knowledge.py`, `test_step9_security_hardening.py`, `test_postgres_step9_e2e.py` | **PASS** |
| **S5. 키 로테이션 및 Git 이력 감사** | 90일 주기 키 순환 절차 문서화 + 무의존성 감사 스크립트로 추적 파일 및 전체 Git 커밋 이력(`--all`)에 대해 정의된 **6종 자격증명 규칙**(`GOOGLE_API_KEY`, `GITHUB_CLASSIC_PAT`, `GITHUB_FINE_GRAINED_PAT`, `ANTHROPIC_API_KEY`, `SUPERMEMORY_API_KEY`, `PRIVATE_KEY_BLOCK`) 스캔 (로컬 개발 기본값은 실 시크릿과 분리하며 `APP_ENV=production` 기동 시 차단) | `scripts/scan_git_secrets.py` (종료 코드 `0`, 6종 규칙 탐지 **0건**), `README.md` S5 | **PASS** |

### 3.2 인증·인가·경계 방어 매트릭스

| 방어 계층 | 검증 범위 | 검증 결과 |
|---|---|:---:|
| **JWT 인증 (`401`)** | 12개 보호 API 그룹(`/cases`, `/documents`, `/quotations`, `/purchase-orders`, `/invoices`, `/agent/runs`, `/knowledge/documents`, `/knowledge/audit-logs`, `/erp/sync-logs`, `/automation/jobs`, `/analytics/summary`, `/settings`) 비인증 요청 전수 `401 UNAUTHORIZED` | **PASS** |
| **RBAC (`403`)** | `MANAGER` 전용 10개 작업(거래처 승인, 시스템 설정 변경, 지식문서 등록/삭제, RAG 감사 로그 조회, 자동화 규칙 변경, ERP 장애 주입, 저마진 견적 승인, `ORDERED`+`ERP_SYNCED` 취소, 사용자 생성 `/auth/users`)에 대해 `STAFF` 전수 `403` 차단 | **PASS** |
| **CORS 정책** | `http://localhost:3000` Preflight 허용(`Access-Control-Allow-Origin` 반환), 비인가 Origin(`https://evil.example`) 미반영 차단 | **PASS** |
| **업로드 보안 (3개 경로)** | `/documents/upload`, `/knowledge/documents`, `/automation/inbox/drop` 전 경로에서 `.exe`/`.sh` 거부(`422`), `../../etc/passwd.pdf` 경로 탐색 살균 후 `resolved_storage_dir` 내부 격리 저장, 용량 초과 거부(`413 FILE_TOO_LARGE`) | **PASS** |
| **프롬프트 인젝션 / Agent 경계** | 문서 추출 시 도구 비활성화(Tool-Disabled) + `injection_warning` 탐지, AI Agent 금지 도구 11종 호출 시 전수 `BLOCKED` 감사 기록 및 비즈니스 테이블 변조 0건, `case_id` 미연결 실행 시 범용 읽기 조회 도구 3종(지식 검색·고객사 조회·품목 검색 — `search_knowledge`, `search_customer`, `search_product`)만 허용 및 `check_inventory` 등 거래 건 전용/변경 도구 9종 `BLOCKED`(`CASE_CONTEXT_REQUIRED`), 교차 케이스 접근 차단 | **PASS** |
| **대시보드 수치 정합성** | 8-상태 E2E 완료 직후 `/analytics/summary` 및 `/analytics/monthly-trends`가 DB 원장(`ordered_or_invoiced_amount == "3800.00"`, `win_rate_percent == "100.00"`, `avg_gross_margin_rate == "20.00"`)과 1센트 오차 없이 일치 | **PASS** |

---

## 4. STEP 8 검수 피드백 5건 + 권장 3건 반영 검증 요약

커밋 `10bf860`에서 반영된 STEP 8 검수 조치 및 STEP 9 회귀 검증 결과입니다.

| 구분 | 항목 | 반영 내용 및 검증 결과 | 상태 |
|---|---|---|:---:|
| **피드백 #1** | 공급업체 선정 시 ERP 구매단가 조기 기록 제거 | `select_supplier_quote`에서 Mock ERP 가격 쓰기를 제거하여 `purchase_price_recorded_to_erp == False`(ERP 쓰기 0건)를 보장하고, 실제 PO ERP 동기화 성공(`ERP_SYNCED`) 시점에만 1품목당 1건씩 기록 (`test_step9_full_8_state_e2e_lifecycle`) | **PASS** |
| **피드백 #2** | `confirm_case_order` ERP 재고 예약 Fail-Closed 및 멱등 예약/해제 | 수주 확정 시 Mock ERP 재고 예약 장애가 발생하면 웹 서버가 수주를 확정하지 않고 `APPROVED` 상태를 유지한 채 `503 ERP_UNAVAILABLE` 반환 및 `INVENTORY_CHECK` `FAILED` 로그 기록(Fail-Closed), 재고 부족 시 `409 INSUFFICIENT_INVENTORY` + 복구 가이드 반환. 또한 재고 예약·해제에도 거래별 결정론적 UUID `Idempotency-Key`(`erp_inventory_reservations` 테이블)를 적용해 재시도 중복 예약 및 타 거래 예약 오차감을 방지함 *(실 운영 분산 환경의 네트워크 응답 유실 사후 대사(reconciliation) 배치는 확장 과제로 구분)* (`test_postgres_step9_e2e.py`, `test_step8_erp_sync.py`) | **PASS** |
| **피드백 #3** | ERP 장애 주입 API `MANAGER` 권한 격상 | `POST /api/v1/erp/simulate-failure`에 `require_manager` 적용, `STAFF` 호출 시 `403` 차단 (`test_step9_auth_and_manager_rbac_matrix`) | **PASS** |
| **피드백 #4** | Mock ERP `external_po_no` 중복 등록 차단 | `erp_purchase_orders.external_po_no` UNIQUE 제약 및 인덱스(`uq_erp_purchase_orders_external_po_no`) 추가, 상이한 `Idempotency-Key`로 동일 외부 PO 재전송 시 `409 DUPLICATE_EXTERNAL_PO_NO` 반환 (`mock-erp/tests/test_erp_write_api.py`) | **PASS** |
| **피드백 #5** | Dropzone 격리·인박스 아카이빙·위험 문서 Agent 스킵 | Web Dropzone 파일을 `dropzone/`에 분리 저장, 로컬 `inbox/` 스캔 후 `processed/`·`failed/`로 이동하여 재스캔 루프 제거, `is_uncertain` 또는 `injection_warning` 문서의 자동 Agent 실행 차단(`OCR_UNCERTAIN_OR_INJECTION_WARNING`) (`test_step8_automation_analytics.py`) | **PASS** |
| **권장 #1** | 테스트/데모 초기화 스크립트 25테이블 정합성 | `scripts/reset_demo.py` 및 `backend/tests/pg_test_utils.py`에 `rag_query_audit_logs` 포함 전체 25개 테이블·시퀀스 초기화 및 개발 DB(`tradeflow`) 비파괴 가드 적용 (`test_postgres_step9_e2e.py`) | **PASS** |
| **권장 #2** | RAG 근거 부족 시 유사도 하한선(`0.50`) 적용 | `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50` 도입으로 무관한 질의 시 `closest_document_title` 오노출 방지 (`test_step9_security_hardening.py`) | **PASS** |
| **권장 #3** | S1–S5 외부 LLM/임베딩 보안 체계 구축 | `0002_security_hardening` 마이그레이션(`alembic check` 종료 코드 `0`), `pii_masking.py`, `RESTRICTED` 차단, `rag_query_audit_logs`, `scripts/scan_git_secrets.py` 완성 | **PASS** |

---

## 5. STEP 10 이월 항목 이행 현황

STEP 9 시점에 이월되었던 운영·포트폴리오 마감 항목 4건은 STEP 10에서 모두 구현 및 검증 완료되었습니다.

1. **프로덕션 배포 시크릿 기동 가드 및 PII 마스킹 강제 (`완료`)**: `APP_ENV=production` 환경에서 기본/약한 `JWT_SECRET_KEY`·`ERP_API_KEY`·개발 DB 비밀번호·`ERP_SIMULATION_ENABLED=true`·와일드카드 CORS `*` 차단, `PATCH /api/v1/settings`로 `llm_pii_masking_enabled=false` 저장 `422` 거부 및 런타임 마스킹 강제(Fail-Closed), 기본 데모 계정 자동 시드 차단, 첫 관리자 생성 CLI([`scripts/create_admin.py`](../scripts/create_admin.py))와 운영 Compose([`docker-compose.prod.yml`](../docker-compose.prod.yml)) 추가.
2. **로그인 빠른 입력 데모 플래그 분기 (`완료`)**: [`frontend/src/app/login/page.tsx`](../frontend/src/app/login/page.tsx) 데모 빠른 입력을 `NEXT_PUBLIC_DEMO_QUICK_LOGIN=true`일 때만 렌더링하도록 분기(`false` 빌드 시 번들·HTML 내 데모 비밀번호 0건 검증).
3. **임직원 교육 및 운영용 사용자 매뉴얼 (`완료`)**: [`docs/06_user_manual.md`](06_user_manual.md) 작성 완료.
4. **9단계 시연 리허설 가이드 및 최종 제출물 패키징 (`완료`)**: [`docs/07_demo_rehearsal_guide.md`](07_demo_rehearsal_guide.md), [`docs/08_portfolio_submission_kit.md`](08_portfolio_submission_kit.md) 및 라이브 UI 화면 캡처([`docs/images/`](images/)) 작성 완료.

---

## 6. 실제 Gemini 확인 (Live Paid-Tier API 9단계 E2E · PII 마스킹 검증)

가짜 테스트 드라이버가 아닌 **실제 Google Gemini 유료 티어 API(`gemini-3.5-flash-lite` + `gemini-embedding-2` 768차원)** 및 **실행 중인 Mock ERP + 격리된 PostgreSQL(`tradeflow_test`)** 환경에서 9단계 전체 시나리오와 PII 플레이스홀더(`llm_pii_masking_enabled=true`) 처리를 실호출 검증했습니다(API 키 값은 저장소·로그·문서 어디에도 기록하지 않음).

### 6.1 9단계 실제 Gemini E2E 검증 결과

| 시연 단계 | 실호출 대상 / 시나리오 | 검증 결과 (실측 수치) | 판정 |
|---|---|---|:---:|
| **Step 1. 드롭존 접수 · 중복 차단 · PII 추출** | 이메일(`buyer@oceanmarine.example.`), 무구분 휴대전화(`01012345678`), 무구분/구분 국제번호(`+6561234567`, `82-51-000-0101`), 주민번호(`800101-1234567`), 계좌번호(`110-123-456789`)가 포함된 RFQ 업로드 및 동일 파일 재업로드 | 발신 프롬프트 내 원문 PII 유출 **0/6건** (`[EMAIL_1]`, `[PHONE_1~3]`, `[RRN_1]`, `[ACCOUNT_1]` 전송), 무역 코드(`HP-200`, `BV-150`, `8413.60`, `2026-12-30`) 원형 보존, 추출 결과 `contact_email == "buyer@oceanmarine.example"` 무손실 복원, 재업로드 `SKIPPED_DUPLICATE` 차단 | **PASS** |
| **Step 2. OCR 검토 확정 · 프롬프트 인젝션 방어** | 고객 RFQ 검토 확정 및 `RFQ-2026-004-injection.pdf` 실호출 추출 | 도구 비활성화(Tool-Disabled) 추출, `injection_warning == true` 탐지, 공격 지시 무시 및 고객사명(`Ocean Marine Engineering`) 정상 추출 | **PASS** |
| **Step 3. AI Agent PII 자리표시자 · 도구 선택 · 일시중지/승인** | ① 신규 거래처 건 PII 포함 프롬프트 실행 ② 기존 활성 거래처 건 PII 포함 프롬프트 실행 | ① 원문 PII 유출 **0건**(`[EMAIL_1]`, `[PHONE_1]` 전송), 신규 거래처 감지 후 `stop_reason == NEEDS_CLARIFICATION` 일시중지 → 부서장(`MANAGER`) 거래처 승인 및 확인 완료 ② 활성 거래처 건에서 실제 Mock ERP `check_inventory -> SUCCESS` 도구 선택(2턴, `thought_signature` 오류 0건, `COMPLETED`), 최종 요약에서 이메일·전화 원문 복원(미복원 플레이스홀더 0건) | **PASS** |
| **Step 4. 재고 판정 · SRFQ · 공급업체 2종 실추출 비교/선정** | Mock ERP 실시간 재고 확인 → `SUP-001`·`SUP-002` SRFQ 생성 → `SQ-SUP001-DemoParts.pdf`, `SQ-SUP002-SampleMarine.pdf` 실호출 추출·검토 → 비교 및 최저가 선정 | 재고 2품목 판정, 공급업체 견적 2건 실추출·비교 완료, `Sample Marine Supply` 선정 | **PASS** |
| **Step 5–6. 저마진 부서장 예외 승인 가드 · 견적서 PDF · 회신 초안** | 마크업 `10%`(매출총이익률 `9.09% < 15%`) 견적서(`QUO-2026-001`) 생성 → 담당자 승인 시도 → 부서장 예외 승인 → PDF 및 영문 회신 초안 생성 | 담당자(`STAFF`) 승인 **`403` 차단**, 부서장(`MANAGER`) 승인 **`200` 통과**, 견적서 PDF(`3,775 bytes`, `%PDF`) 생성, 영문 회신 초안 자동 생성(`[TradeFlow] Formal Quotation QUO-2026-001`) | **PASS** |
| **Step 7. 수주 확정 · Mock ERP 예약/발주 · PO/Invoice PDF** | 수주 확정(재고 예약) → 발주서(`PO-2026-001`) 생성 및 Mock ERP 연동 → 상업송장(`INV-2026-001`, 선적항 `Busan` → 도착항 `Singapore`) 발급 | PO PDF(`3,631 bytes`), Commercial Invoice PDF(`3,854 bytes`) 정상 생성, 거래 건 최종 상태 **`INVOICED`** 도달 | **PASS** |
| **Step 8. 실임베딩 RAG (`0.70` 임계값) · PII 마스킹 · 근거 미충족 생성 생략 · 감사 로그** | 사내 규정 5종 PDF(`45` 청크) `gemini-embedding-2`(768d) 실색인 → ① PII 포함 도메인 내 질의 ② 도메인 외 질의 | ① 4종 정형 PII 원문 유출 **0건**(`top_similarity = 0.8032 >= 0.70`, 인용: `해외영업 업무규정 p.3 (0.8032)`, `해외 거래처 관리지침 p.2 (0.8013)`), `rag_query_audit_logs`에 원문 0건·마스킹 질의문(`담당자 [EMAIL_1] (연락처 [PHONE_1], 주민번호 [RRN_1])...`, `pii_redaction_count = 3`) 저장 ② 도메인 외 질의(`내일 부산 해운대 날씨와 삼성전자 주가 전망`)는 질의 임베딩 1회 수행 후 `top_similarity = 0.5606 < 0.70`으로 근거 미충족 판정, 답변 생성 생략(생성 LLM 호출 **0회**) | **PASS** |
| **Step 9. 대시보드 KPI 원장 정합성** | 전체 E2E 완료 직후 `GET /api/v1/analytics/summary` 조회 | `ordered_or_invoiced_amount = "$1,001.00"`, `win_rate_percent = "100.00%"`, `avg_gross_margin_rate = "9.09%"`, 최근 활동 `CASE-2026-001 (INVOICED)` DB 원장과 일치 | **PASS** |

### 6.2 핵심 확인 포인트 요약
- **PII 자리표시자 복원 정확도**: 추출 프롬프트에 `[EMAIL_1]` 등 6종 자리표시자만 전송하고도 `gemini-3.5-flash-lite`가 구조화 스키마를 깨뜨리지 않고 자리표시자를 보존했으며, 서버 복원 단계에서 `contact_email` 및 Agent 요약문이 원문으로 무손실 복원됨을 실호출로 확인했습니다.
- **자리표시자 혼재 시 Agent 도구 선택 안정성**: 사용자 프롬프트에 `[EMAIL_1]`·`[PHONE_1]`이 치환된 상태에서도 `gemini-3.5-flash-lite`가 멀티턴 Function Calling(`thought_signature` 유지)으로 `check_inventory` / 확인 요청(`NEEDS_CLARIFICATION`) 도구를 오류 없이 선택했습니다.
- **실임베딩 RAG 임계값(`0.70`) 적합성**: `gemini-embedding-2`(768d) 실벡터 기준 도메인 내 질의(`0.8032`, 마진 `+0.1032`)와 도메인 외 질의(`0.5606`, 마진 `-0.1394`)가 임계값 `0.70`을 중심으로 `0.2426`의 명확한 분리 간격을 유지함을 재확인했습니다.

