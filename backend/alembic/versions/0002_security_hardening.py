"""Security hardening schema: knowledge confidentiality_level (S3) & rag_query_audit_logs (S4).

Revision ID: 0002_security_hardening
Revises: 0001_initial_schema
Create Date: 2026-12-15 00:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_security_hardening"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # S3: Knowledge document confidentiality classification
    # ------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE knowledge_documents
            ADD COLUMN confidentiality_level VARCHAR(20) NOT NULL DEFAULT 'INTERNAL'
        """
    )
    op.execute(
        """
        ALTER TABLE knowledge_documents
            ADD CONSTRAINT knowledge_documents_confidentiality_level_check
            CHECK (confidentiality_level IN ('PUBLIC', 'INTERNAL', 'RESTRICTED'))
        """
    )

    # ------------------------------------------------------------------
    # S4: RAG query audit log table
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE rag_query_audit_logs (
            id                      BIGSERIAL PRIMARY KEY,
            user_id                 BIGINT REFERENCES users(id) ON DELETE SET NULL,
            source                  VARCHAR(20) NOT NULL
                                    CONSTRAINT rag_query_audit_logs_source_check
                                    CHECK (source IN ('KNOWLEDGE_API', 'AGENT_TOOL')),
            masked_question         TEXT NOT NULL,
            category_filter         VARCHAR(50),
            applied_threshold       NUMERIC(4,2) NOT NULL,
            top_similarity          NUMERIC(5,4),
            has_sufficient_evidence BOOLEAN NOT NULL,
            citation_count          INTEGER NOT NULL DEFAULT 0
                                    CONSTRAINT rag_query_audit_logs_citation_count_non_negative
                                    CHECK (citation_count >= 0),
            cited_documents_json    JSONB NOT NULL DEFAULT '[]'::jsonb,
            pii_redaction_count     INTEGER NOT NULL DEFAULT 0
                                    CONSTRAINT rag_query_audit_logs_pii_redaction_count_non_negative
                                    CHECK (pii_redaction_count >= 0),
            created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_rag_query_audit_logs_created ON rag_query_audit_logs (created_at DESC)"
    )
    op.execute("CREATE INDEX idx_rag_query_audit_logs_user ON rag_query_audit_logs (user_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS rag_query_audit_logs")
    op.execute(
        """
        ALTER TABLE knowledge_documents
            DROP CONSTRAINT IF EXISTS knowledge_documents_confidentiality_level_check
        """
    )
    op.execute("ALTER TABLE knowledge_documents DROP COLUMN IF EXISTS confidentiality_level")
