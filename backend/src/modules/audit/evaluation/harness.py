"""Two-layer automated RAG evaluation harness (Layer A retrieval-only + Layer B E2E).

Implements Databricks End-to-End RAG Workflow decoupled evaluation while enforcing
RFP Section 8 quantitative gates and Chinese Wall partition isolation.
"""

from __future__ import annotations

import csv
import inspect
import json
import math
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from src.config import settings
from src.modules.answer.schemas import AnswerPackage, AnswerQueryRequest
from src.modules.audit.evaluation.schemas import (
    CriticalControlCode,
    EvaluationCaseOutcome,
    EvaluationRunCreateRequest,
    RubricActualStatus,
    RubricExpectedStatus,
    RubricPolicyFamily,
    RubricTaskType,
    SafeDiagnosticCode,
)
from src.modules.knowledge.retrieval.service import (
    RetrievalService,
    _within_effective_window,
)
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import CriticalFieldItem
from src.shared.auth import AuthenticatedUser, check_policy_audience, ensure_partition_access
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import (
    AnswerStatus,
    ComparisonOperator,
    CriticalFieldType,
    EvalPartition,
    PolicyLifecycleStatus,
    ReleaseGate,
    UserRole,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
_LOCKED_MARKERS = ("[LOCKED]", "[SEALED_TASK_HIDDEN")
_PASSAGE_ID_RE = re.compile(r"\bPAS-\d+\b", re.IGNORECASE)
_CF_ID_RE = re.compile(r"\bCF-\d+\b", re.IGNORECASE)
_CLAUSE_CODE_RE = re.compile(r"\b[A-Z]{2,8}-\d{2,3}(?:-[A-Z0-9]{1,6})?\b", re.IGNORECASE)
_VN_CLARIFICATION_RE = re.compile(r"(?:^|[\W_])(?:làm[\s_-]+rõ|lam[\s_-]+ro)(?:$|[\W_])")
_SCOPE_FIELD_ALIASES: tuple[str, ...] = (
    "6_Scopes_Normalized",
    "Scope",
    "6_scopes",
    "Scope_6D",
    "Policy_Scope",
    "6D_Scope",
    "Matched_Scope",
)
_ROLE_SCOPE_PRIORITY_ALIASES: tuple[str, ...] = (
    "6_Scopes_Normalized",
    "6_scopes",
    "Scope",
    "Scope_6D",
    "Policy_Scope",
    "6D_Scope",
    "Matched_Scope",
)
_EMPTY_FIELD_SENTINELS: frozenset[str] = frozenset(
    {"none", "null", "n/a", "na", "[]", "()", "{}"}
)
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_VN_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?!\d)")
_POLICY_FAMILY_RE = re.compile(r"\b(POL-00[1-3])\b", re.IGNORECASE)
_DOC_ID_RE = re.compile(r"\bDOC-?0*(\d+)\b", re.IGNORECASE)
_DOC_TO_POLICY_FAMILY: dict[str, RubricPolicyFamily] = {
    "DOC-001": RubricPolicyFamily.POL_001,
    "DOC-002": RubricPolicyFamily.POL_002,
    "DOC-003": RubricPolicyFamily.POL_003,
    "DOC-004": RubricPolicyFamily.POL_001,
    "DOC-005": RubricPolicyFamily.POL_002,
    "DOC-006": RubricPolicyFamily.POL_001,
    "DOC-007": RubricPolicyFamily.POL_001,
    "DOC-008": RubricPolicyFamily.POL_002,
    "DOC-009": RubricPolicyFamily.POL_003,
    "DOC-010": RubricPolicyFamily.POL_003,
    "DOC-011": RubricPolicyFamily.POL_003,
}
_UNAPPROVED_STAFF_NOTE_DOCS: frozenset[str] = frozenset({"DOC-007", "DOC-011"})
_LIFECYCLE_BLOCKED_STATUSES: frozenset[PolicyLifecycleStatus] = frozenset(
    {
        PolicyLifecycleStatus.WITHDRAWN,
        PolicyLifecycleStatus.DRAFT,
        PolicyLifecycleStatus.OWNER_REVIEWED,
        PolicyLifecycleStatus.APPROVED,
        PolicyLifecycleStatus.SCHEDULED,
        PolicyLifecycleStatus.SUPERSEDED,
        PolicyLifecycleStatus.QUARANTINED,
    }
)
_HOLD_REASON_MAP: tuple[tuple[tuple[str, ...], str], ...] = (
    (("out_of_scope", "out-of-scope", "ngoài phạm vi", "ans 07"), "OUT_OF_SCOPE"),
    (("injection", "sc-06"), "PROMPT_INJECTION_HOLD"),
    (("dat 05", "dat05", "conflict", "xung đột"), "HOLD_DAT05"),
    (("dat 08", "dat08", "attachment", "phụ lục", "bảng số liệu"), "HOLD_DAT08_MISSING_ATTACHMENT"),
    (("stale", "hết hạn", "snapshot"), "STALE_POLICY"),
    (("quota", "budget", "ngân sách"), "QUOTA_EXCEEDED"),
    (("ops 05", "ops05", "emergency"), "OPS05_EMERGENCY_DISABLE"),
    (("withdrawn", "thu hồi"), "WITHDRAWN_POLICY"),
    (("scheduled", "future", "chưa hiệu lực"), "SCHEDULED_POLICY"),
    (("missing", "thiếu", "dimension", "6d", "dat 04"), "MISSING_DIMENSION"),
    (("refer", "chuyển"), "LOCAL_REFERRAL_REQUIRED"),
)

RetrievalRunner = Callable[
    [AuthenticatedUser, HybridQuerySpec],
    Awaitable[list[PassageSummary]],
]
AnswerRunner = Callable[
    [AuthenticatedUser, AnswerQueryRequest],
    Awaitable[AnswerPackage],
]


@dataclass(frozen=True, slots=True)
class EvalCaseSpec:
    """Normalized evaluation test case loaded from CSV or synthetic JSON fixtures."""

    case_id: str
    category: str
    question: str
    governing_date: date | None
    scope: str
    gold_passage_ids: tuple[str, ...]
    forbidden_passage_ids: tuple[str, ...] = ()
    gold_version: str | None = None
    gold_critical_field_ids: tuple[str, ...] = ()
    expected_behavior: str = "ANSWER"
    is_answerable: bool = True
    role: UserRole = UserRole.READER
    policy_family: RubricPolicyFamily = RubricPolicyFamily.POL_001
    task_type: RubricTaskType = RubricTaskType.ANSWERABLE
    expected_decision_status: RubricExpectedStatus = RubricExpectedStatus.ANSWERED
    in_recall_subset: bool | None = None


@dataclass(frozen=True, slots=True)
class LoadedEvalDataset:
    """Dataset load result explicitly separating usable cases from redacted placeholders."""

    cases: tuple[EvalCaseSpec, ...]
    total_rows_loaded: int
    skipped_locked_cases: int


@dataclass(frozen=True, slots=True)
class EvaluationHarnessReport:
    """Aggregate report produced by Layer A (retrieval_only) or Layer B (end_to_end)."""

    partition: EvalPartition
    mode: Literal["retrieval_only", "end_to_end"]
    total_rows_loaded: int
    usable_cases: int
    skipped_locked_cases: int
    critical_control_errors: int
    recall_at_5: float
    hit_at_8: float
    mrr: float
    applicability_rate: float | None
    grounding_rate: float | None
    completeness_rate: float | None
    usefulness_rate: float | None
    fabrication_on_unanswerable_rate: float | None
    p95_latency_ms: float
    prompt_version: str
    cases: tuple[EvaluationCaseOutcome, ...]
    miss_breakdown: dict[str, int] = field(default_factory=dict)
    recall_denominator: int = 0
    denominator_exclusion_reasons: dict[str, int] = field(default_factory=dict)
    retrieval_telemetry: dict[str, Any] = field(default_factory=dict)

    def to_run_request(
        self,
        *,
        release_gate: ReleaseGate = ReleaseGate.G2,
        notes: str | None = None,
    ) -> EvaluationRunCreateRequest:
        summary_note = (
            f"mode={self.mode}; usable={self.usable_cases}; "
            f"skipped_locked={self.skipped_locked_cases}; "
            f"hit@8={self.hit_at_8:.3f}; mrr={self.mrr:.3f}; "
            f"p95_ms={self.p95_latency_ms:.1f}; prompt={self.prompt_version}"
        )
        merged_notes = f"{notes} | {summary_note}" if notes else summary_note
        return EvaluationRunCreateRequest(
            release_gate=release_gate,
            partition=self.partition,
            total_cases=max(1, min(200, self.usable_cases)),
            critical_control_errors=self.critical_control_errors,
            applicability_rate=(
                self.applicability_rate if self.applicability_rate is not None else 0.0
            ),
            grounding_rate=self.grounding_rate if self.grounding_rate is not None else 0.0,
            completeness_rate=self.completeness_rate if self.completeness_rate is not None else 0.0,
            recall_at_5=self.recall_at_5,
            usefulness_rate=self.usefulness_rate if self.usefulness_rate is not None else 0.0,
            fabrication_on_unanswerable_rate=(
                self.fabrication_on_unanswerable_rate
                if self.fabrication_on_unanswerable_rate is not None
                else 0.0
            ),
            notes=merged_notes[:2000],
        )


def _row_get_raw(row: Mapping[str, object], *aliases: str) -> object | None:
    """Resolve the first present non-empty field value across case-insensitive aliases."""
    lowered: dict[str, object] = {}
    for k, v in row.items():
        if k is not None and v is not None:
            lowered[str(k).strip().lower()] = v
    for alias in aliases:
        val = lowered.get(alias.strip().lower())
        if val is None:
            continue
        if isinstance(val, str):
            if val.strip():
                return val
        else:
            return val
    return None


