"""Active PII redaction pipeline backed by Google Cloud DLP with local deterministic fallback.

Scrubs sensitive traveler information (emails, phone numbers, credit card numbers,
passport numbers, SSNs, and API secrets) BEFORE any payload is written to structured
logs, OpenTelemetry span attributes, or long-term memory storage.
"""

from __future__ import annotations

import re
from typing import Any, Protocol

from tripcraft_agent.config import settings

DEFAULT_DLP_INFO_TYPES: list[str] = [
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD_NUMBER",
    "PASSPORT",
    "US_SOCIAL_SECURITY_NUMBER",
    "DATE_OF_BIRTH",
]

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PASSPORT_RE = re.compile(
    r"(?i)\b(?:passport(?:\s*(?:number|no\.?|#|id))?\s*[:#=-]?\s*)([A-Z]{1,2}\d{6,9}|\d{9})\b"
)
_MRZ_PASSPORT_RE = re.compile(r"\bP<[A-Z]{3}[A-Z<]{10,40}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\w)"
)
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_API_SECRET_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z\-_]{30,45}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|Bearer\s+[A-Za-z0-9\-._~+/]+=*)\b"
)


def _passes_luhn(digits: str) -> bool:
    """Validate candidate credit card digits with the Luhn checksum algorithm."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


class DlpClientProtocol(Protocol):
    """Minimal protocol for injecting/mocking Google Cloud DLP clients."""

    def deidentify_content(self, request: dict[str, Any]) -> Any: ...


class PIIRedactor:
    """Scrubs sensitive PII via Google Cloud DLP and deterministic regex safeguards."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enable_cloud_dlp: bool = False,
        info_types: list[str] | None = None,
        dlp_client: DlpClientProtocol | None = None,
    ) -> None:
        self._project_id = project_id
        self._enable_cloud_dlp = enable_cloud_dlp
        self._info_types = info_types or list(DEFAULT_DLP_INFO_TYPES)
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> DlpClientProtocol:
        if self._dlp_client is None:
            from google.cloud import dlp_v2

            self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _redact_with_cloud_dlp(self, text: str) -> str:
        """Call Google Cloud DLP `deidentify_content` replacing findings with infoType tags."""
        client = self._get_dlp_client()
        parent = f"projects/{self._project_id}/locations/global"
        request = {
            "parent": parent,
            "inspect_config": {
                "info_types": [{"name": info_type} for info_type in self._info_types]
            },
            "deidentify_config": {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            },
            "item": {"value": text},
        }
        response = client.deidentify_content(request=request)
        return str(response.item.value)

    @staticmethod
    def _redact_local_patterns(text: str) -> str:
        """Apply deterministic regex and Luhn-validated redaction rules."""
        scrubbed = _API_SECRET_RE.sub("[REDACTED_SECRET]", text)
        scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
        scrubbed = _SSN_RE.sub("[REDACTED_SSN]", scrubbed)
        scrubbed = _MRZ_PASSPORT_RE.sub("[REDACTED_PASSPORT]", scrubbed)
        scrubbed = _PASSPORT_RE.sub("passport [REDACTED_PASSPORT]", scrubbed)

        def _replace_card(match: re.Match[str]) -> str:
            raw = match.group(0)
            digits = re.sub(r"[^0-9]", "", raw)
            if _passes_luhn(digits):
                return "[REDACTED_CREDIT_CARD]"
            return raw

        scrubbed = _CARD_CANDIDATE_RE.sub(_replace_card, scrubbed)
        scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
        return scrubbed

    def redact_text(self, text: str) -> str:
        """Redact all sensitive PII from a string.

        When `enable_cloud_dlp=True` and `project_id` is configured, invokes Google
        Cloud DLP first and always runs deterministic local rules as defense-in-depth.
        """
        if not text:
            return text

        working = text
        if self._enable_cloud_dlp and self._project_id:
            try:
                working = self._redact_with_cloud_dlp(working)
            except Exception:
                # Never allow DLP transport errors to leak unredacted PII
                working = text

        return self._redact_local_patterns(working)

    def redact_payload(self, value: Any) -> Any:
        """Recursively scrub strings inside nested dicts, lists, and tuples."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {k: self.redact_payload(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_payload(item) for item in value)
        return value

    def contains_pii(self, text: str) -> bool:
        """Return True if the text contains any locally detectable PII or secret."""
        return self._redact_local_patterns(text) != text


_redactor_singleton: PIIRedactor | None = None


def get_pii_redactor() -> PIIRedactor:
    """Return the shared configured `PIIRedactor` instance."""
    global _redactor_singleton
    if _redactor_singleton is None:
        _redactor_singleton = PIIRedactor(
            project_id=settings.gcp_project,
            enable_cloud_dlp=settings.enable_cloud_dlp,
        )
    return _redactor_singleton
