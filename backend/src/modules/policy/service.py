"""Policy applicability, authority matrix, and deterministic threshold logic (DAT 03-06)."""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.policy.models import AuthorityEntry, CriticalField, PolicyVersion
from src.modules.policy.schemas import (
    ApplicabilityCandidate,
    ApplicabilityResult,
    AuthorityEntryResponse,
    CriticalFieldItem,
)
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import PolicyGateDecision
from src.shared.enums import (
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.exceptions import AccessDenied, PolicyNotFound, PolicyWithdrawn
from src.shared.scope import parse_scope_6dim, scope_matches_filter, scopes_overlap_6dim

_PRIVILEGED_POLICY_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)


@lru_cache(maxsize=4)
def _get_tz(tz_name: str) -> ZoneInfo:
    return ZoneInfo(tz_name)


def has_authoritative_scope_conflict(
    candidates: Sequence[ApplicabilityCandidate],
) -> bool:
    """Return True on overlapping same-(policy_id, tier) versions or any contract overlap."""
    non_note = [c for c in candidates if c.authority_tier != AuthorityTier.STAFF_NOTE]

    by_policy_tier: dict[tuple[str, AuthorityTier], list[ApplicabilityCandidate]] = {}
    for c in non_note:
        by_policy_tier.setdefault(
            (c.policy_id or "__default__", c.authority_tier), []
        ).append(c)
    for group in by_policy_tier.values():
        if len(group) > 1 and any(
            scopes_overlap_6dim(group[i].scope, group[j].scope)
            for i in range(len(group))
            for j in range(i + 1, len(group))
        ):
            return True

    for i, cand in enumerate(non_note):
        if cand.authority_tier != AuthorityTier.CUSTOMER_CONTRACT:
            continue
        if any(
            scopes_overlap_6dim(cand.scope, other.scope)
            for j, other in enumerate(non_note)
            if j != i
        ):
            return True

    return False


