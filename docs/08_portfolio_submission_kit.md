# TradeFlow AI — 최종 제출용 포트폴리오 요약서 및 이력서·경력기술서 키트

- **문서 유형**: 범용 포트폴리오 요약서 · 이력서/경력기술서 복사 템플릿 · 최종 제출 산출물 인덱스
- **적용 범위**: 제조·조선/해양·무역·물류·엔터프라이즈 AI 업무 자동화 등 모든 지원 기업·직무에 그대로 활용 가능한 범용 키트
- **기준 버전**: STEP 10 최종 패키징 기준 (실제 Gemini 9단계 실호출 검증 및 운영 보안 하드닝 완료)

---

## 1. 프로젝트 한 장 요약 (Executive Summary)

### 1.1 프로젝트 개요

| 항목 | 내용 |
|---|---|
| **프로젝트명** | **TradeFlow AI** — AI 기반 B2B 무역·수출 영업 업무 자동화 플랫폼 |
| **한 줄 정의** | 비정형 영문 견적 요청서(RFQ) 접수부터 재고·공급업체 비교, 결정론적 마진 산출, 무역 문서 PDF 발행, 사내 규정 RAG 검색, 멱등 ERP 연동까지 **AI 추론·서버 정밀 계산·사람 승인(Human-in-the-Loop)**을 분리해 구현한 End-to-End 풀스택 AI 업무 플랫폼 |
| **아키텍처 규모** | **4-컨테이너** Docker Compose (`frontend`, `backend`, `mock-erp`, `db`) · **32개 DB 테이블** (`tradeflow` 25 + `mock_erp` 7 — `erp_inventory_reservations` 포함, PostgreSQL 16 + `pgvector`/`pg_trgm`) · **100개 REST API** (Backend `/api/v1/*` 84개 + Mock ERP `/erp/v1/*` 16개) |
| **AI · 업무 통제** | **8-상태** 업무 상태 머신 · **12종 허용 / 11종 차단** Agent 도구 경계(`case_id` 미연결 시 범용 읽기 3종 `search_knowledge`·`search_customer`·`search_product`만 허용, `check_inventory` 등 거래 건 전용/변경 도구 9종 `CASE_CONTEXT_REQUIRED` 차단) · **4종** 영문 무역 PDF 자동 생성(SRFQ · Quotation · PO · Commercial Invoice) · **7개 메뉴 / 5개 탭** 운영 콘솔 |
| **품질 · 보안 검증** | 자동 테스트 **215건 100% 통과** (Backend 186 + Mock ERP 29, `0 failed`, `0 skipped`) · **실제 Gemini 9단계 E2E & 4종 정형 PII 유출 0/6건** 검증 · RAG **Dev 8/8 PASS · 5/5 REJECT / Held-Out 22/22(KR)·3/3(EN) PASS · 10/10(OOD) REJECT** *(합계 30+3 / 15)* · `scan_git_secrets.py` 정의 **6종 규칙** 탐지 **0건** |

### 1.2 기술 스택 요약

| 영역 | 주요 기술 및 라이브러리 | 핵심 역할 |
|---|---|---|
| **Frontend** | Next.js (App Router), TypeScript (Strict), Tailwind CSS | 7-메뉴 운영 대시보드, 6단계 진행 바 + 5-탭 거래 건 워크스페이스, AI Agent 타임라인/일시중지·재개 UI, RAG 지식 검색·감사 로그 UI, RBAC 권한 분기 |
| **Backend** | Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, Alembic, ReportLab | 84개 REST API, 8-상태 상태 머신(`is_agent` 가드), `Decimal(ROUND_HALF_UP)` 결정론적 가격·비교 엔진, 4종 영문 무역 PDF 생성, JWT + RBAC(`STAFF`/`MANAGER`) |
| **AI · RAG · OCR** | Google `gemini-3.5-flash-lite`, `gemini-embedding-2` (768d), PyMuPDF, Tesseract OCR | 도구 비활성화(`tools=[]`) 구조화 문서 추출, 12종 화이트리스트 Function Calling Agent(`thought_signature` 멀티턴), `pgvector` HNSW 코사인 유사도 RAG(`0.70` 임계값) |
| **Database** | PostgreSQL 16 (`pgvector/pgvector:pg16`), `pgvector`, `pg_trgm` | 물리적 이중 DB(`tradeflow` 25테이블 / `mock_erp` 7테이블 — `erp_inventory_reservations` 포함, 총 32테이블), HNSW 벡터 인덱스, 부분 유니크 인덱스(`uq_automation_jobs_active_hash`), 문서번호 시퀀스 6종 |
| **Mock ERP** | Python 3.12, FastAPI, SQLAlchemy 2.0 (독립 컨테이너) | 16개 `/erp/v1/*` 엔드포인트, API Key 인증, 발주·재고 예약/해제 UUID `Idempotency-Key` + `external_po_no UNIQUE` 이중 멱등성, 수주 확정 재고 예약 Fail-Closed, 장애 주입(`503`) 시뮬레이션 |
| **보안 · 운영 · QA** | S1–S5 보안 정책, `pii_masking.py`, `create_admin.py`, `scan_git_secrets.py`, pytest, Ruff | 외부 LLM 전송 전 4종 정형 패턴 가역 PII 마스킹(개인 이름·회사명·주소 제외, `APP_ENV=production` 비활성화 `422` 거부 및 런타임 강제), `RESTRICTED` 기밀 문서 차단, RAG 질의 감사 로그, `APP_ENV=production` Fail-Fast 가드, 프로덕션 번들 데모 자격증명 제거 |