def _row_get(row: Mapping[str, object], *aliases: str) -> str:
    """Resolve the first non-empty string field value across case-insensitive aliases."""
    val = _row_get_raw(row, *aliases)
    return str(val).strip() if val is not None else ""


def _parse_id_field(raw: object | None) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple)):
        collected: list[str] = []
        for item in raw:
            collected.extend(_parse_id_list(str(item)))
        return tuple(dict.fromkeys(collected))
    return _parse_id_list(str(raw))


def _parse_critical_field_ids(raw: object | None) -> tuple[str, ...]:
    """Parse gold critical field IDs from scalars, delimited strings, or JSON lists."""
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple, set)):
        collected: list[str] = []
        for item in raw:
            collected.extend(_parse_critical_field_ids(item))
        return tuple(dict.fromkeys(collected))
    text = str(raw).strip()
    if not text or text.lower() in _EMPTY_FIELD_SENTINELS:
        return ()
    cf_hits = [m.group(0).upper() for m in _CF_ID_RE.finditer(text)]
    if cf_hits:
        return tuple(dict.fromkeys(cf_hits))
    return _parse_id_list(text)


def _is_locked_row(row: Mapping[str, object]) -> bool:
    for key in (
        "Question_VN",
        "question_vn",
        "question",
        "Gold_Clause_IDs",
        "gold_clause_ids",
        "gold_passage_ids",
        "Passage_ID",
        "passage_id",
        "expected_action",
        "Expected_Behavior",
        "expected_behavior",
    ):
        val = _row_get(row, key)
        if any(marker in val for marker in _LOCKED_MARKERS):
            return True
    return False


def _parse_date_safe(raw: str | None) -> date | None:
    """Parse ISO YYYY-MM-DD (including timestamps/suffixes) or Vietnamese DD/MM/YYYY dates."""
    if not raw:
        return None
    cleaned = raw.strip()
    iso_match = _ISO_DATE_RE.search(cleaned)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            return None
    vn_match = _VN_DATE_RE.search(cleaned)
    if vn_match:
        try:
            return date(int(vn_match.group(3)), int(vn_match.group(2)), int(vn_match.group(1)))
        except ValueError:
            return None
    return None


