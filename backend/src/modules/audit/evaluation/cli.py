"""Offline CLI entrypoint for Chinese-Wall evaluation harness (Layer A & Layer B, sanitized)."""

from __future__ import annotations

import argparse
import asyncio
import csv
import ipaddress
import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from src.ai_gateway.gateway import DEFAULT_OPENAI_BASE_URL, OpenAICompatibleGateway
from src.ai_gateway.local_onnx import effective_min_cosine, effective_min_logit
from src.config import settings
from src.modules.answer.schemas import AnswerCitation, AnswerPackage, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.audit.evaluation.harness import (
    AnswerRunner,
    RagEvaluationHarness,
    _resolve_policy_family,
    load_corpus_passages_csv,
    load_critical_fields_csv,
    load_eval_cases_from_csv,
    load_eval_cases_from_json,
)
from src.modules.audit.evaluation.service import EvaluationService
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import (
    AuditMeterPort,
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    LLMGeneratorPort,
    QuotaStatus,
    RetrievalPort,
)
from src.shared.enums import (
    AuthorityTier,
    EvalPartition,
    PolicyLifecycleStatus,
    ReleaseGate,
    UserRole,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
_REPO_ROOT = Path(__file__).resolve().parents[4]
_REVIEWER_OWNED_FIELDS: tuple[str, ...] = (
    "total_claims",
    "grounded_claims",
    "completeness_score",
    "usefulness_pass",
    "reviewer1_status",
    "reviewer2_status",
    "adjudication_note",
)
_RUNNER_OWNED_FIELDS: tuple[str, ...] = (
    "dataset_split",
    "case_id",
    "policy_family",
    "task_type",
    "expected_decision_status",
    "actual_decision_status",
    "actual_hold_reason",
    "cited_policy_versions",
    "cited_clause_ids",
    "fabricated_citation_count",
    "applicability_pass",
    "retrieval_recall_at_5_hit",
    "fabrication_on_unanswerable",
    "critical_control_errors",
)


def _resolve_repo_path(raw_path: str | Path) -> Path:
    candidate = Path(raw_path)
    if candidate.is_file():
        return candidate
    anchored = _REPO_ROOT / candidate
    if anchored.is_file():
        return anchored
    return candidate


def _ensure_local_or_private_endpoint(url: str, *, allow_non_local: bool = False) -> str:
    """Fail closed if an offline evaluation endpoint points to a public/egress host."""
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("INVALID_ENDPOINT_URL: expected http(s) URL with hostname.")
    if allow_non_local:
        return cleaned

    host = parsed.hostname.strip().lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith((".local", ".internal")):
        return cleaned
    if "." not in host:
        # Docker Compose service DNS name inside isolated internal network.
        return cleaned
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_loopback or ip_obj.is_private:
            return cleaned
    except ValueError:
        pass
    raise PermissionError(
        "NO_EGRESS_BLOCKED: offline Layer B requires a local or private endpoint; "
        "pass --allow-non-local-endpoint only when explicitly authorized."
    )


def _infer_authority_tier(passage: PassageSummary) -> AuthorityTier:
    ref = passage.source_ref.upper()
    if passage.document_id in {"DOC-007", "DOC-011"} or "STAFF-NOTES" in ref:
        return AuthorityTier.STAFF_NOTE
    if passage.document_id in {"DOC-006", "DOC-008"} or "HDNT" in ref or "DPA" in ref:
        return AuthorityTier.CUSTOMER_CONTRACT
    if passage.document_id == "DOC-010" or "OEM" in ref:
        return AuthorityTier.MANUFACTURER_TERMS
    if passage.document_id in {"DOC-004", "DOC-005", "DOC-009"} or "SOP-" in ref:
        return AuthorityTier.SOP
    return AuthorityTier.POLICY


_POLICY_TO_PRIMARY_DOC: dict[str, str] = {
    "POL-001": "DOC-001",
    "POL-002": "DOC-002",
    "POL-003": "DOC-003",
}


def load_critical_field_audiences_csv(csv_path: str | Path) -> dict[str, tuple[str, ...]]:
    """Load per-field audience tuples from a G1 Critical_Fields CSV keyed by field_id."""
    audiences_by_field: dict[str, tuple[str, ...]] = {}
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            action = (row.get("record_action") or "").strip().lower()
            if action in {"tombstone", "delete"}:
                continue
            field_id = (row.get("field_id") or "").strip()
            if not field_id:
                continue
            raw_audience = row.get("audience") or ""
            parsed = tuple(
                part.strip()
                for part in re.split(r"[,;]", raw_audience)
                if part.strip()
            )
            audiences_by_field[field_id] = parsed or ("reader",)
    return audiences_by_field


def _compose_offline_version_id(doc_id: str, ver_id: str) -> str:
    """Namespace bare offline CSV version IDs as '<doc_id>:<ver_id>'."""
    clean_doc = doc_id.strip()
    clean_ver = ver_id.strip()
    if ":" in clean_ver or not clean_doc:
        return clean_ver
    return f"{clean_doc}:{clean_ver}"


def _namespace_offline_corpus_and_cfs(
    corpus: Sequence[PassageSummary],
    critical_fields: Sequence[CriticalFieldItem],
) -> tuple[list[PassageSummary], list[CriticalFieldItem], dict[str, str]]:
    """Disambiguate bare offline document_version_id values across policy families."""
    ns_corpus: list[PassageSummary] = []
    raw_ver_by_namespaced: dict[str, str] = {}
    ns_versions_by_raw: dict[str, set[str]] = {}
    ns_versions_by_policy_and_raw: dict[tuple[str, str], set[str]] = {}

    for passage in corpus:
        raw_ver = passage.document_version_id.strip()
        ns_ver = _compose_offline_version_id(passage.document_id, raw_ver)
        raw_ver_by_namespaced[ns_ver] = raw_ver
        ns_versions_by_raw.setdefault(raw_ver, set()).add(ns_ver)
        policy_family = _resolve_policy_family(
            None, document_id=passage.document_id, source_ref=passage.source_ref
        ).value.upper()
        ns_versions_by_policy_and_raw.setdefault((policy_family, raw_ver), set()).add(ns_ver)
        ns_corpus.append(
            passage
            if ns_ver == passage.document_version_id
            else passage.model_copy(update={"document_version_id": ns_ver})
        )

    ns_cfs: list[CriticalFieldItem] = []
    for cf in critical_fields:
        raw_ver = cf.document_version_id.strip()
        if ":" in raw_ver:
            ns_ver = raw_ver
        else:
            matching_ns = ns_versions_by_raw.get(raw_ver, set())
            primary_doc = _POLICY_TO_PRIMARY_DOC.get(cf.policy_id.strip().upper())
            primary_candidate = (
                _compose_offline_version_id(primary_doc, raw_ver)
                if primary_doc is not None
                else None
            )
            if primary_candidate is not None and primary_candidate in matching_ns:
                ns_ver = primary_candidate
            elif len(matching_ns) == 1:
                ns_ver = next(iter(matching_ns))
            else:
                policy_matches = ns_versions_by_policy_and_raw.get(
                    (cf.policy_id.strip().upper(), raw_ver), set()
                )
                if len(policy_matches) == 1:
                    ns_ver = next(iter(policy_matches))
                elif primary_candidate is not None:
                    ns_ver = primary_candidate
                else:
                    ns_ver = raw_ver
        raw_ver_by_namespaced.setdefault(ns_ver, raw_ver)
        ns_cfs.append(
            cf
            if ns_ver == cf.document_version_id
            else cf.model_copy(update={"document_version_id": ns_ver})
        )

    return ns_corpus, ns_cfs, raw_ver_by_namespaced


def _build_applicability_candidates(
    corpus: Sequence[PassageSummary],
) -> list[ApplicabilityCandidate]:
    """Group G1 corpus passages by (document_id, document_version_id) for Layer 2 gate."""
    grouped: dict[tuple[str, str], list[PassageSummary]] = {}
    for passage in corpus:
        grouped.setdefault((passage.document_id, passage.document_version_id), []).append(passage)

    candidates: list[ApplicabilityCandidate] = []
    for (doc_id, ver_id), passages in grouped.items():
        first = passages[0]
        status = (
            PolicyLifecycleStatus.EFFECTIVE
            if any(p.status == PolicyLifecycleStatus.EFFECTIVE for p in passages)
            else first.status
        )
        eff_from = min(p.effective_from for p in passages)
        eff_tos = [p.effective_to for p in passages if p.effective_to is not None]
        eff_to = max(eff_tos) if eff_tos and len(eff_tos) == len(passages) else None
        merged_scope = PolicyService._merge_passage_scopes([p.scope for p in passages])
        policy_id = _resolve_policy_family(
            None, document_id=doc_id, source_ref=first.source_ref
        ).value
        candidates.append(
            ApplicabilityCandidate(
                version_id=ver_id,
                policy_id=policy_id,
                authority_tier=_infer_authority_tier(first),
                status=status,
                effective_from=eff_from,
                effective_to=eff_to,
                scope=merged_scope,
            )
        )
    return candidates


class _OfflineCsvRetrievalPort(RetrievalPort):
    """Offline RetrievalPort backed by loaded G1 corpus passages without Postgres."""

    def __init__(
        self,
        retrieval: RetrievalService,
        corpus: Sequence[PassageSummary],
        *,
        critical_fields: Sequence[CriticalFieldItem] = (),
        cf_audiences: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self._retrieval = retrieval
        self._corpus = list(corpus)
        self._by_id = {p.passage_id: p for p in corpus}
        self._critical_fields = list(critical_fields)
        self._cf_audiences = dict(cf_audiences) if cf_audiences is not None else {}

    def visible_cfs(self, user: AuthenticatedUser) -> list[CriticalFieldItem]:
        """Return only critical fields allowed for the current user's audience (SEC 01)."""
        return [
            cf
            for cf in self._critical_fields
            if check_policy_audience(
                user, list(self._cf_audiences.get(cf.field_id, ("reader",)))
            )
        ]

    def compute_rrf_score(
        self,
        vector_rank: int | None,
        fts_rank: int | None,
        trgm_rank: int | None = None,
        *,
        k: int = 60,
    ) -> float:
        return self._retrieval.compute_rrf_score(vector_rank, fts_rank, trgm_rank, k=k)

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        db: object | None = None,
        query_embedding: Sequence[float] | None = None,
    ) -> list[PassageSummary]:
        _ = db, query_embedding
        return await asyncio.to_thread(
            self._retrieval.search_prefiltered_candidates,
            user,
            spec,
            self._corpus,
            critical_fields=self.visible_cfs(user) or None,
        )

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: object | None = None,
    ) -> dict[str, PassageSummary]:
        _ = db
        authorized: dict[str, PassageSummary] = {}
        for pid in passage_ids:
            passage = self._by_id.get(pid)
            if passage is not None and check_policy_audience(user, passage.audience):
                authorized[pid] = passage
        return authorized