> [!NOTE]
> **가상 데이터 및 모의 ERP 고지**: 본 프로젝트에 사용된 모든 거래처·품목·공급업체·사내 규정 PDF 문서는 포트폴리오 및 검증 목적으로 제작된 **100% 가상 데이터**입니다. 또한 ERP 연동 계층은 독립 서비스(`mock-erp`)를 대상으로 멱등성·장애 복구 아키텍처를 검증한 구현이며, 실제 상용 ERP 구축 경험과는 명확히 구분됩니다.

---

## 2. 이력서 · 경력기술서 바로 복사 템플릿 (범용)

아래 문구는 지원 기업의 업종(제조, 조선·해양, 무역·상사, 물류, 엔터프라이즈 SaaS/AX 등)에 관계없이 이력서·경력기술서·포트폴리오 문서에 그대로 복사해 사용할 수 있도록 작성했습니다.

### A. 이력서용 3줄 압축 요약 (바로 복붙용)

- **TradeFlow AI (AI 기반 B2B 무역·수출 업무 자동화 풀스택 플랫폼)** — 비정형 영문 RFQ 접수부터 재고·공급업체 비교, 견적서·발주서·상업송장 PDF 발행, 사내 규정 RAG 검색, 모의 ERP 발주·재고 예약 연동까지 End-to-End 자동화 구현 (`Next.js · FastAPI · PostgreSQL/pgvector · Docker 4-컨테이너`, REST API 100개, DB 32테이블).
- **AI 안전 경계 및 결정론적 금융 연산 설계** — LLM은 문서 추출·RAG·Agent 추론(`gemini-3.5-flash-lite`)만 담당하고, 마크업·마진·공급업체 비교는 Python `Decimal` 서버 모듈로 완전 분리했으며, 12종 허용 / 11종 차단 도구 경계(`case_id` 미연결 시 범용 읽기 3종 `search_knowledge`·`search_customer`·`search_product`만 허용, `check_inventory` 등 거래 건 전용/변경 도구 9종 `CASE_CONTEXT_REQUIRED` 차단)와 상태 머신·RBAC 가드로 승인 없는 거래 확정·발주를 차단.
- **기업 보안(S1–S5) 및 정량 품질 검증** — 외부 LLM 호출 전 4종 정형 패턴(이메일·전화·계좌/IBAN·주민번호) 가역 치환 적용(개인 이름·회사명·주소 제외, 실호출 유출 0/6건, `APP_ENV=production` 비활성화 불가 강제), `RESTRICTED` 기밀 문서 색인 차단, `APP_ENV=production` Fail-Fast 가드, 발주·재고 예약/해제 UUID `Idempotency-Key` 멱등 ERP 연동 구현; 자동 테스트 **215건 100% 통과**, RAG **Dev 8/8·5/5 & Held-Out 22/22(KR)·3/3(EN) PASS / 10/10(OOD) REJECT**, `scan_git_secrets.py` 정의 **6종 규칙** 탐지 **0건** 검증.

---

### B. 경력기술서 · 포트폴리오 소개용 상세 요약 (1페이지 분량)

#### 1) 프로젝트 배경 및 해결하고자 한 문제
B2B 제조·부품 수출 영업 현장에서는 해외 고객의 비정형 영문 견적 요청서(PDF/스캔/이메일)를 수작업으로 해독한 뒤 ERP 재고 조회, 복수 공급업체 단가 비교, 마진율 검토, 영문 무역 서류(견적서·발주서·상업송장) 작성, 사내 규정 확인, ERP 발주 등록까지 여러 시스템을 오가며 처리합니다. 이 과정에 단순 생성형 AI를 바로 도입할 경우 **① 수치·마진 계산 환각**, **② AI의 무단 승인·오발주 위험**, **③ 사내 규정 외 질의에 대한 환각 답변**, **④ 외부 LLM으로의 민감정보(PII·기밀 문서) 유출**, **⑤ ERP 연동 장애 시 중복 발주**라는 다섯 가지 실무 장벽이 발생합니다.

