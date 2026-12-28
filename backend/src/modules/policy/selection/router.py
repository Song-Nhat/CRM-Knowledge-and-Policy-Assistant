"""FastAPI router for the Selection layer (CRM-G1-SUB14, WP03-Selection)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db import get_db
from src.modules.knowledge.models import Passage
from src.modules.policy.models import PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.selection.schemas import ScopeDimensions, SelectionResult
from src.modules.policy.selection.service import SelectionService
from src.shared.auth import AuthenticatedUser, check_policy_audience, get_current_user
from src.shared.contracts import PolicyGateDecision
from src.shared.enums import PolicyLifecycleStatus, UserRole
from src.shared.exceptions import AccessDenied
from src.shared.scope import (
    DEFAULT_SCOPE_DIMENSIONS,
    SCOPE_DIMENSION_LABELS_VI,
    format_scope_option,
    parse_scope_6dim,
)

router = APIRouter(tags=["Selection"])

_FUTURE_PREVIEW_ALLOWED_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)


class SelectionRequest(BaseModel):
    """Body for POST /selection/run."""

    task_id: str | None = None
    requested_date: date | None = Field(
        default=None,
        description="Caller-supplied governing date (UTC+7). Falls back to today.",
    )
    dimensions: ScopeDimensions
    candidates: list[ApplicabilityCandidate] = Field(default_factory=list)
    critical_fields: list[CriticalFieldItem] = Field(default_factory=list)
    missing_tables_or_attachments: bool = Field(
        default=False,
        description="Flag indicating missing essential tables or attachments (DAT 08).",
    )
    missing_attachment_detail: str | None = Field(
        default=None,
        description="Detail of missing table or attachment (DAT 08).",
    )
    allow_historical: bool = Field(
        default=True,
        description="Allow query on SUPERSEDED historical versions.",
    )
    allow_future_preview: bool = Field(
        default=False,
        description="Allow preview of SCHEDULED future versions (requires explicit permission).",
    )
    # Deprecated wire field retained for compatibility only; ALWAYS ignored server-side (INV-01).
    gate_decision: PolicyGateDecision | None = Field(
        default=None,
        deprecated=True,
        description=(
            "Deprecated and ignored server-side for INV-01 security; "
            "server always evaluates Layer-2 PolicyGateDecision deterministically."
        ),
    )


def _synthesise_gate(
    candidates: list[ApplicabilityCandidate],
    requested_date: date | None,
    *,
    allow_future_preview: bool = False,
) -> PolicyGateDecision:
    """Synthesise a minimal PolicyGateDecision when the caller omits one."""
    from src.modules.policy.service import PolicyService

    svc = PolicyService()
    return svc.evaluate_policy_gate(
        candidates,
        requested_date=requested_date,
        allow_future_preview=allow_future_preview,
    )


@router.get(
    "/scope-options",
    summary="List canonical 6-dimension scope options synced with active corpus",
    status_code=status.HTTP_200_OK,
)
async def get_scope_options(
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, object]:
    """Return 6-dim scope options collected from active Passages & PolicyVersions with VN labels."""
    is_privileged = bool(current_user.roles & _FUTURE_PREVIEW_ALLOWED_ROLES)
    collected: dict[str, set[str]] = {
        "company": set(),
        "branch": set(),
        "role": set(),
        "customer_group": set(),
        "product": set(),
        "transaction_scope": set(),
    }
    source = "fallback"

    try:
        p_status_filter = (
            Passage.status != PolicyLifecycleStatus.WITHDRAWN.value
            if is_privileged
            else Passage.status == PolicyLifecycleStatus.EFFECTIVE.value
        )
        pv_status_filter = (
            PolicyVersion.status != PolicyLifecycleStatus.WITHDRAWN.value
            if is_privileged
            else PolicyVersion.status == PolicyLifecycleStatus.EFFECTIVE.value
        )
        p_rows = (
            await db.execute(
                select(Passage.scope, Passage.audience)
                .where(
                    Passage.is_tombstoned.is_(False),
                    p_status_filter,
                )
                .limit(settings.CORPUS_MAX_PASSAGES)
            )
        ).all()
        pv_rows = (
            await db.execute(
                select(PolicyVersion.scope, PolicyVersion.audience)
                .where(pv_status_filter)
                .limit(settings.CORPUS_MAX_PASSAGES)
            )
        ).all()
        for raw_scope, raw_aud in (*p_rows, *pv_rows):
            if not raw_scope:
                continue
            aud_list = [a.strip() for a in (raw_aud or "").split(",") if a.strip()]
            if not check_policy_audience(current_user, aud_list):
                continue
            parsed = parse_scope_6dim(raw_scope)
            for key, vals in parsed.items():
                if key in collected:
                    collected[key].update(vals)
        if any(collected.values()):
            source = "corpus_db"
    except (SQLAlchemyError, OSError, TimeoutError, ValueError):
        source = "fallback"

    dimensions_out: list[dict[str, object]] = []
    for dim_key, default_vals in DEFAULT_SCOPE_DIMENSIONS:
        internal_key = "customer_group" if dim_key == "customer_category" else dim_key
        raw_vals = set(collected.get(internal_key, set()))
        options: list[dict[str, str]] = []
        seen_values: set[str] = set()

        def _append_opt(raw_v: str, *, _dim: str = dim_key) -> None:
            wire_val, label_vi = format_scope_option(_dim, raw_v)
            if wire_val not in seen_values:
                seen_values.add(wire_val)
                options.append({"value": wire_val, "label_vi": label_vi})

        if dim_key == "company":
            _append_opt("SN")
            _append_opt("all")
        else:
            _append_opt("all")

        for val in sorted(raw_vals):
            _append_opt(val)
        if not raw_vals:
            for val in default_vals:
                _append_opt(val)

        dimensions_out.append(
            {
                "key": dim_key,
                "label_vi": SCOPE_DIMENSION_LABELS_VI.get(dim_key, dim_key),
                "options": options,
            }
        )

    return {"dimensions": dimensions_out, "source": source}


@router.post(
    "/run",
    response_model=SelectionResult,
    summary="Run Selection layer: Date/6-Dim/CriticalFields/Hold (SUB14)",
    status_code=status.HTTP_200_OK,
)
async def run_selection(
    body: SelectionRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> SelectionResult:
    """Execute the full Selection pipeline deterministically (0% LLM).

    Returns a ``SelectionResult`` with:
    - Resolved governing date (UTC+7)
    - 6-dimension scope matches for each candidate
    - Typed critical-field lookup (≤ 50 rows)
    - Mandatory Hold decision (DAT 04/05/08, OPS 03)
    """
    if body.allow_future_preview and not (current_user.roles & _FUTURE_PREVIEW_ALLOWED_ROLES):
        raise AccessDenied(
            "FUTURE_PREVIEW_FORBIDDEN: Chỉ policy_owner, steward hoặc "
            "administrator mới được xem trước phiên bản SCHEDULED.",
            error_code="FUTURE_PREVIEW_FORBIDDEN",
        )

    gate = _synthesise_gate(
        body.candidates,
        body.requested_date,
        allow_future_preview=body.allow_future_preview,
    )

    svc = SelectionService()
    result = svc.run_selection(
        task_id=body.task_id,
        candidates=body.candidates,
        dimensions=body.dimensions,
        all_critical_fields=body.critical_fields,
        gate_decision=gate,
        requested_date=body.requested_date,
        allow_historical=body.allow_historical,
        allow_future_preview=body.allow_future_preview,
        missing_tables_or_attachments=body.missing_tables_or_attachments,
        missing_attachment_detail=body.missing_attachment_detail,
    )
    return result


@router.get(
    "/health",
    summary="Selection layer health (SUB14)",
    status_code=status.HTTP_200_OK,
)
async def selection_health() -> dict[str, str]:
    """Return health confirmation for the Selection layer."""
    return {"status": "ok", "module": "selection", "sub": "CRM-G1-SUB14"}