class PolicyService:
    """Enforces VN governing-date logic, conflict hold, and typed critical field arithmetic."""

    @staticmethod
    def _candidate_matches_scope_filter(candidate_scope: str, scope_filter: str | None) -> bool:
        """Return True when candidate scope matches every non-wildcard requested 6D dimension."""
        if not scope_filter:
            return True
        return scope_matches_filter(candidate_scope, scope_filter)

    @staticmethod
    def _merge_passage_scopes(raw_scopes: list[str]) -> str:
        """Merge visible passage 6D scopes for one DocumentVersion without self-conflict."""
        if not raw_scopes:
            return "all"
        dim_keys = ("company", "branch", "role", "customer_group", "product", "transaction_scope")
        parsed = [parse_scope_6dim(raw) for raw in raw_scopes]
        parts: list[str] = []
        for key in dim_keys:
            if any(key not in p or not p[key] for p in parsed):
                parts.append(f"{key}:all")
            else:
                merged_vals = sorted({val for p in parsed for val in p[key]})
                parts.append(f"{key}:{'|'.join(merged_vals)}")
        return ";".join(parts)

    def resolve_governing_date_vn(
        self, requested_date: date | None
    ) -> tuple[date, bool, bool]:
        """Resolve effective calendar date in Asia/Ho_Chi_Minh and historical/future flags."""
        today_vn = datetime.now(_get_tz(settings.APP_TIMEZONE)).date()
        target = requested_date or today_vn
        return target, target < today_vn, target > today_vn

    def evaluate_candidates(
        self,
        candidates: list[ApplicabilityCandidate],
        *,
        requested_date: date | None = None,
        allow_future_preview: bool = False,
        scope_filter: str | None = None,
    ) -> ApplicabilityResult:
        """Select applicable versions without inferring implicit contract override precedence."""
        tz = _get_tz(settings.APP_TIMEZONE)
        gov_date, is_historical, is_future = self.resolve_governing_date_vn(requested_date)
        future_preview = is_future and allow_future_preview
        eligible: list[ApplicabilityCandidate] = []

        for c in candidates:
            if not self._is_status_eligible(
                c.status,
                is_historical=is_historical,
                is_future_preview=future_preview,
            ):
                continue

            eff_from = self._to_vn_date(c.effective_from, tz)
            eff_to = self._to_vn_date(c.effective_to, tz) if c.effective_to else None
            if eff_from <= gov_date and (eff_to is None or gov_date <= eff_to):
                if self._candidate_matches_scope_filter(c.scope, scope_filter):
                    eligible.append(c)

        non_note = [c for c in eligible if c.authority_tier != AuthorityTier.STAFF_NOTE]
        has_conflict = has_authoritative_scope_conflict(non_note)
        hold_reason = (
            "DAT 05 Hold: Phát hiện hiệu lực chồng lấn hoặc tương tác hợp đồng-chính sách "
            "chưa có quy tắc ưu tiên được phê duyệt; cần chuyển chủ sở hữu chính sách."
            if has_conflict
            else None
        )
        return ApplicabilityResult(
            governing_date=gov_date,
            timezone=settings.APP_TIMEZONE,
            is_historical=is_historical,
            is_future_preview=future_preview,
            applicable_version_ids=[c.version_id for c in non_note],
            has_conflict=has_conflict,
            hold_reason=hold_reason,
        )

    def evaluate_policy_gate(
        self,
        candidates: list[ApplicabilityCandidate],
        *,
        requested_date: date | None = None,
        allow_future_preview: bool = False,
        critical_fields: list[CriticalFieldItem] | None = None,
        snapshot_age_hours: float | None = None,
        is_snapshot_stale: bool = False,
        scope_filter: str | None = None,
    ) -> PolicyGateDecision:
        """Evaluate Layer 2 deterministic applicability, conflict hold, and critical fields."""
        if requested_date is None:
            today_vn = datetime.now(_get_tz(settings.APP_TIMEZONE)).date()
            return PolicyGateDecision(
                governing_date=today_vn,
                timezone=settings.APP_TIMEZONE,
                is_historical=False,
                is_future_preview=False,
                applicable_version_ids=(),
                has_conflict=False,
                can_proceed=False,
                hold_reason=(
                    "OPS 03 / DAT 04 Hold: Thiếu ngày chi phối (requested_date=None); "
                    "không thể xác định phiên bản chính sách áp dụng."
                ),
                critical_fields=(),
                snapshot_age_hours=snapshot_age_hours,
                is_snapshot_stale=is_snapshot_stale,
            )

        applicability = self.evaluate_candidates(
            candidates,
            requested_date=requested_date,
            allow_future_preview=allow_future_preview,
            scope_filter=scope_filter,
        )
        applicable_ids = tuple(applicability.applicable_version_ids)
        applicable_set = set(applicable_ids)

        filtered_fields: tuple[CriticalFieldItem, ...] = ()
        if critical_fields and applicable_set:
            filtered_fields = tuple(
                cf
                for cf in critical_fields
                if self._is_status_eligible(
                    cf.status,
                    is_historical=applicability.is_historical,
                    is_future_preview=applicability.is_future_preview,
                )
                and (
                    cf.policy_version_id in applicable_set
                    or cf.document_version_id in applicable_set
                )
            )

        hold_reason = applicability.hold_reason
        if not applicability.has_conflict and not applicable_ids:
            hold_reason = (
                "DAT 04 Hold: Không tìm thấy phiên bản chính sách hiệu lực cho ngày chi phối; "
                "cần chuyển chủ sở hữu chính sách."
            )

        return PolicyGateDecision(
            governing_date=applicability.governing_date,
            timezone=applicability.timezone,
            is_historical=applicability.is_historical,
            is_future_preview=applicability.is_future_preview,
            applicable_version_ids=applicable_ids,
            has_conflict=applicability.has_conflict,
            can_proceed=bool(applicable_ids) and not applicability.has_conflict,
            hold_reason=hold_reason,
            critical_fields=filtered_fields,
            snapshot_age_hours=snapshot_age_hours,
            is_snapshot_stale=is_snapshot_stale,
        )

    def _to_vn_date(self, dt: datetime, tz: ZoneInfo) -> date:
        localized = dt.astimezone(tz) if dt.tzinfo is not None else dt.replace(tzinfo=tz)
        return localized.date()

    def _is_status_eligible(
        self,
        status: PolicyLifecycleStatus,
        *,
        is_historical: bool,
        is_future_preview: bool,
    ) -> bool:
        if status in {
            PolicyLifecycleStatus.DRAFT,
            PolicyLifecycleStatus.OWNER_REVIEWED,
            PolicyLifecycleStatus.APPROVED,
            PolicyLifecycleStatus.WITHDRAWN,
            PolicyLifecycleStatus.QUARANTINED,
            PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
        }:
            return False
        if status == PolicyLifecycleStatus.SCHEDULED and not is_future_preview:
            return False
        if status == PolicyLifecycleStatus.SUPERSEDED and not is_historical:
            return False
        return True

    @staticmethod
    def _parse_finite_decimal(raw: str | Decimal, label: str) -> Decimal:
        """Parse a finite Decimal value or raise ValueError without leaking internal reprs."""
        try:
            value = raw if isinstance(raw, Decimal) else Decimal(raw.strip())
        except InvalidOperation as exc:
            raise ValueError(f"{label} must be a valid finite decimal number.") from exc
        if not value.is_finite():
            raise ValueError(f"{label} must be a finite number (NaN/Infinity not allowed).")
        return value

    def evaluate_numeric_threshold(
        self, operator: ComparisonOperator, actual: Decimal, target: str
    ) -> bool:
        """Compute threshold checks deterministically in Python instead of in the LLM."""
        if operator == ComparisonOperator.REQUIRED:
            if isinstance(actual, bool):
                return False
            if isinstance(actual, Decimal):
                return actual.is_finite()
            return bool(str(actual).strip())
        actual_val = self._parse_finite_decimal(actual, "actual_value")
        if operator == ComparisonOperator.IN:
            sep = ";" if ";" in target else ","
            items = [part.strip() for part in target.split(sep) if part.strip()]
            if not items:
                return False
            parsed_targets: set[Decimal] = set()
            for item in items:
                try:
                    item_val = Decimal(item)
                except InvalidOperation:
                    return False
                if not item_val.is_finite():
                    raise ValueError(
                        "IN threshold_value items must be finite numbers "
                        "(NaN/Infinity not allowed)."
                    )
                parsed_targets.add(item_val)
            return actual_val in parsed_targets
        if operator == ComparisonOperator.BETWEEN:
            if ";" not in target:
                raise ValueError("BETWEEN threshold_value must use 'low;high' format.")
            low_s, high_s = [part.strip() for part in target.split(";", maxsplit=1)]
            low = self._parse_finite_decimal(low_s, "BETWEEN lower bound")
            high = self._parse_finite_decimal(high_s, "BETWEEN upper bound")
            if low > high:
                raise ValueError("BETWEEN threshold_value requires low <= high.")
            return low <= actual_val <= high
        bound = self._parse_finite_decimal(target, "threshold_value")
        comparators = {
            ComparisonOperator.LE: actual_val <= bound,
            ComparisonOperator.LT: actual_val < bound,
            ComparisonOperator.GE: actual_val >= bound,
            ComparisonOperator.GT: actual_val > bound,
            ComparisonOperator.EQ: actual_val == bound,
        }
        return comparators.get(operator, False)

    async def list_authority_entries(self, db: AsyncSession) -> list[AuthorityEntryResponse]:
        """Return configured 5-tier authority hierarchy rows."""
        rows = (await db.execute(select(AuthorityEntry))).scalars().all()
        return [
            AuthorityEntryResponse(
                id=row.id,
                authority_tier=AuthorityTier(row.authority_tier),
                policy_family=PolicyFamily(row.policy_family),
                owner_name=row.owner_name,
                owner_role=row.owner_role,
                backup_owner=row.backup_owner,
                escalation_sla_hours=row.escalation_sla_hours,
            )
            for row in rows
        ]

    async def list_critical_fields(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        policy_version_id: str,
        *,
        allow_historical: bool = False,
    ) -> list[CriticalFieldItem]:
        """Fetch deterministic structured critical fields guarded by audience & lifecycle RBAC."""
        version = await db.get(PolicyVersion, policy_version_id)
        if version is None:
            raise PolicyNotFound(f"Policy version {policy_version_id} was not found.")
        if version.status == PolicyLifecycleStatus.WITHDRAWN.value:
            raise PolicyWithdrawn(
                f"Policy version {policy_version_id} is withdrawn and cannot be viewed."
            )

        is_reader_only = not bool(user.roles & _PRIVILEGED_POLICY_ROLES)
        allowed_reader_statuses = {PolicyLifecycleStatus.EFFECTIVE.value}
        if allow_historical:
            allowed_reader_statuses.add(PolicyLifecycleStatus.SUPERSEDED.value)
        if is_reader_only and version.status not in allowed_reader_statuses:
            if version.status == PolicyLifecycleStatus.SUPERSEDED.value:
                raise AccessDenied("Superseded policy version requires explicit historical mode.")
            raise AccessDenied(
                f"Reader cannot access policy version in '{version.status}' lifecycle state."
            )

        rows = (
            await db.execute(
                select(CriticalField).where(
                    CriticalField.policy_version_id == policy_version_id,
                    CriticalField.status != PolicyLifecycleStatus.WITHDRAWN.value,
                    CriticalField.is_tombstoned.is_(False),
                )
            )
        ).scalars().all()

        visible_rows: list[CriticalField] = []
        for r in rows:
            audiences = [a.strip() for a in r.audience.split(",") if a.strip()]
            if not check_policy_audience(user, audiences):
                continue
            if is_reader_only and r.status not in allowed_reader_statuses:
                continue
            visible_rows.append(r)

        return [self._to_critical_field_item(r) for r in visible_rows]

    @staticmethod
    def _to_critical_field_item(r: CriticalField) -> CriticalFieldItem:
        return CriticalFieldItem(
            field_id=r.id,
            policy_id=r.policy_id,
            policy_version_id=r.policy_version_id,
            document_version_id=r.document_version_id,
            field_name=r.field_name,
            field_type=CriticalFieldType(r.field_type),
            operator=ComparisonOperator(r.operator),
            value=r.value,
            unit=r.unit,
            currency=r.currency,
            approval_role=r.approval_role,
            time_limit=r.time_limit,
            exception_condition=r.exception_condition,
            required_documents=(
                [d.strip() for d in r.required_documents.split(";") if d.strip()]
                if r.required_documents
                else []
            ),
            source_clause=r.source_clause,
            status=PolicyLifecycleStatus(r.status),
        )

    async def load_gate_inputs_for_versions(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        document_version_ids: list[str],
        *,
        allow_historical: bool = False,
    ) -> tuple[list[ApplicabilityCandidate], list[CriticalFieldItem]]:
        """Load RBAC-filtered applicability candidates and critical fields for matched versions."""
        if not document_version_ids:
            return [], []

        matched_versions = (
            await db.execute(
                select(PolicyVersion).where(
                    PolicyVersion.document_version_id.in_(document_version_ids),
                )
            )
        ).scalars().all()
        # Any PolicyVersion (including WITHDRAWN) takes precedence over DocumentVersion synthesis.
        covered_doc_version_ids: set[str] = {
            pv.document_version_id for pv in matched_versions if pv.document_version_id
        }

        all_policy_version_rows: list[tuple[PolicyVersion, AuthorityTier]] = []
        if matched_versions:
            raw_rows = (
                await db.execute(
                    select(PolicyVersion, Document.authority_tier)
                    .outerjoin(
                        DocumentVersion,
                        PolicyVersion.document_version_id == DocumentVersion.id,
                    )
                    .outerjoin(Document, DocumentVersion.document_id == Document.id)
                    .where(
                        PolicyVersion.document_version_id.in_(document_version_ids),
                        PolicyVersion.status != PolicyLifecycleStatus.WITHDRAWN.value,
                    )
                )
            ).all()
            for row in raw_rows:
                if isinstance(row, tuple) or (
                    hasattr(row, "__len__") and hasattr(row, "__getitem__") and len(row) == 2
                ):
                    pv_obj, raw_tier = row[0], row[1]
                    try:
                        tier = (
                            raw_tier
                            if isinstance(raw_tier, AuthorityTier)
                            else AuthorityTier(raw_tier)
                        )
                    except (ValueError, TypeError):
                        tier = AuthorityTier.POLICY
                else:
                    pv_obj, tier = row, AuthorityTier.POLICY
                all_policy_version_rows.append((pv_obj, tier))

        is_reader_only = not bool(user.roles & _PRIVILEGED_POLICY_ROLES)
        allowed_reader_statuses = {PolicyLifecycleStatus.EFFECTIVE.value}
        if allow_historical:
            allowed_reader_statuses.add(PolicyLifecycleStatus.SUPERSEDED.value)

        visible_pvs: list[tuple[PolicyVersion, AuthorityTier]] = []
        for pv, tier in all_policy_version_rows:
            audiences = [a.strip() for a in pv.audience.split(",") if a.strip()]
            if not check_policy_audience(user, audiences):
                continue
            if is_reader_only and pv.status not in allowed_reader_statuses:
                continue
            visible_pvs.append((pv, tier))

        candidates: list[ApplicabilityCandidate] = []
        seen_candidate_keys: set[tuple[str, str | None]] = set()
        for pv, tier in visible_pvs:
            cand_key = (pv.document_version_id, pv.policy_id)
            if cand_key in seen_candidate_keys:
                continue
            seen_candidate_keys.add(cand_key)
            candidates.append(
                ApplicabilityCandidate(
                    version_id=pv.document_version_id,
                    policy_id=pv.policy_id,
                    authority_tier=tier,
                    status=PolicyLifecycleStatus(pv.status),
                    effective_from=pv.effective_from,
                    effective_to=pv.effective_to,
                    scope=pv.scope,
                )
            )

        # Fallback: synthesize ApplicabilityCandidate from DocumentVersion + Document + visible
        # Passages for passage-only documents lacking PolicyVersion rows (e.g. DOC-004..009).
        missing_dv_ids = [
            dv_id
            for dv_id in dict.fromkeys(document_version_ids)
            if dv_id not in covered_doc_version_ids
        ]
        if missing_dv_ids:
            dv_rows = (
                await db.execute(
                    select(DocumentVersion, Document, Passage)
                    .join(Document, DocumentVersion.document_id == Document.id)
                    .join(Passage, Passage.document_version_id == DocumentVersion.id)
                    .where(
                        DocumentVersion.id.in_(missing_dv_ids),
                        DocumentVersion.status != PolicyLifecycleStatus.WITHDRAWN.value,
                        Passage.status != PolicyLifecycleStatus.WITHDRAWN.value,
                        Passage.is_tombstoned.is_(False),
                    )
                )
            ).all()

            grouped: dict[str, tuple[DocumentVersion, Document, list[str]]] = {}
            for dv_row in dv_rows:
                if not (
                    isinstance(dv_row, tuple) or (hasattr(dv_row, "__len__") and len(dv_row) == 3)
                ):
                    continue
                dv_item: DocumentVersion = dv_row[0]
                doc_item: Document = dv_row[1]
                passage_item: Passage = dv_row[2]
                raw_aud = (passage_item.audience or "").split(",")
                audiences = [a.strip() for a in raw_aud if a.strip()]
                if not check_policy_audience(user, audiences):
                    continue
                if is_reader_only and (
                    dv_item.status not in allowed_reader_statuses
                    or passage_item.status not in allowed_reader_statuses
                ):
                    continue
                grouped_entry = grouped.get(dv_item.id)
                if grouped_entry is None:
                    grouped[dv_item.id] = (dv_item, doc_item, [passage_item.scope or "all"])
                else:
                    grouped_entry[2].append(passage_item.scope or "all")

            for dv_item, doc_item, raw_scopes in grouped.values():
                try:
                    dv_status = PolicyLifecycleStatus(dv_item.status)
                except ValueError:
                    continue
                try:
                    dv_tier = (
                        doc_item.authority_tier
                        if isinstance(doc_item.authority_tier, AuthorityTier)
                        else AuthorityTier(doc_item.authority_tier)
                    )
                except (ValueError, TypeError):
                    dv_tier = AuthorityTier.POLICY

                merged_scope = self._merge_passage_scopes(raw_scopes)
                synth_policy_id = f"{doc_item.policy_family}::{doc_item.id}"
                cand_key = (dv_item.id, synth_policy_id)
                if cand_key in seen_candidate_keys:
                    continue
                seen_candidate_keys.add(cand_key)
                candidates.append(
                    ApplicabilityCandidate(
                        version_id=dv_item.id,
                        policy_id=synth_policy_id,
                        authority_tier=dv_tier,
                        status=dv_status,
                        effective_from=dv_item.effective_from,
                        effective_to=dv_item.effective_to,
                        scope=merged_scope,
                    )
                )

        visible_pv_ids = list(dict.fromkeys(pv.id for pv, _ in visible_pvs))
        critical_fields: list[CriticalFieldItem] = []
        seen_cf_ids: set[str] = set()
        if visible_pv_ids:
            cf_rows = (
                await db.execute(
                    select(CriticalField).where(
                        CriticalField.policy_version_id.in_(visible_pv_ids),
                        CriticalField.status != PolicyLifecycleStatus.WITHDRAWN.value,
                        CriticalField.is_tombstoned.is_(False),
                    )
                )
            ).scalars().all()
            for r in cf_rows:
                if r.id in seen_cf_ids:
                    continue
                audiences = [a.strip() for a in r.audience.split(",") if a.strip()]
                if not check_policy_audience(user, audiences):
                    continue
                if is_reader_only and r.status not in allowed_reader_statuses:
                    continue
                seen_cf_ids.add(r.id)
                critical_fields.append(self._to_critical_field_item(r))

        return candidates, critical_fields