#### 2) 아키텍처 설계 및 핵심 구현 역할
- **3계층 책임 분리 아키텍처**: `AI 추론 계층(문서 추출·RAG·Agent)` — `결정론적 비즈니스 로직 계층(Python Decimal·상태 머신·PDF 엔진)` — `사람 승인 계층(Human-in-the-Loop + JWT/RBAC)`을 API·DB·도구 레벨에서 엄격히 분리했습니다.
- **문서 접수 자동화 및 OCR/추출 파이프라인**: SHA-256 해시 및 PostgreSQL 부분 유니크 인덱스 기반 웹 드롭존 중복 접수 차단, PyMuPDF 텍스트 파싱 + Tesseract 스캔 OCR 신뢰도 판정, 도구 비활성화(`tools=[]`) + `<untrusted_document_data>` 경계 격리를 통한 프롬프트 인젝션 방어를 구현했습니다.
- **일시중지/재개 가능한 AI Agent 워크플로우**: 12종 조회·초안 화이트리스트 도구만 노출하고 11종 사람 전용 결정 도구는 코드 레벨에서 `BLOCKED` 감사 기록과 함께 차단했으며, `case_id`가 연결되지 않은 실행은 범용 읽기 조회 도구 3종(지식 검색·고객사 조회·품목 검색 — `search_knowledge`, `search_customer`, `search_product`)만 허용하고 `check_inventory` 등 거래 건 전용/변경 도구 9종은 `BLOCKED`(`CASE_CONTEXT_REQUIRED`)로 차단했습니다. 신규 거래처·품목 불일치·공급업체 회신 대기 시점에는 실행 상태와 Gemini 3.5 `thought_signature`를 DB에 영속 저장하고 일시중지(`PAUSED`)한 뒤, 담당자 확인·부서장 승인 이후 불변 Resume(`resumed_from_run_id`)으로 재개되도록 설계했습니다.
- **근거 기반 사내 규정 RAG 시스템**: PostgreSQL `pgvector` HNSW 코사인 유사도 검색과 `gemini-embedding-2`(768d) 기반으로 5종 사내 규정 PDF를 색인하고, Dev/Held-Out 분리 평가로 확정한 임계값(`0.70`) 기준으로 근거 미충족 시 답변 생성을 생략(질의 임베딩 1회 수행 후 임계값 `0.70` 미만이면 생성 LLM 호출 0회)하며 모든 질의를 감사 로그(`rag_query_audit_logs`)에 기록했습니다.
- **기업 보안(S1–S5) 및 운영 배포 하드닝**: 외부 LLM 호출 3개 경로(추출·Agent·RAG) 전송 직전 **4종 정형 패턴(이메일·전화/팩스·계좌/IBAN·주민번호) 가역 치환**을 적용(개인 이름·회사명·주소는 제외)하고, 운영 환경(`APP_ENV=production`)에서는 `PATCH /api/v1/settings`로 `llm_pii_masking_enabled=false` 저장을 `422`로 거부하고 런타임에서도 마스킹을 강제(Fail-Closed)했습니다. 또한 `RESTRICTED` 기밀 문서 색인 차단, `APP_ENV=production` Fail-Fast 시크릿·CORS·장애주입 가드, 첫 관리자 생성 CLI(`create_admin.py`)를 구축했습니다.
- **독립 모의 ERP 멱등 연동 및 장애 복구**: 별도 컨테이너의 Mock ERP(`mock-erp`, 7테이블)와 API Key·UUID `Idempotency-Key`·`external_po_no UNIQUE` 이중 멱등성으로 연결해 `503` 장애 발생 후 재시도 시에도 발주서와 구매단가 이력이 단 1건만 생성되도록 보장했습니다. 수주 확정 시 모의 ERP 재고 예약 오류가 발생하면 웹 서버가 수주를 확정하지 않으며(Fail-Closed), 재고 예약·해제에도 거래별 결정론적 UUID `Idempotency-Key`(`erp_inventory_reservations` 테이블)를 적용해 재시도 중복 예약 및 타 거래 예약 오차감을 방지했습니다 *(실 운영 분산 환경의 네트워크 응답 유실 사후 대사(reconciliation) 배치는 확장 과제로 구분)*.

