"""Generate 5 deterministic multi-page Korean internal knowledge PDFs for TradeFlow AI RAG.

Creates 5 realistic 3-page marine spare parts trading policy/guide/catalog PDFs under
`sample_data/knowledge/` using ReportLab + `UnicodeCIDFont("HYGothic-Medium")`:
1. 01_해외영업_업무규정.pdf      (SALES_POLICY, 3 pages)
2. 02_견적서_작성_지침.pdf       (QUOTATION_GUIDE, 3 pages)
3. 03_품목_카탈로그.pdf          (PRODUCT_CATALOG, 3 pages)
4. 04_거래처_관리지침.pdf        (CUSTOMER_GUIDE, 3 pages)
5. 05_무역업무_매뉴얼.pdf        (TRADE_MANUAL, 3 pages)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

REPO_ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE_DIR = REPO_ROOT / "sample_data" / "knowledge"
KOREAN_FONT = "HYGothic-Medium"


@dataclass(frozen=True)
class KnowledgePageSpec:
    """One page of a virtual internal knowledge PDF."""

    section_heading: str
    paragraphs: tuple[str, ...]


@dataclass(frozen=True)
class KnowledgePdfSpec:
    """Metadata and 3-page content specification for one internal knowledge PDF."""

    filename: str
    title: str
    category: str
    doc_code: str
    effective_date: str
    owner_dept: str
    pages: tuple[KnowledgePageSpec, ...]


SAMPLE_KNOWLEDGE_SPECS: tuple[KnowledgePdfSpec, ...] = (
    KnowledgePdfSpec(
        filename="01_해외영업_업무규정.pdf",
        title="해외영업 업무규정",
        category="SALES_POLICY",
        doc_code="TF-POL-001",
        effective_date="2026-01-01",
        owner_dept="해외영업팀 (Overseas Sales Dept.)",
        pages=(
            KnowledgePageSpec(
                section_heading="제1장 총칙 및 해외영업 기본 거래 원칙",
                paragraphs=(
                    ("제1조(목적) 본 규정은 TradeFlow Marine Parts Trading Co.(이하 '당사')의 "
                    "선박 부품 해외 수출 영업, 고객 견적 요청(RFQ) 접수, 재고·조달 판정, "
                    "공급업체 선정, 견적 승인, 수주 확정 및 거래 종료 전반의 표준 업무 절차와 "
                    "권한 경계를 정의함을 목적으로 한다."),
                    ("제2조(단일 통화 및 기본 거래조건) 당사의 모든 해외 견적서(Quotation), "
                    "공급업체 견적 요청서(SRFQ), 발주서(PO) 및 상업송장(Commercial Invoice)은 "
                    "미국 달러(USD) 단일 통화 원칙을 적용한다. 기본 인코텀즈(Incoterms)는 "
                    "FOB Busan(부산항 본선인도 조건)을 원칙으로 하며, 모든 금액 계산은 "
                    "소수점 둘째 자리까지 고정소수점(Decimal, HALF_UP 반올림)으로 산출한다."),
                    ("제3조(8단계 거래 상태 흐름) 모든 해외 거래 건(RFQ Case)은 다음 8단계 상태 "
                    "흐름에 따라 관리한다: 1) RECEIVED(접수 완료), 2) NEEDS_CLARIFICATION(담당자 "
                    "확인 필요), 3) WAITING_SUPPLIER_QUOTES(공급업체 견적 회신 대기), "
                    "4) QUOTATION_PENDING_APPROVAL(견적 승인 대기), 5) APPROVED(견적 승인 완료), "
                    "6) ORDERED(수주 확정), 7) INVOICED(상업송장 발행 완료), "
                    "8) CANCELLED(거래 취소). 단, 전 품목 재고가 충분한 경우 RECEIVED에서 "
                    "QUOTATION_PENDING_APPROVAL로 단축 전이할 수 있으며, 승인 완료(APPROVED) "
                    "이전 단계에서는 수주 확정(ORDERED)으로 전이할 수 없다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제2장 재고·조달 판정, 공급업체 비교 및 AI 자동화 경계",
                paragraphs=(
                    ("제3조의2(품목별 재고·조달 판정 및 부분 출고 금지 원칙) 거래 건의 모든 "
                    "품목은 Mock ERP 실시간 가용 재고(available_qty)를 기준으로 개별 판정한다. "
                    "가용 재고가 고객 요청 수량 이상이면 재고 출고(INVENTORY)로 분류하고, "
                    "가용 재고가 요청 수량보다 단 1개라도 부족한 경우에는 부분 출고를 엄격히 "
                    "금지하며 요청 수량 전량을 외부 조달(PROCUREMENT)로 분류한다. 예를 들어 "
                    "요청 수량이 10개이고 가용 재고가 4개인 경우 4개 재고·6개 발주로 분할하지 "
                    "않고 10개 전량을 PROCUREMENT로 조달해야 한다."),
                    ("제3조의3(공급업체 비교 및 선정 기준) 조달(PROCUREMENT) 판정 품목에 대해 "
                    "2곳 이상의 공급업체 회신(Supplier Quote)이 접수된 경우, 시스템은 품목별 "
                    "총 매입 원가 오름차순(동률 시 납기일 오름차순)으로 자동 비교표를 생성한다. "
                    "단, 최종 공급업체 선정 및 매입 단가 확정은 반드시 담당자(STAFF 또는 MANAGER)가 "
                    "수동으로 확정해야 하며 AI가 자동 선정할 수 없다."),
                    ("제3조의4(AI 자동화 범위 및 승인 경계) AI Agent는 문서 분석, 거래처·품목 "
                    "검색, 재고 조회, 공급업체 견적 요청서(SRFQ) 초안 생성, 회신 비교표 생성, "
                    "결정론적 가격 계산 도구 호출 및 견적서·이메일 초안 작성까지만 수행할 수 있다. "
                    "신규 거래처 활성화(ACTIVE), 공급업체 최종 선정, 견적서 최종 승인, 수주 확정, "
                    "발주서(PO) 발행·ERP 등록, 상업송장 발행, 거래 취소 및 외부 이메일 직접 발송은 "
                    "인간 전용(Human-Only) 권한으로 AI 자동 실행을 영구 금지한다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제3장 신규 해외거래처 결제조건 및 거래 종료 권한",
                paragraphs=(
                    ("제4조(신규 해외거래처 결제조건) 신규로 등록되는 해외 거래처에 대해서는 "
                    "거래 안정성 확보 및 미수금 리스크 방지를 위해 최초 2건의 수출 거래까지 "
                    "선금 30%, 선적 전 잔금 70%(30% Advance, 70% Prior to Shipment) 결제 조건을 "
                    "필수 원칙으로 적용한다. 신규 거래처에 대해 T/T 30일(T/T 30 days) 등 예외적인 "
                    "외상 거래 조건을 적용하려는 경우에는 반드시 부서장(MANAGER)의 사전 승인을 "
                    "득하고 승인 사유를 거래 이력에 기록해야 한다."),
                    ("제5조(거래 종료 및 취소 권한) 접수(RECEIVED) 단계부터 견적 승인 완료(APPROVED) "
                    "이전의 일반 거래 취소는 담당자(STAFF) 또는 부서장(MANAGER)이 수행할 수 있다. "
                    "그러나 수주 확정(ORDERED) 상태이면서 ERP에 이미 등록된 발주서(PO, 상태 "
                    "ERP_SYNCED 포함)를 보유한 거래 건을 취소(CANCELLED)하는 경우에는 공급업체 "
                    "위약금 및 ERP 역분개 위험을 통제하기 위해 부서장(MANAGER) 전용 권한으로 "
                    "제한하며, 취소 시 구체적인 취소 사유 입력을 필수 요건으로 한다."),
                    ("제6조(종결 거래 불변 원칙) 상업송장 발행 완료(INVOICED) 또는 거래 취소"
                    "(CANCELLED) 상태에 도달한 거래 건은 종결 상태로 간주하며, 이후 어떠한 품목 "
                    "수정, 견적 개정, 문서 재검수 또는 AI Agent 재실행도 허용하지 않는다."),
                ),
            ),
        ),
    ),
    KnowledgePdfSpec(
        filename="02_견적서_작성_지침.pdf",
        title="견적서 작성 지침",
        category="QUOTATION_GUIDE",
        doc_code="TF-POL-002",
        effective_date="2026-01-01",
        owner_dept="해외영업팀·재무관리팀 (Sales & Finance)",
        pages=(
            KnowledgePageSpec(
                section_heading="제1장 표준 마크업, 최저 매출총이익률 및 예외 승인 기준",
                paragraphs=(
                    ("제1조(표준 마크업 및 판매가 산출 공식) 해외 고객 대상 영문 견적서의 판매 "
                    "단가는 확정 매입 원가(재고 출고 품목은 ERP 평균 매입단가, 조달 품목은 선정된 "
                    "공급업체 확정 단가)에 원가 기준 표준 마크업 25.00%를 가산하여 산출한다. "
                    "계산식: 판매 단가 = 확정 원가 × (1 + 마크업율 / 100). 모든 가격·마크업·총액·"
                    "이익률 연산은 AI(LLM)가 추정하지 않고 반드시 서버의 결정론적 Decimal 가격 "
                    "계산 엔진을 통해서만 수행한다."),
                    ("제2조(최저 매출총이익률 15.00% 및 저마진 예외 승인) 매출총이익률(Gross Margin "
                    "Rate)은 판매가 기준으로 산출한다: 매출총이익률(%) = (총 판매가 - 총 원가) / "
                    "총 판매가 × 100. 표준 마크업 25.00% 적용 시 매출총이익률은 20.00%가 된다. "
                    "당사의 최저 매출총이익률 기준은 15.00%이며, 가격 협상 또는 마크업 하향 조정 "
                    "등으로 매출총이익률이 15.00% 미만으로 하락한 저마진 견적(is_below_min_margin "
                    "= true)은 일반 담당자(STAFF)가 승인할 수 없다."),
                    ("제3조(저마진 예외 승인 절차) 매출총이익률 15.00% 미만 견적서의 예외 승인은 "
                    "부서장(MANAGER) 전용 권한으로만 가능하며, 승인 시 반드시 구체적인 예외 승인 "
                    "사유(approval_comment, 예: 장기 전략 고객 확보, 대량 발주 연계 등)를 입력해야 "
                    "한다. 승인 사유가 누락되었거나 STAFF 계정으로 저마진 승인을 시도하면 시스템이 "
                    "자동으로 차단(403/400)한다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제2장 인코텀즈별 가격 구성 및 비-FOB 부대비용 처리",
                paragraphs=(
                    ("제4조(FOB Busan 기본 가격 구성) 기본 거래 조건인 FOB Busan(부산항 본선인도) "
                    "견적서는 상품 판매가 합계(Total Sell)에 부산항 본선 적재까지의 국내 물류비를 "
                    "포함한 기준으로 산출하며 별도의 해외 운임·보험료 부대비용(surcharge_amount)은 "
                    "$0.00으로 처리한다."),
                    ("제5조(비-FOB 조건 운임·보험료 자동 추정 금지) 고객이 CIF(운임·보험료 포함), "
                    "CFR(운임 포함), DAP(도착지 인도) 등 비-FOB(Non-FOB) 인코텀즈 조건을 요청한 "
                    "경우, 해상 운임·항공 운임·적하 보험료·현지 통관비는 선박 크기·중량·항로·시황에 "
                    "따라 변동 폭이 크므로 AI 또는 시스템이 임의로 자동 추정하여 견적서에 반영하는 "
                    "것을 엄격히 금지한다."),
                    ("제6조(담당자 수동 입력 및 확정 의무) 비-FOB 조건 거래 건은 자동으로 수동 "
                    "부대비용 확인 필요 플래그(requires_manual_surcharge = true)가 설정된다. "
                    "담당자(STAFF 또는 MANAGER)는 포워더 실견적을 확인한 후 부대비용 금액"
                    "(surcharge_amount)을 수동으로 입력하고 수동 확정(surcharge_confirmed = true)을 "
                    "완료해야만 견적서 승인 단계로 진행할 수 있다. 최종 견적 총액(Grand Total)은 "
                    "상품 판매가 합계 + 확정 부대비용으로 산출한다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제3장 견적 유효기간, 납기 산정, 버전 개정 및 회신 초안",
                paragraphs=(
                    ("제7조(견적 유효기간 및 납기 산정) 영문 견적서의 기본 유효기간(Validity)은 "
                    "발행일로부터 30일(quotation_validity_days = 30)을 원칙으로 한다. 고객에게 "
                    "제시하는 예상 납기(Delivery Lead Time)는 재고 품목의 경우 검수 및 선적 준비 "
                    "기간을 반영하고, 외부 조달 품목의 경우 선정된 공급업체 납기일(Supplier Lead "
                    "Time)에 당사 입출고 검수 및 선적 준비 버퍼 7일(inspection_shipping_buffer_days "
                    "= 7)을 가산하여 산정한다."),
                    ("제8조(견적서 버전 개정 및 SUPERSEDED 불변 이력) 한 번 생성된 견적서 버전"
                    "(예: QUO-2026-001 v1)은 감사 추적성을 위해 단가·수량·조건을 직접 덮어쓰지 "
                    "않는다. 반려(REJECTED) 또는 조건 변경으로 견적을 개정할 때는 기존 버전을 "
                    "SUPERSEDED(대체됨) 상태로 불변 보존하고, 신규 버전 번호(v2, v3...)를 부여한 "
                    "새 견적서를 생성한다. 동일 거래 건에서 승인(APPROVED) 상태의 견적서는 최대 "
                    "1건만 유지할 수 있다."),
                    ("제9조(영문 회신 이메일 초안 규칙) 견적서가 최종 승인(APPROVED)되면 시스템은 "
                    "승인된 견적 번호, 품목 요약, 총액, 인코텀즈, 결제 조건 및 유효기간이 반영된 "
                    "영문 고객 회신 이메일 초안(CUSTOMER_QUOTATION_REPLY)을 자동 생성한다. "
                    "모든 이메일은 초안 저장 및 복사/검토까지만 지원하며, 담당자가 승인된 영문 PDF "
                    "견적서를 첨부하여 최종 검토 후 직접 발송한다."),
                ),
            ),
        ),
    ),
    KnowledgePdfSpec(
        filename="03_품목_카탈로그.pdf",
        title="선박 부품 품목 카탈로그",
        category="PRODUCT_CATALOG",
        doc_code="TF-CAT-003",
        effective_date="2026-01-01",
        owner_dept="기술영업팀·자재구매팀 (Technical Sales & Procurement)",
        pages=(
            KnowledgePageSpec(
                section_heading="제1장 유압 펌프 및 정비 키트 계열 (Hydraulic System & Repair Kits)",
                paragraphs=(
                    (
                        "1. 품번 HP-200 — Hydraulic Pump HP-200 (선박용 고압 유압 펌프): "
                        "카테고리 Hydraulic System. 제조사 Kagawa Marine Machinery (일본, Japan). "
                        "원산지(Country of Origin): Japan. 수출 HS 코드: 8413.60 (기타 회전식 용적형 펌프). "
                        "규격: High-pressure marine axial piston hydraulic pump, 200 bar rated. "
                        "기본 거래 단위: EA. 등록 공급업체: SUP-001 (Demo Parts Supplier, 표준 납기 21일), "
                        "SUP-002 (Sample Marine Supply, 표준 납기 35일)."
                    ),
                    (
                        "2. 품번 HP-200A-KIT — Hydraulic Pump HP-200A Repair Kit "
                        "(HP-200A 유압 펌프 정비 키트): 카테고리 Repair Kits. "
                        "제조사 Kagawa Marine Machinery (일본, Japan). "
                        "원산지(Country of Origin): Japan. 수출 HS 코드: 8413.91 (액체 펌프의 부분품). "
                        "규격: Overhaul seal & valve plate repair kit for HP-200A series. "
                        "기본 거래 단위: EA. 등록 공급업체: SUP-002 (Sample Marine Supply, 표준 납기 28일)."
                    ),
                    (
                        "3. 유압 계통 유사 품번 확인 지침: HP-200 본체와 HP-200A-KIT 정비 키트는 "
                        "동일 제조사(Kagawa Marine Machinery) 계열이나 품번·HS 코드·단가가 완전히 "
                        "다르다. 고객 RFQ에 'HP-200A' 등 유사 표기가 기재된 경우 임의로 매칭하지 말고 "
                        "반드시 품목 불일치 확인(PRODUCT_MISMATCH)을 통해 담당자 확정 후 진행한다."
                    ),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제2장 선박 밸브 및 씰·가스켓 계열 (Valves & Piping / Seals & Gaskets)",
                paragraphs=(
                    (
                        "1. 품번 BV-150 — Ball Valve BV-150 (선박용 150mm 볼 밸브): "
                        "카테고리 Valves & Piping. 제조사 Hanbit Valve Co. (대한민국, Republic of Korea). "
                        "원산지(Country of Origin): Republic of Korea. 수출 HS 코드: 8481.80 "
                        "(기타 탭·코크·밸브류). 규격: SUS316 marine flanged ball valve, DN150, PN16. "
                        "기본 거래 단위: EA. 등록 공급업체: SUP-001 (Demo Parts Supplier, 표준 납기 21일), "
                        "SUP-002 (Sample Marine Supply, 표준 납기 35일)."
                    ),
                    (
                        "2. 품번 SG-300 — Shaft Seal Gasket SG-300 (선미관 축 씰 가스켓): "
                        "카테고리 Seals & Gaskets. 제조사 Busan Marine Seal (대한민국, Republic of Korea). "
                        "원산지(Country of Origin): Republic of Korea. 수출 HS 코드: 8484.20 "
                        "(기계식 씰). 규격: Marine stern tube shaft mechanical seal gasket, 300mm. "
                        "기본 거래 단위: EA. 등록 공급업체: SUP-001 (Demo Parts Supplier, 표준 납기 14일)."
                    ),
                    (
                        "3. 국산 밸브·가스켓 원산지 확인 지침: BV-150 및 SG-300은 대한민국 "
                        "(Republic of Korea) 원산지 기준으로 마스터(product_trade_meta)에 등록되어 "
                        "있다. 공급업체 견적 회신서에 타국 원산지(예: China 등)가 기재된 경우 "
                        "원산지 불일치(ORIGIN_MISMATCH) 검토 대상이 되며 담당자 확정 전 견적 승인이 "
                        "불가하다."
                    ),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제3장 계측·센서 특수 조달 부품 (Sensors & Instruments)",
                paragraphs=(
                    (
                        "1. 품번 MP-900 — Marine Pressure Sensor MP-900 (선박용 압력 센서): "
                        "카테고리 Sensors & Instruments. 제조사 Rhine Marine Instruments "
                        "(독일, Germany). 원산지(Country of Origin): Germany. 수출 HS 코드: 9026.20 "
                        "(압력 측정·검사용 기기). 규격: 4-20mA marine engine room pressure "
                        "transmitter, IP67 방수·방진 등급. 기본 거래 단위: EA."
                    ),
                    (
                        "2. MP-900 단가 미등록 및 지정 공급업체 견적 요청 규칙: MP-900은 상시 "
                        "재고를 보유하지 않는 주문 조달 특수 계측 부품으로, Mock ERP에 구매 단가 "
                        "이력이나 기본 등록 공급업체가 미등록된 상태이다. 이 경우 AI 및 담당자는 "
                        "단가를 임의로 추정·가정하는 것을 엄격히 금지하며, 본 카탈로그의 제조사 "
                        "정보(Rhine Marine Instruments, Germany)를 참고하여 담당자에게 지정 공급업체 "
                        "확인(UNREGISTERED_PRICE_OR_SUPPLIER)을 요청한 뒤 공식 견적 요청서(SRFQ)를 "
                        "발행해야 한다."
                    ),
                    (
                        "3. 계측·센서 부품 수출 통관 및 검수 기준: MP-900 등 정밀 계측기(HS 9026.20)는 "
                        "출하 전 방수 등급(IP67) 및 출력 신호(4-20mA) 성적서 동봉 여부를 검수하며, "
                        "수출 상업송장(Commercial Invoice) 발행 시 독일 원산지(Germany)와 HS 코드 "
                        "9026.20을 정확히 기재해야 한다."
                    ),
                ),
            ),
        ),
    ),
    KnowledgePdfSpec(
        filename="04_거래처_관리지침.pdf",
        title="해외 거래처 관리지침",
        category="CUSTOMER_GUIDE",
        doc_code="TF-POL-004",
        effective_date="2026-01-01",
        owner_dept="해외영업팀 (Overseas Sales Dept.)",
        pages=(
            KnowledgePageSpec(
                section_heading="제1장 해외 고객사 신규 등록 및 부서장 승인 절차",
                paragraphs=(
                    ("제1조(신규 해외 고객사 등록 원칙) 고객 견적 요청서(RFQ) 분석 결과 당사 "
                    "거래처 마스터(customers)에 등록되지 않은 신규 해외 선주사 또는 선박 관리회사"
                    "(예: Nordic Shipyards AS 등)가 확인된 경우, 정식 견적 발행에 앞서 신규 "
                    "거래처 등록 및 신용 검토 절차를 반드시 완료해야 한다."),
                    ("제2조(초안 등록과 부서장 승인 경계) 영업 담당자(STAFF)와 AI Agent는 신규 "
                    "해외 고객사를 오직 초안(DRAFT) 상태로만 등록할 수 있으며, 활성(ACTIVE) 상태로 "
                    "직접 등록하거나 임의로 상태를 변경할 수 없다. 초안(DRAFT) 등록이 완료되면 "
                    "AI Agent는 거래 건을 담당자 확인 필요(NEEDS_CLARIFICATION, 유형 NEW_CUSTOMER) "
                    "상태로 일시 정지하고 검토를 요청한다."),
                    ("제3조(활성 승인 절차) 부서장(MANAGER)은 신규 고객사의 법인명, 국가, 담당자 "
                    "이메일, 기본 인코텀즈 및 결제 조건을 검토한 후 전용 승인 절차(POST /customers/"
                    "{id}/approve)를 통해 상태를 DRAFT에서 ACTIVE로 승인한다. 부서장 승인이 완료되기 "
                    "전에는 해당 고객사 앞으로 최종 견적서 승인 또는 수주 확정을 진행할 수 없다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제2장 거래처 등급별 결제 조건 및 외상 거래 예외 승인",
                paragraphs=(
                    ("제4조(신규 거래처 기본 결제 조건) 신규 승인된 해외 거래처(is_new_customer = true)는 "
                    "최초 2건의 수출 거래 완료 시점까지 '선금 30%, 선적 전 잔금 70%(30% Advance, "
                    "70% Prior to Shipment)' 조건을 기본 결제 조건(default_payment_terms)으로 적용한다. "
                    "선금 30% 입금 확인 후 조달 발주(PO)를 개시하며, 선적 전 잔금 70% 수령을 확인한 "
                    "후 선하증권(B/L) 및 상업송장 원본을 인도한다."),
                    ("제5조(기존 우수 거래처 결제 조건) 누적 2건 이상의 수출 대금 결제를 연체 없이 "
                    "완료하고 부서장이 기존 우수 거래처(is_new_customer = false)로 전환한 고객사"
                    "(예: Ocean Marine Engineering, Pacific Vessel Services 등)에는 선적 후 30일 "
                    "전신환 송금 조건인 'T/T 30 days' 결제 조건을 적용할 수 있다."),
                    ("제6조(외상 거래 예외 승인 절차) 신규 거래처임에도 불구하고 전략적 제휴 또는 "
                    "대형 선주사 보증 등의 사유로 선금 없는 외상 거래(T/T 30 days 등)를 예외 "
                    "적용해야 하는 경우, 담당자는 거래처 비고 및 확인 사유를 작성하여 부서장(MANAGER)의 "
                    "사전 서면 승인을 받아야 한다. 미승인 상태에서 신규 거래처에 외상 조건을 부여할 "
                    "수 없다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제3장 거래처 정보 유지, 비활성화 및 중복 등록 방지",
                paragraphs=(
                    ("제7조(거래처 정보 현행화) 활성(ACTIVE) 거래처의 담당자명, 이메일, 전화번호, "
                    "기본 인코텀즈 등 일반 연락처 정보 변경은 담당자(STAFF) 또는 부서장(MANAGER)이 "
                    "수시로 현행화할 수 있다. 다만 결제 조건의 외상 완화 또는 거래처 상태 전환"
                    "(ACTIVE <-> INACTIVE)은 부서장(MANAGER) 권한으로 통제한다."),
                    ("제8조(거래처 비활성화 처리) 장기 미거래(24개월 이상 거래 실적 없음), 대금 "
                    "연체 발생 또는 제재 대상(Sanctions) 해당 우려가 확인된 고객사는 데이터를 "
                    "물리적으로 삭제하지 않고 비활성(INACTIVE) 상태로 전환하여 과거 견적·수주·송장 "
                    "감사 이력을 영구 보존한다."),
                    ("제9조(중복 등록 방지 규칙) 신규 거래처 초안(DRAFT)을 등록하기 전에는 반드시 "
                    "거래처 검색(search_customer, 회사명 대소문자·공백 정규화 및 유사도 매칭)을 "
                    "선행하여 동일 회사명 또는 동일 대표 이메일을 가진 기존 거래처의 중복 등록을 "
                    "방지해야 한다. 이미 동일 법인이 존재하는 경우 기존 customer_id를 연결한다."),
                ),
            ),
        ),
    ),
    KnowledgePdfSpec(
        filename="05_무역업무_매뉴얼.pdf",
        title="선박 부품 무역업무 매뉴얼",
        category="TRADE_MANUAL",
        doc_code="TF-MAN-005",
        effective_date="2026-01-01",
        owner_dept="무역물류팀·구매팀 (Trade Logistics & Purchasing)",
        pages=(
            KnowledgePageSpec(
                section_heading="제1장 선박 부품 수출 필수 기재 항목 및 통관 기준",
                paragraphs=(
                    ("제1조(수출 서류 필수 항목) 선박 부품의 해외 수출 통관 및 선적을 위해 견적서, "
                    "발주서, 상업송장 등 모든 무역 서류에는 다음 필수 항목이 누락 없이 기재되어야 "
                    "한다: 1) 품번(Part Number) 및 영문 품명, 2) 6자리 이상 HS 코드(Harmonized "
                    "System Code), 3) 원산지(Country of Origin), 4) 인코텀즈(Incoterms 2020 기준), "
                    "5) 선적항(Port of Loading) 및 도착항(Port of Discharge), 6) USD 단일 통화 기준 "
                    "수량·단가·총액."),
                    ("제2조(기본 선적항 및 도착항 표기) 당사의 모든 한국발 수출 건은 기본 선적항을 "
                    "'Busan, Republic of Korea'로 표기한다. 도착항은 고객 RFQ 및 거래처 마스터에 "
                    "명시된 목적지 항구(예: Singapore, Port Klang, Rotterdam 등)를 정확히 기재하며, "
                    "누락 시 상업송장 발행 전 반드시 보완해야 한다."),
                    ("제3조(HS 코드 및 원산지 마스터 관리) 품목별 HS 코드와 원산지는 당사 내부 "
                    "무역 메타 테이블(product_trade_meta)에서 중앙 관리한다. ERP 동기화 시 신규 "
                    "유입된 품목에 HS 코드 또는 원산지가 비어 있는 경우, 상업송장 발행 이전에 "
                    "무역물류팀 담당자가 품목 마스터에서 확인 후 입력해야 한다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제2장 원산지 불일치 확인 및 발주서(PO) 발행·ERP 등록",
                paragraphs=(
                    ("제4조(공급업체 견적 원산지 불일치 확인 절차) 공급업체로부터 회신받은 견적서"
                    "(Supplier Quote)에 표기된 품목 원산지가 당사 품목 마스터(product_trade_meta)의 "
                    "기준 원산지와 상이한 경우(예: 마스터 Japan vs 회신 China), 시스템은 해당 "
                    "회신 품목에 원산지 불일치 플래그(origin_mismatch_flag = true)를 표시한다. "
                    "AI Agent는 즉시 ORIGIN_MISMATCH 확인 요청을 생성하여 작업을 일시 정지하며, "
                    "담당자가 고객 수용 여부 및 원산지 증명(C/O) 요건을 확인한 뒤에만 후속 견적을 "
                    "진행할 수 있다."),
                    ("제5조(발주서(PO) 발행 대상 — 조달 품목 전용) 고객으로부터 최종 수주 확정"
                    "(ORDERED)을 받은 거래 건에 대해 발주서(Purchase Order)를 발행할 때, 발주 대상은 "
                    "반드시 외부 조달 판정(fulfillment_source = PROCUREMENT) 품목으로만 한정한다. "
                    "자체 재고 출고 판정(INVENTORY) 품목은 발주서 품목에서 자동 제외되며, 전 품목이 "
                    "재고 출고인 거래 건에 대해서는 PO를 생성하지 않는다(409 NO_PROCUREMENT_ITEMS)."),
                    ("제6조(멱등키 기반 ERP 등록 및 장애 재시도) 발행된 발주서(PO-YYYY-NNN)에는 "
                    "건별 고유 RFC 4122 UUID 멱등키(idempotency_key)가 부여된다. Mock ERP 발주 등록 "
                    "호출 시 HTTP 헤더 Idempotency-Key에 해당 UUID를 전송하며, 일시적 네트워크 장애 "
                    "또는 ERP 오류(ERP_SYNC_FAILED)로 수동 재시도(sync-erp)를 수행할 때에도 반드시 "
                    "동일한 idempotency_key를 재사용하여 ERP 내 중복 발주 생성을 원천 차단한다."),
                ),
            ),
            KnowledgePageSpec(
                section_heading="제3장 상업송장(Commercial Invoice) 발행 요건 및 서류 보관",
                paragraphs=(
                    ("제7조(상업송장 발행 필수 요건) 상업송장(Commercial Invoice, INV-YYYY-NNN)은 "
                    "거래 건이 수주 확정(ORDERED) 상태이고 승인된 견적서가 존재하는 경우에만 담당자"
                    "(Human-Only)가 발행할 수 있다. 발행 시 다음 항목이 모두 완비되어야 한다: "
                    "1) 선적 예정일(shipment_date) 필수 입력, 2) 모든 품목의 HS 코드 및 원산지 "
                    "완비, 3) 인코텀즈 및 결제 조건(payment_terms) 확정, 4) 선적항 및 도착항 기재."),
                    ("제8조(상업송장 발행 효과 및 상태 전이) 상업송장 발행이 완료되면 승인된 견적서의 "
                    "판매가 및 부대비용이 송장에 스냅샷으로 고정되고 영문 Commercial Invoice PDF가 "
                    "생성된다. 동시에 해당 거래 건의 상태는 ORDERED에서 종결 상태인 INVOICED로 "
                    "전이되며, 이후 거래 조건 및 금액은 변경할 수 없다."),
                    ("제9조(무역 서류 PDF 보관 및 감사 추적 지침) 당사가 발행한 모든 영문 거래 서류 "
                    "PDF(공급업체 견적 요청서 SRFQ, 고객 견적서 Quotation, 발주서 PO, 상업송장 "
                    "Commercial Invoice)와 접수된 고객 RFQ·공급업체 회신 원본 파일은 SHA-256 해시값과 "
                    "함께 안전한 저장소에 보관하며, 모든 AI 실행 이력(agent_runs, agent_tool_calls) "
                    "및 ERP 연동 로그(erp_sync_logs)와 연계하여 감사 추적성을 유지한다."),
                ),
            ),
        ),
    ),
)


def _wrap_korean_text(text: str, font_name: str, font_size: float, max_width: float) -> list[str]:
    """Wrap Korean/English mixed text accurately using ReportLab glyph widths."""
    words = text.split(" ")
    lines: list[str] = []
    current = ""

    def _flush_long_token(token: str) -> None:
        nonlocal current
        buf = ""
        for ch in token:
            candidate = buf + ch
            if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
                buf = candidate
            else:
                if buf:
                    lines.append(buf)
                buf = ch
        current = buf

    for word in words:
        candidate = word if not current else f"{current} {word}"
        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
                current = ""
            if pdfmetrics.stringWidth(word, font_name, font_size) <= max_width:
                current = word
            else:
                _flush_long_token(word)

    if current:
        lines.append(current)
    return lines


def _render_knowledge_pdf(spec: KnowledgePdfSpec, output_path: Path) -> None:
    """Render one 3-page internal knowledge PDF with clean Korean text extraction."""
    pdfmetrics.registerFont(UnicodeCIDFont(KOREAN_FONT))
    c = canvas.Canvas(str(output_path), pagesize=A4)
    c.setTitle(spec.title)
    c.setAuthor("TradeFlow AI Operations")
    c.setSubject(f"{spec.category} ({spec.doc_code})")

    width, height = A4
    margin_x = 20 * mm
    content_width = width - 2 * margin_x
    total_pages = len(spec.pages)

    for page_idx, page_spec in enumerate(spec.pages, start=1):
        # Top banner
        banner_top = height - 18 * mm
        banner_h = 16 * mm
        c.setFillColor(colors.HexColor("#0F2942"))
        c.rect(margin_x, banner_top - banner_h, content_width, banner_h, fill=1, stroke=0)

        c.setFillColor(colors.white)
        c.setFont(KOREAN_FONT, 13.5)
        c.drawString(margin_x + 4 * mm, banner_top - 7 * mm, spec.title)

        c.setFont(KOREAN_FONT, 8.5)
        c.drawString(
            margin_x + 4 * mm,
            banner_top - 13 * mm,
            f"문서번호: {spec.doc_code}  |  분류: {spec.category}  |  소관부서: {spec.owner_dept}",
        )
        c.drawRightString(
            width - margin_x - 4 * mm,
            banner_top - 7 * mm,
            f"시행일: {spec.effective_date}",
        )
        c.drawRightString(
            width - margin_x - 4 * mm,
            banner_top - 13 * mm,
            f"Page {page_idx} / {total_pages}",
        )

        # Section heading
        y = banner_top - banner_h - 10 * mm
        c.setFillColor(colors.HexColor("#0F2942"))
        c.setFont(KOREAN_FONT, 11.5)
        c.drawString(margin_x, y, page_spec.section_heading)

        y -= 3.5 * mm
        c.setStrokeColor(colors.HexColor("#94A3B8"))
        c.setLineWidth(0.8)
        c.line(margin_x, y, width - margin_x, y)
        y -= 9 * mm

        # Body paragraphs
        body_font_size = 10.0
        line_height = 5.6 * mm
        para_gap = 5.0 * mm
        c.setFillColor(colors.HexColor("#1E293B"))
        c.setFont(KOREAN_FONT, body_font_size)

        for paragraph in page_spec.paragraphs:
            wrapped = _wrap_korean_text(paragraph, KOREAN_FONT, body_font_size, content_width)
            for line in wrapped:
                c.drawString(margin_x, y, line)
                y -= line_height
            y -= para_gap

        # Footer
        footer_y = 14 * mm
        c.setStrokeColor(colors.HexColor("#CBD5E1"))
        c.setLineWidth(0.5)
        c.line(margin_x, footer_y + 4 * mm, width - margin_x, footer_y + 4 * mm)
        c.setFillColor(colors.HexColor("#64748B"))
        c.setFont(KOREAN_FONT, 8.5)
        c.drawString(
            margin_x,
            footer_y,
            f"TradeFlow Marine Parts Trading Co. — 사내 규정/지침 ({spec.filename})",
        )
        c.drawRightString(
            width - margin_x,
            footer_y,
            f"{page_idx} / {total_pages} 페이지",
        )

        c.showPage()

    c.save()


def generate_all_knowledge_pdfs(output_dir: Path = KNOWLEDGE_DIR) -> list[Path]:
    """Generate all 5 internal knowledge PDFs into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []
    for spec in SAMPLE_KNOWLEDGE_SPECS:
        target = output_dir / spec.filename
        _render_knowledge_pdf(spec, target)
        generated.append(target)
    return generated


def main() -> None:
    generated = generate_all_knowledge_pdfs()
    print(f"Generated {len(generated)} knowledge PDFs in {KNOWLEDGE_DIR}:")
    for path in generated:
        print(f" - {path.name} ({path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
