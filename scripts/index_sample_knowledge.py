#!/usr/bin/env python3
"""Index the 5 canonical sample internal knowledge PDFs into TradeFlow AI RAG.

Indexes all 5 PDFs from `sample_data/knowledge/` with their exact canonical Korean titles
and distinct categories (`SALES_POLICY`, `QUOTATION_GUIDE`, `PRODUCT_CATALOG`,
`CUSTOMER_GUIDE`, `TRADE_MANUAL`) using `gemini-embedding-2` (768d).

Supported execution modes:
  1. Host Python (connects to localhost:5432 by default):
       GEMINI_API_KEY=... backend/.venv/bin/python scripts/index_sample_knowledge.py
  2. Inside the backend container:
       docker compose exec backend python /app/scripts/index_sample_knowledge.py

Options:
  --db-url URL          Override TRADEFLOW_DB_URL
  --force               Delete & re-index already-indexed sample PDFs
  --skip-if-no-key      Exit 0 with a friendly notice if GEMINI_API_KEY is unset
  --knowledge-dir PATH  Override path to `sample_data/knowledge`
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path


def _ensure_backend_on_syspath() -> None:
    """Resolve `backend` package root cleanly on both host and Docker container layouts."""
    script_root = Path(__file__).resolve().parent.parent
    for candidate in (script_root / "backend", script_root, Path("/app")):
        if (candidate / "app" / "services" / "rag_service.py").is_file():
            candidate_str = str(candidate)
            if candidate_str not in sys.path:
                sys.path.insert(0, candidate_str)
            return


_ensure_backend_on_syspath()

from app.config import Settings
from app.core.errors import ConflictError
from app.models.master import User
from app.models.operations import KnowledgeDocument
from app.services.rag_service import (
    EmbeddingDriver,
    GeminiEmbeddingDriver,
    delete_knowledge_document,
    index_knowledge_pdf_bytes,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker


@dataclass(frozen=True)
class SampleKnowledgeEntry:
    """Canonical filename, Korean title, and category for a sample knowledge PDF."""

    filename: str
    title: str
    category: str


SAMPLE_KNOWLEDGE_CATALOG: tuple[SampleKnowledgeEntry, ...] = (
    SampleKnowledgeEntry("01_해외영업_업무규정.pdf", "해외영업 업무규정", "SALES_POLICY"),
    SampleKnowledgeEntry("02_견적서_작성_지침.pdf", "견적서 작성 지침", "QUOTATION_GUIDE"),
    SampleKnowledgeEntry("03_품목_카탈로그.pdf", "선박 부품 품목 카탈로그", "PRODUCT_CATALOG"),
    SampleKnowledgeEntry("04_거래처_관리지침.pdf", "해외 거래처 관리지침", "CUSTOMER_GUIDE"),
    SampleKnowledgeEntry("05_무역업무_매뉴얼.pdf", "선박 부품 무역업무 매뉴얼", "TRADE_MANUAL"),
)


@dataclass(frozen=True)
class IndexSampleSummary:
    """Summary counts returned by `index_sample_knowledge`."""

    indexed_count: int
    skipped_count: int
    reindexed_count: int
    total_chunks: int


def resolve_sample_knowledge_dir(override: str | Path | None = None) -> Path:
    """Locate `sample_data/knowledge` cleanly on both host and Docker container (`/app`)."""
    if override is not None:
        return Path(override).resolve()
    script_root = Path(__file__).resolve().parent.parent
    for base in (script_root, Path("/app")):
        candidate = base / "sample_data" / "knowledge"
        if candidate.is_dir():
            return candidate
    return script_root / "sample_data" / "knowledge"


def normalize_db_url(url: str) -> str:
    """Ensure SQLAlchemy uses the psycopg v3 driver for PostgreSQL URLs."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def resolve_tradeflow_db_url(db_url_override: str | None = None) -> str:
    """Resolve TradeFlow PostgreSQL DB URL from CLI arg, env var, or local dev default."""
    if db_url_override:
        return normalize_db_url(db_url_override)
    env_url = os.environ.get("TRADEFLOW_DB_URL", "").strip()
    if env_url:
        return normalize_db_url(env_url)
    pg_user = os.environ.get("POSTGRES_USER", "tradeflow")
    pg_password = os.environ.get("POSTGRES_PASSWORD", "tradeflow_dev_pw")
    return f"postgresql+psycopg://{pg_user}:{pg_password}@localhost:5432/tradeflow"


