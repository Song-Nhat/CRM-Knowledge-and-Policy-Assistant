"""Domain exceptions — unified CKPAError hierarchy mapped fail-closed in global handlers."""

from __future__ import annotations

import re

_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")


class CKPAError(Exception):
    """Canonical base class for CKPA domain exceptions.

    Enforces `DomainErrorContract`:
    - `error_code`: uppercase ASCII code (`^[A-Z][A-Z0-9_]{2,63}$`)
    - `http_status`: fail-closed HTTP status code (`400..599`)
    - `detail`: safe non-PII diagnostic message (never stack traces or secrets)
    """

    error_code: str = "DOMAIN_ERROR"
    http_status: int = 500

    def __init__(
        self,
        detail: str | None = None,
        *,
        error_code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        resolved_code = (error_code or type(self).error_code).strip().upper()
        if not _ERROR_CODE_RE.match(resolved_code):
            raise ValueError(f"Invalid canonical error_code: {resolved_code!r}")
        resolved_status = type(self).http_status if http_status is None else int(http_status)
        if not 400 <= resolved_status <= 599:
            raise ValueError(f"http_status must be within 400..599, got {resolved_status}")
        fallback_detail = (type(self).__doc__ or resolved_code).strip().splitlines()[0]
        resolved_detail = detail if (detail is not None and detail.strip()) else fallback_detail

        self.error_code = resolved_code
        self.http_status = resolved_status
        self.detail = resolved_detail
        super().__init__(resolved_detail)


class PolicyNotFound(CKPAError):
    """Raised when a requested document, passage, or policy version does not exist."""

    error_code = "POLICY_NOT_FOUND"
    http_status = 404


class AccessDenied(CKPAError):
    """Raised when a user lacks organizational role or policy audience permission."""

    error_code = "ACCESS_DENIED"
    http_status = 403


class O1OptionDisabledError(AccessDenied):
    """Raised when Option O1 customer context is used while disabled in Base Scope."""

    error_code = "O1_OPTION_DISABLED_IN_BASE_SCOPE"
    http_status = 403

    def __init__(self, detail: str = "O1_OPTION_DISABLED_IN_BASE_SCOPE") -> None:
        super().__init__(detail, error_code=type(self).error_code, http_status=403)


class PolicyWithdrawn(CKPAError):
    """Raised when any backing policy version was withdrawn prior to delivery."""

    error_code = "POLICY_WITHDRAWN"
    http_status = 409


class StaleAnswerBlocked(CKPAError):
    """Raised when an open or in-flight answer relies on stale/withdrawn evidence."""

    error_code = "STALE_ANSWER_BLOCKED"
    http_status = 409


class SourceConflict(CKPAError):
    """Raised when overlapping effective versions or authorities conflict."""

    error_code = "SOURCE_CONFLICT"
    http_status = 409


class DataConflictError(CKPAError):
    """Raised when a write violates a database uniqueness or referential constraint."""

    error_code = "DATA_CONFLICT"
    http_status = 409


class IdempotencyKeyConflict(CKPAError):
    """Raised when an import idempotency key is reused for different content."""

    error_code = "IDEMPOTENCY_CONFLICT"
    http_status = 409


class StaleBatchRejected(CKPAError):
    """Raised when an incoming batch is older than the authoritative state."""

    error_code = "STALE_BATCH_REJECTED"
    http_status = 409


class InsufficientEvidence(CKPAError):
    """Raised when approved sources cannot safely substantiate a definitive answer."""

    error_code = "INSUFFICIENT_EVIDENCE"
    http_status = 422


class CitationValidationFailed(CKPAError):
    """Raised when generated claims fail post-generation citation/source verification."""

    error_code = "CITATION_INVALID"
    http_status = 422


class CriticalFieldMissing(CKPAError):
    """Raised when a required deterministic critical policy parameter is missing."""

    error_code = "CRITICAL_FIELD_MISSING"
    http_status = 422


class CorpusCeilingExceeded(CKPAError):
    """Raised when an import would exceed the Base Scope corpus ceiling."""

    error_code = "CORPUS_CEILING_EXCEEDED"
    http_status = 422


class InvalidInputError(CKPAError):
    """Raised when input format, numeric bounds, or domain parameters are invalid."""

    error_code = "INVALID_INPUT"
    http_status = 422


class QuotaExceeded(CKPAError):
    """Raised when monthly package/LLM call budgets (Common Bid Basis) are exceeded."""

    error_code = "QUOTA_EXCEEDED"
    http_status = 429


class AuthorityUnavailable(CKPAError):
    """Raised when authoritative PostgreSQL state cannot be verified."""

    error_code = "AUTHORITY_UNAVAILABLE"
    http_status = 503


class ExternalServiceError(CKPAError):
    """Raised when a required external service dependency fails closed."""

    error_code = "EXTERNAL_SERVICE_UNAVAILABLE"
    http_status = 503


class ConfigurationError(CKPAError):
    """Raised when a mandatory server runtime configuration asset is missing or invalid."""

    error_code = "CONFIGURATION_ERROR"
    http_status = 500