#### 3) 정량 검증 성과
- **자동화 회귀 테스트**: Backend **186건** + Mock ERP **29건** = 총 **215건** 자동 테스트 `100% PASS` (`0 failed`, `0 skipped`, 실 PostgreSQL 16 격리 DB 및 `alembic check` 통과).
- **실제 Gemini 유료 티어 9단계 E2E & PII 검증**: 4종 정형 PII 발신 프롬프트 원문 유출 **0/6건** 및 추출/Agent 응답 무손실 복원, 멀티턴 `thought_signature` 오류 **0건**, 실임베딩 RAG 도메인 내 유사도 `0.8032` vs 도메인 외 `0.5606` (분리 간격 `0.2426`, 질의 임베딩 1회 후 OOD 생성 LLM 호출 `0`회).
- **RAG 정량 평가 (Dev / Held-Out 분리)**: **Dev 세트** 도메인 내 **8/8 PASS** · 도메인 외 **5/5 REJECT** (`T = 0.70` 산출) / **Held-Out 세트** 한국어 패러프레이즈 **22/22** · 영문 **3/3 PASS** · 도메인 외 **10/10 REJECT** *(전체 합계 30+3 도메인 내 / 15 도메인 외; 임계값 통과율과 Top-1 근거 문서 적중·인용 정확도 구분 측정)*.
- **보안·운영 점검**: `scripts/scan_git_secrets.py` 정의 **6종 자격증명 규칙**(`GOOGLE_API_KEY`, `GITHUB_CLASSIC_PAT`, `GITHUB_FINE_GRAINED_PAT`, `ANTHROPIC_API_KEY`, `SUPERMEMORY_API_KEY`, `PRIVATE_KEY_BLOCK`) 탐지 **0건** (로컬 개발 기본값은 실 시크릿과 분리하며 `APP_ENV=production` 기동 시 차단), 비인증 API 전수 `401` · `MANAGER` 전용 10개 작업 `STAFF` 전수 `403` 차단, 프로덕션 프론트엔드 번들 내 데모 비밀번호 노출 **0건**.

---

## 3. 핵심 기술적 도전과 해결 사례 (STAR 형식 5선)

### 사례 1. LLM 수치 오류 방지 — AI 추론과 결정론적 `Decimal` 계산 계층 분리
- **Situation (상황)**: 무역 견적 업무에서 단가·마크업·매출총이익률·공급업체 총액 비교가 단 1센트라도 틀어지면 수익성 악화나 계약 분쟁으로 직결됩니다. 그러나 LLM에 가격 계산이나 부동소수점(`float`) 연산을 맡기면 반올림 오차와 수치 환각이 발생합니다.
- **Task (과제)**: AI가 견적 초안 작성과 공급업체 비교 업무를 보조하되, 금액·마진·순위 계산 결과에는 AI의 확률적 출력이 단 1바이트도 개입하지 않도록 강제해야 했습니다.
- **Action (해결)**:
  - 가격 계산 도구(`calculate_price`)의 입력 스키마를 오직 `{ "case_id": integer }`로 제한하여 AI가 원가·수량·마크업률·계산식을 임의로 전달하지 못하도록 설계했습니다.
  - 모든 금액(`NUMERIC(12,2)`)과 비율(`NUMERIC(5,2)`) 연산을 Python `Decimal`과 `ROUND_HALF_UP` 기반 결정론적 서버 모듈로 구현하고, 기본 마크업률(`25.00%`)과 최저 매출총이익률(`15.00%`)은 `system_settings` DB 원장만 참조하도록 강제했습니다.
  - 공급업체 비교(`compare_supplier_quotes`) 역시 총액·납기·최저가 기준에 따라 서버가 결정론적 순위를 산출하고, 견적서·발주서·상업송장 PDF는 ReportLab 서버 엔진이 DB 원장에서 직접 렌더링하도록 분리했습니다.
- **Result (결과)**: 8-상태 E2E 회귀 검증에서 공급업체 비교(`$3,040 / 21일` vs `$3,050 / 35일`), 견적 산출(`$3,040.00 → $3,800.00`, 매출총이익 `$760.00`, 매출총이익률 `20.00%`), PDF 출력 금액, 대시보드 KPI 원장 집계 간 **1센트 오차 없이 100% 정합성**을 검증했습니다.

---

