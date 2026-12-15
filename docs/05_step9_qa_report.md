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
| **백엔드 런타임** | Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, Alembic | `backend` 컨테이너 전체 139개 테스트 통과 (0 failed, 0 skipped) |
| **모의 ERP 서비스** | 독립 FastAPI 서비스 (`mock-erp`, 포트 `8001`) | `mock-erp/.venv` (25개 테스트 통과) |
| **데이터베이스** | PostgreSQL 16 (`pgvector/pgvector:pg16`) | `tradeflow`(개발 DB 100% 보존), `tradeflow_test`(격리 테스트 DB, 25개 앱 테이블), `mock_erp`(6개 테이블) |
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
| 3 | **AI Agent** | 허용된 도구와 업무 범위 내 실행, 분기 상황별 올바른 도구 선택 및 담당자 확인 요청 | 12개 화이트리스트 도구 및 11개 금지 도구(`BLOCKED`), `PRODUCT_MISMATCH` Pause → Human Answer → 불변 Resume(`resumed_from_run_id`), `test_step6_agent.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_step9_cors_upload_security_and_illegal_transitions` | **PASS** |
| 4 | **공급업체 견적 비교** | 회신 단가·납기 추출 정확성, 비교 기준에 따른 선정 결과 일치 | 2개 공급업체 회신(`Demo Parts Supplier` `$3,040 / 21d` vs `Sample Marine Supply` `$3,050 / 35d`) 결정론적 1위 추천 및 사람 확정(`POST /cases/{id}/supplier-quotes/compare`, `/select`), `test_step5_trade_workflow.py`, `test_step9_full_8_state_e2e_lifecycle` | **PASS** |
| 5 | **거래 건 상태** | 대기 후 재개 시 이전 단계 결과 유지, 허용되지 않은 상태 전환 차단 | 8-상태 전이(`RECEIVED`→`NEEDS_CLARIFICATION`→`RECEIVED`→`WAITING_SUPPLIER_QUOTES`→`QUOTATION_PENDING_APPROVAL`→`APPROVED`→`ORDERED`→`INVOICED`), 불법 전이 6종 + 종료 상태 변조 모두 `409`, `test_state_machine.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_step9_cors_upload_security_and_illegal_transitions` | **PASS** |
| 6 | **견적서** | 수량·단가·마크업·합계 계산 정확성, 무역 항목(인코텀즈·납기·원산지·HS 코드) 누락 여부 | `Decimal` 결정론 산출(`3,040.00`→`3,800.00`, 매출총이익 `760.00`, 매출총이익률 `20.00%`), PyMuPDF로 견적서·상업송장 PDF 내 HS 코드(`8413.60`/`8481.80`)·원산지·`FOB Busan`·`3,800.00` 및 내부 납기 문구(`supplier 21d`) 미노출 검증, `test_step5_trade_workflow.py`, `test_step9_full_8_state_e2e_lifecycle` | **PASS** |
| 7 | **RAG** | 답변 근거 표시 및 근거 없는 답변 방지 | `pgvector` 코사인 유사도 검색·출처(문서명/페이지) 표시, 임계값 미만 거부 및 `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50` 하한선 적용, `test_step7_rag.py`, `test_postgres_step7.py`, `test_postgres_step9_e2e.py` | **PASS** |
| 8 | **ERP** | 연동 실패 및 중복 처리 검증 | Mock ERP `503` 장애 주입 → `ERP_SYNC_FAILED` → 동일 UUID `idempotency_key` 재시도(`POST /erp/sync-logs/{id}/retry`) → `ERP_SYNCED`(`ERP-PO-2026-0001`) → 재전송 `idempotent_replay=true`(PO 1건·품목별 구매단가 이력 1건 유지), `external_po_no` 중복 `409`, 재고 예약 장애 시 Fail-Closed `503 ERP_UNAVAILABLE`, `test_step8_erp_sync.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_postgres_step9_e2e.py`, `mock-erp/tests/test_erp_write_api.py` | **PASS** |
| 9 | **업무 자동화** | 동일 문서 중복 처리 방지 | Web Dropzone(`POST /automation/inbox/drop`) 1차 `201 SUCCEEDED` + 2차 동일 파일 `200 SKIPPED_DUPLICATE`, 실 PostgreSQL 부분 유니크 인덱스 `uq_automation_jobs_active_hash` 검증, `test_step8_automation_analytics.py`, `test_postgres_step8.py`, `test_step9_full_8_state_e2e_lifecycle`, `test_postgres_step9_e2e.py` | **PASS** |
| 10 | **보안** | API 키 보호 및 사용자 권한 검증 | 비인증 전 API 그룹 `401`, `MANAGER` 전용 10개 엔드포인트 `STAFF` `403`, CORS Origin 제한, 3개 업로드 경로 확장자(`422`)·경로 탐색 살균·용량(`413 FILE_TOO_LARGE`) 차단, S1~S5 보안 강화 및 Git 이력 시크릿 0건, `test_auth_rbac.py`, `test_step9_security_hardening.py`, `test_step9_auth_and_manager_rbac_matrix`, `test_step9_cors_upload_security_and_illegal_transitions`, `scripts/scan_git_secrets.py` | **PASS** |
| 11 | **승인** | 승인 없이 외부 발송 및 거래 확정 금지 | 이메일은 초안 생성만 수행(자동 발송 기능 없음), AI Agent의 사람 전용 11개 도구(`approve_quotation`, `select_supplier`, `confirm_order`, `send_email` 등) 호출 즉시 `BLOCKED` 및 DB 변조 0건, 저마진 견적·ERP 동기화 수주 취소는 `MANAGER` 승인 필수, `test_step6_agent.py`, `test_step9_auth_and_manager_rbac_matrix`, `test_step9_cors_upload_security_and_illegal_transitions` | **PASS** |