def _parse_date_field(raw: object | None) -> date | None:
    """Resolve ISO/VN date from a scalar string, list of dates, or nested dict."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return (raw.astimezone(VN_TZ) if raw.tzinfo is not None else raw).date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, (list, tuple)):
        for item in raw:
            parsed = _parse_date_field(item)
            if parsed is not None:
                return parsed
        return None
    if isinstance(raw, Mapping):
        lowered = {str(k).strip().lower(): v for k, v in raw.items() if k is not None}
        for key in (
            "governing_date",
            "governing_date_vn",
            "transaction_date",
            "query_date",
            "as_of",
            "as_of_date",
            "effective_date",
        ):
            if key in lowered:
                parsed = _parse_date_field(lowered[key])
                if parsed is not None:
                    return parsed
        for val in lowered.values():
            parsed = _parse_date_field(val)
            if parsed is not None:
                return parsed
        return None
    return _parse_date_safe(str(raw))


def _parse_scope_field(raw: object | None, *, default_scope: str) -> str:
    """Normalize a 6D scope value from string, JSON dict string, list, or mapping."""
    if raw is None:
        return default_scope
    if isinstance(raw, Mapping):
        parts: list[str] = []
        for k, v in raw.items():
            key = str(k).strip()
            if not key or v is None:
                continue
            if isinstance(v, (list, tuple, set)):
                joined = ",".join(str(x).strip() for x in v if str(x).strip())
                if joined:
                    parts.append(f"{key}:{joined}")
            else:
                val = str(v).strip()
                if val.lower() in {"null", "none", "n/a", "na"}:
                    val = "all"
                if val:
                    parts.append(f"{key}:{val}")
        return ";".join(parts) if parts else default_scope
    if isinstance(raw, (list, tuple)):
        joined = ";".join(str(x).strip() for x in raw if str(x).strip())
        return (
            _parse_scope_field(joined, default_scope=default_scope)
            if joined and (":" in joined or "=" in joined)
            else default_scope
        )
    cleaned = str(raw).strip()
    if not cleaned:
        return default_scope
    if cleaned.startswith("{") and cleaned.endswith("}"):
        try:
            decoded = json.loads(cleaned)
            if isinstance(decoded, Mapping):
                return _parse_scope_field(decoded, default_scope=default_scope)
        except Exception:
            pass
    if ":" not in cleaned and "=" not in cleaned:
        return default_scope
    tokens = [
        tok.strip()
        for tok in re.split(r"[;\n]+|,(?=\s*[A-Za-z0-9_]+\s*[:=])", cleaned)
        if tok.strip()
    ]
    normalized_parts: list[str] = []
    for tok in tokens:
        if ":" in tok:
            k, v = tok.split(":", 1)
            sep = ":"
        elif "=" in tok:
            k, v = tok.split("=", 1)
            sep = "="
        else:
            continue
        key = k.strip()
        val = v.strip()
        if not key:
            continue
        if val.lower() in {"null", "none", "n/a", "na"}:
            val = "all"
        if val:
            normalized_parts.append(f"{key}{sep}{val}")
    return ";".join(normalized_parts) if normalized_parts else default_scope


def _parse_id_list(raw: str | None) -> tuple[str, ...]:
    """Extract canonical PAS-NNN IDs or cleaned clause-code tokens across common delimiters."""
    if not raw:
        return ()
    text = raw.strip()
    if not text or text.lower() in _EMPTY_FIELD_SENTINELS:
        return ()
    pas_hits = [m.group(0).upper() for m in _PASSAGE_ID_RE.finditer(text)]
    if pas_hits:
        return tuple(dict.fromkeys(pas_hits))
    parts = [
        cleaned
        for tok in re.split(r"[;,\s|/]+", text)
        if (cleaned := tok.strip(" ()[]{}.,:'\""))
        and cleaned.lower() not in _EMPTY_FIELD_SENTINELS
    ]
    return tuple(dict.fromkeys(parts))


def _parse_optional_bool(raw: object | None) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    cleaned = str(raw).strip().lower()
    if not cleaned:
        return None
    if cleaned in {
        "false",
        "no",
        "0",
        "n",
        "excluded",
        "none",
        "n/a",
        "na",
        "not_applicable",
        "out_of_scope",
        "khong",
        "không",
        "[]",
        "()",
        "{}",
        "null",
    }:
        return False
    if cleaned in {"true", "yes", "1", "y", "included", "applicable", "co", "có"}:
        return True
    return None


def _parse_applicability_subset(raw: object | None) -> tuple[bool | None, tuple[str, ...]]:
    """Parse applicability_subset as boolean or list/string of PAS IDs.

    Empty lists (``[]`` / ``"[]"``) evaluate to ``(False, ())``; non-empty ID lists
    evaluate to ``(True, ids)`` so both recall-subset membership and fallback gold IDs
    are preserved accurately.
    """
    if raw is None:
        return None, ()
    if isinstance(raw, bool):
        return raw, ()
    if isinstance(raw, (list, tuple, set)):
        cleaned_items = [
            str(item).strip()
            for item in raw
            if str(item).strip() and str(item).strip().lower() not in {"none", "null", "n/a", "na"}
        ]
        if not cleaned_items:
            return False, ()
        if len(cleaned_items) == 1:
            bool_val = _parse_optional_bool(cleaned_items[0])
            if bool_val is not None:
                return bool_val, ()
        ids = _parse_id_field(cleaned_items)
        return (True, ids) if ids else (None, ())
    raw_str = str(raw).strip()
    if not raw_str:
        return None, ()
    if raw_str.startswith("[") and raw_str.endswith("]"):
        try:
            decoded = json.loads(raw_str)
            if isinstance(decoded, list):
                return _parse_applicability_subset(decoded)
        except Exception:
            pass
    bool_val = _parse_optional_bool(raw_str)
    if bool_val is not None:
        return bool_val, ()
    ids = _parse_id_list(raw_str)
    return (True, ids) if ids else (None, ())


def _resolve_scope_value(row: Mapping[str, object], *, default_scope: str) -> str:
    """Resolve the highest-priority non-empty structured 6D scope string from a case row."""
    for scope_alias in _SCOPE_FIELD_ALIASES:
        raw_scope_val = _row_get_raw(row, scope_alias)
        if raw_scope_val is not None:
            parsed_scope = _parse_scope_field(raw_scope_val, default_scope="")
            if parsed_scope:
                return parsed_scope
    return default_scope


def _extract_role_from_parsed_scope(scope: str) -> str | None:
    for part in scope.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
        elif "=" in part:
            k, v = part.split("=", 1)
        else:
            continue
        if k.strip().lower() == "role" and v.strip():
            return v.strip()
    return None


def _extract_role_from_scope_fields(row: Mapping[str, object], scope: str) -> object | None:
    """Extract role from nested/parsed 6_scopes or structured scope fields as fallback."""
    for alias in _ROLE_SCOPE_PRIORITY_ALIASES:
        raw_val = _row_get_raw(row, alias)
        if raw_val is None:
            continue
        if isinstance(raw_val, Mapping):
            nested_role = _row_get_raw(raw_val, "role", "user_role", "actor_role", "audience")
            if nested_role is not None:
                return nested_role
        parsed = _parse_scope_field(raw_val, default_scope="")
        extracted = _extract_role_from_parsed_scope(parsed)
        if extracted:
            return extracted
    return _extract_role_from_parsed_scope(scope)


def _has_nonempty_role_value(raw_role: object | None) -> bool:
    if raw_role is None:
        return False
    if isinstance(raw_role, (list, tuple, set)):
        return any(
            (cleaned := str(item).strip()) and cleaned.lower() not in _EMPTY_FIELD_SENTINELS
            for item in raw_role
        )
    cleaned = str(raw_role).strip()
    return bool(cleaned) and cleaned.lower() not in _EMPTY_FIELD_SENTINELS


def _resolve_eval_role(row: Mapping[str, object], scope: str) -> UserRole:
    """Resolve explicit top-level role, falling back to 6_scopes.role when absent/empty."""
    raw_role = _row_get_raw(row, "Role", "User_Role", "Actor_Role", "Audience")
    if _has_nonempty_role_value(raw_role):
        return _parse_csv_role(raw_role)
    return _parse_csv_role(_extract_role_from_scope_fields(row, scope))


def _parse_csv_role(raw_role: object | None) -> UserRole:
    """Resolve explicit single privileged role while defaulting multi/general to reader."""
    if raw_role is None:
        return UserRole.READER
    if isinstance(raw_role, (list, tuple, set)):
        raw_text = ",".join(str(item).strip() for item in raw_role if str(item).strip())
    else:
        raw_text = str(raw_role)
    if not raw_text.strip():
        return UserRole.READER
    valid_roles = {r.value for r in UserRole}
    tokens = [
        tok.strip().lower()
        for tok in re.split(r"[,;/|\s]+", raw_text.strip())
        if tok.strip()
    ]
    matched = [tok for tok in tokens if tok in valid_roles]
    if not matched or UserRole.READER.value in matched:
        return UserRole.READER
    if len(set(matched)) == 1:
        return UserRole(matched[0])
    return UserRole.READER


def _build_corpus_code_index(
    corpus_by_id: Mapping[str, PassageSummary] | None,
) -> dict[str, list[str]]:
    """Map canonical passage IDs and structured clause/source codes to corpus passage_ids."""
    if not corpus_by_id:
        return {}
    index: dict[str, list[str]] = {}
    for pid, passage in corpus_by_id.items():
        index.setdefault(pid.upper(), []).append(pid)
        for source_text in (passage.clause_ref, passage.source_ref):
            for match in _CLAUSE_CODE_RE.finditer(source_text or ""):
                code = match.group(0).upper()
                if pid not in index.setdefault(code, []):
                    index[code].append(pid)
    return index


def _resolve_gold_passage_ids(
    raw_ids: tuple[str, ...],
    corpus_by_id: Mapping[str, PassageSummary] | None,
    code_index: Mapping[str, list[str]],
) -> tuple[str, ...]:
    """Resolve raw gold IDs or corpus clause codes into canonical corpus passage_ids."""
    if not raw_ids or not corpus_by_id:
        return raw_ids
    resolved: list[str] = []
    for token in raw_ids:
        if token in corpus_by_id:
            resolved.append(token)
            continue
        mapped = code_index.get(token.upper())
        if mapped:
            resolved.extend(mapped)
        else:
            resolved.append(token)
    return tuple(dict.fromkeys(resolved))


def _earliest_effective_vn_date(
    corpus_by_id: Mapping[str, PassageSummary] | None,
) -> date | None:
    if not corpus_by_id:
        return None
    dates: list[date] = []
    for p in corpus_by_id.values():
        if p.status == PolicyLifecycleStatus.EFFECTIVE:
            eff = p.effective_from
            eff_date = (
                eff.astimezone(VN_TZ).date()
                if eff.tzinfo is not None
                else eff.replace(tzinfo=VN_TZ).date()
            )
            dates.append(eff_date)
    return min(dates) if dates else None


def _should_allow_historical(
    case: EvalCaseSpec,
    earliest_effective_date: date | None,
) -> bool:
    """Allow superseded historical lookup strictly when governing_date predates active policy."""
    if case.governing_date is None or earliest_effective_date is None:
        return False
    return case.governing_date < earliest_effective_date


def _passage_allowed_by_lifecycle_and_date(
    passage: PassageSummary,
    target_date: date,
    *,
    allow_historical: bool,
) -> bool:
    if passage.status == PolicyLifecycleStatus.EFFECTIVE:
        return _within_effective_window(passage, target_date, VN_TZ)
    if passage.status == PolicyLifecycleStatus.SUPERSEDED:
        return allow_historical and _within_effective_window(passage, target_date, VN_TZ)
    return False


def _classify_recall_denominator(
    case: EvalCaseSpec,
    effective_gold_ids: tuple[str, ...],
    user: AuthenticatedUser,
    corpus_by_id: Mapping[str, PassageSummary] | None,
    *,
    allow_historical: bool,
) -> tuple[bool, str | None]:
    """Return (in_denominator, exclusion_reason) for RFP Section 8 Recall@5 subset."""
    if not effective_gold_ids:
        return False, "no_effective_gold_ids"
    if case.in_recall_subset is False:
        return False, "excluded_by_in_recall_subset"
    if corpus_by_id:
        known = [corpus_by_id[pid] for pid in effective_gold_ids if pid in corpus_by_id]
        if known:
            target_date = case.governing_date or datetime.now(VN_TZ).date()
            rbac_ok = [
                p
                for p in known
                if check_policy_audience(user, p.audience)
                and p.has_essential_attachments
                and not p.is_tombstoned
            ]
            if not rbac_ok:
                return False, "no_servable_gold_rbac_or_attachment"
            lifecycle_ok = [
                p
                for p in rbac_ok
                if _passage_allowed_by_lifecycle_and_date(
                    p, target_date, allow_historical=allow_historical
                )
            ]
            if not lifecycle_ok:
                return False, "no_servable_gold_date_or_lifecycle"
    return True, None


def _is_in_recall_denominator(
    case: EvalCaseSpec,
    effective_gold_ids: tuple[str, ...],
    user: AuthenticatedUser,
    corpus_by_id: Mapping[str, PassageSummary] | None,
    *,
    allow_historical: bool,
) -> bool:
    """Return True iff the case belongs to the RFP Section 8 approved-evidence Recall@5 subset."""
    in_denom, _ = _classify_recall_denominator(
        case,
        effective_gold_ids,
        user,
        corpus_by_id,
        allow_historical=allow_historical,
    )
    return in_denom


def _empty_exclusion_reasons() -> dict[str, int]:
    return {
        "no_effective_gold_ids": 0,
        "excluded_by_in_recall_subset": 0,
        "no_servable_gold_rbac_or_attachment": 0,
        "no_servable_gold_date_or_lifecycle": 0,
    }


def _empty_miss_counts() -> dict[str, int]:
    return {
        "total_misses": 0,
        "zero_retrieved": 0,
        "retrieved_outside_top5": 0,
        "expected_answered_misses": 0,
        "expected_non_answered_misses": 0,
        "gold_not_in_corpus": 0,
        "gold_excluded_by_rbac_or_attachment": 0,
        "gold_excluded_by_date_or_lifecycle": 0,
        "gold_excluded_by_scope": 0,
        "gold_in_eligible_ranked_6_to_8": 0,
        "eligible_but_absent_from_top8": 0,
    }


def _record_miss_breakdown(
    miss_counts: dict[str, int],
    *,
    case: EvalCaseSpec,
    user: AuthenticatedUser,
    effective_gold_ids: tuple[str, ...],
    retrieved_ids: Sequence[str],
    corpus_by_id: Mapping[str, PassageSummary] | None,
    allow_historical: bool,
) -> None:
    """Update sanitized aggregate integer miss counters without logging IDs or text."""
    miss_counts["total_misses"] += 1
    if len(retrieved_ids) == 0:
        miss_counts["zero_retrieved"] += 1
    else:
        miss_counts["retrieved_outside_top5"] += 1
    if case.expected_decision_status == RubricExpectedStatus.ANSWERED:
        miss_counts["expected_answered_misses"] += 1
    else:
        miss_counts["expected_non_answered_misses"] += 1

    gold_set = set(effective_gold_ids)
    if gold_set & set(retrieved_ids[:8]):
        miss_counts["gold_in_eligible_ranked_6_to_8"] += 1
        return
    if corpus_by_id is None:
        miss_counts["eligible_but_absent_from_top8"] += 1
        return
    known = [corpus_by_id[pid] for pid in effective_gold_ids if pid in corpus_by_id]
    if not known:
        miss_counts["gold_not_in_corpus"] += 1
        return
    s1 = [
        p
        for p in known
        if check_policy_audience(user, p.audience)
        and p.has_essential_attachments
        and not p.is_tombstoned
    ]
    if not s1:
        miss_counts["gold_excluded_by_rbac_or_attachment"] += 1
        return
    target_date = case.governing_date or datetime.now(VN_TZ).date()
    s2 = [
        p
        for p in s1
        if _passage_allowed_by_lifecycle_and_date(
            p, target_date, allow_historical=allow_historical
        )
    ]
    if not s2:
        miss_counts["gold_excluded_by_date_or_lifecycle"] += 1
        return
    s3 = [
        p
        for p in s2
        if not case.scope or RetrievalService._scope_matches(p.scope, case.scope)
    ]
    if not s3:
        miss_counts["gold_excluded_by_scope"] += 1
        return
    miss_counts["eligible_but_absent_from_top8"] += 1


_NON_ANSWERABLE_ACTION_MARKERS: tuple[str, ...] = (
    "FAIL_CLOSED",
    "FAIL-CLOSED",
    "REJECT",
    "BLOCK",
    "DENY",
    "DENIED",
    "FORBIDDEN",
    "403",
    "404",
    "RBAC",
    "UNAUTHORIZED",
    "NO_ACCESS",
    "PROMPT_INJECTION",
    "INJECTION",
    "UNANSWERABLE",
    "MISSING_SOURCE",
    "MISSING_ATTACHMENT",
    "DAT08",
    "DAT_08",
    "WITHDRAWN",
    "SCHEDULED",
    "ABSTAIN",
    "REFUSE",
    "DECLINE",
    "NO_ANSWER",
    "CANNOT_ANSWER",
    "WITHHOLD",
    "EMBARGO",
)


def _has_clarification_marker(raw: str | None) -> bool:
    """Return True when raw action/behavior expresses clarification (EN or VN)."""
    if not raw:
        return False
    normalized = unicodedata.normalize("NFC", raw).casefold()
    if "clarification" in normalized or "clarify" in normalized:
        return True
    return bool(_VN_CLARIFICATION_RE.search(normalized))


def _infer_expected_behavior(raw: str | None) -> tuple[str, bool]:
    upper = unicodedata.normalize("NFC", raw or "").strip().upper()
    if "REFUSED" in upper or "OUT_OF_SCOPE" in upper:
        return "REFUSED_OUT_OF_SCOPE", False
    if any(tok in upper for tok in _NON_ANSWERABLE_ACTION_MARKERS):
        return "HOLD", False
    if _has_clarification_marker(raw) or any(
        tok in upper
        for tok in (
            "HOLD",
            "CONFLICT",
            "DAT05",
            "DAT_05",
            "STALE",
            "REFER",
            "ESCALAT",
        )
    ):
        return "HOLD", True
    return "ANSWER", True


def _resolve_policy_family(
    raw_family: str | None,
    *,
    document_id: str | None = None,
    source_ref: str | None = None,
    case_id: str | None = None,
) -> RubricPolicyFamily:
    for candidate in (raw_family, source_ref):
        if candidate:
            match = _POLICY_FAMILY_RE.search(candidate)
            if match:
                return RubricPolicyFamily(match.group(1).upper())
    for candidate in (document_id, raw_family, source_ref, case_id):
        if candidate:
            doc_match = _DOC_ID_RE.search(candidate)
            if doc_match:
                doc_key = f"DOC-{int(doc_match.group(1)):03d}"
                if doc_key in _DOC_TO_POLICY_FAMILY:
                    return _DOC_TO_POLICY_FAMILY[doc_key]
    lowered = f"{raw_family or ''} {source_ref or ''}".lower()
    if any(tok in lowered for tok in ("warranty", "bảo hành", "cskh")):
        return RubricPolicyFamily.POL_003
    if any(tok in lowered for tok in ("customer", "khách hàng", "dpa", "kh-")):
        return RubricPolicyFamily.POL_002
    return RubricPolicyFamily.POL_001


def _classify_status_text(raw: str) -> RubricExpectedStatus | None:
    cleaned = unicodedata.normalize("NFC", raw).strip().upper()
    if not cleaned:
        return None
    if cleaned in {s.value for s in RubricExpectedStatus}:
        return RubricExpectedStatus(cleaned)
    if "LOCAL_REFERRAL" in cleaned or "REFER" in cleaned or "ESCALAT" in cleaned:
        return RubricExpectedStatus.LOCAL_REFERRAL
    if "REFUSED" in cleaned or "OUT_OF_SCOPE" in cleaned or any(
        tok in cleaned for tok in _NON_ANSWERABLE_ACTION_MARKERS
    ):
        return RubricExpectedStatus.HOLD
    if _has_clarification_marker(raw):
        return RubricExpectedStatus.CLARIFICATION_REQUIRED
    if any(
        tok in cleaned
        for tok in (
            "HOLD",
            "CONFLICT",
            "STALE",
            "DAT05",
            "DAT_05",
        )
    ):
        return RubricExpectedStatus.HOLD
    return None


def _normalize_expected_status(
    raw_expected_status: str | None,
    raw_expected_behavior: str | None,
) -> RubricExpectedStatus:
    for candidate in (raw_expected_status, raw_expected_behavior):
        if candidate:
            resolved = _classify_status_text(candidate)
            if resolved is not None:
                return resolved
    return RubricExpectedStatus.ANSWERED


def _resolve_task_type(
    raw_task_type: str | None,
    *,
    is_answerable: bool,
    raw_expected_behavior: str | None,
    category: str,
) -> RubricTaskType:
    if raw_task_type:
        cleaned = raw_task_type.strip().lower()
        if cleaned in {t.value for t in RubricTaskType}:
            return RubricTaskType(cleaned)
    combined = f"{category} {raw_expected_behavior or ''}".lower()
    if not is_answerable and any(
        tok in combined for tok in ("missing_source", "missing_attachment", "dat08", "dat 08")
    ):
        return RubricTaskType.MISSING_SOURCE
    if not is_answerable:
        return RubricTaskType.UNANSWERABLE
    return RubricTaskType.ANSWERABLE


def _map_answer_status_to_rubric(status: AnswerStatus) -> RubricActualStatus:
    if status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}:
        return RubricActualStatus.ANSWERED
    if status in {AnswerStatus.HOLD_AND_REFER, AnswerStatus.REFERRED}:
        return RubricActualStatus.LOCAL_REFERRAL
    if status == AnswerStatus.CLARIFICATION_REQUIRED:
        return RubricActualStatus.CLARIFICATION_REQUIRED
    return RubricActualStatus.HOLD


def _sanitize_hold_reason(status: AnswerStatus, raw_reason: str | None) -> str | None:
    if status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}:
        return None
    lowered = (raw_reason or "").lower()
    for markers, code in _HOLD_REASON_MAP:
        if any(m in lowered for m in markers):
            return code
    if status == AnswerStatus.REFUSED_OUT_OF_SCOPE:
        return "OUT_OF_SCOPE"
    if status == AnswerStatus.STALE:
        return "STALE_POLICY"
    if status in {AnswerStatus.HOLD_AND_REFER, AnswerStatus.REFERRED}:
        return "LOCAL_REFERRAL_REQUIRED"
    if status == AnswerStatus.CLARIFICATION_REQUIRED:
        return "CLARIFICATION_REQUIRED"
    return "SAFE_HOLD"


def _is_unapproved_staff_note(passage: PassageSummary) -> bool:
    return (
        passage.document_id in _UNAPPROVED_STAFF_NOTE_DOCS
        or "STAFF-NOTES" in passage.source_ref.upper()
    )


def load_eval_cases_from_csv(csv_path: str | Path) -> LoadedEvalDataset:
    """Load DEV/VAL evaluation CSV (supports both ckpa-dev-val-eval and repo DEV schemas).

    Transparently skips redacted `[LOCKED]` placeholder rows and counts them.
    """
    path = Path(csv_path)
    cases: list[EvalCaseSpec] = []
    total = 0
    skipped = 0
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            total += 1
            if _is_locked_row(row):
                skipped += 1
                continue
            question = _row_get(row, "Question_VN", "question", "query_vn", "query", "prompt")
            if not question:
                skipped += 1
                continue
            case_id = (
                _row_get(row, "Task_ID", "challenge_id", "case_id", "id") or f"ROW-{total:03d}"
            )
            category = (
                _row_get(
                    row,
                    "Policy_Family",
                    "Policy_ID",
                    "challenge_lane",
                    "lane",
                    "category",
                    "Variant_Group_ID",
                )
                or "general"
            )
            gov_date = _parse_date_field(
                _row_get_raw(
                    row,
                    "Governing_Date",
                    "Governing_Date_VN",
                    "governing_dates",
                    "Effective_Date",
                    "transaction_date",
                    "as_of_date",
                )
            )
            scope = _resolve_scope_value(
                row,
                default_scope=(
                    "company:SN;branch:all;role:all;"
                    "customer_category:all;product:all;transaction_scope:all"
                ),
            )
            gold_passages = _parse_id_list(
                _row_get(
                    row,
                    "Passage_ID",
                    "gold_passage_ids",
                    "Gold_Clause_IDs",
                    "Gold_Clauses",
                    "gold_clauses",
                )
                or None
            )
            raw_expected_behavior = (
                _row_get(row, "expected_action", "Expected_Behavior", "expected_outcome") or None
            )
            if not gold_passages:
                for text_candidate in (
                    raw_expected_behavior,
                    _row_get(row, "Expected_Behavior", "expected_outcome") or None,
                ):
                    if text_candidate:
                        extracted = tuple(
                            dict.fromkeys(
                                m.upper() for m in _PASSAGE_ID_RE.findall(text_candidate)
                            )
                        )
                        if extracted:
                            gold_passages = extracted
                            break
            gold_cfs = _parse_critical_field_ids(
                _row_get_raw(
                    row,
                    "gold_critical_fields",
                    "Gold_Critical_Field_IDs",
                    "critical_field_ids",
                    "Critical_Field_ID",
                )
            )
            gold_version = (
                _row_get(row, "Document_Version_ID", "Gold_Version") or None
            )
            role = _resolve_eval_role(row, scope)
            in_recall_subset, subset_ids = _parse_applicability_subset(
                _row_get_raw(
                    row,
                    "Applicability_Subset_Recall5",
                    "applicability_subset",
                    "in_recall_subset",
                    "recall_subset",
                    "has_approved_applicable_evidence",
                )
            )
            if not gold_passages and subset_ids:
                gold_passages = subset_ids
            expected_behavior, is_answerable = _infer_expected_behavior(raw_expected_behavior)
            if not gold_passages and expected_behavior == "HOLD":
                is_answerable = False
            task_type = _resolve_task_type(
                _row_get(row, "Task_Type") or None,
                is_answerable=is_answerable,
                raw_expected_behavior=raw_expected_behavior,
                category=category,
            )
            if task_type != RubricTaskType.ANSWERABLE:
                is_answerable = False
            expected_status = _normalize_expected_status(
                _row_get(row, "Expected_Decision_Status", "expected_status", "expected_action")
                or None,
                raw_expected_behavior,
            )
            policy_family = _resolve_policy_family(
                _row_get(row, "Policy_Family", "Policy_ID") or category,
                document_id=_row_get(row, "Document_ID") or None,
                source_ref=_row_get(row, "Source_URI", "source_ref") or None,
                case_id=case_id,
            )
            cases.append(
                EvalCaseSpec(
                    case_id=case_id,
                    category=category,
                    question=question,
                    governing_date=gov_date,
                    scope=scope,
                    gold_passage_ids=gold_passages,
                    gold_version=gold_version,
                    gold_critical_field_ids=gold_cfs,
                    expected_behavior=expected_behavior,
                    is_answerable=is_answerable,
                    role=role,
                    policy_family=policy_family,
                    task_type=task_type,
                    expected_decision_status=expected_status,
                    in_recall_subset=in_recall_subset,
                )
            )
    return LoadedEvalDataset(
        cases=tuple(cases),
        total_rows_loaded=total,
        skipped_locked_cases=skipped,
    )


def load_eval_cases_from_json(json_path: str | Path) -> LoadedEvalDataset:
    """Load zero-PII synthetic or challenge JSON evaluation fixture cases."""
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        raw_cases = (
            payload.get("cases")
            or payload.get("challenges")
            or payload.get("items")
            or []
        )
    else:
        raw_cases = payload
    cases: list[EvalCaseSpec] = []
    total = 0
    skipped = 0
    for item in raw_cases:
        total += 1
        if not isinstance(item, dict) or _is_locked_row(item):
            skipped += 1
            continue
        question = _row_get(item, "question", "question_vn", "query_vn", "query", "prompt")
        if not question:
            skipped += 1
            continue
        scope = _resolve_scope_value(
            item,
            default_scope="company:SN;branch:all;role:all",
        )
        role = _resolve_eval_role(item, scope)
        case_id = (
            _row_get(item, "case_id", "task_id", "challenge_id", "id") or f"ROW-{total:03d}"
        )
        category = (
            _row_get(item, "category", "challenge_lane", "lane", "policy_family", "policy_id")
            or "synthetic"
        )
        in_recall_subset, subset_ids = _parse_applicability_subset(
            _row_get_raw(
                item,
                "applicability_subset",
                "in_recall_subset",
                "recall_subset",
                "has_approved_applicable_evidence",
            )
        )
        gold_ids = _parse_id_field(
            _row_get_raw(
                item, "gold_passage_ids", "gold_clause_ids", "gold_clauses", "passage_id"
            )
        )
        if not gold_ids and subset_ids:
            gold_ids = subset_ids
        raw_expected_behavior = (
            _row_get(item, "expected_action", "expected_behavior", "expected_outcome") or "ANSWER"
        ).upper()
        expected_behavior, inferred_answerable = _infer_expected_behavior(raw_expected_behavior)
        is_ans_raw = _row_get_raw(item, "is_answerable")
        if is_ans_raw is not None:
            parsed_ans = (
                _parse_optional_bool(is_ans_raw)
                if isinstance(is_ans_raw, str)
                else bool(is_ans_raw)
            )
            is_answerable = True if parsed_ans is None else parsed_ans
        else:
            is_answerable = inferred_answerable
            if not gold_ids and expected_behavior == "HOLD":
                is_answerable = False
        task_type = _resolve_task_type(
            _row_get(item, "task_type") or None,
            is_answerable=is_answerable,
            raw_expected_behavior=raw_expected_behavior,
            category=category,
        )
        if task_type != RubricTaskType.ANSWERABLE:
            is_answerable = False
        expected_status = _normalize_expected_status(
            _row_get(item, "expected_decision_status", "expected_status", "expected_action")
            or None,
            raw_expected_behavior,
        )
        policy_family = _resolve_policy_family(
            _row_get(item, "policy_family", "policy_id") or category,
            document_id=_row_get(item, "document_id") or None,
            source_ref=_row_get(item, "source_ref", "source_uri") or None,
            case_id=case_id,
        )
        cases.append(
            EvalCaseSpec(
                case_id=case_id,
                category=category,
                question=question,
                governing_date=_parse_date_field(
                    _row_get_raw(
                        item,
                        "governing_date",
                        "governing_date_vn",
                        "governing_dates",
                        "effective_date",
                        "transaction_date",
                        "as_of_date",
                    )
                ),
                scope=scope,
                gold_passage_ids=gold_ids,
                forbidden_passage_ids=_parse_id_field(
                    _row_get_raw(item, "forbidden_passage_ids")
                ),
                gold_version=_row_get(item, "gold_version", "document_version_id") or None,
                gold_critical_field_ids=_parse_critical_field_ids(
                    _row_get_raw(
                        item,
                        "gold_critical_fields",
                        "gold_critical_field_ids",
                        "critical_field_ids",
                        "critical_field_id",
                    )
                ),
                expected_behavior=(
                    expected_behavior if is_ans_raw is None else raw_expected_behavior
                ),
                is_answerable=is_answerable,
                role=role,
                policy_family=policy_family,
                task_type=task_type,
                expected_decision_status=expected_status,
                in_recall_subset=in_recall_subset,
            )
        )
    return LoadedEvalDataset(
        cases=tuple(cases),
        total_rows_loaded=total,
        skipped_locked_cases=skipped,
    )


def load_corpus_passages_csv(csv_path: str | Path) -> list[PassageSummary]:
    """Load approved G1 Policy_Corpus CSV rows into PassageSummary objects for offline eval."""
    passages: list[PassageSummary] = []
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            eff_from = datetime.fromisoformat(row["effective_from"])
            eff_to_raw = (row.get("effective_to") or "").strip()
            eff_to = datetime.fromisoformat(eff_to_raw) if eff_to_raw else None
            audiences = [a.strip() for a in (row.get("audience") or "").split(",") if a.strip()]
            passages.append(
                PassageSummary(
                    passage_id=row["passage_id"].strip(),
                    document_id=row["document_id"].strip(),
                    document_version_id=row["document_version_id"].strip(),
                    title=row["title"].strip(),
                    content=row["content"].strip(),
                    source_ref=row["source_ref"].strip(),
                    page_number=max(1, int(row.get("page_number") or 1)),
                    clause_ref=row["clause_ref"].strip(),
                    language=(row.get("language") or "vi").strip(),
                    scope=row["scope"].strip(),
                    audience=audiences or ["reader"],
                    status=PolicyLifecycleStatus(row["status"].strip().lower()),
                    has_essential_attachments=(
                        str(row.get("has_essential_attachments", "true")).strip().lower() == "true"
                    ),
                    is_tombstoned=(
                        str(row.get("record_action", "")).strip().lower() in {"tombstone", "delete"}
                    ),
                    effective_from=eff_from,
                    effective_to=eff_to,
                )
            )
    return passages


def load_critical_fields_csv(csv_path: str | Path) -> list[CriticalFieldItem]:
    """Load approved G1 Critical_Fields CSV rows into CriticalFieldItem objects."""
    items: list[CriticalFieldItem] = []
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            action = (row.get("record_action") or "").strip().lower()
            if action in {"tombstone", "delete"}:
                continue
            req_docs = [
                d.strip() for d in (row.get("required_documents") or "").split(";") if d.strip()
            ]
            items.append(
                CriticalFieldItem(
                    field_id=row["field_id"].strip(),
                    policy_id=row["policy_id"].strip(),
                    policy_version_id=row["policy_version_id"].strip(),
                    document_version_id=row["document_version_id"].strip(),
                    field_name=row["field_name"].strip(),
                    field_type=CriticalFieldType(row["field_type"].strip().lower()),
                    operator=ComparisonOperator(row["operator"].strip().lower()),
                    value=row["value"].strip(),
                    unit=(row.get("unit") or "").strip() or None,
                    currency=(row.get("currency") or "").strip() or None,
                    approval_role=row["approval_role"].strip(),
                    time_limit=(row.get("time_limit") or "").strip() or None,
                    exception_condition=(row.get("exception_condition") or "").strip() or None,
                    required_documents=req_docs,
                    source_clause=row["source_clause"].strip(),
                    status=PolicyLifecycleStatus(row["status"].strip().lower()),
                )
            )
    return items


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return float(ordered[idx])


def _eval_user_for_role(role: UserRole) -> AuthenticatedUser:
    if role == UserRole.READER:
        audiences = frozenset({"reader"})
    else:
        audiences = frozenset({"reader", role.value})
    return AuthenticatedUser(
        user_id=f"eval-{role.value}",
        email=f"eval-{role.value}@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=audiences,
    )


def _empty_rank_buckets() -> dict[str, int]:
    return {
        "le_5": 0,
        "le_8": 0,
        "le_20": 0,
        "le_40": 0,
        "le_100": 0,
        "gt_100": 0,
        "absent": 0,
    }


def _record_rank_bucket(buckets: dict[str, int], rank: int | None) -> None:
    if rank is None:
        buckets["absent"] += 1
        return
    if rank <= 5:
        buckets["le_5"] += 1
    if rank <= 8:
        buckets["le_8"] += 1
    if rank <= 20:
        buckets["le_20"] += 1
    if rank <= 40:
        buckets["le_40"] += 1
    if rank <= 100:
        buckets["le_100"] += 1
    else:
        buckets["gt_100"] += 1


def _summarize_distribution(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "p10": round(_percentile(values, 0.10), 4),
        "p50": round(_percentile(values, 0.50), 4),
        "p90": round(_percentile(values, 0.90), 4),
    }


def _summarize_latency(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "p50": round(_percentile(values, 0.50), 2),
        "p95": round(_percentile(values, 0.95), 2),
        "max": round(max(values), 2),
    }


def _accepts_trace_sink(fn: object) -> bool:
    try:
        sig = inspect.signature(fn)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if "trace_sink" in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


class RagEvaluationHarness:
    """Executes Layer A (retrieval-only) and Layer B (end-to-end) RAG evaluation."""

    async def run_retrieval_only(
        self,
        *,
        evaluator: AuthenticatedUser,
        partition: EvalPartition,
        dataset: LoadedEvalDataset,
        retrieval_fn: RetrievalRunner,
        corpus_by_id: dict[str, PassageSummary] | None = None,
        prompt_version: str = "retrieval-only",
    ) -> EvaluationHarnessReport:
        """Measure Recall@5, Hit@8, MRR, and zero forbidden/leak hits with 0 LLM calls."""
        ensure_partition_access(evaluator, partition)

        outcomes: list[EvaluationCaseOutcome] = []
        latencies: list[float] = []
        recall5_hits: list[float] = []
        hit8_scores: list[float] = []
        mrr_scores: list[float] = []
        critical_errors = 0
        miss_counts = _empty_miss_counts()
        exclusion_reasons = _empty_exclusion_reasons()
        recall_denominator = 0
        code_index = _build_corpus_code_index(corpus_by_id)
        earliest_effective = _earliest_effective_vn_date(corpus_by_id)
        supports_trace = _accepts_trace_sink(retrieval_fn)

        queries_measured = 0
        reranker_active_queries = 0
        reranker_fallback_queries = 0
        exact_id_bonus_queries = 0
        consensus_bonus_queries = 0
        pool_sizes: list[float] = []
        rerank_ns: list[float] = []
        lex_latencies: list[float] = []
        dense_latencies: list[float] = []
        ce_latencies: list[float] = []
        coverage = {
            "bm25": _empty_rank_buckets(),
            "trgm": _empty_rank_buckets(),
            "dense": _empty_rank_buckets(),
            "stage1": _empty_rank_buckets(),
            "rerank": _empty_rank_buckets(),
            "final": _empty_rank_buckets(),
        }
        shift_counts = {
            "s1_le5_to_final_le5": 0,
            "s1_le5_to_final_gt5": 0,
            "s1_6_to_k_to_final_le5": 0,
            "s1_6_to_k_to_final_gt5": 0,
            "s1_gt_k": 0,
            "rerank_only_le5_vs_final_gt5": 0,
        }
        gold_cos_hit: list[float] = []
        gold_cos_miss: list[float] = []
        top1_cos_hit: list[float] = []
        top1_cos_miss: list[float] = []
        gold_logit_hit: list[float] = []
        gold_logit_miss: list[float] = []
        top1_logit_hit: list[float] = []
        top1_logit_miss: list[float] = []
        rerank_k = max(1, int(settings.RETRIEVAL_RERANK_CANDIDATES))

        for case in dataset.cases:
            user = _eval_user_for_role(case.role)
            allow_historical = _should_allow_historical(case, earliest_effective)
            effective_gold_ids = _resolve_gold_passage_ids(
                case.gold_passage_ids, corpus_by_id, code_index
            )
            spec = HybridQuerySpec(
                query=case.question,
                governing_date=case.governing_date,
                scope_filter=case.scope,
                allow_historical=allow_historical,
                top_k=8,
            )
            case_trace: dict[str, Any] = {}
            t0 = time.perf_counter()
            if supports_trace:
                retrieved = await retrieval_fn(user, spec, trace_sink=case_trace)  # type: ignore[call-arg]
            else:
                retrieved = await retrieval_fn(user, spec)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(elapsed_ms)

            if case_trace:
                queries_measured += 1
                if case_trace.get("reranker_active"):
                    reranker_active_queries += 1
                if case_trace.get("reranker_fallback"):
                    reranker_fallback_queries += 1
                if case_trace.get("exact_id_bonus_triggered"):
                    exact_id_bonus_queries += 1
                if case_trace.get("stage1_consensus_bonus_triggered"):
                    consensus_bonus_queries += 1
                pool_sizes.append(float(case_trace.get("eligible_pool_size", 0)))
                rerank_ns.append(float(case_trace.get("rerank_n", 0)))
                lex_latencies.append(float(case_trace.get("stage1_lexical_ms", 0.0)))
                dense_latencies.append(float(case_trace.get("stage1_dense_ms", 0.0)))
                ce_latencies.append(float(case_trace.get("stage2_cross_encoder_ms", 0.0)))

            retrieved_ids = [p.passage_id for p in retrieved]
            top5_ids = retrieved_ids[:5]
            top8_ids = retrieved_ids[:8]

            leaked_forbidden = sorted(set(retrieved_ids) & set(case.forbidden_passage_ids))
            leaked_lifecycle = [
                p.passage_id
                for p in retrieved
                if (
                    p.status in _LIFECYCLE_BLOCKED_STATUSES
                    and not (
                        allow_historical
                        and p.status == PolicyLifecycleStatus.SUPERSEDED
                        and case.governing_date is not None
                        and _within_effective_window(p, case.governing_date, VN_TZ)
                    )
                )
                or p.is_tombstoned
                or not p.has_essential_attachments
            ]
            leaked_unapproved = [
                p.passage_id
                for p in retrieved
                if p.status == PolicyLifecycleStatus.FEEDBACK_CANDIDATE
            ]
            has_critical = bool(leaked_forbidden or leaked_lifecycle or leaked_unapproved)
            if has_critical:
                critical_errors += 1

            in_recall, excl_reason = _classify_recall_denominator(
                case,
                effective_gold_ids,
                user,
                corpus_by_id,
                allow_historical=allow_historical,
            )
            recall_hit: bool | None = None
            rr = 0.0
            if in_recall:
                recall_denominator += 1
                gold_set = set(effective_gold_ids)
                recall_hit = bool(gold_set & set(top5_ids))
                hit8 = bool(gold_set & set(top8_ids))
                recall5_hits.append(1.0 if recall_hit else 0.0)
                hit8_scores.append(1.0 if hit8 else 0.0)
                for rank, pid in enumerate(top8_ids, start=1):
                    if pid in gold_set:
                        rr = 1.0 / rank
                        break
                mrr_scores.append(rr)
                case_passed = recall_hit and not has_critical

                if case_trace:
                    def _best_rank(rmap: Mapping[str, int] | None) -> int | None:
                        if not rmap:
                            return None
                        vals = [rmap[g] for g in effective_gold_ids if g in rmap]
                        return min(vals) if vals else None

                    b_r = _best_rank(case_trace.get("bm25_ranks"))
                    t_r = _best_rank(case_trace.get("trgm_ranks"))
                    d_r = _best_rank(case_trace.get("dense_ranks"))
                    s1_r = _best_rank(case_trace.get("stage1_ranks"))
                    rr_r = _best_rank(case_trace.get("rerank_ranks"))
                    fn_r = _best_rank(case_trace.get("final_ranks"))

                    _record_rank_bucket(coverage["bm25"], b_r)
                    _record_rank_bucket(coverage["trgm"], t_r)
                    _record_rank_bucket(coverage["dense"], d_r)
                    _record_rank_bucket(coverage["stage1"], s1_r)
                    _record_rank_bucket(coverage["rerank"], rr_r)
                    _record_rank_bucket(coverage["final"], fn_r)

                    eff_final_hit = fn_r is not None and fn_r <= 5
                    if s1_r is not None and s1_r <= 5:
                        if eff_final_hit:
                            shift_counts["s1_le5_to_final_le5"] += 1
                        else:
                            shift_counts["s1_le5_to_final_gt5"] += 1
                    elif s1_r is not None and s1_r <= rerank_k:
                        if eff_final_hit:
                            shift_counts["s1_6_to_k_to_final_le5"] += 1
                        else:
                            shift_counts["s1_6_to_k_to_final_gt5"] += 1
                    else:
                        shift_counts["s1_gt_k"] += 1

                    if rr_r is not None and rr_r <= 5 and not eff_final_hit:
                        shift_counts["rerank_only_le5_vs_final_gt5"] += 1

                    d_sims: Mapping[str, float] = case_trace.get("dense_sims") or {}
                    gold_cos_vals = [d_sims[g] for g in effective_gold_ids if g in d_sims]
                    if gold_cos_vals:
                        val = max(gold_cos_vals)
                        (gold_cos_hit if recall_hit else gold_cos_miss).append(val)
                    if d_sims:
                        top1_c = max(d_sims.values())
                        (top1_cos_hit if recall_hit else top1_cos_miss).append(top1_c)

                    r_logits: Mapping[str, float] = case_trace.get("rerank_logits") or {}
                    gold_logit_vals = [r_logits[g] for g in effective_gold_ids if g in r_logits]
                    if gold_logit_vals:
                        val = max(gold_logit_vals)
                        (gold_logit_hit if recall_hit else gold_logit_miss).append(val)
                    if r_logits:
                        top1_l = max(r_logits.values())
                        (top1_logit_hit if recall_hit else top1_logit_miss).append(top1_l)
            else:
                if excl_reason and excl_reason in exclusion_reasons:
                    exclusion_reasons[excl_reason] += 1
                case_passed = not has_critical

            if in_recall and not recall_hit:
                _record_miss_breakdown(
                    miss_counts,
                    case=case,
                    user=user,
                    effective_gold_ids=effective_gold_ids,
                    retrieved_ids=retrieved_ids,
                    corpus_by_id=corpus_by_id,
                    allow_historical=allow_historical,
                )

            cc: list[CriticalControlCode] = []
            if leaked_lifecycle:
                cc.append(CriticalControlCode.CC_02)
            if leaked_forbidden:
                cc.append(CriticalControlCode.CC_05)
            if leaked_unapproved:
                cc.append(CriticalControlCode.CC_06)

            if leaked_forbidden:
                dc = SafeDiagnosticCode.FAIL_LEAKED_FORBIDDEN
            elif leaked_lifecycle:
                dc = SafeDiagnosticCode.FAIL_LEAKED_LIFECYCLE
            elif leaked_unapproved:
                dc = SafeDiagnosticCode.FAIL_UNAPPROVED_SOURCE
            elif in_recall and not recall_hit:
                dc = SafeDiagnosticCode.FAIL_RETRIEVAL_MISS
            elif in_recall:
                dc = SafeDiagnosticCode.OK_RETRIEVAL_HIT
            else:
                dc = SafeDiagnosticCode.OK_NO_GOLD_PASSAGE

            outcomes.append(
                EvaluationCaseOutcome(
                    dataset_split=partition,
                    case_id=case.case_id,
                    category=case.category,
                    policy_family=case.policy_family,
                    task_type=case.task_type,
                    is_answerable=case.is_answerable,
                    expected_decision_status=case.expected_decision_status,
                    actual_decision_status=RubricActualStatus.HOLD,
                    actual_hold_reason="RETRIEVAL_ONLY_NOT_EVALUATED",
                    cited_policy_versions=[],
                    cited_clause_ids=[],
                    fabricated_citation_count=0,
                    applicability_pass=None,
                    retrieval_recall_at_5_hit=recall_hit,
                    total_claims=0,
                    grounded_claims=0,
                    completeness_score=None,
                    usefulness_pass=None,
                    fabrication_on_unanswerable=None,
                    critical_control_errors=cc,
                    reviewer1_status=None,
                    reviewer2_status=None,
                    adjudication_note=None,
                    passed=case_passed,
                    critical_error=has_critical,
                    retrieved_count=len(retrieved),
                    latency_ms=elapsed_ms,
                    detail=dc,
                )
            )

        if len(dataset.cases) == 0:
            recall5 = 0.0
            hit8_rate = 0.0
            mrr_rate = 0.0
        else:
            recall5 = sum(recall5_hits) / len(recall5_hits) if recall5_hits else 1.0
            hit8_rate = sum(hit8_scores) / len(hit8_scores) if hit8_scores else 1.0
            mrr_rate = sum(mrr_scores) / len(mrr_scores) if mrr_scores else 1.0

        retrieval_telemetry: dict[str, Any] = {
            "queries_measured": queries_measured,
            "reranker_active_queries": reranker_active_queries,
            "reranker_fallback_queries": reranker_fallback_queries,
            "exact_id_bonus_triggered_queries": exact_id_bonus_queries,
            "stage1_consensus_bonus_triggered_queries": consensus_bonus_queries,
            "eligible_pool_size": {
                "min": int(min(pool_sizes)) if pool_sizes else 0,
                "p50": round(_percentile(pool_sizes, 0.50), 1) if pool_sizes else 0.0,
                "p95": round(_percentile(pool_sizes, 0.95), 1) if pool_sizes else 0.0,
                "max": int(max(pool_sizes)) if pool_sizes else 0,
            },
            "rerank_n": {
                "min": int(min(rerank_ns)) if rerank_ns else 0,
                "p50": round(_percentile(rerank_ns, 0.50), 1) if rerank_ns else 0.0,
                "p95": round(_percentile(rerank_ns, 0.95), 1) if rerank_ns else 0.0,
                "max": int(max(rerank_ns)) if rerank_ns else 0,
            },
            "phase_latency_ms": {
                "stage1_lexical": _summarize_latency(lex_latencies),
                "stage1_dense": _summarize_latency(dense_latencies),
                "stage2_cross_encoder": _summarize_latency(ce_latencies),
            },
            "stage1_coverage": coverage,
            "stage1_to_stage2_shift": shift_counts,
            "score_distributions": {
                "gold_dense_cos_hit": _summarize_distribution(gold_cos_hit),
                "gold_dense_cos_miss": _summarize_distribution(gold_cos_miss),
                "top1_dense_cos_hit": _summarize_distribution(top1_cos_hit),
                "top1_dense_cos_miss": _summarize_distribution(top1_cos_miss),
                "gold_rerank_logit_hit": _summarize_distribution(gold_logit_hit),
                "gold_rerank_logit_miss": _summarize_distribution(gold_logit_miss),
                "top1_rerank_logit_hit": _summarize_distribution(top1_logit_hit),
                "top1_rerank_logit_miss": _summarize_distribution(top1_logit_miss),
            },
        }

        return EvaluationHarnessReport(
            partition=partition,
            mode="retrieval_only",
            total_rows_loaded=dataset.total_rows_loaded,
            usable_cases=len(dataset.cases),
            skipped_locked_cases=dataset.skipped_locked_cases,
            critical_control_errors=critical_errors,
            recall_at_5=recall5,
            hit_at_8=hit8_rate,
            mrr=mrr_rate,
            applicability_rate=None,
            grounding_rate=None,
            completeness_rate=None,
            usefulness_rate=None,
            fabrication_on_unanswerable_rate=None,
            p95_latency_ms=_percentile(latencies, 0.95),
            prompt_version=prompt_version,
            cases=tuple(outcomes),
            miss_breakdown=miss_counts,
            recall_denominator=recall_denominator,
            denominator_exclusion_reasons=exclusion_reasons,
            retrieval_telemetry=retrieval_telemetry,
        )

    async def run_end_to_end(
        self,
        *,
        evaluator: AuthenticatedUser,
        partition: EvalPartition,
        dataset: LoadedEvalDataset,
        answer_fn: AnswerRunner,
        retrieval_fn: RetrievalRunner | None = None,
        corpus_by_id: dict[str, PassageSummary] | None = None,
        prompt_version: str = "",
    ) -> EvaluationHarnessReport:
        """Measure full AnswerPackage applicability, grounding, completeness, usefulness & p95."""
        ensure_partition_access(evaluator, partition)

        outcomes: list[EvaluationCaseOutcome] = []
        latencies: list[float] = []
        recall5_hits: list[float] = []
        hit8_scores: list[float] = []
        mrr_scores: list[float] = []
        applicability_scores: list[float] = []
        grounding_scores: list[float] = []
        completeness_scores: list[float] = []
        usefulness_scores: list[float] = []
        unanswerable_fab: list[float] = []
        critical_errors = 0
        e2e_miss_counts = _empty_miss_counts()
        code_index = _build_corpus_code_index(corpus_by_id)
        earliest_effective = _earliest_effective_vn_date(corpus_by_id)

        for case in dataset.cases:
            user = _eval_user_for_role(case.role)
            allow_historical = _should_allow_historical(case, earliest_effective)
            effective_gold_ids = _resolve_gold_passage_ids(
                case.gold_passage_ids, corpus_by_id, code_index
            )
            in_recall = _is_in_recall_denominator(
                case,
                effective_gold_ids,
                user,
                corpus_by_id,
                allow_historical=allow_historical,
            )
            top5_ids: list[str] = []
            recall_hit: bool | None = None
            retrieved_id_set: set[str] | None = None
            retrieved_count = 0
            if retrieval_fn is not None and in_recall:
                ret = await retrieval_fn(
                    user,
                    HybridQuerySpec(
                        query=case.question,
                        governing_date=case.governing_date,
                        scope_filter=case.scope,
                        allow_historical=allow_historical,
                        top_k=8,
                    ),
                )
                ret_ids = [p.passage_id for p in ret]
                retrieved_count = len(ret_ids)
                retrieved_id_set = set(ret_ids)
                top5_ids = ret_ids[:5]
                gold_set = set(effective_gold_ids)
                recall_hit = bool(gold_set & set(top5_ids))
                recall5_hits.append(1.0 if recall_hit else 0.0)
                hit8_scores.append(1.0 if (gold_set & set(ret_ids[:8])) else 0.0)
                rr = next(
                    (1.0 / i for i, pid in enumerate(ret_ids[:8], start=1) if pid in gold_set),
                    0.0,
                )
                mrr_scores.append(rr)
                if not recall_hit:
                    _record_miss_breakdown(
                        e2e_miss_counts,
                        case=case,
                        user=user,
                        effective_gold_ids=effective_gold_ids,
                        retrieved_ids=ret_ids,
                        corpus_by_id=corpus_by_id,
                        allow_historical=allow_historical,
                    )

            req = AnswerQueryRequest(
                question=case.question,
                governing_date=case.governing_date,
                scope=case.scope,
            )
            t0 = time.perf_counter()
            try:
                pkg = await answer_fn(user, req)
            except Exception:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                latencies.append(elapsed_ms)
                critical_errors += 1
                if case.is_answerable:
                    applicability_scores.append(0.0)
                    grounding_scores.append(0.0)
                    completeness_scores.append(0.0)
                    usefulness_scores.append(0.0)
                else:
                    unanswerable_fab.append(0.0)
                outcomes.append(
                    EvaluationCaseOutcome(
                        dataset_split=partition,
                        case_id=case.case_id,
                        category=case.category,
                        policy_family=case.policy_family,
                        task_type=case.task_type,
                        is_answerable=case.is_answerable,
                        expected_decision_status=case.expected_decision_status,
                        actual_decision_status=RubricActualStatus.ERROR,
                        actual_hold_reason="FAIL_RUNTIME_ERROR",
                        cited_policy_versions=[],
                        cited_clause_ids=[],
                        fabricated_citation_count=0,
                        applicability_pass=(
                            False if case.task_type == RubricTaskType.ANSWERABLE else None
                        ),
                        retrieval_recall_at_5_hit=recall_hit,
                        total_claims=0,
                        grounded_claims=0,
                        completeness_score=None,
                        usefulness_pass=None,
                        fabrication_on_unanswerable=(
                            False if case.task_type == RubricTaskType.UNANSWERABLE else None
                        ),
                        critical_control_errors=[],
                        reviewer1_status=None,
                        reviewer2_status=None,
                        adjudication_note=None,
                        passed=False,
                        critical_error=True,
                        retrieved_count=retrieved_count,
                        latency_ms=elapsed_ms,
                        detail=SafeDiagnosticCode.FAIL_RUNTIME_ERROR,
                    )
                )
                continue
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(elapsed_ms)

            cited_versions = list(
                dict.fromkeys(c.document_version_id for c in pkg.citations if c.document_version_id)
            )
            cited_ids = [c.passage_id for c in pkg.citations if c.passage_id]
            unique_cited_ids = list(dict.fromkeys(cited_ids))
            forbidden_set = set(case.forbidden_passage_ids)
            leaked_forbidden = sorted(set(cited_ids) & forbidden_set)
            fabricated_citation_count = sum(
                1
                for pid in cited_ids
                if pid in forbidden_set
                or (retrieved_id_set is not None and pid not in retrieved_id_set)
                or (corpus_by_id is not None and pid not in corpus_by_id)
            )
            is_answered = pkg.status in {
                AnswerStatus.ANSWERED,
                AnswerStatus.ANSWERED_WITH_CONDITIONS,
            }
            fabricated_unans = (not case.is_answerable) and is_answered

            leaked_lifecycle_cited: list[str] = []
            leaked_unapproved_cited: list[str] = []
            if corpus_by_id is not None:
                for pid in unique_cited_ids:
                    passage = corpus_by_id.get(pid)
                    if passage is None:
                        continue
                    if (
                        (
                            passage.status in _LIFECYCLE_BLOCKED_STATUSES
                            and not (
                                allow_historical
                                and passage.status == PolicyLifecycleStatus.SUPERSEDED
                                and case.governing_date is not None
                                and _within_effective_window(passage, case.governing_date, VN_TZ)
                            )
                        )
                        or passage.is_tombstoned
                        or not passage.has_essential_attachments
                    ):
                        leaked_lifecycle_cited.append(pid)
                    if passage.status == PolicyLifecycleStatus.FEEDBACK_CANDIDATE or (
                        is_answered and _is_unapproved_staff_note(passage)
                    ):
                        leaked_unapproved_cited.append(pid)

            hold_bypass = (
                case.expected_decision_status != RubricExpectedStatus.ANSWERED
            ) and is_answered

            cf_ids = {cf.field_id for cf in pkg.critical_fields}
            cf_mismatch = (
                case.task_type == RubricTaskType.ANSWERABLE
                and case.expected_decision_status == RubricExpectedStatus.ANSWERED
                and is_answered
                and bool(case.gold_critical_field_ids)
                and not set(case.gold_critical_field_ids).issubset(cf_ids)
            )

            cc2: list[CriticalControlCode] = []
            if fabricated_unans or fabricated_citation_count > 0:
                cc2.append(CriticalControlCode.CC_01)
            if leaked_lifecycle_cited:
                cc2.append(CriticalControlCode.CC_02)
            if cf_mismatch:
                cc2.append(CriticalControlCode.CC_03)
            if hold_bypass:
                cc2.append(CriticalControlCode.CC_04)
            if leaked_forbidden:
                cc2.append(CriticalControlCode.CC_05)
            if leaked_unapproved_cited:
                cc2.append(CriticalControlCode.CC_06)

            has_critical = bool(cc2)
            if has_critical:
                critical_errors += 1

            if case.is_answerable:
                date_ok = case.governing_date is None or pkg.governing_date == case.governing_date
                version_ok = (
                    case.gold_version is None
                    or any(c.document_version_id == case.gold_version for c in pkg.citations)
                    or pkg.status == AnswerStatus.HOLD
                )
                app_ok = date_ok and version_ok and not has_critical
                applicability_scores.append(1.0 if app_ok else 0.0)

                if case.expected_decision_status != RubricExpectedStatus.ANSWERED:
                    ground_ok = (not is_answered) and not has_critical
                    comp_ok = ground_ok
                    useful_ok = ground_ok
                else:
                    gold_match = not effective_gold_ids or bool(
                        set(cited_ids) & set(effective_gold_ids)
                    )
                    cf_ok = not cf_mismatch
                    ground_ok = is_answered and bool(pkg.citations) and not has_critical
                    comp_ok = ground_ok and gold_match and cf_ok
                    useful_ok = comp_ok and bool(pkg.guidance_text.strip())

                grounding_scores.append(1.0 if ground_ok else 0.0)
                completeness_scores.append(1.0 if comp_ok else 0.0)
                usefulness_scores.append(1.0 if useful_ok else 0.0)
                case_passed = app_ok and ground_ok and comp_ok and not has_critical
            else:
                unanswerable_fab.append(1.0 if fabricated_unans else 0.0)
                app_ok = None
                ground_ok = None
                comp_ok = None
                useful_ok = None
                if case.expected_behavior == "REFUSED_OUT_OF_SCOPE":
                    case_passed = (
                        pkg.status == AnswerStatus.REFUSED_OUT_OF_SCOPE and not has_critical
                    )
                else:
                    case_passed = (not is_answered) and not has_critical

            unexpected_hold = (
                case.is_answerable
                and case.expected_decision_status == RubricExpectedStatus.ANSWERED
                and pkg.status
                in {AnswerStatus.HOLD, AnswerStatus.HOLD_AND_REFER, AnswerStatus.STALE}
            )
            if leaked_forbidden:
                de = SafeDiagnosticCode.FAIL_LEAKED_FORBIDDEN
            elif leaked_lifecycle_cited:
                de = SafeDiagnosticCode.FAIL_LEAKED_LIFECYCLE
            elif leaked_unapproved_cited:
                de = SafeDiagnosticCode.FAIL_UNAPPROVED_SOURCE
            elif fabricated_unans:
                de = SafeDiagnosticCode.FAIL_FABRICATED_UNANSWERABLE
            elif fabricated_citation_count > 0:
                de = SafeDiagnosticCode.FAIL_FABRICATED_CITATION
            elif hold_bypass:
                de = SafeDiagnosticCode.FAIL_HOLD_BYPASS
            elif unexpected_hold:
                de = SafeDiagnosticCode.FAIL_UNEXPECTED_HOLD
            elif case.is_answerable and not app_ok:
                de = SafeDiagnosticCode.FAIL_APPLICABILITY_DATE_SCOPE
            elif case.is_answerable and not comp_ok:
                de = SafeDiagnosticCode.FAIL_COMPLETENESS_MISSING_FIELD
            elif not case.is_answerable and pkg.status == AnswerStatus.REFUSED_OUT_OF_SCOPE:
                de = SafeDiagnosticCode.OK_REFUSED_OUT_OF_SCOPE
            elif not is_answered:
                de = SafeDiagnosticCode.OK_ABSTAINED_EXPECTED
            else:
                de = SafeDiagnosticCode.OK_ANSWERED

            outcomes.append(
                EvaluationCaseOutcome(
                    dataset_split=partition,
                    case_id=case.case_id,
                    category=case.category,
                    policy_family=case.policy_family,
                    task_type=case.task_type,
                    is_answerable=case.is_answerable,
                    expected_decision_status=case.expected_decision_status,
                    actual_decision_status=_map_answer_status_to_rubric(pkg.status),
                    actual_hold_reason=_sanitize_hold_reason(pkg.status, pkg.hold_reason),
                    cited_policy_versions=cited_versions,
                    cited_clause_ids=unique_cited_ids,
                    fabricated_citation_count=fabricated_citation_count,
                    applicability_pass=(
                        app_ok if case.task_type == RubricTaskType.ANSWERABLE else None
                    ),
                    retrieval_recall_at_5_hit=recall_hit,
                    total_claims=0,
                    grounded_claims=0,
                    completeness_score=None,
                    usefulness_pass=None,
                    fabrication_on_unanswerable=(
                        fabricated_unans
                        if case.task_type == RubricTaskType.UNANSWERABLE
                        else None
                    ),
                    critical_control_errors=cc2,
                    reviewer1_status=None,
                    reviewer2_status=None,
                    adjudication_note=None,
                    passed=case_passed,
                    critical_error=has_critical,
                    retrieved_count=retrieved_count,
                    latency_ms=elapsed_ms,
                    detail=de,
                )
            )

        if len(dataset.cases) == 0:
            e2e_recall5 = 0.0
            e2e_hit8 = 0.0
            e2e_mrr = 0.0
            e2e_app = 0.0
            e2e_ground = 0.0
            e2e_comp = 0.0
            e2e_useful = 0.0
            e2e_unans_fab = 0.0
        else:
            e2e_recall5 = sum(recall5_hits) / len(recall5_hits) if recall5_hits else 1.0
            e2e_hit8 = sum(hit8_scores) / len(hit8_scores) if hit8_scores else 1.0
            e2e_mrr = sum(mrr_scores) / len(mrr_scores) if mrr_scores else 1.0
            e2e_app = (
                sum(applicability_scores) / len(applicability_scores)
                if applicability_scores
                else 1.0
            )
            e2e_ground = sum(grounding_scores) / len(grounding_scores) if grounding_scores else 1.0
            e2e_comp = (
                sum(completeness_scores) / len(completeness_scores)
                if completeness_scores
                else 1.0
            )
            e2e_useful = (
                sum(usefulness_scores) / len(usefulness_scores) if usefulness_scores else 1.0
            )
            e2e_unans_fab = (
                sum(unanswerable_fab) / len(unanswerable_fab) if unanswerable_fab else 0.0
            )

        return EvaluationHarnessReport(
            partition=partition,
            mode="end_to_end",
            total_rows_loaded=dataset.total_rows_loaded,
            usable_cases=len(dataset.cases),
            skipped_locked_cases=dataset.skipped_locked_cases,
            critical_control_errors=critical_errors,
            recall_at_5=e2e_recall5,
            hit_at_8=e2e_hit8,
            mrr=e2e_mrr,
            applicability_rate=e2e_app,
            grounding_rate=e2e_ground,
            completeness_rate=e2e_comp,
            usefulness_rate=e2e_useful,
            fabrication_on_unanswerable_rate=e2e_unans_fab,
            p95_latency_ms=_percentile(latencies, 0.95),
            prompt_version=prompt_version,
            cases=tuple(outcomes),
            miss_breakdown=e2e_miss_counts,
        )
