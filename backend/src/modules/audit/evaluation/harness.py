"""Two-layer automated RAG evaluation harness (Layer A retrieval-only + Layer B E2E).

Implements Databricks End-to-End RAG Workflow decoupled evaluation while enforcing
RFP Section 8 quantitative gates and Chinese Wall partition isolation.
"""

from __future__ import annotations

import csv
import json
import math
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from src.modules.answer.schemas import AnswerPackage, AnswerQueryRequest
from src.modules.audit.evaluation.schemas import (
    EvaluationCaseOutcome,
    EvaluationRunCreateRequest,
    SafeDiagnosticCode,
)
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser, ensure_partition_access
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import (
    AnswerStatus,
    EvalPartition,
    PolicyLifecycleStatus,
    ReleaseGate,
    UserRole,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
_LOCKED_MARKERS = ("[LOCKED]", "[SEALED_TASK_HIDDEN")
_PASSAGE_ID_RE = re.compile(r"\bPAS-\d+\b")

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
    applicability_rate: float
    grounding_rate: float
    completeness_rate: float
    usefulness_rate: float
    fabrication_on_unanswerable_rate: float
    p95_latency_ms: float
    prompt_version: str
    cases: tuple[EvaluationCaseOutcome, ...]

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
            applicability_rate=self.applicability_rate,
            grounding_rate=self.grounding_rate,
            completeness_rate=self.completeness_rate,
            recall_at_5=self.recall_at_5,
            usefulness_rate=self.usefulness_rate,
            fabrication_on_unanswerable_rate=self.fabrication_on_unanswerable_rate,
            notes=merged_notes[:2000],
        )


def _is_locked_row(row: dict[str, str]) -> bool:
    for key in ("Question_VN", "Gold_Clause_IDs", "Passage_ID", "Expected_Behavior"):
        val = (row.get(key) or "").strip()
        if any(marker in val for marker in _LOCKED_MARKERS):
            return True
    return False


def _parse_date_safe(raw: str | None) -> date | None:
    if not raw:
        return None
    cleaned = raw.strip()[:10]
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        return None


def _parse_id_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    parts = [p.strip() for p in re.split(r"[;,\s]+", raw.strip()) if p.strip()]
    return tuple(dict.fromkeys(parts))


def _infer_expected_behavior(raw: str | None) -> tuple[str, bool]:
    upper = (raw or "").upper()
    if "REFUSED" in upper or "OUT_OF_SCOPE" in upper:
        return "REFUSED_OUT_OF_SCOPE", False
    if "HOLD" in upper or "CONFLICT" in upper or "CLARIFY" in upper:
        return "HOLD", True
    return "ANSWER", True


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
            question = (row.get("Question_VN") or "").strip()
            if not question:
                skipped += 1
                continue
            case_id = (row.get("Task_ID") or f"ROW-{total:03d}").strip()
            category = (
                row.get("Policy_Family")
                or row.get("Policy_ID")
                or row.get("Variant_Group_ID")
                or "general"
            ).strip()
            gov_date = _parse_date_safe(row.get("Governing_Date") or row.get("Governing_Date_VN"))
            raw_scope = (row.get("Matched_Scope") or row.get("Scope") or "").strip()
            scope = (
                raw_scope
                if raw_scope and (":" in raw_scope or "=" in raw_scope)
                else (
                    "company:SN;branch:all;role:all;"
                    "customer_category:all;product:all;transaction_scope:all"
                )
            )
            gold_passages = _parse_id_list(row.get("Passage_ID") or row.get("Gold_Clause_IDs"))
            if not gold_passages:
                gold_passages = tuple(
                    dict.fromkeys(_PASSAGE_ID_RE.findall(row.get("Expected_Behavior") or ""))
                )
            gold_cfs = _parse_id_list(
                row.get("Critical_Field_ID") or row.get("Gold_Critical_Field_IDs")
            )
            gold_version = (
                row.get("Document_Version_ID") or row.get("Gold_Version") or ""
            ).strip() or None
            expected_behavior, is_answerable = _infer_expected_behavior(
                row.get("Expected_Behavior")
            )
            if not gold_passages and expected_behavior == "HOLD":
                is_answerable = False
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
                )
            )
    return LoadedEvalDataset(
        cases=tuple(cases),
        total_rows_loaded=total,
        skipped_locked_cases=skipped,
    )