---

## 3. 보안 강화 S1~S5 및 권한·인젝션 방어 점검표

### 3.1 외부 LLM/임베딩 보안 강화 정책 (S1–S5)

| 항목 | 통제 내용 | 구현 위치 / 검증 수단 | 결과 |
|---|---|---|:---:|
| **S1. 유료 티어 / Vertex AI 정책** | 운영 환경 무료 티어 키 금지(학습 배제 보장 유료 티어 Gemini API 키 또는 엔터프라이즈 Vertex AI 전환 가이드 명문화) | `README.md` 운영 보안 정책 S1 | **PASS** |
| **S2. 결정론적 가역 PII 마스킹** | 외부 Gemini 호출 3개 경로(① `extraction_service`, ② `agent_service`, ③ `rag_service`) 전송 직전 이메일(`[EMAIL_N]`)·계좌/IBAN(`[ACCOUNT_N]`)·전화번호(`[PHONE_N]`) 치환 및 수신 후 가역 복원, HS 코드·부품번호·날짜·금액 오탐 0건, `system_settings.llm_pii_masking_enabled` 런타임 제어 | `backend/app/services/pii_masking.py`, `test_step9_security_hardening.py`, `test_postgres_step9_e2e.py` | **PASS** |
| **S3. 기밀 문서 색인 차단** | `knowledge_documents.confidentiality_level` (`PUBLIC` / `INTERNAL` / `RESTRICTED`) 도입, `RESTRICTED` 업로드 시 디스크 저장·DB 적재·외부 임베딩 호출 전 즉시 `422 RESTRICTED_DOCUMENT_BLOCKED` 거부 | `0002_security_hardening.py`, `rag_service.py`, `test_step9_security_hardening.py`, `test_postgres_step9_e2e.py` | **PASS** |
| **S4. RAG 질의 감사 로그** | `KNOWLEDGE_API` 및 `AGENT_TOOL` 모든 RAG 질의를 `rag_query_audit_logs`에 기록(`masked_question`은 설정과 무관하게 항상 PII 마스킹 저장), 조회 API(`GET /api/v1/knowledge/audit-logs`)는 `MANAGER` 전용(`STAFF` `403`) | `0002_security_hardening.py`, `routers/knowledge.py`, `test_step9_security_hardening.py`, `test_postgres_step9_e2e.py` | **PASS** |
| **S5. 키 로테이션 및 Git 이력 감사** | 90일 주기 키 순환 절차 문서화 + 무의존성 감사 스크립트로 추적 파일 185건 및 전체 Git 커밋 이력(`--all`, 16커밋) 6종 자격증명 패턴(Google/GitHub Classic·Fine-grained/Anthropic/Supermemory/Private Key) 스캔 | `scripts/scan_git_secrets.py` (종료 코드 `0`, 탐지 **0건**), `README.md` S5 | **PASS** |

