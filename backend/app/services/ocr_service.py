"""File validation, safe local storage, and OCR / text extraction service.

Implements the STEP 4 document ingestion pipeline (`docs/01` Section 7.1):
- Extension whitelist (.pdf, .png, .jpg, .jpeg, .tiff, .tif, .xlsx, .txt)
- 20 MB upload size guard (413 FILE_TOO_LARGE) and non-empty check
- SHA-256 hex digest computation & UUID-prefixed safe storage filename
- Multi-format extraction:
  - `.xlsx` -> openpyxl (`OPENPYXL`, confidence 100.00)
  - `.txt`  -> UTF-8 decode (`PLAIN_TEXT`, confidence 100.00)
  - Images  -> Pillow + Tesseract OCR (`TESSERACT_OCR`, average word confidence)
  - `.pdf`  -> PyMuPDF per-page check (`>= 30` meaningful chars -> direct text;
               `< 30` chars -> 300 DPI render + Tesseract OCR)
"""

from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import zipfile
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import openpyxl
import pymupdf
import pytesseract
from fastapi import UploadFile
from openpyxl.utils.exceptions import InvalidFileException
from PIL import Image, UnidentifiedImageError
from pytesseract import Output, TesseractError, TesseractNotFoundError

from app.config import Settings, get_settings
from app.core.errors import AppError, OcrUnavailableError

ExtractionMethod = Literal["PYMUPDF", "TESSERACT_OCR", "OPENPYXL", "PLAIN_TEXT"]

ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif", ".xlsx", ".txt"}
)
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".tiff", ".tif"})
MIN_TEXT_PDF_MEANINGFUL_CHARS = 30
LOW_TOKEN_CONFIDENCE_THRESHOLD = Decimal("70.00")
DECIMAL_2 = Decimal("0.01")
HUNDRED = Decimal("100.00")
ZERO = Decimal("0.00")

_SAFE_FILENAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class SavedUploadFile:
    """Metadata for a validated and safely persisted uploaded file."""

    original_filename: str
    sanitized_filename: str
    storage_path: Path
    mime_type: str
    file_size_bytes: int
    file_sha256: str


@dataclass(frozen=True)
class OcrResult:
    """Result of document text/OCR extraction."""

    raw_text: str
    extraction_method: ExtractionMethod
    ocr_confidence: Decimal
    low_confidence_tokens: list[dict[str, str]] = field(default_factory=list)
    page_count: int = 1


def _quantize_2(value: Decimal) -> Decimal:
    return value.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)


def sanitize_filename(filename: str | None) -> str:
    """Strip directory traversal components and unsafe characters from a filename."""
    raw = (filename or "document").strip()
    # Strip both POSIX and Windows directory separators
    base = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = base.lstrip(".")
    sanitized = _SAFE_FILENAME_CHARS_RE.sub("_", base).strip("_")
    if not sanitized:
        sanitized = "document"
    if len(sanitized) > 180:
        stem = Path(sanitized).stem[:150]
        suffix = Path(sanitized).suffix[:20]
        sanitized = f"{stem}{suffix}"
    return sanitized