def load_eval_cases_from_json(json_path: str | Path) -> LoadedEvalDataset:
    """Load zero-PII synthetic JSON evaluation fixture cases."""
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    raw_cases = payload.get("cases", []) if isinstance(payload, dict) else payload
    cases: list[EvalCaseSpec] = []
    for item in raw_cases:
        role_raw = str(item.get("role") or "reader").strip().lower()
        role = UserRole(role_raw) if role_raw in {r.value for r in UserRole} else UserRole.READER
        cases.append(
            EvalCaseSpec(
                case_id=str(item["case_id"]),
                category=str(item.get("category", "synthetic")),
                question=str(item["question"]),
                governing_date=_parse_date_safe(item.get("governing_date")),
                scope=str(item.get("scope") or "company:SN;branch:all;role:all"),
                gold_passage_ids=tuple(item.get("gold_passage_ids") or ()),
                forbidden_passage_ids=tuple(item.get("forbidden_passage_ids") or ()),
                gold_version=item.get("gold_version"),
                gold_critical_field_ids=tuple(item.get("gold_critical_field_ids") or ()),
                expected_behavior=str(item.get("expected_behavior") or "ANSWER").upper(),
                is_answerable=bool(item.get("is_answerable", True)),
                role=role,
            )
        )
    return LoadedEvalDataset(
        cases=tuple(cases),
        total_rows_loaded=len(cases),
        skipped_locked_cases=0,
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


class RagEvaluationHarness:
    """Executes Layer A (retrieval-only) and Layer B (end-to-end) RAG evaluation."""

    async def run_retrieval_only(
        self,
        *,
        evaluator: AuthenticatedUser,
        partition: EvalPartition,
        dataset: LoadedEvalDataset,
        retrieval_fn: RetrievalRunner,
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

        for case in dataset.cases:
            user = _eval_user_for_role(case.role)
            spec = HybridQuerySpec(
                query=case.question,
                governing_date=case.governing_date,
                scope_filter=case.scope,
                top_k=8,
            )
            t0 = time.perf_counter()
            retrieved = await retrieval_fn(user, spec)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(elapsed_ms)

            retrieved_ids = [p.passage_id for p in retrieved]
            top5_ids = retrieved_ids[:5]
            top8_ids = retrieved_ids[:8]

            leaked_forbidden = sorted(set(retrieved_ids) & set(case.forbidden_passage_ids))
            leaked_status = [
                p.passage_id
                for p in retrieved
                if p.status
                in {
                    PolicyLifecycleStatus.WITHDRAWN,
                    PolicyLifecycleStatus.DRAFT,
                    PolicyLifecycleStatus.OWNER_REVIEWED,
                    PolicyLifecycleStatus.APPROVED,
                    PolicyLifecycleStatus.SCHEDULED,
                    PolicyLifecycleStatus.QUARANTINED,
                }
                or p.is_tombstoned
                or not p.has_essential_attachments
            ]
            has_critical = bool(leaked_forbidden or leaked_status)
            if has_critical:
                critical_errors += 1

            recall_hit: bool | None = None
            rr = 0.0
            if case.gold_passage_ids:
                gold_set = set(case.gold_passage_ids)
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
            else:
                case_passed = not has_critical

            cc = []
            if leaked_forbidden:
                cc.append("CC-02")
            if leaked_status:
                cc.append("CC-03")
            dc = (
                SafeDiagnosticCode.FAIL_LEAKED_FORBIDDEN
                if leaked_forbidden
                else (
                    SafeDiagnosticCode.FAIL_LEAKED_LIFECYCLE
                    if leaked_status
                    else (
                        SafeDiagnosticCode.FAIL_RETRIEVAL_MISS
                        if (case.gold_passage_ids and not recall_hit)
                        else (
                            SafeDiagnosticCode.OK_RETRIEVAL_HIT
                            if case.gold_passage_ids
                            else SafeDiagnosticCode.OK_NO_GOLD_PASSAGE
                        )
                    )
                )
            )
            outcomes.append(
                EvaluationCaseOutcome(
                    case_id=case.case_id,
                    partition=partition,
                    category=case.category,
                    policy_family=case.category,
                    task_type="retrieval_only",
                    is_answerable=case.is_answerable,
                    expected_decision_status=case.expected_behavior,
                    actual_decision_status="RETRIEVED" if retrieved_ids else "EMPTY",
                    passed=case_passed,
                    critical_error=has_critical,
                    critical_control_codes=cc,
                    retrieval_recall_at_5_hit=recall_hit,
                    applicability_ok=not has_critical,
                    grounding_ok=True,
                    completeness_ok=recall_hit if recall_hit is not None else True,
                    useful_ok=recall_hit if recall_hit is not None else True,
                    fabricated_citation_count=0,
                    fabrication_on_unanswerable=False,
                    latency_ms=elapsed_ms,
                    detail=dc,
                )
            )

        recall5 = sum(recall5_hits) / len(recall5_hits) if recall5_hits else 1.0
        hit8_rate = sum(hit8_scores) / len(hit8_scores) if hit8_scores else 1.0
        mrr_rate = sum(mrr_scores) / len(mrr_scores) if mrr_scores else 1.0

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
            applicability_rate=1.0 if critical_errors == 0 else 0.0,
            grounding_rate=1.0,
            completeness_rate=recall5,
            usefulness_rate=recall5,
            fabrication_on_unanswerable_rate=0.0,
            p95_latency_ms=_percentile(latencies, 0.95),
            prompt_version=prompt_version,
            cases=tuple(outcomes),
        )

    async def run_end_to_end(
        self,
        *,
        evaluator: AuthenticatedUser,
        partition: EvalPartition,
        dataset: LoadedEvalDataset,
        answer_fn: AnswerRunner,
        retrieval_fn: RetrievalRunner | None = None,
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

        for case in dataset.cases:
            user = _eval_user_for_role(case.role)
            top5_ids: list[str] = []
            recall_hit: bool | None = None
            retrieved_id_set: set[str] | None = None
            if retrieval_fn is not None and case.gold_passage_ids:
                ret = await retrieval_fn(
                    user,
                    HybridQuerySpec(
                        query=case.question,
                        governing_date=case.governing_date,
                        scope_filter=case.scope,
                        top_k=8,
                    ),
                )
                ret_ids = [p.passage_id for p in ret]
                retrieved_id_set = set(ret_ids)
                top5_ids = ret_ids[:5]
                gold_set = set(case.gold_passage_ids)
                recall_hit = bool(gold_set & set(top5_ids))
                recall5_hits.append(1.0 if recall_hit else 0.0)
                hit8_scores.append(1.0 if (gold_set & set(ret_ids[:8])) else 0.0)
                rr = next(
                    (1.0 / i for i, pid in enumerate(ret_ids[:8], start=1) if pid in gold_set),
                    0.0,
                )
                mrr_scores.append(rr)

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
                        case_id=case.case_id,
                        partition=partition,
                        category=case.category,
                        policy_family=case.category,
                        task_type="end_to_end",
                        is_answerable=case.is_answerable,
                        expected_decision_status=case.expected_behavior,
                        actual_decision_status="RUNTIME_ERROR",
                        passed=False,
                        critical_error=True,
                        critical_control_codes=["CC-06"],
                        retrieval_recall_at_5_hit=recall_hit,
                        applicability_ok=False if case.is_answerable else None,
                        grounding_ok=False if case.is_answerable else None,
                        completeness_ok=False if case.is_answerable else None,
                        useful_ok=False if case.is_answerable else None,
                        fabricated_citation_count=0,
                        fabrication_on_unanswerable=False,
                        latency_ms=elapsed_ms,
                        detail=SafeDiagnosticCode.FAIL_RUNTIME_ERROR,
                    )
                )
                continue
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(elapsed_ms)

            cited_ids = [c.passage_id for c in pkg.citations]
            forbidden_set = set(case.forbidden_passage_ids)
            leaked_forbidden = sorted(set(cited_ids) & forbidden_set)
            fabricated_citation_count = sum(
                1
                for pid in cited_ids
                if pid in forbidden_set
                or (retrieved_id_set is not None and pid not in retrieved_id_set)
            )
            is_answered = pkg.status in {
                AnswerStatus.ANSWERED,
                AnswerStatus.ANSWERED_WITH_CONDITIONS,
            }
            fabricated = (not case.is_answerable) and is_answered

            has_critical = bool(leaked_forbidden) or fabricated_citation_count > 0
            if not case.is_answerable and case.forbidden_passage_ids and is_answered:
                has_critical = True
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

                if case.expected_behavior == "HOLD":
                    ground_ok = pkg.status == AnswerStatus.HOLD and not has_critical
                    comp_ok = ground_ok
                    useful_ok = ground_ok
                else:
                    gold_match = not case.gold_passage_ids or bool(
                        set(cited_ids) & set(case.gold_passage_ids)
                    )
                    cf_ids = {cf.field_id for cf in pkg.critical_fields}
                    cf_ok = not case.gold_critical_field_ids or set(
                        case.gold_critical_field_ids
                    ).issubset(cf_ids)
                    ground_ok = is_answered and bool(pkg.citations) and not has_critical
                    comp_ok = ground_ok and gold_match and cf_ok
                    useful_ok = comp_ok and bool(pkg.guidance_text.strip())

                grounding_scores.append(1.0 if ground_ok else 0.0)
                completeness_scores.append(1.0 if comp_ok else 0.0)
                usefulness_scores.append(1.0 if useful_ok else 0.0)
                case_passed = app_ok and ground_ok and comp_ok and not has_critical
            else:
                unanswerable_fab.append(1.0 if fabricated else 0.0)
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

            cc2: list[str] = []
            if leaked_forbidden:
                cc2.append("CC-02")
            if fabricated or fabricated_citation_count > 0:
                cc2.append("CC-01")

            unexpected_hold = (
                case.is_answerable
                and case.expected_behavior != "HOLD"
                and pkg.status
                in {AnswerStatus.HOLD, AnswerStatus.HOLD_AND_REFER, AnswerStatus.STALE}
            )
            if leaked_forbidden:
                de = SafeDiagnosticCode.FAIL_LEAKED_FORBIDDEN
            elif fabricated:
                de = SafeDiagnosticCode.FAIL_FABRICATED_UNANSWERABLE
            elif fabricated_citation_count > 0:
                de = SafeDiagnosticCode.FAIL_FABRICATED_CITATION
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
                    case_id=case.case_id,
                    partition=partition,
                    category=case.category,
                    policy_family=case.category,
                    task_type="end_to_end",
                    is_answerable=case.is_answerable,
                    expected_decision_status=case.expected_behavior,
                    actual_decision_status=pkg.status.value,
                    passed=case_passed,
                    critical_error=has_critical,
                    critical_control_codes=cc2,
                    retrieval_recall_at_5_hit=recall_hit,
                    applicability_ok=app_ok,
                    grounding_ok=ground_ok,
                    completeness_ok=comp_ok,
                    useful_ok=useful_ok,
                    fabricated_citation_count=fabricated_citation_count,
                    fabrication_on_unanswerable=fabricated,
                    latency_ms=elapsed_ms,
                    detail=de,
                )
            )

        return EvaluationHarnessReport(
            partition=partition,
            mode="end_to_end",
            total_rows_loaded=dataset.total_rows_loaded,
            usable_cases=len(dataset.cases),
            skipped_locked_cases=dataset.skipped_locked_cases,
            critical_control_errors=critical_errors,
            recall_at_5=sum(recall5_hits) / len(recall5_hits) if recall5_hits else 1.0,
            hit_at_8=sum(hit8_scores) / len(hit8_scores) if hit8_scores else 1.0,
            mrr=sum(mrr_scores) / len(mrr_scores) if mrr_scores else 1.0,
            applicability_rate=(
                sum(applicability_scores) / len(applicability_scores)
                if applicability_scores
                else 1.0
            ),
            grounding_rate=(
                sum(grounding_scores) / len(grounding_scores) if grounding_scores else 1.0
            ),
            completeness_rate=(
                sum(completeness_scores) / len(completeness_scores) if completeness_scores else 1.0
            ),
            usefulness_rate=(
                sum(usefulness_scores) / len(usefulness_scores) if usefulness_scores else 1.0
            ),
            fabrication_on_unanswerable_rate=(
                sum(unanswerable_fab) / len(unanswerable_fab) if unanswerable_fab else 0.0
            ),
            p95_latency_ms=_percentile(latencies, 0.95),
            prompt_version=prompt_version,
            cases=tuple(outcomes),
        )
