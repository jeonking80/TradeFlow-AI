"""Deterministic reversible PII masking/restoration before external LLM & embedding API calls.

Security Hardening S2:
- Masks sensitive PII (email addresses, Korean RRNs, bank account / IBAN numbers,
  and phone / fax numbers) with deterministic sequential placeholder tokens
  (`[EMAIL_1]`, `[RRN_1]`, `[ACCOUNT_1]`, `[PHONE_1]`) before transmitting text
  to external Gemini LLM or embedding endpoints.
- Stateful per-request/run `PiiMasker` guarantees identical values map to the exact same
  placeholder token across prompts, retrieved context, and tool responses, enabling clean
  lossless restoration on responses and tool call arguments.
- Carefully avoids false positives on marine trade & engineering identifiers such as HS codes
  (`8413.60`, `9026.20`), part numbers (`HP-200`, `MP-900`, `HP-200A-KIT`), ISO dates
  (`2026-12-14`), document numbers (`RFQ-2026-001`, `CASE-2026-001`), and monetary amounts
  (`3,800.00`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.operations import SystemSetting

logger = logging.getLogger(__name__)

# 1. Email addresses (handles trailing sentence periods and multi-part TLDs)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9_%+-])"
    r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
    r"(?![A-Za-z0-9_@%+-]|\.[A-Za-z0-9])"
)

# 1b. Korean Resident Registration Number (주민등록번호: YYMMDD-[1-4]XXXXXX)
# Runs BEFORE generic bank-account and phone masking so RRNs always become [RRN_N].
_KR_RRN_RE = re.compile(
    r"(?<![\dA-Za-z\-])"
    r"(?:[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01]))-[1-4][0-9]{6}"
    r"(?![\dA-Za-z\-])"
)

# 2a. Labeled bank account numbers (preserve label prefix, mask only the account value)
# Matches: "Account No.: 110-123-456789", "Account Number: 1234 5678 9012",
#          "Account #: 1234567890", "계좌번호: 110-123-456789", "계좌: 1002-123-456789"
_LABELED_ACCOUNT_RE = re.compile(
    r"(?P<label>(?:Account\s*(?:No\.?|Number|#)|계좌(?:번호)?)\s*[:\-]?\s*)"
    r"(?P<value>[0-9][0-9\- ]{6,22}[0-9])"
    r"(?![0-9A-Za-z\-])",
    re.IGNORECASE,
)

# 2b. IBAN numbers (ISO 13616: 2 uppercase country letters + 2 check digits + 10..30 BBAN chars)
# Supports both compact (`DE89370400440532013000`) and space/hyphen-grouped
# (`DE89 3704 0044 0532 0130 00`, `GB29 NWBK 6016 1331 9268 19`).
# Grouped form requires the final group to contain at least one digit so trailing words
# like "USD" or "SWIFT" are never consumed.
_IBAN_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:"
    r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}"
    r"|"
    r"[A-Z]{2}\d{2}(?:[ -][A-Z0-9]{2,4}){2,6}[ -][A-Z0-9]*\d[A-Z0-9]*"
    r")"
    r"(?![A-Za-z0-9])"
)

# 3a. International phone / fax numbers (+CC ...)
# Matches: +65-6000-1001, +60-3-0000-2002, +82-51-000-0101, +82-10-1234-5678,
#          +1 (415) 555-0199, +49 40 12345678
_INTL_PHONE_RE = re.compile(
    r"(?<![\dA-Za-z+])"
    r"\+\d{1,3}"
    r"(?:[ .-]*\(\d{1,4}\)|[ .-]+\d{1,4})"
    r"(?:[ .-]+\d{2,8}){1,3}"
    r"(?![\dA-Za-z])"
)

# 3a-compact. Unseparated international phone numbers with leading '+'
# Matches: +6561234567, +821012345678, +14155550199
_INTL_PHONE_COMPACT_RE = re.compile(
    r"(?<![\dA-Za-z+])"
    r"\+[1-9]\d{7,14}"
    r"(?![\dA-Za-z])"
)

# 3b. Korean domestic mobile / landline / fax numbers
# Matches: 010-1234-5678, 011-234-5678, 02-1234-5678, 051-740-1234, (051) 740-1234, 070-1234-5678
_KR_PHONE_RE = re.compile(
    r"(?<![\dA-Za-z\-])"
    r"(?:"
    r"\((?:02|0[3-6]\d)\)[ .-]?\d{3,4}[ .-]\d{4}"
    r"|"
    r"(?:01[016789]|02|0[3-6]\d|070|080|050\d)[ .-]\d{3,4}[ .-]\d{4}"
    r")"
    r"(?![\dA-Za-z\-])"
)

# 3b-compact. Unseparated Korean mobile phone numbers
# Matches: 01012345678, 0119876543
_KR_MOBILE_COMPACT_RE = re.compile(
    r"(?<![\dA-Za-z\-])"
    r"01[016789]\d{7,8}"
    r"(?![\dA-Za-z\-])"
)

# 3c. Formatted international phone numbers without leading '+'
# Matches realistic country-code formatted numbers (9..14 total digits):
#   82-51-000-0101, 82-10-1234-5678, 65-6123-4567, 1-415-555-0199,
#   44-20-7946-0958, 81-3-1234-5678, 60-3-0000-2002
# Constrains prefixes to 1-2 digit country codes and consistent separators so 3-4 digit
# Korean bank account prefixes (110-, 1002-, 301-, 123-), HS codes (8413.60), dates,
# UUIDs, and prices are never falsely matched.
_INTL_PHONE_NO_PLUS_RE = re.compile(
    r"(?<![\dA-Za-z\-$€£¥])(?<!\d\.)"
    r"(?:1|3[0-9]|4[0-9]|6[0-6]|8[1246])"
    r"(?:"
    r"(?P<sep>[ .-])\d{1,4}(?P=sep)\d{2,4}(?:(?P=sep)\d{2,4})?"
    r"|"
    r" \d{1,4}-\d{2,4}(?:-\d{2,4})?"
    r")"
    r"(?![\dA-Za-z\-]|\.\d)"
)

# 4. Unlabeled Korean 3- or 4-segment bank account numbers (e.g., 110-123-456789,
#    1002-123-456789, 123-45-678901, 301-1234-5678-91).
# Runs AFTER RRN and phone masking so RRNs ([RRN_N]) and phones ([PHONE_N]) are already
# replaced, and requires >= 10 total digits + non-date structure.
_KR_BANK_ACCOUNT_RE = re.compile(
    r"(?<![\dA-Za-z\-])"
    r"(\d{3,4}-\d{2,6}-\d{4,7}(?:-\d{2,4})?)"
    r"(?![\dA-Za-z\-])"
)

# Guard against ISO or reversed dates (YYYY-MM-DD / DD-MM-YYYY)
_DATE_LIKE_RE = re.compile(r"^(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$")


def _digit_count(value: str) -> int:
    return sum(1 for ch in value if ch.isdigit())


@dataclass(frozen=True)
class PiiMaskResult:
    """Result of masking PII in a text string."""

    masked_text: str
    token_map: dict[str, str]
    redaction_count: int


class PiiMasker:
    """Stateful per-request/run deterministic PII masker with lossless restoration.

    Repeated identical PII values within the same masker instance always map to the
    exact same placeholder token (e.g., `[EMAIL_1]`).
    """

    def __init__(self) -> None:
        self._value_to_token: dict[tuple[str, str], str] = {}
        self._token_to_value: dict[str, str] = {}
        self._counters: dict[str, int] = {"EMAIL": 0, "RRN": 0, "ACCOUNT": 0, "PHONE": 0}
        self._redaction_count: int = 0

    @property
    def token_map(self) -> dict[str, str]:
        """Return a shallow copy of placeholder-token -> original-value mappings."""
        return dict(self._token_to_value)

    @property
    def redaction_count(self) -> int:
        """Total number of PII occurrences masked across all calls on this instance."""
        return self._redaction_count

    @property
    def unique_redaction_count(self) -> int:
        """Number of distinct PII values masked by this instance."""
        return len(self._token_to_value)

    def _register_token(self, category: str, original_value: str) -> str:
        key = (category, original_value)
        existing = self._value_to_token.get(key)
        if existing is not None:
            return existing
        next_idx = self._counters.get(category, 0) + 1
        self._counters[category] = next_idx
        token = f"[{category}_{next_idx}]"
        self._value_to_token[key] = token
        self._token_to_value[token] = original_value
        return token

    def mask_text_with_stats(self, text: str) -> PiiMaskResult:
        """Mask emails, RRNs, bank accounts/IBANs, and phones in `text`, returning stats."""
        if not text:
            return PiiMaskResult(masked_text=text, token_map=self.token_map, redaction_count=0)

        local_count = 0

        def _replace_email(match: re.Match[str]) -> str:
            nonlocal local_count
            local_count += 1
            return self._register_token("EMAIL", match.group(0))

        def _replace_kr_rrn(match: re.Match[str]) -> str:
            nonlocal local_count
            local_count += 1
            return self._register_token("RRN", match.group(0))

        def _replace_labeled_account(match: re.Match[str]) -> str:
            nonlocal local_count
            raw_val = match.group("value").strip()
            if _digit_count(raw_val) < 8:
                return match.group(0)
            local_count += 1
            token = self._register_token("ACCOUNT", raw_val)
            return f"{match.group('label')}{token}"

        def _replace_iban(match: re.Match[str]) -> str:
            nonlocal local_count
            candidate = match.group(0)
            alnum = re.sub(r"[ -]", "", candidate)
            if not (14 <= len(alnum) <= 34) or _digit_count(alnum) < 6:
                return candidate
            local_count += 1
            return self._register_token("ACCOUNT", candidate)

        def _replace_intl_phone(match: re.Match[str]) -> str:
            nonlocal local_count
            candidate = match.group(0)
            digits = _digit_count(candidate)
            if not (8 <= digits <= 15):
                return candidate
            local_count += 1
            return self._register_token("PHONE", candidate)

        def _replace_kr_phone(match: re.Match[str]) -> str:
            nonlocal local_count
            local_count += 1
            return self._register_token("PHONE", match.group(0))

        def _replace_intl_phone_no_plus(match: re.Match[str]) -> str:
            nonlocal local_count
            candidate = match.group(0)
            if _DATE_LIKE_RE.match(candidate):
                return candidate
            digits = _digit_count(candidate)
            if not (9 <= digits <= 14):
                return candidate
            local_count += 1
            return self._register_token("PHONE", candidate)

        def _replace_kr_account(match: re.Match[str]) -> str:
            nonlocal local_count
            candidate = match.group(1)
            if _DATE_LIKE_RE.match(candidate):
                return candidate
            if _digit_count(candidate) < 10:
                return candidate
            local_count += 1
            return self._register_token("ACCOUNT", candidate)

        masked = _EMAIL_RE.sub(_replace_email, text)
        masked = _KR_RRN_RE.sub(_replace_kr_rrn, masked)
        masked = _LABELED_ACCOUNT_RE.sub(_replace_labeled_account, masked)
        masked = _IBAN_RE.sub(_replace_iban, masked)
        masked = _INTL_PHONE_RE.sub(_replace_intl_phone, masked)
        masked = _INTL_PHONE_COMPACT_RE.sub(_replace_intl_phone, masked)
        masked = _KR_PHONE_RE.sub(_replace_kr_phone, masked)
        masked = _KR_MOBILE_COMPACT_RE.sub(_replace_kr_phone, masked)
        masked = _INTL_PHONE_NO_PLUS_RE.sub(_replace_intl_phone_no_plus, masked)
        masked = _KR_BANK_ACCOUNT_RE.sub(_replace_kr_account, masked)

        self._redaction_count += local_count
        return PiiMaskResult(
            masked_text=masked,
            token_map=self.token_map,
            redaction_count=local_count,
        )

    def mask_text(self, text: str) -> str:
        """Mask PII in `text` and return only the masked string."""
        return self.mask_text_with_stats(text).masked_text

    def restore_text(self, text: str) -> str:
        """Restore all placeholder tokens recorded by this masker back to original values."""
        return restore_pii(text, self._token_to_value)

    def mask_structure(self, obj: Any) -> Any:
        """Recursively mask PII in all string values inside a JSON-like structure."""
        return mask_pii_in_structure(obj, self)

    def restore_structure(self, obj: Any) -> Any:
        """Recursively restore PII tokens in all string values inside a JSON-like structure."""
        return restore_pii_in_structure(obj, self._token_to_value)


def mask_pii(text: str) -> PiiMaskResult:
    """One-shot convenience helper returning `PiiMaskResult(masked_text, token_map, count)`."""
    masker = PiiMasker()
    return masker.mask_text_with_stats(text)


def restore_pii(text: str, token_map: Mapping[str, str]) -> str:
    """Restore placeholder tokens in `text` using a single-pass deterministic substitution."""
    if not text or not token_map:
        return text
    # Sort longest tokens first so e.g. [EMAIL_10] is matched before [EMAIL_1]
    escaped = "|".join(re.escape(tok) for tok in sorted(token_map, key=len, reverse=True))
    pattern = re.compile(escaped)
    return pattern.sub(lambda m: token_map[m.group(0)], text)


def mask_pii_in_structure(obj: Any, masker: PiiMasker) -> Any:
    """Recursively mask string values in dicts, lists, and tuples using `masker`."""
    if obj is None or isinstance(obj, (int, float, bool)):
        return obj
    if isinstance(obj, str):
        return masker.mask_text(obj)
    if isinstance(obj, list):
        return [mask_pii_in_structure(item, masker) for item in obj]
    if isinstance(obj, tuple):
        return tuple(mask_pii_in_structure(item, masker) for item in obj)
    if isinstance(obj, dict):
        return {k: mask_pii_in_structure(v, masker) for k, v in obj.items()}
    return obj


def restore_pii_in_structure(obj: Any, token_map: Mapping[str, str]) -> Any:
    """Recursively restore placeholder tokens in string values of dicts, lists, and tuples."""
    if not token_map or obj is None or isinstance(obj, (int, float, bool)):
        return obj
    if isinstance(obj, str):
        return restore_pii(obj, token_map)
    if isinstance(obj, list):
        return [restore_pii_in_structure(item, token_map) for item in obj]
    if isinstance(obj, tuple):
        return tuple(restore_pii_in_structure(item, token_map) for item in obj)
    if isinstance(obj, dict):
        return {k: restore_pii_in_structure(v, token_map) for k, v in obj.items()}
    return obj


def is_pii_masking_enabled(
    db: Session | None = None,
    *,
    settings: Settings | None = None,
) -> bool:
    """Resolve `llm_pii_masking_enabled` from `system_settings` with fail-closed prod guard.

    In `APP_ENV=production`, PII masking is ALWAYS enforced (`True`) regardless of
    database or environment toggles. In non-production environments, any unexpected
    database read failure fails closed (`True`) so raw PII is never leaked.
    """
    cfg = settings or get_settings()
    if cfg.app_env == "production":
        return True
    if db is not None:
        try:
            row = db.execute(
                select(SystemSetting).where(SystemSetting.key == "llm_pii_masking_enabled")
            ).scalar_one_or_none()
        except Exception as exc:
            logger.warning(
                "Failed to read llm_pii_masking_enabled setting (%s); failing closed to True.",
                type(exc).__name__,
            )
            return True
        if row is not None and row.value_json is not None:
            raw = row.value_json
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str):
                normalized = raw.strip().lower()
                if normalized in ("true", "1", "yes", "on"):
                    return True
                if normalized in ("false", "0", "no", "off"):
                    return False
            return bool(raw)
    return bool(cfg.llm_pii_masking_enabled)
