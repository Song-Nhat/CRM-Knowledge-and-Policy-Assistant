"""Selection Service: Date (UTC+7), 6-Dim Scope, Critical-Field Lookup, Conflict Hold.

Implements CRM-G1-SUB14 (WP03-Selection, DEL02-Working-Core).

RFP requirements covered:
  DAT 04 – 6-Dimension applicability matching + Hold when no governing rule found
  DAT 05 – Source-conflict detection → mandatory Hold
  DAT 06 – Typed deterministic critical-field lookup (≤ 50 rows, 0% LLM)
  DAT 08 – Hold when essential table/annotation is missing
  OPS 03 – Mandatory Hold gate (can_proceed=False propagation)
  OPS 04 – Deterministic numeric threshold (via PolicyService.evaluate_numeric_threshold)
  VN 01  – Vietnamese normalisation through SUB08 dictionary (RetrievalService)

Acceptance Criteria (G1-AC05, G1-AC06):
  Given module SUB07 and VN 01 SUB08 dictionary
  When S3 codes the Selection Date/Scope/Critical-Fields/Hold tier
  Then 0% arithmetic goes through LLM and 100% of missing-date / missing-annotation /
       conflict cases are automatically held.
"""

from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from zoneinfo import ZoneInfo

from src.config import settings
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.selection.schemas import (
    CriticalFieldLookupRequest,
    CriticalFieldLookupResult,
    GoverningDateResult,
    HoldTrigger,
    ScopeDimensions,
    ScopeMatchResult,
    SelectionHoldDecision,
    SelectionResult,
)
from src.shared.contracts import PolicyGateDecision
from src.shared.enums import (
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
)
from src.shared.scope import (
    SCOPE_WILDCARDS,
    normalize_scope_value,
    scope_dim_value_matches,
    scopes_overlap_6dim,
)
from src.shared.vn_glossary import (
    VIETNAMESE_CRM_SYNONYMS,
    VIETNAMESE_TECHNICAL_TERMS,
    VIETNAMESE_UNACCENT_MAPPINGS,
)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_VN_TZ = ZoneInfo(settings.APP_TIMEZONE)

_WILDCARD_VALUES: frozenset[str] = frozenset(w for w in SCOPE_WILDCARDS if w)

_DIMENSION_KEYS: tuple[str, ...] = (
    "company",
    "branch",
    "role",
    "customer_category",
    "product",
    "transaction_scope",
)

_SORTED_DIM_UNACCENT = sorted(VIETNAMESE_UNACCENT_MAPPINGS.keys(), key=len, reverse=True)
_PATTERN_DIM_UNACCENT = re.compile(
    rf"(?<!\w)({'|'.join(re.escape(k) for k in _SORTED_DIM_UNACCENT)})(?!\w)",
    re.IGNORECASE,
)


@lru_cache(maxsize=2048)
def _normalize_dim_token_cached(value: str) -> str:
    val = " ".join(value.strip().lower().split())
    return _PATTERN_DIM_UNACCENT.sub(
        lambda m: VIETNAMESE_UNACCENT_MAPPINGS[m.group(0).lower()],
        val,
    )


def _normalize_dim_token(value: str | None) -> str | None:
    """Normalize whitespace and map unaccented phrases using VN 01 SUB08 dictionary."""
    if value is None:
        return None
    return _normalize_dim_token_cached(value)


def _get_synonym_family(value: str) -> set[str]:
    """Retrieve synonym family from SUB08 dictionary (synonyms, technical terms)."""
    norm = _normalize_dim_token(value)
    if not norm:
        return set()
    syns = {norm, value.strip().lower()}

    # Check VIETNAMESE_CRM_SYNONYMS
    for k, v_tuple in VIETNAMESE_CRM_SYNONYMS.items():
        family = {k.lower()} | {item.lower() for item in v_tuple}
        if any(item in syns for item in family):
            syns.update(family)

    # Check VIETNAMESE_TECHNICAL_TERMS
    for k, v in VIETNAMESE_TECHNICAL_TERMS.items():
        pair = {k.lower(), v.lower()}
        if any(item in syns for item in pair):
            syns.update(pair)

    return syns