def index_sample_knowledge(
    db: Session,
    *,
    knowledge_dir: Path | None = None,
    force: bool = False,
    embedding_driver: EmbeddingDriver | None = None,
    settings: Settings | None = None,
    verbose: bool = True,
) -> IndexSampleSummary:
    """Idempotently index all 5 canonical sample knowledge PDFs into `db`."""
    resolved_dir = resolve_sample_knowledge_dir(knowledge_dir)
    manager = db.execute(
        select(User).where(User.email == "manager@tradeflow.local")
    ).scalar_one_or_none()

    indexed_count = 0
    skipped_count = 0
    reindexed_count = 0
    total_chunks = 0

    for entry in SAMPLE_KNOWLEDGE_CATALOG:
        pdf_path = resolved_dir / entry.filename
        if not pdf_path.is_file():
            raise FileNotFoundError(
                f"Missing sample knowledge PDF: {pdf_path}. "
                "Run scripts/generate_sample_knowledge_pdfs.py first."
            )

        pdf_bytes = pdf_path.read_bytes()
        digest = hashlib.sha256(pdf_bytes).hexdigest().lower()

        if force:
            existing_rows = list(
                db.execute(
                    select(KnowledgeDocument).where(
                        (KnowledgeDocument.file_sha256 == digest)
                        | (KnowledgeDocument.original_filename == entry.filename)
                    )
                ).scalars()
            )
            if existing_rows:
                for existing in existing_rows:
                    delete_knowledge_document(
                        db,
                        knowledge_doc_id=existing.id,
                        settings=settings,
                    )
                reindexed_count += 1

        try:
            doc = index_knowledge_pdf_bytes(
                db,
                content=pdf_bytes,
                original_filename=entry.filename,
                title=entry.title,
                category=entry.category,
                uploaded_by=manager,
                file_sha256=digest,
                embedding_driver=embedding_driver,
                settings=settings,
            )
            indexed_count += 1
            total_chunks += doc.chunk_count
            if verbose:
                action = "RE-INDEXED" if force and reindexed_count else "INDEXED"
                print(
                    f"[index_sample_knowledge] {action} {entry.filename} "
                    f"(doc_id={doc.id}, category={doc.category}, "
                    f"pages={doc.page_count}, chunks={doc.chunk_count})"
                )
        except ConflictError as exc:
            if exc.code != "DUPLICATE_KNOWLEDGE_DOCUMENT":
                raise
            skipped_count += 1
            existing_id = exc.details.get("existing_knowledge_doc_id")
            if verbose:
                print(
                    f"[index_sample_knowledge] SKIP {entry.filename} "
                    f"(already indexed, doc_id={existing_id})"
                )

    return IndexSampleSummary(
        indexed_count=indexed_count,
        skipped_count=skipped_count,
        reindexed_count=reindexed_count,
        total_chunks=total_chunks,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Index the 5 canonical sample internal knowledge PDFs into TradeFlow AI RAG."
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help="Override TRADEFLOW_DB_URL",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Delete and re-index sample PDFs that are already present in the database",
    )
    parser.add_argument(
        "--skip-if-no-key",
        action="store_true",
        help="Exit 0 with a friendly notice when GEMINI_API_KEY is unset or blank",
    )
    parser.add_argument(
        "--knowledge-dir",
        default=None,
        help="Override path to sample_data/knowledge directory",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        msg = (
            "[index_sample_knowledge] GEMINI_API_KEY is unset or blank. "
            "Configure GEMINI_API_KEY before indexing sample RAG knowledge PDFs."
        )
        if args.skip_if_no_key:
            print(msg)
            return 0
        print(msg, file=sys.stderr)
        return 1

    db_url = resolve_tradeflow_db_url(args.db_url)
    knowledge_dir = resolve_sample_knowledge_dir(args.knowledge_dir)
    settings = Settings(
        TRADEFLOW_DB_URL=db_url,
        GEMINI_API_KEY=api_key,
    )
    driver = GeminiEmbeddingDriver(api_key=api_key)

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(
        bind=engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        with SessionLocal() as db:
            summary = index_sample_knowledge(
                db,
                knowledge_dir=knowledge_dir,
                force=args.force,
                embedding_driver=driver,
                settings=settings,
                verbose=True,
            )
    finally:
        engine.dispose()

    print(
        f"[index_sample_knowledge] Complete: indexed={summary.indexed_count}, "
        f"skipped={summary.skipped_count}, total_new_chunks={summary.total_chunks}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