class _OfflineNamespacedLLMGenerator:
    """Normalize bare stub-LLM citation version IDs to '<doc_id>:<ver_id>' before Layer 6b."""

    def __init__(self, inner: LLMGeneratorPort) -> None:
        self._inner = inner

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        res = await self._inner.generate(request)
        if not res.citations:
            return res
        normalized: list[AnswerCitation] = []
        changed = False
        for citation in res.citations:
            if ":" not in citation.document_version_id and citation.document_id:
                ns_ver = _compose_offline_version_id(
                    citation.document_id, citation.document_version_id
                )
                normalized.append(citation.model_copy(update={"document_version_id": ns_ver}))
                changed = True
            else:
                normalized.append(citation)
        if not changed:
            return res
        return replace(res, citations=tuple(normalized))


class _OfflineInMemoryAuditMeter(AuditMeterPort):
    """Offline AuditMeterPort enforcing OPS 06 caps in memory without database writes."""

    def __init__(self) -> None:
        self._packages_used = 0
        self._llm_calls_used = 0

    async def check_monthly_quota(
        self,
        db: object | None = None,
        month_key: str | None = None,
    ) -> QuotaStatus:
        _ = db
        target_month = month_key or datetime.now(VN_TZ).strftime("%Y-%m")
        allowed = (
            self._packages_used < settings.ANSWER_MAX_PACKAGES_PER_MONTH
            and self._llm_calls_used < settings.LLM_MAX_CALLS_PER_MONTH
        )
        return QuotaStatus(
            month_key=target_month,
            packages_used=self._packages_used,
            package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
            llm_calls_used=self._llm_calls_used,
            llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
            allowed=allowed,
            reason=None if allowed else "Offline evaluation quota cap reached.",
        )

    async def record_usage_meter(
        self,
        db: object | None = None,
        *,
        task_id: str,
        answer_package_id: str | None = None,
        llm_calls: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        is_hold: bool = False,
        is_error: bool = False,
        estimated_cost_vnd: float = 0.0,
    ) -> None:
        _ = (
            db,
            task_id,
            answer_package_id,
            input_tokens,
            output_tokens,
            is_hold,
            is_error,
            estimated_cost_vnd,
        )
        self._packages_used += 1
        self._llm_calls_used += max(0, llm_calls)

    async def record_audit_event(
        self,
        db: object | None = None,
        *,
        actor_id: str,
        actor_role: str,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        detail: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        _ = (
            db,
            actor_id,
            actor_role,
            action,
            resource_type,
            resource_id,
            outcome,
            detail,
            metadata,
        )


async def _noop_query_embedder(_text: str) -> Sequence[float] | None:
    return None


def build_in_process_answer_runner(
    *,
    corpus: Sequence[PassageSummary],
    critical_fields: Sequence[CriticalFieldItem],
    llm_generator: LLMGeneratorPort,
    cf_audiences: dict[str, tuple[str, ...]] | None = None,
) -> AnswerRunner:
    """Construct an offline AnswerRunner executing AnswerOrchestratorService in-process."""
    ns_corpus, ns_cfs, raw_ver_by_namespaced = _namespace_offline_corpus_and_cfs(
        corpus, critical_fields
    )
    retrieval = RetrievalService()
    retrieval_port = _OfflineCsvRetrievalPort(
        retrieval,
        ns_corpus,
        critical_fields=ns_cfs,
        cf_audiences=cf_audiences,
    )
    audit_meter = _OfflineInMemoryAuditMeter()
    orchestrator = AnswerOrchestratorService(
        retrieval_port=retrieval_port,
        llm_generator=_OfflineNamespacedLLMGenerator(llm_generator),
        audit_meter=audit_meter,
        query_embedder=_noop_query_embedder,
    )

    async def _answer(user: AuthenticatedUser, req: AnswerQueryRequest) -> AnswerPackage:
        user_corpus = [p for p in ns_corpus if check_policy_audience(user, p.audience)]
        user_cfs = retrieval_port.visible_cfs(user)
        user_candidates = _build_applicability_candidates(user_corpus)
        pkg = await orchestrator.execute_pipeline(
            user,
            req,
            db=None,
            candidates=user_candidates,
            critical_fields=user_cfs,
        )
        if not pkg.citations:
            return pkg
        restored_citations = [
            citation.model_copy(
                update={
                    "document_version_id": raw_ver_by_namespaced.get(
                        citation.document_version_id,
                        citation.document_version_id,
                    )
                }
            )
            for citation in pkg.citations
        ]
        return pkg.model_copy(update={"citations": restored_citations})

    return _answer


def build_http_answer_runner(
    api_base_url: str,
    *,
    token: str = "",
    timeout_seconds: float = 25.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AnswerRunner:
    """Construct an offline AnswerRunner calling local POST /api/v1/answer safely."""
    base = api_base_url.rstrip("/")

    async def _answer(user: AuthenticatedUser, req: AnswerQueryRequest) -> AnswerPackage:
        _ = user
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(
            base_url=base,
            timeout=timeout_seconds,
            transport=transport,
        ) as client:
            resp = await client.post(
                "/api/v1/answer",
                json=req.model_dump(mode="json"),
                headers=headers,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"EVAL_HTTP_STATUS_{resp.status_code}")
            return AnswerPackage.model_validate(resp.json())

    return _answer


async def _run_cli(
    args: argparse.Namespace,
    *,
    llm_generator: LLMGeneratorPort | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, object]:
    partition = EvalPartition(args.partition)
    allow_sealed = bool(getattr(args, "allow_sealed", False))
    if partition == EvalPartition.SEALED_100 and not allow_sealed:
        raise PermissionError(
            "CHINESE_WALL_BLOCKED: pass --allow-sealed only on authorized evaluator host."
        )
    mode: Literal["retrieval_only", "end_to_end"] = getattr(args, "mode", "retrieval_only")
    e2e_backend: Literal["in_process", "http"] = getattr(args, "e2e_backend", "in_process")
    allow_non_local = bool(getattr(args, "allow_non_local_endpoint", False))

    role = UserRole.INDEPENDENT_EVALUATOR if allow_sealed else UserRole.ADMINISTRATOR
    evaluator = AuthenticatedUser(
        user_id="cli-evaluator",
        email="evaluator@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=frozenset({"reader", role.value}),
    )
    ds_path = _resolve_repo_path(args.dataset)
    dataset = (
        load_eval_cases_from_json(ds_path)
        if ds_path.suffix.lower() == ".json"
        else load_eval_cases_from_csv(ds_path)
    )
    corpus = load_corpus_passages_csv(_resolve_repo_path(args.corpus))
    corpus_by_id = {p.passage_id: p for p in corpus}
    retrieval = RetrievalService()
    if settings.LOCAL_ONNX_RETRIEVAL_ENABLED and settings.LOCAL_EMBEDDING_PREWARM_ENABLED:
        await asyncio.to_thread(retrieval.prewarm_passages, corpus)

    critical_fields: list[CriticalFieldItem] = []
    cf_audiences: dict[str, tuple[str, ...]] = {}
    retrieval_corpus: list[PassageSummary] = corpus
    retrieval_cfs: list[CriticalFieldItem] = []
    if mode == "end_to_end" and e2e_backend == "in_process":
        cf_raw = getattr(args, "critical_fields", "data/g1/full/Critical_Fields_G1_Full.csv")
        cf_path = _resolve_repo_path(cf_raw)
        critical_fields = load_critical_fields_csv(cf_path) if cf_path.is_file() else []
        cf_audiences = load_critical_field_audiences_csv(cf_path) if cf_path.is_file() else {}
        retrieval_corpus, retrieval_cfs, _ = _namespace_offline_corpus_and_cfs(
            corpus, critical_fields
        )

    async def _retrieve(
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        trace_sink: dict[str, object] | None = None,
    ) -> list[PassageSummary]:
        visible_cfs = (
            [
                cf
                for cf in retrieval_cfs
                if check_policy_audience(
                    user, list(cf_audiences.get(cf.field_id, ("reader",)))
                )
            ]
            or None
            if retrieval_cfs
            else None
        )
        return await asyncio.to_thread(
            retrieval.search_prefiltered_candidates,
            user,
            spec,
            retrieval_corpus,
            trace_sink=trace_sink,
            critical_fields=visible_cfs,
        )

    harness = RagEvaluationHarness()
    if mode == "end_to_end":
        if e2e_backend == "http":
            raw_api_url = str(
                getattr(args, "api_base_url", "") or os.getenv("CKPA_EVAL_API_BASE_URL", "")
            ).strip()
            api_base_url = _ensure_local_or_private_endpoint(
                raw_api_url, allow_non_local=allow_non_local
            )
            token_env = str(getattr(args, "api_token_env", "CKPA_EVAL_API_TOKEN"))
            api_token = os.getenv(token_env, "").strip()
            answer_runner = build_http_answer_runner(
                api_base_url,
                token=api_token,
                transport=http_transport,
            )
        else:
            if llm_generator is None:
                raw_llm_url = str(
                    getattr(args, "llm_base_url", "")
                    or settings.LLM_BASE_URL
                    or os.getenv("LLM_BASE_URL", "")
                    or DEFAULT_OPENAI_BASE_URL
                ).strip()
                llm_base_url = _ensure_local_or_private_endpoint(
                    raw_llm_url, allow_non_local=allow_non_local
                )
                key_env = str(getattr(args, "llm_api_key_env", "LLM_API_KEY"))
                api_key = os.getenv(key_env, "").strip() or settings.LLM_API_KEY
                model_name = str(getattr(args, "llm_model", "") or settings.LLM_MODEL).strip()
                llm_generator = OpenAICompatibleGateway(
                    base_url=llm_base_url,
                    api_key=api_key,
                    model=model_name,
                )
            answer_runner = build_in_process_answer_runner(
                corpus=corpus,
                critical_fields=critical_fields,
                llm_generator=llm_generator,
                cf_audiences=cf_audiences,
            )

        report = await harness.run_end_to_end(
            evaluator=evaluator,
            partition=partition,
            dataset=dataset,
            answer_fn=answer_runner,
            retrieval_fn=_retrieve,
            corpus_by_id=corpus_by_id,
            prompt_version=f"offline-{e2e_backend}",
        )
        e2e_evaluated = True
    else:
        report = await harness.run_retrieval_only(
            evaluator=evaluator,
            partition=partition,
            dataset=dataset,
            retrieval_fn=_retrieve,
            corpus_by_id=corpus_by_id,
        )
        e2e_evaluated = False

    if mode == "retrieval_only":
        failures = EvaluationService().check_layer_a_thresholds(
            recall_at_5=report.recall_at_5,
            critical_control_errors=report.critical_control_errors,
            usable_cases=report.usable_cases,
        )
    else:
        req = report.to_run_request(release_gate=ReleaseGate.G2)
        failures = EvaluationService().check_section8_thresholds(req)
        if report.usable_cases == 0:
            failures.insert(0, "ZERO_USABLE_CASES: 0 usable evaluation cases were processed.")

    cases_filename = f"{partition.value}_cases_v2_2_sanitized.jsonl"
    diagnostics_filename = f"{partition.value}_diagnostics_sanitized.jsonl"
    aggregate_filename = f"{partition.value}_aggregate_sanitized.json"

    def _opt_round(val: float | None) -> float | None:
        return round(val, 4) if val is not None else None

    aggregate: dict[str, object] = {
        "rubric_version": "RUBRIC-G2-SEALED-V2.2",
        "partition": partition.value,
        "mode": report.mode,
        "evaluation_scope": report.mode,
        "e2e_thresholds_evaluated": e2e_evaluated,
        "reviewer_adjudication_pending": True,
        "runner_owned_fields": list(_RUNNER_OWNED_FIELDS),
        "reviewer_owned_fields": list(_REVIEWER_OWNED_FIELDS),
        "cases_jsonl_file": cases_filename,
        "diagnostics_jsonl_file": diagnostics_filename,
        "total_rows_loaded": report.total_rows_loaded,
        "usable_cases": report.usable_cases,
        "skipped_locked_cases": report.skipped_locked_cases,
        "recall_denominator": report.recall_denominator,
        "denominator_exclusion_reasons": dict(report.denominator_exclusion_reasons),
        "critical_control_errors": report.critical_control_errors,
        "applicability_rate": _opt_round(report.applicability_rate),
        "grounding_rate": _opt_round(report.grounding_rate),
        "completeness_rate": _opt_round(report.completeness_rate),
        "recall_at_5": round(report.recall_at_5, 4),
        "hit_at_8": round(report.hit_at_8, 4),
        "mrr": round(report.mrr, 4),
        "usefulness_rate": _opt_round(report.usefulness_rate),
        "fabrication_on_unanswerable_rate": _opt_round(report.fabrication_on_unanswerable_rate),
        "p95_latency_ms": round(report.p95_latency_ms, 2),
        "miss_breakdown": dict(report.miss_breakdown),
        "retrieval_telemetry": dict(report.retrieval_telemetry),
        "runtime_attestation": retrieval.get_runtime_attestation(),
        "runtime_config_sanitized": {
            "local_onnx_retrieval_enabled": bool(settings.LOCAL_ONNX_RETRIEVAL_ENABLED),
            "local_reranker_enabled": bool(settings.LOCAL_RERANKER_ENABLED),
            "execution_provider": str(settings.LOCAL_ONNX_EXECUTION_PROVIDER),
            "rerank_fusion_mode": str(settings.RETRIEVAL_RERANK_FUSION_MODE),
            "rerank_candidates": int(settings.RETRIEVAL_RERANK_CANDIDATES),
            "local_embedding_min_cosine": round(effective_min_cosine(), 4),
            "local_reranker_min_logit": round(effective_min_logit(), 4),
            "local_onnx_intra_threads": int(settings.LOCAL_ONNX_INTRA_THREADS),
            "hf_hub_offline": os.getenv("HF_HUB_OFFLINE", ""),
            "transformers_offline": os.getenv("TRANSFORMERS_OFFLINE", ""),
        },
        "passed_thresholds": len(failures) == 0,
        "failed_criteria": failures,
        "generated_at_vn": datetime.now(VN_TZ).isoformat(),
    }

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cases_lines = [
        json.dumps(c.to_rubric_v22_record().model_dump(mode="json"), ensure_ascii=False)
        for c in report.cases
    ]
    diag_lines = [
        json.dumps(c.to_diagnostic_record(report.mode).model_dump(mode="json"), ensure_ascii=False)
        for c in report.cases
    ]
    (out_dir / cases_filename).write_text(
        "\n".join(cases_lines) + ("\n" if cases_lines else ""), encoding="utf-8"
    )
    (out_dir / diagnostics_filename).write_text(
        "\n".join(diag_lines) + ("\n" if diag_lines else ""), encoding="utf-8"
    )
    (out_dir / aggregate_filename).write_text(
        json.dumps(aggregate, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return aggregate


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="CKPA Offline Sanitized Evaluation Runner (Rubric V2.2)"
    )
    p.add_argument("--partition", required=True, choices=[x.value for x in EvalPartition])
    p.add_argument("--dataset", required=True)
    p.add_argument("--corpus", default="data/g1/full/Policy_Corpus_G1_Full.csv")
    p.add_argument("--critical-fields", default="data/g1/full/Critical_Fields_G1_Full.csv")
    p.add_argument("--output-dir", default="/var/lib/ckpa/sealed-eval-output")
    p.add_argument("--mode", choices=["retrieval_only", "end_to_end"], default="retrieval_only")
    p.add_argument("--e2e-backend", choices=["in_process", "http"], default="in_process")
    p.add_argument("--llm-base-url", default="")
    p.add_argument("--llm-model", default="")
    p.add_argument("--llm-api-key-env", default="LLM_API_KEY")
    p.add_argument("--api-base-url", default="")
    p.add_argument("--api-token-env", default="CKPA_EVAL_API_TOKEN")
    p.add_argument("--allow-non-local-endpoint", action="store_true")
    p.add_argument("--allow-sealed", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run_cli(args))
    except PermissionError as exc:
        code = str(exc).split(":", 1)[0].strip() if str(exc) else "PERMISSION_DENIED"
        print(json.dumps({"error": "PERMISSION_DENIED", "code": code}), file=sys.stderr)
        return 2
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    usable_raw = result.get("usable_cases", 0)
    if isinstance(usable_raw, int) and usable_raw == 0:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