### 사례 2. AI 오작동·무단 실행 방지 — 12종 허용 vs 11종 금지 도구 경계 및 `thought_signature` 영속 일시중지/재개
- **Situation (상황)**: 기업 실무에 AI Agent를 도입할 때 가장 큰 리스크는 AI가 신규 거래처를 임의로 승인하거나, 저마진 견적을 자체 승인해 외부 메일을 발송하거나, ERP 발주를 무단 확정하는 것입니다. 또한 신규 거래처 심사나 품목 불일치처럼 사람 확인이 필요한 지점에서 대화가 끊기면 처음부터 다시 실행해야 하는 비효율이 발생합니다.
- **Task (과제)**: AI의 권한 범위를 코드 레벨에서 물리적으로 차단하고, 멀티턴 Function Calling 실행 중 사람 확인 지점에서 안전하게 일시중지했다가 승인 후 이어서 재개하는 상태 영속 메커니즘을 구축해야 했습니다.
- **Action (해결)**:
  - Agent에 노출하는 도구를 조회·초안 12종으로 화이트리스트 제한하고, 거래처 승인·공급업체 선정·견적 승인·수주 확정·ERP 발주 등록·이메일 발송 등 11종 핵심 결정 도구는 호출 시도 즉시 `BLOCKED` 감사 로그를 남기고 차단했습니다. 또한 `case_id`가 연결되지 않은 Agent 실행은 범용 읽기 조회 도구 3종(지식 검색·고객사 조회·품목 검색 — `search_knowledge`, `search_customer`, `search_product`)만 허용하고 `check_inventory` 등 거래 건 전용/변경 도구 9종은 `BLOCKED`(`CASE_CONTEXT_REQUIRED`)로 차단했습니다.
  - 상태 머신 전이 함수에 `is_agent` 가드와 `MANAGER`/`STAFF` RBAC 검사를 이중 배치해 AI 경로나 권한 부족 계정의 상태 변조(`403`/`409`)를 차단했습니다.
  - `NEEDS_CLARIFICATION` 또는 공급업체 회신 대기 시점에 대화 이력과 Gemini 3.5 멀티턴 필수 필드인 `thought_signature`를 DB(`agent_runs`)에 영속 저장해 일시중지(`PAUSED`)하고, 사람 응답 완료 후 불변 이력 링크(`resumed_from_run_id`)를 유지하며 재개(Resume)하도록 구현했습니다.
- **Result (결과)**: 금지 도구 11종 침입 테스트 및 `case_id` 미연결 컨텍스트 격리 테스트에서 **전수 `BLOCKED` 및 비즈니스 테이블 변조 0건**을 확인했으며, 실제 `gemini-3.5-flash-lite` 멀티턴 실호출 검증에서 신규 거래처 일시중지(`NEEDS_CLARIFICATION`) → 부서장 승인 및 활성 거래처 `check_inventory` 2턴 실행(`thought_signature` 오류 **0건**)을 검증했습니다.

---

### 사례 3. 사내 규정 RAG 근거 미충족 시 생성 생략 및 임계값(`0.70`) 객관적 검증
- **Situation (상황)**: 사내 무역 규정·견적 지침 질의응답에서 근거 없는 답변을 제공하거나 사내 규정과 무관한 일반 질문에 그럴듯하게 답변하면 규정 위반과 잘못된 영업 판단을 유발합니다. 반대로 임계값을 감으로 높게 잡으면 표현이 다른 정상 업무 질문까지 놓치게 됩니다.
- **Task (과제)**: 사내 규정 5종 PDF에 대해 한국어·영문 패러프레이즈 질의는 정확히 출처와 함께 응답하되, 도메인 외 질문은 근거 미충족으로 답변 생성을 생략하는 객관적 유사도 임계값을 산출·검증해야 했습니다.
- **Action (해결)**:
  - PostgreSQL `pgvector` HNSW 코사인 유사도 인덱스 위에 `gemini-embedding-2`(768차원) 기반 색인 파이프라인(`scripts/index_sample_knowledge.py`)을 구축했습니다.
  - 전용 튜닝·평가 스크립트(`scripts/tune_rag_threshold.py`)를 작성해 격리된 `tradeflow_test` DB에서 **Dev 세트**(도메인 내 8문항 + 도메인 외 5문항)로 후보 임계값(`0.70`)을 도출하고, 튜닝에 쓰지 않은 **Held-Out 세트**(한국어 패러프레이즈 22문항 + 영문 3문항 + 도메인 외 10문항)로 일반화 성능을 교차 검증했습니다.
  - 런타임에서 **근거 미충족 시 답변 생성 생략(질의 임베딩 1회 수행 후 임계값 `0.70` 미만이면 생성 LLM 호출 0회)**을 적용하고, 임계값 통과율과 Top-1 근거 문서 적중·인용 정확도를 분리해 검증했으며, 무관한 문서 제목 오노출을 줄이기 위해 `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50` 하한선을 추가했습니다.
