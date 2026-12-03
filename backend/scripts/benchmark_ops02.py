"""CKPA-105 (OPS 02) Benchmark: 5 concurrent users x 20 requests (100 req/round) [CKPA-105].

Runs strictly on non-Sealed allowed fixtures:
  - data/eval/60_dev_tasks_nonleaking_clean_pii.csv (Partition == DEV only)
  - data/g1/full/Policy_Corpus_G1_Full.csv
  - data/g1/full/Critical_Fields_G1_Full.csv

Supports:
  - --mode local-pipeline: measures real PolicyGate, Retrieval, PromptBuild, Validation,
    and DB/Audit stage times without fabricating external LLM network numbers.
  - --mode live-http --base-url http://127.0.0.1:8000: measures end-to-end HTTP p50/p95
    against a live FastAPI server with 5 concurrent user tokens.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import math
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.config import settings
from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService, PipelineStageTimings
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import HybridQuerySpec, LLMGenerationRequest, LLMGenerationResult
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)

ROOT = Path(__file__).resolve().parents[2]
DEV_60_PATH = ROOT / "data" / "eval" / "60_dev_tasks_nonleaking_clean_pii.csv"
CORPUS_PATH = ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
CRITICAL_FIELDS_PATH = ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
P4_CONCURRENT_USER_IDS: tuple[str, ...] = (
    "p4-staff-sales-01",
    "p4-staff-sales-02",
    "p4-staff-cs-01",
    "p4-staff-warranty-01",
    "p4-staff-warranty-02",
)


class _AsyncSessionAdapter:
    """Async adapter over isolated SQLite Session for repeatable local pipeline benchmarking."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.bind = session.get_bind()

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self.session.execute(statement, params)
        return self.session.execute(statement)

    async def get(self, entity: Any, identity: Any) -> Any:
        return self.session.get(entity, identity)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def commit(self) -> None:
        self.session.commit()


class _BenchmarkRetrievalPort:
    """Wraps RetrievalService.search_prefiltered_candidates over non-Sealed G1 corpus."""

    def __init__(
        self,
        passages: list[PassageSummary],
        *,
        use_cache: bool,
    ) -> None:
        cache = PermissionScopedRetrievalCache() if use_cache else None
        self._svc = RetrievalService(cache=cache)
        self._passages = passages
        self._by_id = {p.passage_id: p for p in passages}

    def compute_rrf_score(
        self,
        vector_rank: int | None,
        fts_rank: int | None,
        trgm_rank: int | None = None,
        *,
        k: int = 60,
    ) -> float:
        return self._svc.compute_rrf_score(vector_rank, fts_rank, trgm_rank, k=k)

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
    ) -> list[PassageSummary]:
        # Benchmark full 5-layer flow using company-level scope so all 5 layers execute
        bench_spec = HybridQuerySpec(
            query=spec.query,
            governing_date=spec.governing_date,
            scope_filter="company:SN",
            applicable_version_ids=spec.applicable_version_ids,
            allow_historical=spec.allow_historical,
            allow_future_preview=spec.allow_future_preview,
            top_k=spec.top_k,
        )
        return self._svc.search_prefiltered_candidates(user, bench_spec, self._passages)

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: object | None = None,
    ) -> dict[str, PassageSummary]:
        _ = user, db
        return {pid: self._by_id[pid] for pid in passage_ids if pid in self._by_id}