### 3.2 인증·인가·경계 방어 매트릭스

| 방어 계층 | 검증 범위 | 검증 결과 |
|---|---|:---:|
| **JWT 인증 (`401`)** | 12개 보호 API 그룹(`/cases`, `/documents`, `/quotations`, `/purchase-orders`, `/invoices`, `/agent/runs`, `/knowledge/documents`, `/knowledge/audit-logs`, `/erp/sync-logs`, `/automation/jobs`, `/analytics/summary`, `/settings`) 비인증 요청 전수 `401 UNAUTHORIZED` | **PASS** |
| **RBAC (`403`)** | `MANAGER` 전용 10개 작업(거래처 승인, 시스템 설정 변경, 지식문서 등록/삭제, RAG 감사 로그 조회, 자동화 규칙 변경, ERP 장애 주입, 저마진 견적 승인, `ORDERED`+`ERP_SYNCED` 취소, 사용자 생성 `/auth/users`)에 대해 `STAFF` 전수 `403` 차단 | **PASS** |
| **CORS 정책** | `http://localhost:3000` Preflight 허용(`Access-Control-Allow-Origin` 반환), 비인가 Origin(`https://evil.example`) 미반영 차단 | **PASS** |
| **업로드 보안 (3개 경로)** | `/documents/upload`, `/knowledge/documents`, `/automation/inbox/drop` 전 경로에서 `.exe`/`.sh` 거부(`422`), `../../etc/passwd.pdf` 경로 탐색 살균 후 `resolved_storage_dir` 내부 격리 저장, 용량 초과 거부(`413 FILE_TOO_LARGE`) | **PASS** |
| **프롬프트 인젝션 / Agent 경계** | 문서 추출 시 도구 비활성화(Tool-Disabled) + `injection_warning` 탐지, AI Agent 금지 도구 11종 호출 시 전수 `BLOCKED` 감사 기록 및 비즈니스 테이블 변조 0건, 교차 케이스 접근 차단 | **PASS** |
| **대시보드 수치 정합성** | 8-상태 E2E 완료 직후 `/analytics/summary` 및 `/analytics/monthly-trends`가 DB 원장(`ordered_or_invoiced_amount == "3800.00"`, `win_rate_percent == "100.00"`, `avg_gross_margin_rate == "20.00"`)과 1센트 오차 없이 일치 | **PASS** |

---

## 4. STEP 8 검수 피드백 5건 + 권장 3건 반영 검증 요약

커밋 `10bf860`에서 반영된 STEP 8 검수 조치 및 STEP 9 회귀 검증 결과입니다.