- **Result (결과)**: **Dev 세트** 도메인 내 **8/8 PASS** · 도메인 외 **5/5 REJECT**, **Held-Out 세트** 한국어 패러프레이즈 **22/22** · 영문 **3/3 PASS** · 도메인 외 **10/10 REJECT** *(전체 합계 48문항 중 30+3 도메인 내 / 15 도메인 외)*를 달성했으며, 실제 Gemini E2E 검증에서도 도메인 내 질의(`0.8032`, 페이지 인용)와 도메인 외 질의(`0.5606`, 질의 임베딩 1회 후 생성 LLM 호출 `0`회) 간 `0.2426`의 명확한 분리 간격을 실측 확인했습니다.

---

### 사례 4. 외부 LLM 기업 보안(S1–S5) 및 운영 Fail-Fast/Fail-Closed 하드닝
- **Situation (상황)**: 실제 기업 환경에서 외부 클라우드 LLM/임베딩 API를 사용할 때는 고객 연락처·계좌번호·주민등록번호 유출, 기밀 문서의 외부 벡터화, 감사 추적 불가, 개발용 기본 시크릿·데모 계정의 운영 환경 잔존이 가장 큰 도입 저해 요인입니다.
- **Task (과제)**: 외부 LLM 호출 전 정형 민감정보 치환, 기밀 문서 색인 차단, 전수 감사 로그, 운영 배포 시 위험 설정의 기동/런타임 자동 차단을 일관된 보안 체계(S1–S5)로 구현해야 했습니다.
- **Action (해결)**:
  - **S2 4종 정형 패턴 가역 PII 마스킹 (`pii_masking.py`)**: 문서 추출·AI Agent·RAG 3개 외부 호출 경로 전송 직전에 **4종 정형 패턴(이메일 `[EMAIL_N]`·계좌/IBAN `[ACCOUNT_N]`·국내/국제 전화·팩스 `[PHONE_N]`·주민번호 `[RRN_N]`) 가역 치환**을 적용(개인 이름·회사명·주소는 제외)하고 수신 후 복원하되, HS 코드(`8413.60`)·부품번호(`HP-200`)·날짜·금액은 오탐 없이 보존했습니다. 운영 환경(`APP_ENV=production`)에서는 `PATCH /api/v1/settings`로 `llm_pii_masking_enabled=false` 저장을 `422`로 거부하고 런타임에서도 마스킹을 강제(Fail-Closed)했습니다.
  - **S3 기밀 문서 차단 & S4 감사 로그**: `confidentiality_level=RESTRICTED` 문서는 디스크 저장·임베딩 호출 전 즉시 `422 RESTRICTED_DOCUMENT_BLOCKED`로 거부하고, 모든 RAG 질의는 `rag_query_audit_logs`에 마스킹된 질의문(`masked_question`)과 `pii_redaction_count`로 저장해 `MANAGER` 전용으로 열람을 통제했습니다.
  - **S5 키 감사 & 운영 Fail-Fast**: `scripts/scan_git_secrets.py`로 추적 파일 및 전체 Git 커밋 이력에 대해 정의된 **6종 자격증명 규칙**(`GOOGLE_API_KEY`, `GITHUB_CLASSIC_PAT`, `GITHUB_FINE_GRAINED_PAT`, `ANTHROPIC_API_KEY`, `SUPERMEMORY_API_KEY`, `PRIVATE_KEY_BLOCK`)을 감사하고(로컬 개발 기본값은 실 시크릿과 분리), `APP_ENV=production`에서는 약한 시크릿·개발 DB 비밀번호·`ERP_SIMULATION_ENABLED=true`·와일드카드 CORS·데모 계정 자동 시드를 기동 즉시 차단하도록 구현했으며, 운영 첫 관리자 생성용 CLI(`scripts/create_admin.py`)와 `NEXT_PUBLIC_DEMO_QUICK_LOGIN=false` 번들 분기를 구축했습니다.
- **Result (결과)**: 실제 Gemini 유료 API 호출 검증에서 4종 정형 PII 원문 유출 **0/6건** 및 추출/Agent 요약 무손실 복원을 확인했고, `scripts/scan_git_secrets.py` 정의 6종 규칙 탐지 **0건**, 프로덕션 빌드 번들 내 데모 자격증명 노출 **0건**을 달성했습니다.

---