def _single_dim_matches(
    request_val: str | None, policy_val: str, *, dim_key: str = ""
) -> bool:
    """Match a single policy dimension value against the requested value."""
    norm_policy = _normalize_dim_token(policy_val)
    if norm_policy in _WILDCARD_VALUES:
        return True
    if request_val is None:
        return True
    norm_request = _normalize_dim_token(request_val)
    if norm_request in _WILDCARD_VALUES:
        return True
    if norm_policy == norm_request:
        return True
    if dim_key and norm_policy is not None and norm_request is not None:
        if scope_dim_value_matches(dim_key, norm_request, norm_policy):
            return True

    policy_syns = _get_synonym_family(policy_val)
    request_syns = _get_synonym_family(request_val)
    if dim_key:
        policy_syns = policy_syns | {normalize_scope_value(dim_key, s) for s in policy_syns}
        request_syns = request_syns | {normalize_scope_value(dim_key, s) for s in request_syns}
    return bool(policy_syns & request_syns)


def _dim_matches(
    request_val: str | None, policy_val: str | None, *, dim_key: str = ""
) -> bool:
    """Return True when the policy dimension is compatible with the requested value.

    Rules (DAT 04 / VN 01 / SUB08):
    1. If the policy dimension is a wildcard → always matches.
    2. If the request did not specify the dimension (None) → always matches.
    3. Multi-values separated by ``,``, ``/``, or ``|`` match if any item matches.
    4. Exact match after VN 01 unaccent normalization and canonical scope aliases.
    5. Match via approved SUB08 Vietnamese CRM synonym or technical terms glossary.
    """
    if policy_val is None:
        return True
    if "," in policy_val or "/" in policy_val or "|" in policy_val:
        items = [item.strip() for item in re.split(r"[,/|]", policy_val) if item.strip()]
        if not items:
            return False
        return any(_single_dim_matches(request_val, item, dim_key=dim_key) for item in items)
    return _single_dim_matches(request_val, policy_val, dim_key=dim_key)


# ---------------------------------------------------------------------------
# Selection Service
# ---------------------------------------------------------------------------