def validate_upload_filename(
    filename: str | None,
    mime_type: str | None = None,
) -> tuple[str, str, str]:
    """Validate filename & allowed extension BEFORE reading uploaded bytes."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise AppError(
            f"Unsupported file type '{ext or 'unknown'}'. "
            f"Allowed extensions: {', '.join(sorted(ALLOWED_EXTENSIONS))}.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=422,
            details={
                "filename": safe_name,
                "extension": ext,
                "allowed_extensions": sorted(ALLOWED_EXTENSIONS),
            },
        )

    resolved_mime = (mime_type or "").strip()
    if not resolved_mime or resolved_mime == "application/octet-stream":
        guessed, _ = mimetypes.guess_type(safe_name)
        resolved_mime = guessed or "application/octet-stream"

    return safe_name, ext, resolved_mime


async def read_and_hash_upload_file(
    upload_file: UploadFile,
    *,
    safe_name: str,
    settings: Settings | None = None,
    chunk_size: int = 256 * 1024,
) -> tuple[bytes, str, int]:
    """Stream-read an UploadFile in bounded chunks, computing SHA-256 in a single pass.

    Raises 413 FILE_TOO_LARGE immediately once cumulative bytes exceed `max_upload_bytes`
    without buffering unbounded payload in memory.
    """
    cfg = settings or get_settings()
    max_bytes = cfg.max_upload_bytes
    hasher = hashlib.sha256()
    chunks: list[bytes] = []
    total_bytes = 0

    while True:
        chunk = await upload_file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise AppError(
                f"File exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
                code="FILE_TOO_LARGE",
                status_code=413,
                details={
                    "filename": safe_name,
                    "file_size_bytes": total_bytes,
                    "max_upload_bytes": max_bytes,
                },
            )
        hasher.update(chunk)
        chunks.append(chunk)

    if total_bytes == 0:
        raise AppError(
            "Uploaded file is empty.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"filename": safe_name, "file_size_bytes": 0},
        )

    return b"".join(chunks), hasher.hexdigest().lower(), total_bytes


def validate_upload_bytes(
    *,
    filename: str | None,
    content: bytes,
    mime_type: str | None = None,
    settings: Settings | None = None,
) -> tuple[str, str, str, str]:
    """Validate extension, non-emptiness, and max size; return sanitized metadata + SHA-256."""
    cfg = settings or get_settings()
    safe_name, ext, resolved_mime = validate_upload_filename(filename, mime_type)

    size_bytes = len(content)
    if size_bytes == 0:
        raise AppError(
            "Uploaded file is empty.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"filename": safe_name, "file_size_bytes": 0},
        )

    if size_bytes > cfg.max_upload_bytes:
        raise AppError(
            f"File exceeds the maximum allowed size of {cfg.max_upload_bytes // (1024 * 1024)} MB.",
            code="FILE_TOO_LARGE",
            status_code=413,
            details={
                "filename": safe_name,
                "file_size_bytes": size_bytes,
                "max_upload_bytes": cfg.max_upload_bytes,
            },
        )

    sha256_hex = hashlib.sha256(content).hexdigest().lower()
    return safe_name, ext, resolved_mime, sha256_hex


def save_validated_upload(
    *,
    original_filename: str | None,
    content: bytes,
    mime_type: str | None = None,
    settings: Settings | None = None,
    storage_dir_override: Path | None = None,
    precomputed_sha256: str | None = None,
    sanitized_filename: str | None = None,
    resolved_mime_type: str | None = None,
) -> SavedUploadFile:
    """Persist a validated uploaded file safely using a UUID-prefixed filename."""
    cfg = settings or get_settings()
    if (
        precomputed_sha256 is not None
        and sanitized_filename is not None
        and resolved_mime_type is not None
    ):
        safe_name = sanitized_filename
        resolved_mime = resolved_mime_type
        sha256_hex = precomputed_sha256
    else:
        safe_name, _ext, resolved_mime, sha256_hex = validate_upload_bytes(
            filename=original_filename,
            content=content,
            mime_type=mime_type,
            settings=cfg,
        )

    target_dir = storage_dir_override or cfg.resolved_storage_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    stored_name = f"{uuid4().hex}_{safe_name}"
    storage_path = (target_dir / stored_name).resolve()
    if storage_path.parent != target_dir.resolve():
        raise AppError(
            "Invalid target storage path.",
            code="VALIDATION_ERROR",
            status_code=400,
        )

    storage_path.write_bytes(content)

    return SavedUploadFile(
        original_filename=(original_filename or safe_name).replace("\\", "/").rsplit("/", 1)[-1][
            :255
        ],
        sanitized_filename=safe_name,
        storage_path=storage_path,
        mime_type=resolved_mime[:100],
        file_size_bytes=len(content),
        file_sha256=sha256_hex,
    )


def _run_tesseract_image_to_data(image: Image.Image) -> dict[str, list[Any]]:
    """Invoke Tesseract OCR with `eng+kor` and graceful fallback to `eng`."""
    try:
        return pytesseract.image_to_data(
            image,
            lang="eng+kor",
            output_type=Output.DICT,
        )
    except TesseractNotFoundError as exc:
        raise OcrUnavailableError(
            "Tesseract OCR binary is not installed in the current runtime environment.",
            details={"reason": "tesseract_not_found"},
        ) from exc
    except TesseractError as exc:
        err_msg = str(exc).lower()
        if "kor" in err_msg or "failed loading language" in err_msg or "tessdata" in err_msg:
            try:
                return pytesseract.image_to_data(
                    image,
                    lang="eng",
                    output_type=Output.DICT,
                )
            except TesseractNotFoundError as inner_exc:
                raise OcrUnavailableError(
                    "Tesseract OCR binary is not installed in the current runtime environment.",
                    details={"reason": "tesseract_not_found"},
                ) from inner_exc
            except TesseractError as inner_exc:
                raise OcrUnavailableError(
                    f"Tesseract OCR execution failed: {inner_exc}",
                    details={"reason": "tesseract_error"},
                ) from inner_exc
        raise OcrUnavailableError(
            f"Tesseract OCR execution failed: {exc}",
            details={"reason": "tesseract_error"},
        ) from exc


def _parse_ocr_data(
    data: dict[str, list[Any]],
) -> tuple[str, list[Decimal], list[dict[str, str]]]:
    """Parse `pytesseract.image_to_data` output into text, token confidences, and low tokens."""
    texts = data.get("text", [])
    confs = data.get("conf", [])
    blocks = data.get("block_num")
    pars = data.get("par_num")
    lines = data.get("line_num")

    has_layout = (
        isinstance(blocks, list)
        and isinstance(pars, list)
        and isinstance(lines, list)
        and len(blocks) == len(texts)
        and len(pars) == len(texts)
        and len(lines) == len(texts)
    )

    line_groups: list[tuple[tuple[int, int, int] | None, list[str]]] = []
    current_key: tuple[int, int, int] | None = None
    current_tokens: list[str] = []

    valid_confs: list[Decimal] = []
    low_tokens: list[dict[str, str]] = []

    for idx, raw_token in enumerate(texts):
        token = str(raw_token).strip() if raw_token is not None else ""
        if not token:
            continue

        raw_conf = confs[idx] if idx < len(confs) else -1
        conf_dec: Decimal | None = None
        try:
            conf_float = float(str(raw_conf).strip())
            if int(conf_float) != -1 and conf_float >= 0:
                clamped = max(0.0, min(100.0, conf_float))
                conf_dec = _quantize_2(Decimal(str(clamped)))
        except (ValueError, TypeError):
            conf_dec = None

        if conf_dec is not None:
            valid_confs.append(conf_dec)
            if conf_dec < LOW_TOKEN_CONFIDENCE_THRESHOLD:
                low_tokens.append({"text": token, "confidence": f"{conf_dec:.2f}"})

        if has_layout:
            key = (int(blocks[idx]), int(pars[idx]), int(lines[idx]))
            if current_key is None or key != current_key:
                if current_tokens:
                    line_groups.append((current_key, current_tokens))
                current_key = key
                current_tokens = [token]
            else:
                current_tokens.append(token)
        else:
            current_tokens.append(token)

    if current_tokens:
        line_groups.append((current_key, current_tokens))

    if has_layout:
        assembled_text = "\n".join(" ".join(tokens) for _, tokens in line_groups)
    else:
        assembled_text = " ".join(current_tokens)

    return assembled_text.strip(), valid_confs, low_tokens


def _average_confidence(confs: list[Decimal]) -> Decimal:
    if not confs:
        return ZERO
    total = sum(confs, Decimal("0"))
    return _quantize_2(total / Decimal(len(confs)))


def _extract_from_xlsx(file_path: Path) -> OcrResult:
    try:
        wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
    except (zipfile.BadZipFile, InvalidFileException, OSError, KeyError, ValueError) as exc:
        raise AppError(
            "Unable to parse uploaded Excel (.xlsx) file.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=422,
            details={"filename": file_path.name},
        ) from exc
    try:
        sheet_blocks: list[str] = []
        sheet_count = len(wb.sheetnames)
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_text: list[str] = [f"[Sheet: {sheet_name}]"]
            for row in ws.iter_rows(values_only=True):
                cells = [str(cell).strip() if cell is not None else "" for cell in row]
                if any(cells):
                    rows_text.append("\t".join(cells))
            if len(rows_text) > 1:
                sheet_blocks.append("\n".join(rows_text))
        return OcrResult(
            raw_text="\n\n".join(sheet_blocks).strip(),
            extraction_method="OPENPYXL",
            ocr_confidence=HUNDRED,
            low_confidence_tokens=[],
            page_count=max(sheet_count, 1),
        )
    except (zipfile.BadZipFile, InvalidFileException, OSError, KeyError, ValueError) as exc:
        raise AppError(
            "Unable to parse uploaded Excel (.xlsx) file.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=422,
            details={"filename": file_path.name},
        ) from exc
    finally:
        wb.close()


def _extract_from_txt(file_path: Path) -> OcrResult:
    raw = file_path.read_bytes().decode("utf-8", errors="replace").strip()
    return OcrResult(
        raw_text=raw,
        extraction_method="PLAIN_TEXT",
        ocr_confidence=HUNDRED,
        low_confidence_tokens=[],
        page_count=1,
    )


def _extract_from_image(file_path: Path) -> OcrResult:
    try:
        with Image.open(file_path) as img:
            rgb_img = img.convert("RGB")
            data = _run_tesseract_image_to_data(rgb_img)
    except UnidentifiedImageError as exc:
        raise AppError(
            "Unable to decode uploaded image file.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=422,
            details={"filename": file_path.name},
        ) from exc

    text_out, confs, low_tokens = _parse_ocr_data(data)
    return OcrResult(
        raw_text=text_out,
        extraction_method="TESSERACT_OCR",
        ocr_confidence=_average_confidence(confs),
        low_confidence_tokens=low_tokens,
        page_count=1,
    )


def _extract_from_pdf(file_path: Path) -> OcrResult:
    try:
        pdf_bytes = file_path.read_bytes()
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            page_count = len(doc)
            if page_count == 0:
                return OcrResult(
                    raw_text="",
                    extraction_method="PYMUPDF",
                    ocr_confidence=ZERO,
                    low_confidence_tokens=[],
                    page_count=0,
                )

            page_texts: list[str] = []
            used_ocr = False
            all_ocr_confs: list[Decimal] = []
            all_low_tokens: list[dict[str, str]] = []
            render_matrix = pymupdf.Matrix(300 / 72, 300 / 72)

            for page in doc:
                direct_text = (page.get_text("text") or "").strip()
                meaningful_text = _WHITESPACE_RE.sub("", direct_text)
                if len(meaningful_text) >= MIN_TEXT_PDF_MEANINGFUL_CHARS:
                    page_texts.append(direct_text)
                else:
                    used_ocr = True
                    pixmap = page.get_pixmap(matrix=render_matrix)
                    with Image.open(io.BytesIO(pixmap.tobytes("png"))) as page_img:
                        ocr_data = _run_tesseract_image_to_data(page_img.convert("RGB"))
                    ocr_text, page_confs, page_low_tokens = _parse_ocr_data(ocr_data)
                    if ocr_text:
                        page_texts.append(ocr_text)
                    elif direct_text:
                        page_texts.append(direct_text)
                    all_ocr_confs.extend(page_confs)
                    all_low_tokens.extend(page_low_tokens)

            combined_text = "\n\n".join(t for t in page_texts if t).strip()
            if used_ocr:
                return OcrResult(
                    raw_text=combined_text,
                    extraction_method="TESSERACT_OCR",
                    ocr_confidence=_average_confidence(all_ocr_confs),
                    low_confidence_tokens=all_low_tokens,
                    page_count=page_count,
                )

            return OcrResult(
                raw_text=combined_text,
                extraction_method="PYMUPDF",
                ocr_confidence=HUNDRED,
                low_confidence_tokens=[],
                page_count=page_count,
            )
    except (pymupdf.FileDataError, RuntimeError, OSError) as exc:
        raise AppError(
            "Unable to parse uploaded PDF file.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=422,
            details={"filename": file_path.name},
        ) from exc


def extract_text_from_file(
    file_path: str | Path,
    mime_type: str | None = None,
    filename: str | None = None,
) -> OcrResult:
    """Extract raw text and OCR confidence from PDF, image, XLSX, or TXT files."""
    path = Path(file_path)
    ext = Path(filename or path.name).suffix.lower()

    if ext == ".xlsx" or (
        mime_type and "spreadsheetml" in mime_type.lower()
    ):
        return _extract_from_xlsx(path)

    if ext == ".txt" or (mime_type and mime_type.lower().startswith("text/plain")):
        return _extract_from_txt(path)

    if ext in IMAGE_EXTENSIONS or (mime_type and mime_type.lower().startswith("image/")):
        return _extract_from_image(path)

    if ext == ".pdf" or (mime_type and "pdf" in mime_type.lower()):
        return _extract_from_pdf(path)

    raise AppError(
        f"Unsupported file type '{ext or mime_type or 'unknown'}'.",
        code="UNSUPPORTED_FILE_TYPE",
        status_code=422,
        details={"filename": filename or path.name, "mime_type": mime_type},
    )
