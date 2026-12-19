#!/usr/bin/env python3
"""CKPA-123 (G3-AC02, G3-AC05): Read-only audit for task_id linkage, Active Refresh, and ANS 04.

Strictly READ-ONLY verification tool for Sprint 7 Batch 1 (P01-P06) and Session P04:
1. Verifies task_id (distinct_task_id) continuity across ask / follow-up / regenerate chains,
   orphan/NULL prevention, multi-user isolation, cumulative UsageCostMeter rows, and Section 2
   bounds (<= 2 LLM calls/package, <= 6,000 input / <= 900 output tokens).
2. Verifies Active View Refresh contract (60s polling interval) and stale invalidation linkage
   against ChangeImpactReport rows.
3. Verifies ANS 04 deterministic critical fields against the approved `critical_fields` table
   (0 fabricated / altered fields) and flags untraceable quantitative claims or arithmetic in
   LLM-generated `guidance_text`.

Never writes to the inspected database, never calls any LLM, and masks user IDs / PII in reports.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from src.modules.answer.validation.service import (  # noqa: E402
    ValidationService,
    _contains_numeric_token,
    _normalize_numeric_text,
    _normalize_numeric_token,
)
from src.modules.policy.schemas import CriticalFieldItem  # noqa: E402
from src.shared.constants import ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS  # noqa: E402
from src.shared.enums import (  # noqa: E402
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
)
from src.shared.pii_guard import scan_query_for_pii  # noqa: E402

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
MAX_CALLS_PER_PACKAGE = 2
MAX_INPUT_TOKENS = 6000
MAX_OUTPUT_TOKENS = 900
EXPECTED_ACTIVE_REFRESH_SECONDS = 60

_UNPUBLISHED_OR_WITHDRAWN_CF_STATUSES: frozenset[str] = frozenset(
    {
        PolicyLifecycleStatus.DRAFT.value,
        PolicyLifecycleStatus.OWNER_REVIEWED.value,
        PolicyLifecycleStatus.APPROVED.value,
        PolicyLifecycleStatus.WITHDRAWN.value,
        PolicyLifecycleStatus.QUARANTINED.value,
        PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
    }
)

_ANSWERED_STATUSES: frozenset[str] = frozenset({"answered", "answered_with_conditions"})

# Match quantitative values accompanied by units, currency, percentages, or comparison operators,
# while avoiding document/clause identifiers (DOC-001, Điều 1.2, CF-004, OPS 08).
_QUANT_WITH_UNIT_RE = re.compile(
    r"(?<![A-Za-zÀ-ỹ0-9\-/])"
    r"(\d+(?:[.,_]\d+)*)\s*"
    r"(%|tỷ|ty|triệu|trieu|nghìn|nghin|ngàn|ngan|k\b|vnd|vnđ|usd|kw|w\b|"
    r"giờ|gio|h\b|phút|phut|ngày|ngay|tháng|thang|năm|nam)",
    re.IGNORECASE,
)
_ARITHMETIC_EXPR_RE = re.compile(
    r"(\d+(?:[.,]\d+)?\s*%?\s*[+\-*/×÷]\s*\d+(?:[.,]\d+)?\s*%?(?:\s*=\s*\d+(?:[.,]\d+)?\s*%?)?)"
)
_CODE_REF_NUMBER_RE = re.compile(
    r"\b(?:DOC|PAS|CF|VER|POL|SOP|OPS|ANS|KNW|DAT|SEC|SC|CKPA|TASK|ANS|USR)-?\d+",
    re.IGNORECASE,
)
_CLAUSE_LABEL_RE = re.compile(
    r"\b(?:Điều|Khoản|Mục|Phụ lục|Trang|Section)\s+\d+(?:[.,]\d+)*",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b")

_CF_COMPARE_FIELDS: tuple[str, ...] = (
    "policy_id",
    "policy_version_id",
    "document_version_id",
    "field_name",
    "field_type",
    "operator",
    "value",
    "unit",
    "currency",
    "approval_role",
    "time_limit",
    "exception_condition",
    "source_clause",
)


@dataclass(frozen=True, slots=True)
class AuditFinding:
    finding_id: str
    category: str  # linkage | usage_meter | active_refresh | ans04
    code: str
    severity: str  # CRITICAL_GATE | HIGH | MEDIUM
    answer_package_id: str | None
    task_id: str | None
    actor_masked: str | None
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AuditSummary:
    data_source: str
    is_mock_or_temp: bool
    scope_window_vn: str
    total_answer_packages_in_scope: int
    inspected_answer_packages: int
    total_distinct_tasks: int
    total_usage_meter_rows: int
    total_critical_fields_in_table: int
    total_change_impact_reports: int
    linkage_findings_count: int
    usage_meter_findings_count: int
    active_refresh_findings_count: int
    ans04_findings_count: int
    critical_gate_findings_count: int
    passed: bool
    findings: list[AuditFinding] = field(default_factory=list)
    task_usage_rollup: list[dict[str, Any]] = field(default_factory=list)
    static_contract_checks: dict[str, Any] = field(default_factory=dict)


def _mask_actor(user_id: str | None) -> str | None:
    if not user_id:
        return None
    digest = hashlib.sha256(user_id.strip().encode("utf-8")).hexdigest()[:8].upper()
    return f"USR-{digest}"


def _redact_text(text: str | None) -> str:
    if not text:
        return ""
    return scan_query_for_pii(text).redacted_preview


def _parse_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(VN_TZ)
    return dt.astimezone(VN_TZ)


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "t", "yes", "y"}


def _parse_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    return int(value)


def _parse_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    return float(value)


def _parse_json_obj(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    return json.loads(str(value))


def _norm_opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _normalize_cf_dict(raw: dict[str, Any], *, from_db_table: bool) -> dict[str, Any]:
    field_id = str(raw.get("field_id") or raw.get("id") or "").strip()
    req_docs_raw = raw.get("required_documents")
    if isinstance(req_docs_raw, str):
        req_docs = [p.strip() for p in req_docs_raw.split(";") if p.strip()]
    elif isinstance(req_docs_raw, list):
        req_docs = [str(p).strip() for p in req_docs_raw if str(p).strip()]
    else:
        req_docs = []

    return {
        "field_id": field_id,
        "policy_id": str(raw.get("policy_id") or "").strip(),
        "policy_version_id": str(raw.get("policy_version_id") or "").strip(),
        "document_version_id": str(raw.get("document_version_id") or "").strip(),
        "field_name": str(raw.get("field_name") or "").strip(),
        "field_type": str(raw.get("field_type") or "").strip().lower(),
        "operator": str(raw.get("operator") or "").strip().lower(),
        "value": str(raw.get("value") or "").strip(),
        "unit": _norm_opt_str(raw.get("unit")),
        "currency": _norm_opt_str(raw.get("currency")),
        "approval_role": str(raw.get("approval_role") or "").strip(),
        "time_limit": _norm_opt_str(raw.get("time_limit")),
        "exception_condition": _norm_opt_str(raw.get("exception_condition")),
        "required_documents": req_docs,
        "source_clause": str(raw.get("source_clause") or "").strip(),
        "status": str(raw.get("status") or "").strip().lower(),
        "is_tombstoned": _parse_bool(raw.get("is_tombstoned", False)) if from_db_table else False,
    }


def _to_critical_field_item(cf: dict[str, Any]) -> CriticalFieldItem | None:
    try:
        return CriticalFieldItem(
            field_id=cf["field_id"],
            policy_id=cf["policy_id"],
            policy_version_id=cf["policy_version_id"],
            document_version_id=cf["document_version_id"],
            field_name=cf["field_name"],
            field_type=CriticalFieldType(cf["field_type"]),
            operator=ComparisonOperator(cf["operator"]),
            value=cf["value"],
            unit=cf["unit"],
            currency=cf["currency"],
            approval_role=cf["approval_role"],
            time_limit=cf["time_limit"],
            exception_condition=cf["exception_condition"],
            required_documents=list(cf["required_documents"]),
            source_clause=cf["source_clause"],
            status=PolicyLifecycleStatus(cf["status"]),
        )
    except Exception:
        return None


def _extract_quantitative_tokens(text: str) -> list[tuple[str, str]]:
    """Extract (raw_snippet, normalized_numeric_token) pairs from prose text."""
    if not text:
        return []
    cleaned = _CODE_REF_NUMBER_RE.sub(" ", text)
    cleaned = _CLAUSE_LABEL_RE.sub(" ", cleaned)
    cleaned = _DATE_RE.sub(" ", cleaned)
    tokens: list[tuple[str, str]] = []
    for match in _QUANT_WITH_UNIT_RE.finditer(cleaned):
        raw_snippet = match.group(0).strip()
        norm = _normalize_numeric_token(raw_snippet)
        if not norm:
            continue
        try:
            Decimal(norm)
        except InvalidOperation:
            continue
        tokens.append((raw_snippet, norm))
    return tokens


def _collect_allowed_numeric_corpus(
    *,
    package_payload: dict[str, Any],
    pkg_cfs: list[dict[str, Any]],
    passages_by_id: dict[str, dict[str, Any]],
    original_question: str,
) -> str:
    """Build normalized text corpus of authoritative numbers allowed in guidance_text."""
    parts: list[str] = [original_question]
    for cf in pkg_cfs:
        parts.extend(
            [
                cf.get("value") or "",
                cf.get("unit") or "",
                cf.get("currency") or "",
                cf.get("time_limit") or "",
                cf.get("exception_condition") or "",
            ]
        )
    for quote_text in package_payload.get("verbatim_quotes") or []:
        parts.append(str(quote_text))
    for citation in package_payload.get("citations") or []:
        if isinstance(citation, dict):
            parts.append(str(citation.get("quoted_text") or ""))
            pid = str(citation.get("passage_id") or "")
            if pid and pid in passages_by_id:
                parts.append(str(passages_by_id[pid].get("content") or ""))
    snap_age = package_payload.get("snapshot_age_hours")
    if snap_age is not None:
        parts.append(str(snap_age))
    return _normalize_numeric_text(" \n ".join(parts))


def _load_table_from_export_dir(export_dir: Path, table_name: str) -> list[dict[str, Any]]:
    for ext in (".jsonl", ".json", ".csv"):
        candidate = export_dir / f"{table_name}{ext}"
        if not candidate.is_file():
            continue
        if ext == ".jsonl":
            rows: list[dict[str, Any]] = []
            for line in candidate.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped:
                    rows.append(json.loads(stripped))
            return rows
        if ext == ".json":
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                return [dict(item) for item in loaded]
            if isinstance(loaded, dict) and table_name in loaded:
                return [dict(item) for item in loaded[table_name]]
            raise ValueError(f"Unsupported JSON shape in {candidate}")
        with candidate.open("r", encoding="utf-8", newline="") as fh:
            return [dict(row) for row in csv.DictReader(fh)]
    return []


def load_dataset_from_export_dir(export_dir: Path) -> dict[str, list[dict[str, Any]]]:
    tables = (
        "answer_packages",
        "answer_citations",
        "usage_cost_meters",
        "critical_fields",
        "policy_versions",
        "change_impact_reports",
        "audit_logs",
        "passages",
    )
    return {name: _load_table_from_export_dir(export_dir, name) for name in tables}


def load_dataset_from_sqlite_ro(sqlite_path: Path) -> dict[str, list[dict[str, Any]]]:
    resolved = sqlite_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite file not found: {resolved}")
    uri = f"file:{quote(resolved.as_posix())}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        existing_tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        data: dict[str, list[dict[str, Any]]] = {}
        for table in (
            "answer_packages",
            "answer_citations",
            "usage_cost_meters",
            "critical_fields",
            "policy_versions",
            "change_impact_reports",
            "audit_logs",
            "passages",
        ):
            if table not in existing_tables:
                data[table] = []
                continue
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            data[table] = [dict(r) for r in rows]
        return data
    finally:
        conn.close()


async def _load_dataset_from_postgres_ro(database_url: str) -> dict[str, list[dict[str, Any]]]:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    normalized_url = database_url.strip()
    if normalized_url.startswith("postgresql://"):
        normalized_url = "postgresql+asyncpg://" + normalized_url[len("postgresql://") :]
    elif normalized_url.startswith("postgresql+psycopg://"):
        normalized_url = "postgresql+asyncpg://" + normalized_url[len("postgresql+psycopg://") :]

    engine = create_async_engine(
        normalized_url,
        echo=False,
        connect_args={
            "timeout": 5,
            "server_settings": {"default_transaction_read_only": "on"},
        },
    )
    try:
        data: dict[str, list[dict[str, Any]]] = {}
        async with engine.connect() as conn:
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            existing_res = await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = current_schema()"
                )
            )
            existing_tables = {row[0] for row in existing_res.fetchall()}
            for table in (
                "answer_packages",
                "answer_citations",
                "usage_cost_meters",
                "critical_fields",
                "policy_versions",
                "change_impact_reports",
                "audit_logs",
                "passages",
            ):
                if table not in existing_tables:
                    data[table] = []
                    continue
                res = await conn.execute(text(f"SELECT * FROM {table}"))
                data[table] = [dict(row._mapping) for row in res.fetchall()]
        return data
    finally:
        await engine.dispose()


def inspect_static_active_refresh_contract(repo_root: Path = _REPO_ROOT) -> dict[str, Any]:
    """Read-only check that backend & frontend Active View Refresh intervals match 60s."""
    chat_file = repo_root / "frontend" / "src" / "app" / "chat" / "page.tsx"
    evidence_file = repo_root / "frontend" / "src" / "app" / "evidence" / "page.tsx"
    drawer_file = repo_root / "frontend" / "src" / "components" / "EvidenceDrawer.tsx"

    def _has_60s_ms(path: Path) -> bool | None:
        if not path.is_file():
            return None
        content = path.read_text(encoding="utf-8", errors="ignore")
        return "60_000" in content or "60000" in content

    return {
        "backend_active_view_refresh_interval_seconds": ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        "backend_matches_60s": (
            ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS == EXPECTED_ACTIVE_REFRESH_SECONDS
        ),
        "frontend_chat_60s_present": _has_60s_ms(chat_file),
        "frontend_evidence_60s_present": _has_60s_ms(evidence_file),
        "frontend_drawer_60s_present": _has_60s_ms(drawer_file),
    }


def run_audit(
    dataset: dict[str, list[dict[str, Any]]],
    *,
    data_source: str,
    is_mock_or_temp: bool = False,
    since_vn: datetime | None = None,
    until_vn: datetime | None = None,
    sample_limit: int | None = None,
    repo_root: Path = _REPO_ROOT,
) -> AuditSummary:
    """Execute read-only linkage, Usage Meter, Active Refresh, and ANS 04 verification."""
    findings: list[AuditFinding] = []
    seq = 0

    def _add(
        category: str,
        code: str,
        severity: str,
        detail: str,
        *,
        answer_package_id: str | None = None,
        task_id: str | None = None,
        actor_masked: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        nonlocal seq
        seq += 1
        findings.append(
            AuditFinding(
                finding_id=f"P04-F{seq:04d}",
                category=category,
                code=code,
                severity=severity,
                answer_package_id=answer_package_id,
                task_id=task_id,
                actor_masked=actor_masked,
                detail=detail,
                evidence=evidence or {},
            )
        )

    all_packages = list(dataset.get("answer_packages") or [])
    scoped_packages: list[dict[str, Any]] = []
    for row in all_packages:
        created_vn = _parse_dt(row.get("created_at"))
        if since_vn is not None and (created_vn is None or created_vn < since_vn):
            continue
        if until_vn is not None and (created_vn is None or created_vn > until_vn):
            continue
        scoped_packages.append(row)

    scoped_packages.sort(
        key=lambda r: (
            _parse_dt(r.get("created_at")) or datetime.min.replace(tzinfo=VN_TZ),
            str(r.get("id") or ""),
        )
    )
    total_in_scope = len(scoped_packages)
    if sample_limit is not None and sample_limit > 0 and len(scoped_packages) > sample_limit:
        inspected_packages = scoped_packages[:sample_limit]
    else:
        inspected_packages = scoped_packages

    inspected_ids = {str(p.get("id") or "") for p in inspected_packages}

    usage_rows = list(dataset.get("usage_cost_meters") or [])
    meters_by_pkg: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in usage_rows:
        pkg_id = _norm_opt_str(m.get("answer_package_id"))
        if pkg_id:
            meters_by_pkg[pkg_id].append(m)

    audit_rows = list(dataset.get("audit_logs") or [])
    audit_by_pkg: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in audit_rows:
        if str(a.get("resource_type") or "") == "answer_package":
            rid = _norm_opt_str(a.get("resource_id"))
            if rid:
                audit_by_pkg[rid].append(a)

    cf_by_id: dict[str, dict[str, Any]] = {}
    for raw_cf in dataset.get("critical_fields") or []:
        norm_cf = _normalize_cf_dict(raw_cf, from_db_table=True)
        if norm_cf["field_id"]:
            cf_by_id[norm_cf["field_id"]] = norm_cf

    pv_by_id: dict[str, dict[str, Any]] = {
        str(pv.get("id") or ""): pv
        for pv in (dataset.get("policy_versions") or [])
        if pv.get("id")
    }
    passages_by_id: dict[str, dict[str, Any]] = {
        str(ps.get("id") or ""): ps
        for ps in (dataset.get("passages") or [])
        if ps.get("id")
    }

    citations_by_pkg: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cit in dataset.get("answer_citations") or []:
        apid = _norm_opt_str(cit.get("answer_package_id"))
        if apid:
            citations_by_pkg[apid].append(cit)

    # 1. Task linkage & Usage Meter verification
    users_by_task: dict[str, set[str]] = defaultdict(set)
    pkg_by_id: dict[str, dict[str, Any]] = {}
    task_rollup_map: dict[str, dict[str, Any]] = {}

    for pkg in inspected_packages:
        pkg_id = str(pkg.get("id") or "").strip()
        pkg_by_id[pkg_id] = pkg
        task_id = _norm_opt_str(pkg.get("task_id"))
        user_id = _norm_opt_str(pkg.get("user_id"))
        masked_user = _mask_actor(user_id)
        payload = _parse_json_obj(pkg.get("package_payload"), {})
        if not isinstance(payload, dict):
            payload = {}

        if not task_id:
            _add(
                "linkage",
                "TASK_ID_NULL_OR_EMPTY",
                "HIGH",
                "AnswerPackage has NULL or empty task_id.",
                answer_package_id=pkg_id,
                task_id=task_id,
                actor_masked=masked_user,
            )
        else:
            if user_id:
                users_by_task[task_id].add(user_id)
            payload_task_id = _norm_opt_str(payload.get("task_id"))
            if payload_task_id and payload_task_id != task_id:
                _add(
                    "linkage",
                    "TASK_ID_PAYLOAD_MISMATCH",
                    "HIGH",
                    "Column task_id differs from package_payload.task_id.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={"column_task_id": task_id, "payload_task_id": payload_task_id},
                )

            rollup = task_rollup_map.setdefault(
                task_id,
                {
                    "task_id": task_id,
                    "actor_masked": masked_user,
                    "answer_package_count": 0,
                    "usage_meter_rows": 0,
                    "total_llm_calls": 0,
                    "total_input_tokens": 0,
                    "total_output_tokens": 0,
                    "total_estimated_cost_vnd": 0.0,
                },
            )
            rollup["answer_package_count"] += 1

        # Explicit follow-up / regenerate parent linkage marker (if present in audit metadata)
        for aud in audit_by_pkg.get(pkg_id, []):
            meta = _parse_json_obj(aud.get("metadata_json"), {})
            if isinstance(meta, dict):
                parent_tid = _norm_opt_str(meta.get("parent_task_id"))
                if parent_tid and task_id and parent_tid != task_id:
                    _add(
                        "linkage",
                        "FOLLOWUP_OR_REGEN_TASK_ID_MISMATCH",
                        "HIGH",
                        "Follow-up/regenerate created a different task_id from parent task.",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"parent_task_id": parent_tid, "actual_task_id": task_id},
                    )

        # Usage Meter reconciliation for this AnswerPackage
        pkg_meters = meters_by_pkg.get(pkg_id, [])
        if not pkg_meters:
            _add(
                "usage_meter",
                "USAGE_METER_MISSING",
                "HIGH",
                "No UsageCostMeter row recorded for AnswerPackage.",
                answer_package_id=pkg_id,
                task_id=task_id,
                actor_masked=masked_user,
            )
        else:
            seen_month_keys: set[str] = set()
            for m in pkg_meters:
                m_month = str(m.get("month_key") or "")
                if m_month in seen_month_keys:
                    _add(
                        "usage_meter",
                        "USAGE_METER_DUPLICATE_PACKAGE",
                        "MEDIUM",
                        "Duplicate UsageCostMeter rows for the same "
                        "(month_key, answer_package_id).",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"month_key": m_month},
                    )
                seen_month_keys.add(m_month)

                m_tid = _norm_opt_str(m.get("task_id"))
                if not m_tid:
                    _add(
                        "usage_meter",
                        "USAGE_METER_TASK_ID_NULL",
                        "HIGH",
                        "UsageCostMeter row has NULL or empty task_id.",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"meter_id": m.get("id")},
                    )
                elif task_id and m_tid != task_id:
                    _add(
                        "usage_meter",
                        "USAGE_METER_TASK_MISMATCH",
                        "HIGH",
                        "UsageCostMeter.task_id does not match AnswerPackage.task_id.",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"meter_task_id": m_tid, "package_task_id": task_id},
                    )

                m_calls = _parse_int(m.get("llm_calls"), 0)
                m_in = _parse_int(m.get("input_tokens"), 0)
                m_out = _parse_int(m.get("output_tokens"), 0)
                m_cost = _parse_float(m.get("estimated_cost_vnd"), 0.0)
                pkg_calls = _parse_int(pkg.get("llm_calls_used"), 0)

                if m_calls != pkg_calls:
                    _add(
                        "usage_meter",
                        "USAGE_METER_CALLS_MISMATCH",
                        "MEDIUM",
                        "UsageCostMeter.llm_calls differs from AnswerPackage.llm_calls_used.",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"meter_calls": m_calls, "package_calls": pkg_calls},
                    )
                if m_calls > MAX_CALLS_PER_PACKAGE or pkg_calls > MAX_CALLS_PER_PACKAGE:
                    _add(
                        "usage_meter",
                        "RFP_SEC2_CALLS_EXCEEDED",
                        "HIGH",
                        f"LLM calls exceeded RFP Section 2 cap (<= {MAX_CALLS_PER_PACKAGE}).",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"meter_calls": m_calls, "package_calls": pkg_calls},
                    )
                if m_in > MAX_INPUT_TOKENS:
                    _add(
                        "usage_meter",
                        "RFP_SEC2_INPUT_TOKENS_EXCEEDED",
                        "HIGH",
                        f"Input tokens ({m_in}) exceeded cap ({MAX_INPUT_TOKENS}).",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"input_tokens": m_in},
                    )
                if m_out > MAX_OUTPUT_TOKENS:
                    _add(
                        "usage_meter",
                        "RFP_SEC2_OUTPUT_TOKENS_EXCEEDED",
                        "HIGH",
                        f"Output tokens ({m_out}) exceeded cap ({MAX_OUTPUT_TOKENS}).",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                        evidence={"output_tokens": m_out},
                    )

                if task_id and task_id in task_rollup_map:
                    rollup = task_rollup_map[task_id]
                    rollup["usage_meter_rows"] += 1
                    rollup["total_llm_calls"] += m_calls
                    rollup["total_input_tokens"] += m_in
                    rollup["total_output_tokens"] += m_out
                    rollup["total_estimated_cost_vnd"] = round(
                        rollup["total_estimated_cost_vnd"] + m_cost, 4
                    )

    for tid, uids in users_by_task.items():
        if len(uids) > 1:
            _add(
                "linkage",
                "TASK_ID_MULTI_USER_COLLISION",
                "HIGH",
                f"Multiple distinct users ({len(uids)}) share task_id {tid}.",
                task_id=tid,
                evidence={"distinct_users_count": len(uids)},
            )

    # Check orphan UsageCostMeter rows within the requested time window (when inspecting full scope)
    if sample_limit is None:
        all_pkg_ids = {str(p.get("id") or "") for p in all_packages}
        for m in usage_rows:
            m_created = _parse_dt(m.get("created_at"))
            if since_vn is not None and (m_created is None or m_created < since_vn):
                continue
            if until_vn is not None and (m_created is None or m_created > until_vn):
                continue
            m_tid = _norm_opt_str(m.get("task_id"))
            m_apid = _norm_opt_str(m.get("answer_package_id"))
            if not m_tid:
                _add(
                    "usage_meter",
                    "USAGE_METER_TASK_ID_NULL",
                    "HIGH",
                    "UsageCostMeter row has NULL or empty task_id.",
                    answer_package_id=m_apid,
                    evidence={"meter_id": m.get("id")},
                )
            if not m_apid or m_apid not in all_pkg_ids:
                _add(
                    "usage_meter",
                    "USAGE_METER_ORPHAN",
                    "MEDIUM",
                    "UsageCostMeter row does not map to any persisted AnswerPackage.",
                    answer_package_id=m_apid,
                    task_id=m_tid,
                    evidence={"meter_id": m.get("id")},
                )

    # 2. Active Refresh checks (static contract + ChangeImpactReport stale sync)
    static_contract = inspect_static_active_refresh_contract(repo_root)
    if not static_contract["backend_matches_60s"]:
        _add(
            "active_refresh",
            "ACTIVE_REFRESH_BACKEND_INTERVAL_MISMATCH",
            "HIGH",
            "Backend ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS is not 60.",
            evidence=static_contract,
        )
    for fe_key in (
        "frontend_chat_60s_present",
        "frontend_evidence_60s_present",
        "frontend_drawer_60s_present",
    ):
        if static_contract.get(fe_key) is False:
            _add(
                "active_refresh",
                "ACTIVE_REFRESH_FRONTEND_INTERVAL_MISMATCH",
                "HIGH",
                f"Frontend Active View Refresh 60s constant missing in {fe_key}.",
                evidence=static_contract,
            )

    impact_rows = list(dataset.get("change_impact_reports") or [])
    for imp in impact_rows:
        imp_interval = _parse_int(imp.get("active_view_refresh_interval_seconds"), -1)
        if imp_interval != EXPECTED_ACTIVE_REFRESH_SECONDS:
            _add(
                "active_refresh",
                "ACTIVE_REFRESH_REPORT_INTERVAL_MISMATCH",
                "HIGH",
                "ChangeImpactReport recorded unexpected active_view_refresh_interval_seconds.",
                evidence={"report_id": imp.get("id"), "interval_seconds": imp_interval},
            )
        imp_dt = _parse_dt(imp.get("created_at"))
        imp_dv = _norm_opt_str(imp.get("document_version_id"))
        imp_pv = _norm_opt_str(imp.get("policy_version_id"))
        if not imp_dv and not imp_pv:
            continue
        for pkg_id in inspected_ids:
            pkg = pkg_by_id[pkg_id]
            pkg_dt = _parse_dt(pkg.get("created_at"))
            if imp_dt is not None and pkg_dt is not None and imp_dt < pkg_dt:
                continue
            pkg_cits = citations_by_pkg.get(pkg_id, [])
            if not pkg_cits:
                payload = _parse_json_obj(pkg.get("package_payload"), {})
                if isinstance(payload, dict):
                    pkg_cits = [
                        c for c in (payload.get("citations") or []) if isinstance(c, dict)
                    ]
            affected = any(
                (imp_dv and _norm_opt_str(c.get("document_version_id")) == imp_dv)
                or (imp_pv and _norm_opt_str(c.get("policy_version_id")) == imp_pv)
                for c in pkg_cits
            )
            if affected and not _parse_bool(pkg.get("is_stale", False)):
                _add(
                    "active_refresh",
                    "ACTIVE_REFRESH_UNSTALED_ANSWER",
                    "HIGH",
                    "AnswerPackage cites source changed/withdrawn in ChangeImpactReport "
                    "but is_stale=False.",
                    answer_package_id=pkg_id,
                    task_id=_norm_opt_str(pkg.get("task_id")),
                    actor_masked=_mask_actor(_norm_opt_str(pkg.get("user_id"))),
                    evidence={
                        "impact_report_id": imp.get("id"),
                        "event_type": imp.get("event_type"),
                        "document_version_id": imp_dv,
                        "policy_version_id": imp_pv,
                    },
                )

    # 3. ANS 04 deterministic critical fields & 0% LLM arithmetic checks
    validator = ValidationService()
    for pkg in inspected_packages:
        pkg_id = str(pkg.get("id") or "").strip()
        task_id = _norm_opt_str(pkg.get("task_id"))
        masked_user = _mask_actor(_norm_opt_str(pkg.get("user_id")))
        status = str(pkg.get("status") or "").strip().lower()
        guidance_text = str(pkg.get("guidance_text") or "")
        orig_q = str(pkg.get("original_question") or "")
        payload = _parse_json_obj(pkg.get("package_payload"), {})
        if not isinstance(payload, dict):
            payload = {}

        raw_cfs = payload.get("critical_fields") or []
        norm_pkg_cfs: list[dict[str, Any]] = []
        cf_items: list[CriticalFieldItem] = []

        for raw_cf in raw_cfs:
            if not isinstance(raw_cf, dict):
                continue
            cf = _normalize_cf_dict(raw_cf, from_db_table=False)
            norm_pkg_cfs.append(cf)
            item = _to_critical_field_item(cf)
            if item is not None:
                cf_items.append(item)

            db_cf = cf_by_id.get(cf["field_id"])
            if db_cf is None:
                _add(
                    "ans04",
                    "FABRICATED_CRITICAL_FIELD",
                    "CRITICAL_GATE",
                    f"Critical field '{cf['field_id']}' not found in approved critical_fields "
                    "table.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={"field_id": cf["field_id"], "field_name": cf["field_name"]},
                )
                continue

            diffs: dict[str, dict[str, Any]] = {}
            for key in _CF_COMPARE_FIELDS:
                if cf.get(key) != db_cf.get(key):
                    diffs[key] = {"package": cf.get(key), "table": db_cf.get(key)}
            if diffs:
                _add(
                    "ans04",
                    "CRITICAL_FIELD_MISMATCH",
                    "CRITICAL_GATE",
                    f"Critical field '{cf['field_id']}' differs from critical_fields table.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={"field_id": cf["field_id"], "diffs": diffs},
                )

            if db_cf.get("is_tombstoned"):
                _add(
                    "ans04",
                    "CRITICAL_FIELD_TOMBSTONED",
                    "CRITICAL_GATE",
                    f"Critical field '{cf['field_id']}' is tombstoned in critical_fields table.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={"field_id": cf["field_id"]},
                )
            elif (
                status in _ANSWERED_STATUSES
                and db_cf.get("status") in _UNPUBLISHED_OR_WITHDRAWN_CF_STATUSES
                and not _parse_bool(pkg.get("is_stale", False))
            ):
                _add(
                    "ans04",
                    "CRITICAL_FIELD_INVALID_LIFECYCLE",
                    "CRITICAL_GATE",
                    f"Answered package contains critical field '{cf['field_id']}' with "
                    f"non-effective table status '{db_cf.get('status')}'.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={
                        "field_id": cf["field_id"],
                        "table_status": db_cf.get("status"),
                    },
                )

            # Policy version effective window check (when policy_versions table is loaded)
            pv = pv_by_id.get(cf["policy_version_id"])
            if (
                pv is not None
                and status in _ANSWERED_STATUSES
                and not _parse_bool(payload.get("is_historical", False))
                and not _parse_bool(payload.get("is_future_preview", False))
            ):
                pv_status = str(pv.get("status") or "").strip().lower()
                if pv_status in _UNPUBLISHED_OR_WITHDRAWN_CF_STATUSES and not _parse_bool(
                    pkg.get("is_stale", False)
                ):
                    _add(
                        "ans04",
                        "POLICY_VERSION_INVALID_FOR_CRITICAL_FIELD",
                        "CRITICAL_GATE",
                        f"Critical field '{cf['field_id']}' belongs to policy_version "
                        f"'{cf['policy_version_id']}' with status '{pv_status}'.",
                        answer_package_id=pkg_id,
                        task_id=task_id,
                        actor_masked=masked_user,
                    )

        if status in _ANSWERED_STATUSES:
            cited_clauses = {
                str(c.get("clause_ref") or "")
                for c in (payload.get("citations") or [])
                if isinstance(c, dict) and c.get("clause_ref")
            }
            cited_dv_ids = {
                str(c.get("document_version_id") or "")
                for c in (payload.get("citations") or [])
                if isinstance(c, dict) and c.get("document_version_id")
            }
            cf_errors = validator.verify_critical_fields_integrity(
                guidance_text,
                cf_items,
                cited_clause_refs=cited_clauses,
                cited_document_version_ids=cited_dv_ids,
            )
            if cf_errors:
                _add(
                    "ans04",
                    "CRITICAL_FIELD_GUIDANCE_ALTERED",
                    "CRITICAL_GATE",
                    "Guidance text omits or alters deterministic critical field values.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={"errors": list(cf_errors)},
                )

            allowed_corpus = _collect_allowed_numeric_corpus(
                package_payload=payload,
                pkg_cfs=norm_pkg_cfs,
                passages_by_id=passages_by_id,
                original_question=orig_q,
            )
            untraced_tokens: list[str] = []
            for raw_snip, norm_num in _extract_quantitative_tokens(guidance_text):
                if not _contains_numeric_token(allowed_corpus, norm_num):
                    untraced_tokens.append(raw_snip)

            arith_matches = [m.group(1) for m in _ARITHMETIC_EXPR_RE.finditer(guidance_text)]
            if untraced_tokens or arith_matches:
                _add(
                    "ans04",
                    "SUSPECTED_LLM_ARITHMETIC_OR_FABRICATED",
                    "CRITICAL_GATE",
                    "Guidance text contains quantitative values or arithmetic expressions "
                    "not traceable to critical_fields or cited passages.",
                    answer_package_id=pkg_id,
                    task_id=task_id,
                    actor_masked=masked_user,
                    evidence={
                        "untraced_quantitative_tokens": untraced_tokens,
                        "arithmetic_expressions": arith_matches,
                        "guidance_preview_redacted": _redact_text(guidance_text[:240]),
                    },
                )

    linkage_cnt = sum(1 for f in findings if f.category == "linkage")
    meter_cnt = sum(1 for f in findings if f.category == "usage_meter")
    refresh_cnt = sum(1 for f in findings if f.category == "active_refresh")
    ans04_cnt = sum(1 for f in findings if f.category == "ans04")
    crit_cnt = sum(1 for f in findings if f.severity == "CRITICAL_GATE")

    since_s = since_vn.isoformat() if since_vn else "ALL"
    until_s = until_vn.isoformat() if until_vn else "ALL"
    rollup_list = sorted(task_rollup_map.values(), key=lambda x: str(x["task_id"]))

    return AuditSummary(
        data_source=data_source,
        is_mock_or_temp=is_mock_or_temp,
        scope_window_vn=f"{since_s} .. {until_s}",
        total_answer_packages_in_scope=total_in_scope,
        inspected_answer_packages=len(inspected_packages),
        total_distinct_tasks=len(task_rollup_map),
        total_usage_meter_rows=sum(r["usage_meter_rows"] for r in rollup_list),
        total_critical_fields_in_table=len(cf_by_id),
        total_change_impact_reports=len(impact_rows),
        linkage_findings_count=linkage_cnt,
        usage_meter_findings_count=meter_cnt,
        active_refresh_findings_count=refresh_cnt,
        ans04_findings_count=ans04_cnt,
        critical_gate_findings_count=crit_cnt,
        passed=(len(findings) == 0),
        findings=findings,
        task_usage_rollup=rollup_list,
        static_contract_checks=static_contract,
    )


def render_markdown_report(summary: AuditSummary) -> str:
    label = (
        "DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ (KHÔNG PHẢI SỐ LIỆU ĐỢT 1)"
        if summary.is_mock_or_temp
        else "DỮ LIỆU ĐỌC TỪ NGUỒN CHỈ ĐỊNH (CHẾ ĐỘ CHỈ ĐỌC)"
    )
    lines: list[str] = [
        "# Báo cáo Kiểm toán CKPA-123 (P04 — task_id Linkage, Active Refresh & ANS 04)",
        "",
        f"- **Nhãn nguồn dữ liệu:** {label}",
        f"- **Nguồn:** `{summary.data_source}`",
        f"- **Cửa sổ thời gian (Asia/Ho_Chi_Minh):** `{summary.scope_window_vn}`",
        f"- **Số AnswerPackage đã kiểm / Tổng trong phạm vi:** "
        f"`{summary.inspected_answer_packages} / {summary.total_answer_packages_in_scope}`",
        f"- **Số mã ca (`task_id`) duy nhất:** `{summary.total_distinct_tasks}`",
        f"- **Số dòng `UsageCostMeter` khớp trong phạm vi:** `{summary.total_usage_meter_rows}`",
        f"- **Số bản ghi bảng `critical_fields` đối chiếu:** "
        f"`{summary.total_critical_fields_in_table}`",
        f"- **Kết luận công cụ:** `{'PASS' if summary.passed else 'FAIL'}` "
        f"(Critical Gate findings: `{summary.critical_gate_findings_count}`)",
        "",
        "## Tổng hợp theo nhóm kiểm tra",
        "",
        "| Hạng mục | Số lỗi phát hiện |",
        "|---|---:|",
        f"| Linkage (`task_id` / follow-up / regenerate) | {summary.linkage_findings_count} |",
        f"| Usage Meter & Trần Mục 2 (`<=2` calls, `<=6000/900`) | "
        f"{summary.usage_meter_findings_count} |",
        f"| Active Refresh (`60s` & `is_stale`) | {summary.active_refresh_findings_count} |",
        f"| ANS 04 & Critical Gate (`0 fabricated`) | {summary.ans04_findings_count} |",
        "",
    ]

    if summary.critical_gate_findings_count > 0:
        lines.extend(
            [
                "> **CẢNH BÁO CRITICAL GATE:** Phát hiện lỗi chạm Critical Gate "
                "(`FABRICATED_CRITICAL_FIELD` / `CRITICAL_FIELD_MISMATCH` / "
                "`SUSPECTED_LLM_ARITHMETIC_OR_FABRICATED`). Không tự sửa mã nguồn (Code Freeze); "
                "báo ngay cho S1 và P2.",
                "",
            ]
        )

    if summary.findings:
        lines.extend(
            [
                "## Chi tiết phát hiện",
                "",
                "| Mã | Nhóm | Mức độ | Answer ID | Task ID | Chi tiết |",
                "|---|---|---|---|---|---|",
            ]
        )
        for f in summary.findings:
            lines.append(
                f"| `{f.finding_id}` | `{f.category}` | `{f.severity}` | "
                f"`{f.answer_package_id or '—'}` | `{f.task_id or '—'}` | "
                f"`{f.code}`: {f.detail} |"
            )
        lines.append("")

    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only CKPA-123 P04 audit (task_id linkage, Active Refresh, ANS 04)."
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--database-url", help="PostgreSQL read-only URL (asyncpg).")
    src_group.add_argument("--sqlite-ro", type=Path, help="Path to SQLite file opened mode=ro.")
    src_group.add_argument(
        "--export-dir",
        type=Path,
        help="Directory containing exported JSON/JSONL/CSV table snapshots.",
    )
    parser.add_argument("--since-vn", help="Start ISO-8601 datetime in Asia/Ho_Chi_Minh.")
    parser.add_argument("--until-vn", help="End ISO-8601 datetime in Asia/Ho_Chi_Minh.")
    parser.add_argument("--sample-limit", type=int, default=None, help="Optional sample limit.")
    parser.add_argument("--out-json", type=Path, default=None, help="Write JSON report.")
    parser.add_argument("--out-md", type=Path, default=None, help="Write Markdown report.")
    parser.add_argument(
        "--mock-label",
        action="store_true",
        help="Mark report explicitly as mock/temporary test data.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.export_dir is not None:
        dataset = load_dataset_from_export_dir(args.export_dir)
        source_label = str(args.export_dir)
    elif args.sqlite_ro is not None:
        dataset = load_dataset_from_sqlite_ro(args.sqlite_ro)
        source_label = f"sqlite-ro:{args.sqlite_ro}"
    else:
        dataset = asyncio.run(_load_dataset_from_postgres_ro(args.database_url))
        source_label = "postgresql-read-only"

    since_vn = _parse_dt(args.since_vn) if args.since_vn else None
    until_vn = _parse_dt(args.until_vn) if args.until_vn else None

    summary = run_audit(
        dataset,
        data_source=source_label,
        is_mock_or_temp=bool(args.mock_label),
        since_vn=since_vn,
        until_vn=until_vn,
        sample_limit=args.sample_limit,
    )

    payload = asdict(summary)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    md_report = render_markdown_report(summary)
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_report, encoding="utf-8")

    print(md_report)
    return 0 if summary.passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