class SelectionService:
    """Deterministic Selection-layer service (0% LLM, 100% mandatory-hold compliance).

    Designed to be injected via the ``PolicyGatePort`` protocol defined in
    ``src.shared.contracts``; extends the existing ``PolicyService`` logic with
    the richer 6-dimension matching required by CRM-G1-SUB14.
    """

    # ------------------------------------------------------------------
    # 1. Governing Date Resolver (DAT 04 / UTC+7)
    # ------------------------------------------------------------------

    def resolve_governing_date_vn(
        self,
        requested_date: date | None,
    ) -> GoverningDateResult:
        """Resolve the governing calendar date in Asia/Ho_Chi_Minh (UTC+7).

        Returns:
            GoverningDateResult with ``is_historical`` / ``is_future_preview`` flags.

        Determinism guarantee:
            No randomness, no I/O, no LLM call.  ``datetime.now`` is seeded only
            from the system clock, which is the only acceptable non-deterministic
            input for date resolution (OPS 03).
        """
        today_vn: date = datetime.now(_VN_TZ).date()
        if requested_date is not None:
            target = requested_date
            resolved_from = "request"
        else:
            target = today_vn
            resolved_from = "system_now"

        return GoverningDateResult(
            governing_date=target,
            timezone=settings.APP_TIMEZONE,
            is_historical=target < today_vn,
            is_future_preview=target > today_vn,
            resolved_from=resolved_from,  # type: ignore[arg-type]
        )

    # ------------------------------------------------------------------
    # 2. 6-Dimension Scope Matcher (DAT 04)
    # ------------------------------------------------------------------

    def match_scope_6dim(
        self,
        candidate: ApplicabilityCandidate,
        dimensions: ScopeDimensions,
    ) -> ScopeMatchResult:
        """Match a single policy version candidate against 6 applicability dimensions.

        The candidate's ``scope`` field is expected to be a semicolon-delimited
        string with key=value pairs, e.g.::

            "company=SONGNHAT_HN;branch=all;role=sales_executive;
             customer_category=b2b;product=3-phase-motor;transaction_scope=quotation"

        Any dimension absent from the candidate scope string is treated as a
        wildcard (matches any request value).  This follows the DAT 04 partial-match
        rule: a policy that does not declare a dimension applies to all values of
        that dimension.

        Returns:
            ScopeMatchResult – ``matched=True`` only when ALL 6 dimensions pass.
        """
        scope_map: dict[str, str] = {}
        for raw_part in candidate.scope.split(";"):
            part = raw_part.strip()
            if not part:
                continue
            colon_idx = part.find(":")
            eq_idx = part.find("=")
            if colon_idx == -1 and eq_idx == -1:
                return ScopeMatchResult(
                    version_id=candidate.version_id,
                    matched=False,
                    unmatched_dimensions=["malformed_scope"],
                )
            if colon_idx != -1 and (eq_idx == -1 or colon_idx < eq_idx):
                key, _, val = part.partition(":")
            else:
                key, _, val = part.partition("=")
            norm_key = key.strip().lower()
            norm_val = val.strip().lower()
            if not norm_key or not norm_val:
                return ScopeMatchResult(
                    version_id=candidate.version_id,
                    matched=False,
                    unmatched_dimensions=["malformed_scope"],
                )
            if norm_key == "customer_group":
                norm_key = "customer_category"
            scope_map[norm_key] = norm_val

        dim_values: dict[str, str | None] = {
            "company": dimensions.company,
            "branch": dimensions.branch,
            "role": dimensions.role,
            "customer_category": dimensions.customer_category,
            "product": dimensions.product,
            "transaction_scope": dimensions.transaction_scope,
        }

        unmatched: list[str] = []
        for dim_key in _DIMENSION_KEYS:
            policy_dim_val = scope_map.get(dim_key)
            request_dim_val = dim_values.get(dim_key)
            if not _dim_matches(request_dim_val, policy_dim_val, dim_key=dim_key):
                unmatched.append(dim_key)

        return ScopeMatchResult(
            version_id=candidate.version_id,
            matched=len(unmatched) == 0,
            unmatched_dimensions=unmatched,
        )

    def match_scope_6dim_bulk(
        self,
        candidates: list[ApplicabilityCandidate],
        dimensions: ScopeDimensions,
        governing_date: date,
        *,
        allow_historical: bool = False,
        allow_future_preview: bool = False,
    ) -> list[ScopeMatchResult]:
        """Match all candidates against 6 dimensions, pre-filtered by lifecycle + date.

        Only candidates whose lifecycle status is queryable (EFFECTIVE, SUPERSEDED
        when allow_historical, SCHEDULED when allow_future_preview) are evaluated.
        """
        results: list[ScopeMatchResult] = []
        for c in candidates:
            if not self._is_date_eligible(
                c,
                governing_date=governing_date,
                allow_historical=allow_historical,
                allow_future_preview=allow_future_preview,
            ):
                continue
            results.append(self.match_scope_6dim(c, dimensions))
        return results

    # ------------------------------------------------------------------
    # 3. Deterministic Critical-Field Lookup (DAT 06, DAT 08) ≤ 50 rows
    # ------------------------------------------------------------------

    def lookup_critical_fields(
        self,
        request: CriticalFieldLookupRequest,
        all_critical_fields: list[CriticalFieldItem],
    ) -> list[CriticalFieldLookupResult]:
        """Fetch and validate typed critical fields for each applicable version.

        Rules (DAT 06, DAT 08):
        - Only fields whose ``policy_version_id`` is in ``request.version_ids`` are
          returned.
        - Fields with status WITHDRAWN or any unpublished state are excluded.
        - The result is capped at ``settings.CORPUS_MAX_CRITICAL_FIELDS`` (≤ 50).
        - ``has_missing_annotations`` is set True when any matching field has an
          empty ``source_clause`` or empty ``value`` (DAT 08 annotation check).
        - 0% LLM: all logic is pure Python deterministic code.
        """
        cap = settings.CORPUS_MAX_CRITICAL_FIELDS  # ≤ 50
        results: list[CriticalFieldLookupResult] = []
        seen_field_ids: set[str] = set()

        for version_id in dict.fromkeys(request.version_ids):
            matching: list[CriticalFieldItem] = []
            for cf in all_critical_fields:
                if (
                    cf.policy_version_id != version_id
                    and cf.document_version_id != version_id
                ):
                    continue
                if cf.field_id in seen_field_ids:
                    continue
                # Exclude non-queryable lifecycle states (DAT 08)
                if cf.status in {
                    PolicyLifecycleStatus.DRAFT,
                    PolicyLifecycleStatus.OWNER_REVIEWED,
                    PolicyLifecycleStatus.APPROVED,
                    PolicyLifecycleStatus.WITHDRAWN,
                    PolicyLifecycleStatus.QUARANTINED,
                    PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
                }:
                    continue
                seen_field_ids.add(cf.field_id)
                matching.append(cf)
                if len(matching) >= cap:
                    break

            # DAT 08: annotation completeness and unit/currency check
            missing_ann: list[str] = []
            for cf in matching:
                if not cf.source_clause.strip() or not cf.value.strip():
                    missing_ann.append(f"{cf.field_id} (thiếu source_clause hoặc value)")
                elif (
                    cf.field_type == CriticalFieldType.CURRENCY
                    and not (cf.currency or "").strip()
                ):
                    missing_ann.append(f"{cf.field_id} (thiếu currency)")
                elif (
                    cf.field_type in {CriticalFieldType.NUMBER, CriticalFieldType.DURATION}
                    and not (cf.unit or "").strip()
                ):
                    missing_ann.append(f"{cf.field_id} (thiếu unit)")

            has_missing = len(missing_ann) > 0
            missing_detail: str | None = None
            if has_missing:
                missing_detail = (
                    f"DAT 08: {len(missing_ann)} trường thiếu "
                    "source_clause / value / unit / currency: "
                    + ", ".join(missing_ann[:5])
                    + ("…" if len(missing_ann) > 5 else "")
                )

            results.append(
                CriticalFieldLookupResult(
                    version_id=version_id,
                    fields_found=len(matching),
                    fields=[cf.model_dump() for cf in matching],
                    has_missing_annotations=has_missing,
                    missing_annotation_detail=missing_detail,
                )
            )

        return results

    # ------------------------------------------------------------------
    # 4. Mandatory Hold Gate (DAT 04, DAT 05, DAT 08, OPS 03)
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_decimal(raw: Decimal | float | int | str) -> Decimal:
        if isinstance(raw, bool):
            raise ValueError(f"Boolean is not a valid numeric value: {raw}")
        if isinstance(raw, Decimal):
            if not raw.is_finite():
                raise ValueError(f"Non-finite decimal is not a valid numeric value: {raw}")
            return raw
        if isinstance(raw, int):
            return Decimal(raw)
        if isinstance(raw, float):
            if not math.isfinite(raw):
                raise ValueError(f"Non-finite float is not a valid numeric value: {raw}")
            return Decimal(str(raw))
        s = str(raw).strip()
        match = re.search(r"[-+]?\d+(?:[.,]\d+)*", s)
        if not match:
            raise ValueError(f"No numeric component found in: {raw}")
        num_str = match.group(0)

        # Clean thousand separators while preserving decimal fractions
        if "," in num_str and "." in num_str:
            if num_str.rfind(",") > num_str.rfind("."):
                # Vietnamese / European locale: "1.000.000,50" -> "1000000.50"
                num_str = num_str.replace(".", "").replace(",", ".")
            else:
                # US / UK locale: "1,000,000.50" -> "1000000.50"
                num_str = num_str.replace(",", "")
        elif "," in num_str:
            parts = num_str.split(",")
            int_part = parts[0].lstrip("+-")
            if (
                len(parts) > 1
                and 1 <= len(int_part) <= 3
                and int_part != "0"
                and all(len(p) == 3 for p in parts[1:])
            ):
                num_str = num_str.replace(",", "")
            else:
                num_str = num_str.replace(",", ".")
        elif "." in num_str:
            parts = num_str.split(".")
            int_part = parts[0].lstrip("+-")
            if (
                len(parts) >= 3
                and 1 <= len(int_part) <= 3
                and int_part != "0"
                and all(len(p) == 3 for p in parts[1:])
            ):
                num_str = num_str.replace(".", "")

        try:
            parsed = Decimal(num_str)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid numeric value: {raw}") from exc
        if not parsed.is_finite():
            raise ValueError(f"Non-finite numeric value: {raw}")
        return parsed

    def evaluate_numeric_threshold(
        self,
        operator: ComparisonOperator | str,
        actual: Decimal | float | int | str,
        target: str,
    ) -> bool:
        """Compute threshold checks deterministically in Python (OPS 04, 0% LLM)."""
        op_str = (
            operator.value
            if isinstance(operator, ComparisonOperator)
            else str(operator).strip().lower()
        )
        op_map: dict[str, ComparisonOperator] = {
            "<=": ComparisonOperator.LE,
            "le": ComparisonOperator.LE,
            "<": ComparisonOperator.LT,
            "lt": ComparisonOperator.LT,
            ">=": ComparisonOperator.GE,
            "ge": ComparisonOperator.GE,
            ">": ComparisonOperator.GT,
            "gt": ComparisonOperator.GT,
            "==": ComparisonOperator.EQ,
            "=": ComparisonOperator.EQ,
            "eq": ComparisonOperator.EQ,
            "between": ComparisonOperator.BETWEEN,
            "in": ComparisonOperator.IN,
            "required": ComparisonOperator.REQUIRED,
        }
        resolved_op = op_map.get(op_str)
        if resolved_op is None:
            raise ValueError(f"Unsupported comparison operator: {operator}")

        if resolved_op == ComparisonOperator.REQUIRED:
            if isinstance(actual, bool):
                return False
            if isinstance(actual, float):
                return math.isfinite(actual)
            if isinstance(actual, Decimal):
                return actual.is_finite()
            if isinstance(actual, int):
                return True
            return bool(str(actual).strip())

        actual_dec = self._parse_decimal(actual)

        if resolved_op == ComparisonOperator.IN:
            sep = ";" if ";" in target else ","
            items = [part.strip() for part in target.split(sep) if part.strip()]
            if not items:
                return False
            return any(actual_dec == self._parse_decimal(item) for item in items)

        if resolved_op == ComparisonOperator.BETWEEN:
            if ";" not in target:
                raise ValueError("BETWEEN threshold_value must use 'low;high' format.")
            low_s, high_s = [part.strip() for part in target.split(";", maxsplit=1)]
            low = self._parse_decimal(low_s)
            high = self._parse_decimal(high_s)
            if low > high:
                raise ValueError("BETWEEN threshold_value requires low <= high.")
            return low <= actual_dec <= high

        bound = self._parse_decimal(target)
        comparators = {
            ComparisonOperator.LE: actual_dec <= bound,
            ComparisonOperator.LT: actual_dec < bound,
            ComparisonOperator.GE: actual_dec >= bound,
            ComparisonOperator.GT: actual_dec > bound,
            ComparisonOperator.EQ: actual_dec == bound,
        }
        return comparators.get(resolved_op, False)

    def evaluate_hold(
        self,
        gate_decision: PolicyGateDecision,
        critical_field_results: list[CriticalFieldLookupResult],
        *,
        applicable_version_ids: list[str] | tuple[str, ...] | None = None,
        matched_candidates: list[ApplicabilityCandidate] | None = None,
        missing_tables_or_attachments: bool = False,
        missing_attachment_detail: str | None = None,
    ) -> SelectionHoldDecision:
        """Evaluate all mandatory Hold conditions and return a consolidated decision.

        Hold is triggered (OPS 03) for ANY of:
        1. DAT 04 – No governing date rule found (no applicable versions).
        2. DAT 05 – Source conflict detected between overlapping authority tiers.
        3. DAT 08 – Essential table / annotation missing in matched critical fields
           or missing required tables/attachments.

        The pipeline MUST NOT call the LLM if ``must_hold`` is True.
        """
        triggers: list[HoldTrigger] = []

        # Effective applicable version IDs (post 6-dim scope matching when candidates provided)
        effective_version_ids: list[str] | tuple[str, ...] = (
            applicable_version_ids
            if applicable_version_ids is not None
            else gate_decision.applicable_version_ids
        )

        # --- DAT 04: No applicable policy version ---
        if not effective_version_ids:
            reason_vi = (
                gate_decision.hold_reason
                if (not gate_decision.can_proceed and gate_decision.hold_reason)
                else (
                    "DAT 04 Hold: Không tìm thấy phiên bản chính sách hiệu lực "
                    "cho ngày chi phối và phạm vi; cần chuyển chủ sở hữu chính sách."
                )
            )
            triggers.append(
                HoldTrigger(
                    code="DAT04_NO_APPLICABLE_VERSION",
                    reason_vi=reason_vi,
                )
            )

        # --- DAT 05: Source conflict ---
        has_conflict = False
        if matched_candidates is not None:
            # Evaluate conflict specifically among candidates that matched 6 dimensions
            non_note = [
                c for c in matched_candidates
                if c.authority_tier != AuthorityTier.STAFF_NOTE
            ]
            contracts = [c for c in non_note if c.authority_tier == AuthorityTier.CUSTOMER_CONTRACT]
            policies = [c for c in non_note if c.authority_tier == AuthorityTier.POLICY]
            contract_vs_policy = any(
                scopes_overlap_6dim(ct.scope, pol.scope)
                for ct in contracts
                for pol in policies
            )
            by_policy_tier: dict[tuple[str, AuthorityTier], list[ApplicabilityCandidate]] = {}
            for c in non_note:
                by_policy_tier.setdefault(
                    (c.policy_id or "__default__", c.authority_tier), []
                ).append(c)
            multiple_versions = any(
                len(group) > 1
                and any(
                    scopes_overlap_6dim(group[i].scope, group[j].scope)
                    for i in range(len(group))
                    for j in range(i + 1, len(group))
                )
                for group in by_policy_tier.values()
            )
            has_conflict = contract_vs_policy or multiple_versions
        else:
            has_conflict = gate_decision.has_conflict

        if has_conflict:
            triggers.append(
                HoldTrigger(
                    code="DAT05_SOURCE_CONFLICT",
                    reason_vi=(
                        "DAT 05 Hold: Phát hiện hiệu lực chồng lấn hoặc tương tác "
                        "hợp đồng-chính sách chưa có quy tắc ưu tiên được phê duyệt; "
                        "cần chuyển chủ sở hữu chính sách."
                    ),
                )
            )

        # --- DAT 08: Missing table / annotation in critical fields ---
        for cf_result in critical_field_results:
            if cf_result.has_missing_annotations:
                detail = cf_result.missing_annotation_detail or "Thiếu chú thích hoặc bảng nguồn."
                triggers.append(
                    HoldTrigger(
                        code="DAT08_MISSING_TABLE_OR_ANNOTATION",
                        reason_vi=f"DAT 08 Hold [{cf_result.version_id}]: {detail}",
                    )
                )

        # --- DAT 08: Missing essential tables or attachments flag ---
        if missing_tables_or_attachments:
            detail_att = missing_attachment_detail or "Thiếu bảng số liệu hoặc phụ lục bắt buộc."
            triggers.append(
                HoldTrigger(
                    code="DAT08_MISSING_TABLE_OR_ANNOTATION",
                    reason_vi=f"DAT 08 Hold: {detail_att}",
                )
            )

        # --- OPS 03: Propagate gate-level hold (e.g. stale snapshot) ---
        if gate_decision.hold_reason and not gate_decision.can_proceed:
            # Avoid duplicating DAT 04/05 messages already added above
            already_covered = any(
                t.code in {"DAT04_NO_APPLICABLE_VERSION", "DAT05_SOURCE_CONFLICT"}
                for t in triggers
            )
            if not already_covered:
                triggers.append(
                    HoldTrigger(
                        code="OPS03_MANDATORY_HOLD",
                        reason_vi=gate_decision.hold_reason,
                    )
                )

        must_hold = len(triggers) > 0
        combined: str | None = None
        if must_hold:
            combined = " | ".join(t.reason_vi for t in triggers)

        return SelectionHoldDecision(
            must_hold=must_hold,
            triggers=triggers,
            combined_reason_vi=combined,
        )

    # ------------------------------------------------------------------
    # 5. Composite run_selection (full SUB14 pipeline)
    # ------------------------------------------------------------------

    def run_selection(
        self,
        *,
        task_id: str | None = None,
        candidates: list[ApplicabilityCandidate],
        dimensions: ScopeDimensions,
        all_critical_fields: list[CriticalFieldItem],
        gate_decision: PolicyGateDecision,
        requested_date: date | None = None,
        allow_historical: bool = True,
        allow_future_preview: bool = False,
        missing_tables_or_attachments: bool = False,
        missing_attachment_detail: str | None = None,
    ) -> SelectionResult:
        """Execute the full Selection layer pipeline deterministically.

        Steps (all 0% LLM):
        1. Resolve governing date (UTC+7).
        2. Match candidates through 6-dimension scope filter.
        3. Lookup typed critical fields (≤ 50 rows, DAT 06).
        4. Evaluate mandatory Hold (DAT 04/05/08, OPS 03).

        Args:
            task_id: Unique request identifier (auto-generated if None).
            candidates: Policy version candidates to evaluate.
            dimensions: 6-dimension request context (DAT 04).
            all_critical_fields: Pre-fetched critical field rows from DB.
            gate_decision: Layer-2 PolicyGateDecision (from PolicyService).
            requested_date: Optional caller-supplied date; falls back to today UTC+7.
            allow_historical: Allow query on SUPERSEDED historical versions.
            allow_future_preview: Allow preview of SCHEDULED future versions.
            missing_tables_or_attachments: Flag for missing essential evidence.
            missing_attachment_detail: Description of missing attachment/table.

        Returns:
            SelectionResult – fully deterministic, llm_used=False always.
        """
        tid = task_id or str(uuid.uuid4())

        # Step 1: Governing date
        date_result = self.resolve_governing_date_vn(requested_date)
        gov_date = date_result.governing_date
        effective_historical = date_result.is_historical and allow_historical
        effective_future_preview = date_result.is_future_preview and allow_future_preview

        # Step 2: 6-dim scope matching
        if not gate_decision.can_proceed and not gate_decision.applicable_version_ids:
            scope_matches = [
                ScopeMatchResult(
                    version_id=c.version_id,
                    matched=False,
                    unmatched_dimensions=list(_DIMENSION_KEYS),
                )
                for c in candidates
            ]
            matched_version_ids: set[str] = set()
            matched_candidates: list[ApplicabilityCandidate] = []
            applicable_ids: list[str] = []
        else:
            scope_matches = self.match_scope_6dim_bulk(
                candidates,
                dimensions,
                gov_date,
                allow_historical=effective_historical,
                allow_future_preview=effective_future_preview,
            )
            matched_version_ids = {m.version_id for m in scope_matches if m.matched}
            matched_candidates = [c for c in candidates if c.version_id in matched_version_ids]
            applicable_ids = [
                c.version_id
                for c in matched_candidates
                if c.authority_tier != AuthorityTier.STAFF_NOTE
            ]

        # Step 3: Critical field lookup for applicable versions
        cf_lookup_results: list[CriticalFieldLookupResult] = []
        if applicable_ids:
            cf_lookup_results = self.lookup_critical_fields(
                CriticalFieldLookupRequest(
                    version_ids=applicable_ids,
                    governing_date=gov_date,
                ),
                all_critical_fields,
            )

        # Step 4: Hold evaluation
        hold_decision = self.evaluate_hold(
            gate_decision,
            cf_lookup_results,
            applicable_version_ids=applicable_ids if candidates else None,
            matched_candidates=matched_candidates if candidates else None,
            missing_tables_or_attachments=missing_tables_or_attachments,
            missing_attachment_detail=missing_attachment_detail,
        )

        return SelectionResult(
            task_id=tid,
            governing_date_result=date_result,
            scope_matches=scope_matches,
            applicable_version_ids=applicable_ids,
            critical_field_lookups=cf_lookup_results,
            hold_decision=hold_decision,
            llm_used=False,
            resolved_at=datetime.now(_VN_TZ),
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _is_date_eligible(
        self,
        candidate: ApplicabilityCandidate,
        *,
        governing_date: date,
        allow_historical: bool,
        allow_future_preview: bool,
    ) -> bool:
        """Return True when the candidate's lifecycle and effective window are eligible."""
        status = candidate.status

        # Blocked states
        if status in {
            PolicyLifecycleStatus.DRAFT,
            PolicyLifecycleStatus.OWNER_REVIEWED,
            PolicyLifecycleStatus.APPROVED,
            PolicyLifecycleStatus.WITHDRAWN,
            PolicyLifecycleStatus.QUARANTINED,
            PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
        }:
            return False

        # Scheduled: only allowed for future preview
        if status == PolicyLifecycleStatus.SCHEDULED and not allow_future_preview:
            return False

        # Superseded: only allowed for historical queries
        if status == PolicyLifecycleStatus.SUPERSEDED and not allow_historical:
            return False

        # Effective date window
        eff_from: date = (
            candidate.effective_from.astimezone(_VN_TZ).date()
            if candidate.effective_from.tzinfo is not None
            else candidate.effective_from.replace(tzinfo=_VN_TZ).date()
        )
        if governing_date < eff_from:
            return False

        if candidate.effective_to is not None:
            eff_to: date = (
                candidate.effective_to.astimezone(_VN_TZ).date()
                if candidate.effective_to.tzinfo is not None
                else candidate.effective_to.replace(tzinfo=_VN_TZ).date()
            )
            if governing_date > eff_to:
                return False

        return True
