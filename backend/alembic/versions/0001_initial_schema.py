"""Initial TradeFlow AI database schema (24 tables, 4 enums, 5 sequences, pgvector HNSW & pg_trgm).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-14 00:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # Extensions (idempotent safeguard alongside infra/postgres/init.sql)
    # ------------------------------------------------------------------
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    # ------------------------------------------------------------------
    # Canonical PostgreSQL ENUMs
    # ------------------------------------------------------------------
    op.execute("CREATE TYPE user_role AS ENUM ('STAFF', 'MANAGER')")
    op.execute(
        """
        CREATE TYPE case_status AS ENUM (
            'RECEIVED',
            'NEEDS_CLARIFICATION',
            'WAITING_SUPPLIER_QUOTES',
            'QUOTATION_PENDING_APPROVAL',
            'APPROVED',
            'ORDERED',
            'INVOICED',
            'CANCELLED'
        )
        """
    )
    op.execute(
        """
        CREATE TYPE document_type AS ENUM (
            'CUSTOMER_RFQ',
            'SUPPLIER_QUOTE',
            'KNOWLEDGE_DOC'
        )
        """
    )
    op.execute(
        """
        CREATE TYPE trade_doc_type AS ENUM (
            'SRFQ',
            'QUOTATION',
            'PO',
            'COMMERCIAL_INVOICE'
        )
        """
    )

    # ------------------------------------------------------------------
    # Document numbering sequences
    # ------------------------------------------------------------------
    op.execute("CREATE SEQUENCE seq_case_no START 1")
    op.execute("CREATE SEQUENCE seq_srfq_no START 1")
    op.execute("CREATE SEQUENCE seq_quo_no START 1")
    op.execute("CREATE SEQUENCE seq_po_no START 1")
    op.execute("CREATE SEQUENCE seq_inv_no START 1")

    # ------------------------------------------------------------------
    # 1. users
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )

    # ------------------------------------------------------------------
    # 2. customers
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_customers_company_name_lower ON customers (LOWER(company_name))"
    )
    op.execute(
        "CREATE INDEX idx_customers_company_name_trgm "
        "ON customers USING gin (company_name gin_trgm_ops)"
    )

    # ------------------------------------------------------------------
    # 3. products_cache
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_products_cache_part_number_trgm "
        "ON products_cache USING gin (part_number gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX idx_products_cache_product_name_trgm "
        "ON products_cache USING gin (product_name gin_trgm_ops)"
    )

    # ------------------------------------------------------------------
    # 4. product_trade_meta
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE product_trade_meta (
            id                  BIGSERIAL PRIMARY KEY,
            product_cache_id    BIGINT NOT NULL UNIQUE REFERENCES products_cache(id) ON DELETE CASCADE,
            hs_code             VARCHAR(20) NOT NULL,
            origin_country      VARCHAR(100) NOT NULL,
            default_markup_rate NUMERIC(5,2) CHECK (default_markup_rate IS NULL OR default_markup_rate >= 0),
            notes               TEXT,
            updated_by          BIGINT REFERENCES users(id),
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    # ------------------------------------------------------------------
    # 5. rfq_cases
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE rfq_cases (
            id                          BIGSERIAL PRIMARY KEY,
            case_no                     VARCHAR(32) NOT NULL UNIQUE,
            customer_id                 BIGINT REFERENCES customers(id),
            raw_customer_name           VARCHAR(200),
            source_document_id          BIGINT,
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
            selected_supplier_id        BIGINT,
            assigned_to                 BIGINT REFERENCES users(id),
            ordered_by                  BIGINT REFERENCES users(id),
            ordered_at                  TIMESTAMPTZ,
            cancel_reason               TEXT,
            cancelled_by                BIGINT REFERENCES users(id),
            cancelled_at                TIMESTAMPTZ,
            created_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_rfq_cases_status ON rfq_cases (status)")
    op.execute("CREATE INDEX idx_rfq_cases_customer_id ON rfq_cases (customer_id)")
    op.execute("CREATE INDEX idx_rfq_cases_created_at ON rfq_cases (created_at DESC)")

    # ------------------------------------------------------------------
    # 6. rfq_case_items
    # ------------------------------------------------------------------
    op.execute(
        """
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
            selected_quote_item_id  BIGINT,
            match_confidence        NUMERIC(5,2),
            is_uncertain            BOOLEAN NOT NULL DEFAULT FALSE,
            created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (case_id, line_no)
        )
        """
    )
    op.execute("CREATE INDEX idx_rfq_case_items_case_id ON rfq_case_items (case_id)")
    op.execute(
        "CREATE INDEX idx_rfq_case_items_product_cache_id ON rfq_case_items (product_cache_id)"
    )

    # ------------------------------------------------------------------
    # 7. documents + circular FK on rfq_cases.source_document_id
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute("CREATE INDEX idx_documents_case_id ON documents (case_id)")
    op.execute("CREATE INDEX idx_documents_type ON documents (document_type)")
    op.execute(
        """
        ALTER TABLE rfq_cases
            ADD CONSTRAINT fk_rfq_cases_source_document
            FOREIGN KEY (source_document_id) REFERENCES documents(id) ON DELETE SET NULL
        """
    )

    # ------------------------------------------------------------------
    # 8. supplier_rfqs (with sent_confirmed_by & sent_confirmed_at)
    # ------------------------------------------------------------------
    op.execute(
        """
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
            sent_confirmed_by   BIGINT REFERENCES users(id),
            sent_confirmed_at   TIMESTAMPTZ,
            created_by          BIGINT REFERENCES users(id),
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_supplier_rfqs_case_id ON supplier_rfqs (case_id)")
    op.execute("CREATE INDEX idx_supplier_rfqs_status_due ON supplier_rfqs (status, due_date)")

    # ------------------------------------------------------------------
    # 9. supplier_quotes
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute("CREATE INDEX idx_supplier_quotes_case_id ON supplier_quotes (case_id)")
    op.execute(
        "CREATE INDEX idx_supplier_quotes_rank ON supplier_quotes (case_id, comparison_rank)"
    )

    # ------------------------------------------------------------------
    # 10. supplier_quote_items + deferred FK on rfq_case_items
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_supplier_quote_items_quote_id "
        "ON supplier_quote_items (supplier_quote_id)"
    )
    op.execute(
        """
        ALTER TABLE rfq_case_items
            ADD CONSTRAINT fk_rfq_case_items_selected_quote_item
            FOREIGN KEY (selected_quote_item_id) REFERENCES supplier_quote_items(id) ON DELETE SET NULL
        """
    )

    # ------------------------------------------------------------------
    # 11. quotations
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute("CREATE INDEX idx_quotations_case_id ON quotations (case_id)")
    op.execute("CREATE INDEX idx_quotations_status ON quotations (status)")

    # ------------------------------------------------------------------
    # 12. quotation_items
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute("CREATE INDEX idx_quotation_items_quotation_id ON quotation_items (quotation_id)")

    # ------------------------------------------------------------------
    # 13. purchase_orders
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE purchase_orders (
            id                      BIGSERIAL PRIMARY KEY,
            po_no                   VARCHAR(32) NOT NULL UNIQUE,
            case_id                 BIGINT NOT NULL REFERENCES rfq_cases(id),
            quotation_id            BIGINT NOT NULL REFERENCES quotations(id),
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
        )
        """
    )
    op.execute("CREATE INDEX idx_purchase_orders_case_id ON purchase_orders (case_id)")
    op.execute("CREATE INDEX idx_purchase_orders_status ON purchase_orders (status)")
    op.execute(
        """
        CREATE UNIQUE INDEX uq_purchase_orders_case_supplier_active
            ON purchase_orders (case_id, erp_supplier_id)
            WHERE status != 'CANCELLED'
        """
    )

    # ------------------------------------------------------------------
    # 14. purchase_order_items
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_purchase_order_items_po_id ON purchase_order_items (purchase_order_id)"
    )

    # ------------------------------------------------------------------
    # 15. commercial_invoices
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute("CREATE INDEX idx_commercial_invoices_case_id ON commercial_invoices (case_id)")
    op.execute(
        "CREATE INDEX idx_commercial_invoices_issued_at ON commercial_invoices (issued_at DESC)"
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_commercial_invoices_case_active
            ON commercial_invoices (case_id)
            WHERE status != 'VOID'
        """
    )

    # ------------------------------------------------------------------
    # 16. agent_runs
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE agent_runs (
            id                  BIGSERIAL PRIMARY KEY,
            case_id             BIGINT REFERENCES rfq_cases(id) ON DELETE CASCADE,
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
                                    'QUOTATION_PENDING_APPROVAL',
                                    'MAX_STEPS_REACHED',
                                    'COMPLETED',
                                    'ERROR'
                                )),
            summary_message     TEXT,
            error_message       TEXT,
            step_count          INTEGER NOT NULL DEFAULT 0,
            llm_model           VARCHAR(100),
            total_tokens        INTEGER NOT NULL DEFAULT 0,
            started_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            finished_at         TIMESTAMPTZ
        )
        """
    )
    op.execute("CREATE INDEX idx_agent_runs_case_id ON agent_runs (case_id, started_at DESC)")
    op.execute("CREATE INDEX idx_agent_runs_status ON agent_runs (run_status)")

    # ------------------------------------------------------------------
    # 17. agent_tool_calls (12-tool allowlist + BLOCKED audit logging)
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_tool_calls_run_id ON agent_tool_calls (agent_run_id, step_no)"
    )

    # ------------------------------------------------------------------
    # 18. pending_clarifications
    # ------------------------------------------------------------------
    op.execute(
        """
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
                                    'SUPPLIER_QUOTE_OVERDUE',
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_pending_clarifications_case_status "
        "ON pending_clarifications (case_id, status)"
    )

    # ------------------------------------------------------------------
    # 19. email_drafts
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_email_drafts_case_created ON email_drafts (case_id, created_at DESC)"
    )

    # ------------------------------------------------------------------
    # 20. knowledge_documents
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )

    # ------------------------------------------------------------------
    # 21. knowledge_chunks (pgvector 768 + HNSW cosine index)
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_knowledge_chunks_doc_page "
        "ON knowledge_chunks (knowledge_document_id, page_number)"
    )
    op.execute(
        """
        CREATE INDEX idx_knowledge_chunks_embedding_hnsw
            ON knowledge_chunks USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
        """
    )

    # ------------------------------------------------------------------
    # 22. erp_sync_logs
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_erp_sync_logs_type_created ON erp_sync_logs (sync_type, created_at DESC)"
    )
    op.execute("CREATE INDEX idx_erp_sync_logs_status ON erp_sync_logs (status)")
    op.execute("CREATE INDEX idx_erp_sync_logs_idempotency ON erp_sync_logs (idempotency_key)")

    # ------------------------------------------------------------------
    # 23. automation_jobs
    # ------------------------------------------------------------------
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_automation_jobs_active_hash
            ON automation_jobs (job_type, file_sha256)
            WHERE file_sha256 IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'SUCCEEDED')
        """
    )
    op.execute(
        "CREATE INDEX idx_automation_jobs_status_created "
        "ON automation_jobs (status, created_at DESC)"
    )

    # ------------------------------------------------------------------
    # 24. system_settings
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE system_settings (
            key         VARCHAR(100) PRIMARY KEY,
            value_json  JSONB NOT NULL,
            description TEXT,
            updated_by  BIGINT REFERENCES users(id),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS system_settings CASCADE")
    op.execute("DROP TABLE IF EXISTS automation_jobs CASCADE")
    op.execute("DROP TABLE IF EXISTS erp_sync_logs CASCADE")
    op.execute("DROP TABLE IF EXISTS knowledge_chunks CASCADE")
    op.execute("DROP TABLE IF EXISTS knowledge_documents CASCADE")
    op.execute("DROP TABLE IF EXISTS email_drafts CASCADE")
    op.execute("DROP TABLE IF EXISTS pending_clarifications CASCADE")
    op.execute("DROP TABLE IF EXISTS agent_tool_calls CASCADE")
    op.execute("DROP TABLE IF EXISTS agent_runs CASCADE")
    op.execute("DROP TABLE IF EXISTS commercial_invoices CASCADE")
    op.execute("DROP TABLE IF EXISTS purchase_order_items CASCADE")
    op.execute("DROP TABLE IF EXISTS purchase_orders CASCADE")
    op.execute("DROP TABLE IF EXISTS quotation_items CASCADE")
    op.execute("DROP TABLE IF EXISTS quotations CASCADE")
    op.execute(
        "ALTER TABLE IF EXISTS rfq_case_items "
        "DROP CONSTRAINT IF EXISTS fk_rfq_case_items_selected_quote_item"
    )
    op.execute("DROP TABLE IF EXISTS supplier_quote_items CASCADE")
    op.execute("DROP TABLE IF EXISTS supplier_quotes CASCADE")
    op.execute("DROP TABLE IF EXISTS supplier_rfqs CASCADE")
    op.execute(
        "ALTER TABLE IF EXISTS rfq_cases DROP CONSTRAINT IF EXISTS fk_rfq_cases_source_document"
    )
    op.execute("DROP TABLE IF EXISTS documents CASCADE")
    op.execute("DROP TABLE IF EXISTS rfq_case_items CASCADE")
    op.execute("DROP TABLE IF EXISTS rfq_cases CASCADE")
    op.execute("DROP TABLE IF EXISTS product_trade_meta CASCADE")
    op.execute("DROP TABLE IF EXISTS products_cache CASCADE")
    op.execute("DROP TABLE IF EXISTS customers CASCADE")
    op.execute("DROP TABLE IF EXISTS users CASCADE")

    op.execute("DROP SEQUENCE IF EXISTS seq_inv_no")
    op.execute("DROP SEQUENCE IF EXISTS seq_po_no")
    op.execute("DROP SEQUENCE IF EXISTS seq_quo_no")
    op.execute("DROP SEQUENCE IF EXISTS seq_srfq_no")
    op.execute("DROP SEQUENCE IF EXISTS seq_case_no")

    op.execute("DROP TYPE IF EXISTS trade_doc_type")
    op.execute("DROP TYPE IF EXISTS document_type")
    op.execute("DROP TYPE IF EXISTS case_status")
    op.execute("DROP TYPE IF EXISTS user_role")