### 사례 5. 외부 ERP 장애 시 중복 발주·재고 오차감 방지 — 독립 Mock ERP 이중 멱등성 및 Fail-Closed 복구
- **Situation (상황)**: 사내 업무 시스템에서 외부 ERP로 발주서나 재고 예약을 전송할 때 네트워크 타임아웃이나 일시적 `503` 장애가 발생하면, 재전송 과정에서 동일 발주서·재고 예약이 중복 생성되거나 타 거래 예약이 잘못 차감되는 심각한 장애가 발생합니다.
- **Task (과제)**: 실제 ERP 연동 시나리오를 현실적으로 검증할 수 있도록 ERP를 독립 서비스로 분리하고, 장애 발생 후 안전한 재시도와 재고 예약·해제의 멱등성 및 Fail-Closed 정합성을 보장해야 했습니다.
- **Action (해결)**:
  - `mock-erp`를 별도 DB(`mock_erp` **7테이블** — `erp_inventory_reservations` 포함)와 API Key 인증을 갖춘 독립 FastAPI 컨테이너로 분리했습니다.
  - 발주서 연동 시 거래 건 단위로 고정된 RFC 4122 UUID `Idempotency-Key`를 생성·저장하고, Mock ERP 측에는 `Idempotency-Key` 재생 응답(`idempotent_replay=true`)과 `erp_purchase_orders.external_po_no UNIQUE` 제약을 이중 배치했습니다.
  - 수주 확정(`confirm_case_order`) 시 모의 ERP 재고 예약 오류가 발생하면 웹 서버가 수주를 확정하지 않고 `APPROVED` 상태를 유지한 채 `503 ERP_UNAVAILABLE`을 반환하는 Fail-Closed 정책을 적용했으며, 재고 예약·해제에도 거래별 결정론적 UUID `Idempotency-Key`(`erp_inventory_reservations` 테이블)를 적용해 재시도 중복 예약 및 타 거래 예약 오차감을 방지했습니다. 구매단가 이력은 공급업체 선정 시점이 아닌 실제 발주 ERP 동기화 성공(`ERP_SYNCED`) 시점에만 1건씩 기록되도록 정합성을 확보했습니다. *(단, 실 운영 분산 환경에서 네트워크 응답 유실에 대비한 사후 대사(reconciliation) 배치는 향후 엔터프라이즈 확장 과제로 구분합니다.)*
- **Result (결과)**: Mock ERP `503` 장애 주입 → `ERP_SYNC_FAILED` 기록 → 동일 UUID 키 재시도(`POST /erp/sync-logs/{id}/retry`) → `ERP_SYNCED` 복구 → 재전송 `idempotent_replay=true`(PO 1건·구매단가 이력 1건 유지), 상이 키 동일 PO 번호 `409 DUPLICATE_EXTERNAL_PO_NO` 차단, 재고 예약 Fail-Closed 및 멱등 예약/해제를 자동 테스트 29건과 실 PostgreSQL E2E로 검증했습니다.

---

## 4. 최종 제출 산출물 전체 목록 & 링크 인덱스

### 4.1 실행 환경 · 소스 저장소 · 자동화 스크립트

| 구분 | 경로 / 실행 방법 | 설명 |
|---|---|---|
| **프로젝트 개요 (진입점)** | [`README.md`](../README.md) | 3줄 요약, 검증 현황표, 실행 화면 갤러리, S1–S5 보안 정책, 운영 배포 가이드 |
| **로컬 원클릭 실행** | [`docker-compose.yml`](../docker-compose.yml) (`docker compose up -d --build`) | 4-컨테이너 통합 실행 (`localhost:3000` UI · `localhost:8000/docs` Swagger · `localhost:8001` Mock ERP) |
| **운영 배포 Compose** | [`docker-compose.prod.yml`](../docker-compose.prod.yml) | `APP_ENV=production` Fail-Fast 가드, `db`/`mock-erp` 내부망 격리, 데모 빠른 로그인 비활성화 |
| **운영 첫 관리자 생성 CLI** | [`scripts/create_admin.py`](../scripts/create_admin.py) | 프로덕션 환경 첫 `MANAGER` 계정 프로비저닝 (강력한 비밀번호 정책 검증) |
| **데모 초기화 · RAG 색인** | [`scripts/reset_demo.py`](../scripts/reset_demo.py), [`scripts/index_sample_knowledge.py`](../scripts/index_sample_knowledge.py) | 25+7 테이블(총 32 테이블)·6개 시퀀스 초기화 및 사내 규정 5종 PDF 멱등 벡터 색인 |
| **RAG 임계값 튜닝 · 보안 감사** | [`scripts/tune_rag_threshold.py`](../scripts/tune_rag_threshold.py), [`scripts/scan_git_secrets.py`](../scripts/scan_git_secrets.py) | Dev(8+5) / Held-Out(22+3+10) 총 48문항 정량 검증 및 6종 자격증명 규칙 기반 Git 이력 시크릿 스캔 |

### 4.2 설계 · 검증 · 매뉴얼 · 시연 문서 (총 9종)