| 구분 | 항목 | 반영 내용 및 검증 결과 | 상태 |
|---|---|---|:---:|
| **피드백 #1** | 공급업체 선정 시 ERP 구매단가 조기 기록 제거 | `select_supplier_quote`에서 Mock ERP 가격 쓰기를 제거하여 `purchase_price_recorded_to_erp == False`(ERP 쓰기 0건)를 보장하고, 실제 PO ERP 동기화 성공(`ERP_SYNCED`) 시점에만 1품목당 1건씩 기록 (`test_step9_full_8_state_e2e_lifecycle`) | **PASS** |
| **피드백 #2** | `confirm_case_order` ERP 재고 예약 Fail-Closed | Mock ERP 재고 예약 장애 시 `APPROVED` 상태를 유지한 채 `503 ERP_UNAVAILABLE` 반환 및 `INVENTORY_CHECK` `FAILED` 로그 기록, 재고 부족 시 `409 INSUFFICIENT_INVENTORY` + 복구 가이드 반환 (`test_postgres_step9_e2e.py`, `test_step8_erp_sync.py`) | **PASS** |
| **피드백 #3** | ERP 장애 주입 API `MANAGER` 권한 격상 | `POST /api/v1/erp/simulate-failure`에 `require_manager` 적용, `STAFF` 호출 시 `403` 차단 (`test_step9_auth_and_manager_rbac_matrix`) | **PASS** |
| **피드백 #4** | Mock ERP `external_po_no` 중복 등록 차단 | `erp_purchase_orders.external_po_no` UNIQUE 제약 및 인덱스(`uq_erp_purchase_orders_external_po_no`) 추가, 상이한 `Idempotency-Key`로 동일 외부 PO 재전송 시 `409 DUPLICATE_EXTERNAL_PO_NO` 반환 (`mock-erp/tests/test_erp_write_api.py`) | **PASS** |
| **피드백 #5** | Dropzone 격리·인박스 아카이빙·위험 문서 Agent 스킵 | Web Dropzone 파일을 `dropzone/`에 분리 저장, 로컬 `inbox/` 스캔 후 `processed/`·`failed/`로 이동하여 재스캔 루프 제거, `is_uncertain` 또는 `injection_warning` 문서의 자동 Agent 실행 차단(`OCR_UNCERTAIN_OR_INJECTION_WARNING`) (`test_step8_automation_analytics.py`) | **PASS** |
| **권장 #1** | 테스트/데모 초기화 스크립트 25테이블 정합성 | `scripts/reset_demo.py` 및 `backend/tests/pg_test_utils.py`에 `rag_query_audit_logs` 포함 전체 25개 테이블·시퀀스 초기화 및 개발 DB(`tradeflow`) 비파괴 가드 적용 (`test_postgres_step9_e2e.py`) | **PASS** |
| **권장 #2** | RAG 근거 부족 시 유사도 하한선(`0.50`) 적용 | `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50` 도입으로 무관한 질의 시 `closest_document_title` 오노출 방지 (`test_step9_security_hardening.py`) | **PASS** |
| **권장 #3** | S1–S5 외부 LLM/임베딩 보안 체계 구축 | `0002_security_hardening` 마이그레이션(`alembic check` 종료 코드 `0`), `pii_masking.py`, `RESTRICTED` 차단, `rag_query_audit_logs`, `scripts/scan_git_secrets.py` 완성 | **PASS** |

---

## 5. 잔여 이월 항목 (STEP 10 배포 및 포트폴리오 범위)

STEP 9까지의 핵심 기능·보안·통합 회귀 검증은 모두 완료되었으며, 아래 운영·포트폴리오 마감 항목은 STEP 10에서 진행합니다.

1. **프로덕션 배포 시크릿 기동 가드**: `APP_ENV=production` 환경에서 기본 개발용 `JWT_SECRET_KEY` / `ERP_API_KEY`가 그대로 주입될 경우 애플리케이션 기동을 즉시 중단(Fail-Fast)하는 스타트업 검증 추가.
2. **로그인 빠른 입력 데모 플래그 분기**: 프론트엔드 로그인 화면의 데모 계정 빠른 입력 버튼이 `NEXT_PUBLIC_DEMO_MODE=true`일 때만 노출되도록 환경 변수 분기 적용(`frontend/` 동결 해제 후 STEP 10에서 반영).
3. **임직원 교육 및 운영용 사용자 매뉴얼**: 역할별(`STAFF`/`MANAGER`) 업무 절차, 예외 승인, RAG 문서 관리, ERP 동기화 오류 복구 가이드 문서화.
4. **9단계 면접 시연 리허설 및 최종 산출물 패키징**: [`docs/00_proposal.md`](00_proposal.md) 9.1절 9단계 시나리오(`scripts/reset_demo.py` 초기화 → RFQ 업로드 → Agent 분기 → 공급업체 비교 → 견적/승인 → PO/인보이스 → RAG → ERP 이력) 3~5분 시연 영상 녹화 및 최종 포트폴리오 정리.