class _LocalBenchmarkLLM:
    """Deterministic local LLM stub reflecting critical fields without inventing external SLA."""

    def __init__(self, simulated_llm_ms: float = 0.0) -> None:
        self._simulated_llm_ms = simulated_llm_ms

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        if self._simulated_llm_ms > 0:
            await asyncio.sleep(self._simulated_llm_ms / 1000.0)
        if not request.passages:
            return LLMGenerationResult(
                guidance_text="Không tìm thấy đoạn văn bản hiệu lực.",
                hold_reason="No passages supplied.",
                llm_calls_used=1,
            )
        p = request.passages[0]
        cf_fragments = [f"{cf.field_name}: {cf.value}" for cf in request.critical_fields]
        body = (
            f"Căn cứ quy định hiệu lực tại {p.title} ({p.clause_ref}), "
            "nhân viên cần tuân thủ đúng điều kiện áp dụng và thẩm quyền phê duyệt nội bộ. "
            + ("Thông số áp dụng: " + "; ".join(cf_fragments) + ". " if cf_fragments else "")
            + " ".join(["Vui lòng đối chiếu đầy đủ hồ sơ trước khi phát hành cho khách hàng."] * 10)
        )
        cit = AnswerCitation(
            document_id=p.document_id,
            document_version_id=p.document_version_id,
            passage_id=p.passage_id,
            title=p.title,
            page_number=p.page_number,
            clause_ref=p.clause_ref,
            quoted_text=p.content,
            evidence_url=f"/api/v1/knowledge/passages/{p.passage_id}",
            effective_date=p.effective_from.date(),
            owner="Policy Owner",
        )
        return LLMGenerationResult(
            guidance_text=body,
            verbatim_quotes=(p.content,),
            citations=(cit,),
            input_tokens=420,
            output_tokens=165,
            llm_calls_used=1,
            model_name="local-benchmark-stub",
        )


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (len(sorted_vals) - 1) * (pct / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_vals[low]
    weight = rank - low
    return sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight


def _parse_dt(raw: str) -> datetime:
    cleaned = raw.strip()
    if not cleaned:
        return datetime(2026, 11, 6, 9, 0, tzinfo=VN_TZ)
    dt = datetime.fromisoformat(cleaned)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=VN_TZ)