| # | 문서 | 핵심 내용 |
|---:|---|---|
| 00 | [`docs/00_proposal.md`](00_proposal.md) | 프로젝트 기획서 — 문제 정의, 8-상태 업무 흐름, AI 권한 경계, 11개 품질 검증 기준 |
| 01 | [`docs/01_functional_and_state_spec.md`](01_functional_and_state_spec.md) | 기능 및 상태 머신 설계서 *(STEP 1 기준)* — 전이 규칙, `is_agent`/RBAC 가드, 결정론적 가격 공식 |
| 02 | [`docs/02_database_design.md`](02_database_design.md) | 데이터베이스 설계서 *(STEP 1 기준; 최종 구현은 `tradeflow` 25 + `mock_erp` 7 = 32 테이블)* — ERD, `pgvector` 인덱스, 제약조건 |
| 03 | [`docs/03_api_specification.md`](03_api_specification.md) | API 명세서 *(STEP 1 기준)* — Backend `/api/v1/*`, Mock ERP `/erp/v1/*`, Agent 12종 Tool 스키마 |
| 04 | [`docs/04_ui_and_architecture_spec.md`](04_ui_and_architecture_spec.md) | UI 및 시스템 아키텍처 설계서 *(STEP 1 기준)* — 7-메뉴 구조, 5-탭 워크스페이스, 컨테이너 격리 |
| 05 | [`docs/05_step9_qa_report.md`](05_step9_qa_report.md) | 통합 테스트 및 보안 점검 결과서 — 11개 품질 기준 1:1 매핑, S1–S5 점검, **실제 Gemini 9단계 실호출·PII 검증(6장)** |
| 06 | [`docs/06_user_manual.md`](06_user_manual.md) | 운영·사용자 매뉴얼 — `STAFF`/`MANAGER` 권한표, 7개 메뉴별 화면 조작 가이드, 운영 체크리스트 |
| 07 | [`docs/07_demo_rehearsal_guide.md`](07_demo_rehearsal_guide.md) | 3~5분 9단계 시연 리허설 가이드 — 타임라인별 화면 조작, 발표 멘트, 2-창 권한 전환 팁 |
| 08 | [`docs/08_portfolio_submission_kit.md`](08_portfolio_submission_kit.md) | 최종 제출용 포트폴리오 요약서 및 이력서·경력기술서 키트 *(본 문서)* |

### 4.3 실제 실행 화면 캡처 5종 (`docs/images/`)

| 파일 | 화면명 | 주요 확인 요소 |
|---|---|---|
| [`docs/images/01_dashboard.png`](images/01_dashboard.png) | 대시보드 | 핵심 KPI 카드, 월별 견적/수주 추이 차트, 즉시 조치 큐 |
| [`docs/images/02_case_workspace.png`](images/02_case_workspace.png) | 거래 건 상세 워크스페이스 | 6단계 진행 바, 다음 권장 작업 배너, 5개 업무 탭 |
| [`docs/images/03_agent_console.png`](images/03_agent_console.png) | AI 업무처리 콘솔 | 실제 Gemini 도구 호출 타임라인, 일시중지/재개 제어 |
| [`docs/images/04_knowledge_rag.png`](images/04_knowledge_rag.png) | AI 지식 검색 | 5종 사내 규정 벡터 색인 목록, 출처·페이지 인용, 근거 미충족 시 생성 생략 |
| [`docs/images/05_system_erp.png`](images/05_system_erp.png) | 시스템 · ERP 연동 | 모의 ERP 연결 상태, UUID `Idempotency-Key` 감사 로그, 재시도 복구 |

### 4.4 9단계 전체 라이브 시연 영상 및 제출 체크리스트

- **시연 영상 (3분 50초 · 1440×900 · 한국어 AI 내레이션 & 자막)**: [TradeFlow_AI_Demo_9Steps.mp4 (Google Drive 공개 링크)](https://drive.google.com/file/d/1AE4ENLVjhU9wE1WrPfcELbJ_vzBJ5BKd/view?usp=sharing)

제출용 최종 점검 현황:

- [x] **1. 시연 환경 초기화 및 5종 사내 규정 실색인 검증 완료**
- [x] **2. 담당자(`STAFF`) · 부서장(`MANAGER`) 권한 전환 및 RBAC 예외 승인 시연 완료**
- [x] **3. 9단계 전체 라이브 시연 영상 제작 완료 (`TradeFlow_AI_Demo_9Steps.mp4`, 3분 50초, 한국어 AI 내레이션 + 자막)**
- [x] **4. Google Drive 공개 링크 전환 및 [`README.md`](../README.md) 상단 시연 영상 링크 연결 완료**
- [x] **5. 최종 보안 점검 완료 (`scripts/scan_git_secrets.py` 정의 6종 자격증명 규칙 탐지 `0건`)**