def _load_non_sealed_dev_tasks() -> list[dict[str, str]]:
    with open(DEV_60_PATH, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if any(row.get("Partition") != "DEV" for row in rows):
        raise RuntimeError("Chinese Wall violation: non-DEV row found in DEV_60 dataset.")
    return rows


def _load_corpus() -> tuple[list[PassageSummary], list[CriticalFieldItem]]:
    passages: list[PassageSummary] = []
    with open(CORPUS_PATH, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            status_raw = row["status"].strip().lower()
            try:
                status = PolicyLifecycleStatus(status_raw)
            except ValueError:
                continue
            passages.append(
                PassageSummary(
                    passage_id=row["passage_id"].strip(),
                    document_id=row["document_id"].strip(),
                    document_version_id=row["document_version_id"].strip(),
                    title=row["title"].strip(),
                    content=row["content"].strip(),
                    source_ref=row["source_ref"].strip(),
                    page_number=max(1, int(row["page_number"] or 1)),
                    clause_ref=row["clause_ref"].strip(),
                    language=row["language"].strip() or "vi",
                    scope=row["scope"].strip(),
                    audience=[a.strip() for a in row["audience"].split(",") if a.strip()],
                    status=status,
                    has_essential_attachments=row["has_essential_attachments"].strip().lower()
                    == "true",
                    effective_from=_parse_dt(row["effective_from"]),
                    effective_to=_parse_dt(row["effective_to"]) if row["effective_to"] else None,
                    supersedes=row["supersedes"].strip() or None,
                    is_tombstoned=row.get("record_action", "").strip().lower() == "tombstone",
                )
            )

    fields: list[CriticalFieldItem] = []
    op_map = {op.value: op for op in ComparisonOperator}
    type_map = {ft.value: ft for ft in CriticalFieldType}
    with open(CRITICAL_FIELDS_PATH, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            status_raw = row["status"].strip().lower()
            try:
                status = PolicyLifecycleStatus(status_raw)
            except ValueError:
                continue
            op = op_map.get(row["operator"].strip().lower(), ComparisonOperator.EQ)
            ft = type_map.get(row["field_type"].strip().lower(), CriticalFieldType.TEXT_RULE)
            reqs = [
                part.strip()
                for part in row.get("required_documents", "").split(";")
                if part.strip()
            ]
            fields.append(
                CriticalFieldItem(
                    field_id=row["field_id"].strip(),
                    policy_id=row["policy_id"].strip(),
                    policy_version_id=row["policy_version_id"].strip(),
                    document_version_id=row["document_version_id"].strip(),
                    field_name=row["field_name"].strip(),
                    field_type=ft,
                    operator=op,
                    value=row["value"].strip(),
                    unit=row["unit"].strip() or None,
                    currency=row["currency"].strip() or None,
                    approval_role=row["approval_role"].strip(),
                    time_limit=row["time_limit"].strip() or None,
                    exception_condition=row["exception_condition"].strip() or None,
                    required_documents=reqs,
                    source_clause=row["source_clause"].strip(),
                    status=status,
                )
            )
    return passages, fields


@dataclass(frozen=True)
class RoundSummary:
    round_index: int
    total_requests: int
    p50_ms: float
    p95_ms: float
    mean_ms: float
    max_ms: float
    hold_count: int
    error_count: int
    stage_means_ms: dict[str, float]


async def _run_local_round(
    round_index: int,
    *,
    dev_tasks: list[dict[str, str]],
    passages: list[PassageSummary],
    fields: list[CriticalFieldItem],
    use_cache: bool,
    simulated_llm_ms: float,
    concurrency: int = 5,
    requests_per_user: int = 20,
) -> RoundSummary:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            UsageCostMeter.__table__,
            AuditLog.__table__,
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
        ],
    )
    session = Session(engine)
    db = _AsyncSessionAdapter(session)
    db_lock = asyncio.Lock()

    class _LockedDbAdapter:
        def __init__(self, inner: _AsyncSessionAdapter) -> None:
            self._inner = inner
            self.bind = inner.bind

        async def execute(self, statement: Any, params: Any = None) -> Any:
            async with db_lock:
                return await self._inner.execute(statement, params)

        async def get(self, entity: Any, identity: Any) -> Any:
            async with db_lock:
                return await self._inner.get(entity, identity)

        def add(self, entity: Any) -> None:
            self._inner.add(entity)

        async def commit(self) -> None:
            async with db_lock:
                await self._inner.commit()

    safe_db = _LockedDbAdapter(db)
    retrieval_port = _BenchmarkRetrievalPort(passages, use_cache=use_cache)
    orch = AnswerOrchestratorService(
        retrieval_port=retrieval_port,
        llm_generator=_LocalBenchmarkLLM(simulated_llm_ms=simulated_llm_ms),
    )

    users = [
        AuthenticatedUser(
            user_id=f"bench-reader-{u + 1}",
            email=f"bench{u + 1}@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )
        for u in range(concurrency)
    ]

    candidate_ver = ApplicabilityCandidate(
        version_id="VER-001",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 11, 6, 9, 0, tzinfo=VN_TZ),
        scope="company:SN",
    )
    fields_by_id = {cf.field_id: cf for cf in fields}

    latencies_ms: list[float] = []
    timings_list: list[PipelineStageTimings] = []
    holds = 0
    errors = 0

    async def _worker(worker_idx: int) -> None:
        nonlocal holds, errors
        user = users[worker_idx]
        for req_idx in range(requests_per_user):
            task_row = dev_tasks[(worker_idx * requests_per_user + req_idx) % len(dev_tasks)]
            raw_date = task_row["Governing_Date_VN"].split()[0]
            try:
                gov_date = date.fromisoformat(raw_date)
            except ValueError:
                gov_date = date(2026, 11, 6)
            cf_id = task_row.get("Critical_Field_ID", "").strip()
            matched_cfs = [fields_by_id[cf_id]] if cf_id in fields_by_id else []
            req = AnswerQueryRequest(
                question=task_row["Question_VN"],
                task_id=f"BENCH-R{round_index}-U{worker_idx}-{req_idx}",
                governing_date=gov_date,
                scope=task_row["Scope"],
            )
            t0 = time.perf_counter()
            try:
                pkg, timings = await orch.execute_pipeline_with_timings(
                    user,
                    req,
                    db=safe_db,  # type: ignore[arg-type]
                    candidates=[candidate_ver],
                    critical_fields=matched_cfs,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                latencies_ms.append(elapsed_ms)
                timings_list.append(timings)
                if pkg.status in {
                    AnswerStatus.HOLD,
                    AnswerStatus.HOLD_AND_REFER,
                    AnswerStatus.STALE,
                }:
                    holds += 1
            except Exception:
                errors += 1

    await asyncio.gather(*(_worker(idx) for idx in range(concurrency)))
    session.close()

    sorted_lat = sorted(latencies_ms)
    stage_fields = (
        "layer1_guard_quota_ms",
        "layer2_policy_gate_ms",
        "layer3_retrieval_ms",
        "layer4_prompt_build_ms",
        "layer4_llm_ms",
        "layer5_validation_ms",
        "layer5_persist_audit_ms",
        "total_ms",
    )
    stage_means = {
        sf: round(
            sum(getattr(t, sf) for t in timings_list) / max(1, len(timings_list)),
            3,
        )
        for sf in stage_fields
    }
    return RoundSummary(
        round_index=round_index,
        total_requests=len(latencies_ms),
        p50_ms=round(_percentile(sorted_lat, 50), 3),
        p95_ms=round(_percentile(sorted_lat, 95), 3),
        mean_ms=round(statistics.mean(sorted_lat), 3) if sorted_lat else 0.0,
        max_ms=round(max(sorted_lat), 3) if sorted_lat else 0.0,
        hold_count=holds,
        error_count=errors,
        stage_means_ms=stage_means,
    )


async def _run_live_http_round(
    round_index: int,
    *,
    base_url: str,
    dev_tasks: list[dict[str, str]],
    concurrency: int = 5,
    requests_per_user: int = 20,
    access_tokens: list[str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RoundSummary:
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1.")
    if access_tokens is None and concurrency > len(P4_CONCURRENT_USER_IDS):
        raise ValueError(
            f"Max {len(P4_CONCURRENT_USER_IDS)} P4 accounts available without --access-token."
        )

    latencies_ms: list[float] = []
    holds = 0
    errors = 0
    issued_tokens: list[str] = []

    async with httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=30.0,
        transport=transport,
    ) as client:
        try:
            if access_tokens:
                worker_tokens = [access_tokens[i % len(access_tokens)] for i in range(concurrency)]
            else:
                for uid in P4_CONCURRENT_USER_IDS[:concurrency]:
                    tok_resp = await client.post(
                        "/api/v1/identity/token",
                        json={"id_token": f"sso:songnhat:g1:{uid}"},
                    )
                    tok_resp.raise_for_status()
                    token = str(tok_resp.json()["access_token"])
                    issued_tokens.append(token)
                worker_tokens = issued_tokens

            async def _http_worker(worker_idx: int) -> None:
                nonlocal holds, errors
                headers = {"Authorization": f"Bearer {worker_tokens[worker_idx]}"}
                for req_idx in range(requests_per_user):
                    row = dev_tasks[(worker_idx * requests_per_user + req_idx) % len(dev_tasks)]
                    payload = {
                        "question": row["Question_VN"],
                        "task_id": f"HTTP-R{round_index}-U{worker_idx}-{req_idx}",
                        "governing_date": row["Governing_Date_VN"].split()[0],
                        "scope": row["Scope"],
                    }
                    t0 = time.perf_counter()
                    try:
                        resp = await client.post("/api/v1/answer", json=payload, headers=headers)
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0
                        if resp.status_code >= 400:
                            errors += 1
                            continue
                        data = resp.json()
                        latencies_ms.append(elapsed_ms)
                        if isinstance(data, dict) and data.get("status") in {
                            "hold",
                            "hold_and_refer",
                            "stale",
                        }:
                            holds += 1
                    except (httpx.HTTPError, ValueError):
                        errors += 1

            await asyncio.gather(*(_http_worker(idx) for idx in range(concurrency)))
        finally:
            for tok in issued_tokens:
                try:
                    await client.post(
                        "/api/v1/identity/logout",
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                except httpx.HTTPError:
                    pass

    sorted_lat = sorted(latencies_ms)
    return RoundSummary(
        round_index=round_index,
        total_requests=len(latencies_ms),
        p50_ms=round(_percentile(sorted_lat, 50), 3),
        p95_ms=round(_percentile(sorted_lat, 95), 3),
        mean_ms=round(statistics.mean(sorted_lat), 3) if sorted_lat else 0.0,
        max_ms=round(max(sorted_lat), 3) if sorted_lat else 0.0,
        hold_count=holds,
        error_count=errors,
        stage_means_ms={},
    )


def _assert_ops02_passed(label: str, rounds: list[RoundSummary]) -> None:
    limit_ms = float(settings.OPS_LATENCY_P95_SECONDS * 1000)
    total_errors = sum(r.error_count for r in rounds)
    total_success = sum(r.total_requests for r in rounds)
    p95_mean = statistics.mean([r.p95_ms for r in rounds]) if rounds else 0.0
    if total_errors > 0 or total_success == 0 or p95_mean > limit_ms:
        print(
            f"[FAIL] {label}: errors={total_errors}, success={total_success}, "
            f"p95_mean={p95_mean:.3f} ms (limit={limit_ms:.1f} ms)",
            file=sys.stderr,
        )
        sys.exit(1)


def _print_report(label: str, rounds: list[RoundSummary]) -> None:
    p95_vals = [r.p95_ms for r in rounds]
    p50_vals = [r.p50_ms for r in rounds]
    p95_std = round(statistics.stdev(p95_vals), 3) if len(p95_vals) > 1 else 0.0
    print(
        f"\n=== {label} ({len(rounds)} rounds x {rounds[0].total_requests} ok reqs) ==="
    )
    for r in rounds:
        print(
            f"  Round {r.round_index}: ok={r.total_requests} | p50={r.p50_ms:.3f} ms | "
            f"p95={r.p95_ms:.3f} ms | mean={r.mean_ms:.3f} ms | max={r.max_ms:.3f} ms | "
            f"holds={r.hold_count} | errors={r.error_count}"
        )
        if r.stage_means_ms:
            print(f"    stages(ms): {r.stage_means_ms}")
    print(
        f"  Summary: p50_mean={statistics.mean(p50_vals):.3f} ms | "
        f"p95_mean={statistics.mean(p95_vals):.3f} ms | p95_stddev={p95_std:.3f} ms | "
        f"OPS02_limit={settings.OPS_LATENCY_P95_SECONDS * 1000} ms"
    )


async def main_async(
    args: argparse.Namespace,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    dev_tasks = _load_non_sealed_dev_tasks()
    if args.mode == "live-http":
        tokens: list[str] | None = getattr(args, "access_token", None) or None
        rounds = [
            await _run_live_http_round(
                idx + 1,
                base_url=args.base_url,
                dev_tasks=dev_tasks,
                concurrency=args.concurrency,
                requests_per_user=args.requests_per_user,
                access_tokens=tokens,
                transport=transport,
            )
            for idx in range(args.rounds)
        ]
        label = f"OPS 02 LIVE HTTP ({args.base_url})"
        _print_report(label, rounds)
        _assert_ops02_passed(label, rounds)
        return

    passages, fields = _load_corpus()
    uncached = [
        await _run_local_round(
            idx + 1,
            dev_tasks=dev_tasks,
            passages=passages,
            fields=fields,
            use_cache=False,
            simulated_llm_ms=args.simulated_llm_ms,
            concurrency=args.concurrency,
            requests_per_user=args.requests_per_user,
        )
        for idx in range(args.rounds)
    ]
    cached = [
        await _run_local_round(
            idx + 1,
            dev_tasks=dev_tasks,
            passages=passages,
            fields=fields,
            use_cache=True,
            simulated_llm_ms=args.simulated_llm_ms,
            concurrency=args.concurrency,
            requests_per_user=args.requests_per_user,
        )
        for idx in range(args.rounds)
    ]
    _print_report("LOCAL PIPELINE — WITHOUT RETRIEVAL CACHE", uncached)
    _print_report("LOCAL PIPELINE — WITH PERMISSION-SCOPED CACHE", cached)
    _assert_ops02_passed("LOCAL PIPELINE — WITHOUT RETRIEVAL CACHE", uncached)
    _assert_ops02_passed("LOCAL PIPELINE — WITH PERMISSION-SCOPED CACHE", cached)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run CKPA-105 OPS 02 concurrency benchmark.")
    parser.add_argument(
        "--mode",
        choices=("local-pipeline", "live-http"),
        default="local-pipeline",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--access-token",
        action="append",
        default=None,
        help="Optional pre-issued bearer token(s) for --mode live-http.",
    )
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--requests-per-user", type=int, default=20)
    parser.add_argument("--simulated-llm-ms", type=float, default=0.0)
    args = parser.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
