"""Spec 004 regression tests: Live API hardening, critical-field dedupe, SEC 06, observability."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from unittest.mock import patch

import pytest
import redis
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.db import Base, _build_engine_kwargs
from src.main import _resolve_request_id, create_app
from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.audit.service import AuditService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.admin.service import AdminService
from src.modules.policy.models import CriticalField, Policy, PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.selection.schemas import CriticalFieldLookupRequest
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import (
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    QuotaStatus,
)
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.exceptions import AccessDenied, AuthorityUnavailable


def _make_cf(idx: int, dv_id: str = "VER-001", name: str | None = None) -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id=f"CF-{idx:03d}",
        policy_id="POL-001",
        policy_version_id="PV-001",
        document_version_id=dv_id,
        field_name=name or f"Quy định tham số số {idx}",
        field_type=CriticalFieldType.DURATION,
        operator=ComparisonOperator.LE,
        value=str(idx),
        unit="ngày làm việc",
        approval_role="sales",
        source_clause=f"Điều 1.{idx}",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


def _make_passage(pid: str = "PAS-002", dv_id: str = "VER-001") -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="DOC-001",
        document_version_id=dv_id,
        title="Hiệu lực báo giá chuẩn",
        content="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc kể từ ngày phát hành.",
        source_ref="DOC-001#1.2",
        page_number=1,
        clause_ref="Điều 1.2",
        language="vi",
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_db_engine_kwargs_dialect_safe_and_bounded_timeout() -> None:
    """SQLite URLs omit pool_size while asyncpg URLs enforce a bounded connect timeout."""
    sqlite_kw = _build_engine_kwargs("sqlite+aiosqlite:///tmp/test.db")
    assert "pool_size" not in sqlite_kw
    assert "connect_args" not in sqlite_kw

    pg_kw = _build_engine_kwargs("postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa_db")
    assert "pool_size" in pg_kw
    assert pg_kw["connect_args"] == {"timeout": 2}


def test_selection_lookup_deduplicates_duplicate_version_ids_and_field_ids() -> None:
    """Duplicate version_ids never duplicate critical_fields (prevents 75-field prompt overflow)."""
    svc = SelectionService()
    fields = [_make_cf(i) for i in range(1, 13)]
    res = svc.lookup_critical_fields(
        CriticalFieldLookupRequest(
            version_ids=["VER-001", "VER-001", "VER-001"],
            governing_date=date(2026, 12, 8),
        ),
        fields,
    )
    assert len(res) == 1
    assert res[0].fields_found == 12
    ids = [item["field_id"] for item in res[0].fields]
    assert len(ids) == len(set(ids)) == 12


@pytest.mark.asyncio
async def test_orchestrator_deduplicates_and_bounds_prompt_critical_fields_to_8() -> None:
    """Prompt envelope receives <= 8 unique relevant critical fields while cap warning remains."""
    passage = _make_passage()
    many_fields = [_make_cf(i) for i in range(1, 20)]
    target_cf = _make_cf(99, name="Thời hạn hiệu lực báo giá chuẩn")
    # Pass duplicate + 20 fields to simulate multi-version G1 corpus
    input_fields = [*many_fields, target_cf, target_cf, many_fields[0]]
    captured_requests: list[LLMGenerationRequest] = []

    class _CaptureLLM:
        async def generate(self, req: LLMGenerationRequest) -> LLMGenerationResult:
            captured_requests.append(req)
            return LLMGenerationResult(
                guidance_text="Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
                verbatim_quotes=[passage.content],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=600,
                output_tokens=120,
                llm_calls_used=1,
            )

    class _StubRetrieval:
        def compute_rrf_score(self, vector_rank, fts_rank, trgm_rank=None, *, k=60) -> float:
            return 1.0 / (k + (fts_rank or 1))

        async def search_hybrid(
            self, user, spec: HybridQuerySpec, *, db=None, query_embedding=None
        ):
            _ = (user, spec, db, query_embedding)
            return [passage]

        async def fetch_authoritative_passages(self, user, passage_ids, db=None):
            _ = (user, db)
            return {passage.passage_id: passage} if passage.passage_id in passage_ids else {}

    class _StubAudit:
        async def check_monthly_quota(self, db=None, month_key=None) -> QuotaStatus:
            _ = (db, month_key)
            return QuotaStatus(
                month_key="2026-12",
                packages_used=0,
                package_quota=1000,
                llm_calls_used=0,
                llm_call_quota=2000,
                allowed=True,
            )

        async def record_usage_meter(self, db=None, **kwargs) -> None:
            _ = (db, kwargs)

        async def record_audit_event(self, db=None, **kwargs) -> None:
            _ = (db, kwargs)

    user = AuthenticatedUser(
        user_id="u-hardening",
        email="u@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )
    cand = ApplicabilityCandidate(
        version_id="VER-001",
        policy_id="POL-001",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
    )
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval(),
        llm_generator=_CaptureLLM(),
        audit_meter=_StubAudit(),
    )
    pkg, _ = await orch.execute_pipeline_with_timings(
        user,
        AnswerQueryRequest(question="Thời hạn hiệu lực báo giá chuẩn là bao lâu?"),
        candidates=[cand],
        critical_fields=input_fields,
    )

    assert pkg.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert len(req.critical_fields) == 8
    assert req.critical_fields[0].field_id == "CF-099"
    assert req.user_prompt_envelope.count("<critical_field ") == 8
    assert pkg.critical_field_cap_warning is not None
    assert "(20/8" in pkg.critical_field_cap_warning


@pytest.mark.asyncio
async def test_universal_sec06_headers_and_json_503_500_with_request_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """DB outages return JSON 503 and unhandled errors return JSON 500 with SEC 06 headers."""
    test_app = create_app(app_env="production")
    fault_router = APIRouter()

    @fault_router.get("/api/v1/_test/db-refused")
    async def _db_refused() -> dict[str, str]:
        raise ConnectionRefusedError("postgres refused")

    @fault_router.get("/api/v1/_test/sql-error")
    async def _sql_error() -> dict[str, str]:
        raise OperationalError("SELECT 1", {}, Exception("conn lost"))

    @fault_router.get("/api/v1/_test/db-timeout")
    async def _db_timeout() -> dict[str, str]:
        raise TimeoutError("asyncpg connect timeout")

    @fault_router.get("/api/v1/_test/db-dualstack-oserror")
    async def _db_dualstack() -> dict[str, str]:
        raise OSError("Multiple exceptions: [Errno 1225] Connect call failed")

    @fault_router.get("/api/v1/_test/domain-403")
    async def _domain_403() -> dict[str, str]:
        raise AccessDenied("RBAC_DENIED_TEST")

    @fault_router.get("/api/v1/_test/boom")
    async def _boom() -> dict[str, str]:
        raise RuntimeError("sensitive internal traceback detail")

    test_app.include_router(fault_router)

    caplog.set_level(logging.INFO, logger="ckpa.http")
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        r503 = await client.get("/api/v1/_test/db-refused", headers={"X-Request-ID": "req-503.ok"})
        r503_sql = await client.get("/api/v1/_test/sql-error")
        r503_to = await client.get("/api/v1/_test/db-timeout")
        r503_os = await client.get("/api/v1/_test/db-dualstack-oserror")
        r403 = await client.get("/api/v1/_test/domain-403", headers={"X-Request-ID": "req-403.ok"})
        r500 = await client.get(
            "/api/v1/_test/boom",
            headers={"X-Request-ID": "bad\nforged-log-line"},
        )

    for resp, expected_status, expected_code in (
        (r503, 503, "AUTHORITY_UNAVAILABLE"),
        (r503_sql, 503, "AUTHORITY_UNAVAILABLE"),
        (r503_to, 503, "AUTHORITY_UNAVAILABLE"),
        (r503_os, 503, "AUTHORITY_UNAVAILABLE"),
        (r403, 403, "ACCESS_DENIED"),
        (r500, 500, "INTERNAL_SERVER_ERROR"),
    ):
        assert resp.status_code == expected_status
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert resp.headers["Referrer-Policy"] == "no-referrer"
        assert resp.headers["Cache-Control"] == "no-store"
        assert "Strict-Transport-Security" in resp.headers
        assert resp.headers["X-Request-ID"]
        payload = resp.json()
        assert payload["error_code"] == expected_code
        assert payload["request_id"] == resp.headers["X-Request-ID"]
        assert "sensitive internal traceback" not in payload["detail"]

    assert r503.headers["X-Request-ID"] == "req-503.ok"
    assert "\n" not in r500.headers["X-Request-ID"]
    assert _resolve_request_id("bad\r\ninjection") != "bad\r\ninjection"
    assert any(
        "http_request" in rec.getMessage() and "req-503.ok" in rec.getMessage()
        for rec in caplog.records
    )
    assert any(
        "req-403.ok" in rec.getMessage() and "error_code=ACCESS_DENIED" in rec.getMessage()
        for rec in caplog.records
    )


@pytest.mark.asyncio
async def test_uptime_probe_catches_asyncpg_connection_refused_error() -> None:
    """Uptime probe catches bare ConnectionRefusedError from asyncpg and fails closed cleanly."""

    class _RefusingDb:
        async def execute(self, stmt):
            _ = stmt
            raise ConnectionRefusedError("postgres refused")

    with patch(
        "src.modules.policy.admin.service.redis.from_url",
        side_effect=redis.ConnectionError("Redis down"),
    ):
        with pytest.raises(AuthorityUnavailable, match="neither Redis counters nor a database"):
            await AdminService().run_ops06_uptime_probe(_RefusingDb())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_audit_cost_meter_vnd_and_log_metadata_exposed() -> None:
    """Cost meter sums estimated_cost_vnd and audit logs return non-sensitive metadata."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[UsageCostMeter.__table__, AuditLog.__table__])

    class _SyncAsAsync:
        def __init__(self, s: Session) -> None:
            self._s = s

        async def execute(self, stmt):
            return self._s.execute(stmt)

    with Session(engine) as session:
        session.add_all(
            [
                UsageCostMeter(
                    month_key="2026-12",
                    task_id="T-1",
                    llm_calls=1,
                    input_tokens=1000,
                    output_tokens=200,
                    estimated_cost_vnd=114.3,
                ),
                UsageCostMeter(
                    month_key="2026-12",
                    task_id="T-2",
                    llm_calls=2,
                    input_tokens=1500,
                    output_tokens=300,
                    estimated_cost_vnd=171.45,
                ),
                AuditLog(
                    actor_id="p4-staff-sales-01",
                    actor_role="reader",
                    action="answer_execute_pipeline",
                    resource_type="answer_package",
                    resource_id="ANS-1",
                    outcome="answered",
                    metadata_json={"prompt_version": "v1-abc", "estimated_cost_vnd": 114.3},
                ),
            ]
        )
        session.commit()

        svc = AuditService()
        db = _SyncAsAsync(session)
        summary = await svc.summarize_month_usage(db, month_key="2026-12")  # type: ignore[arg-type]
        logs = await svc.list_audit_logs(db, limit=5)  # type: ignore[arg-type]

    engine.dispose()
    assert summary.total_estimated_cost_vnd == pytest.approx(285.75)
    assert len(logs) == 1
    assert logs[0].metadata == {"prompt_version": "v1-abc", "estimated_cost_vnd": 114.3}


@pytest.mark.asyncio
async def test_policy_service_load_gate_inputs_deduplicates_candidates_and_fields() -> None:
    """load_gate_inputs_for_versions deduplicates (version_id, policy_id) and field_id (FR-001)."""
    from src.modules.knowledge.models import Document, DocumentVersion

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Document.__table__,
            DocumentVersion.__table__,
            Policy.__table__,
            PolicyVersion.__table__,
            CriticalField.__table__,
        ],
    )

    class _SyncAsAsync:
        def __init__(self, s: Session) -> None:
            self._s = s

        async def execute(self, stmt):
            return self._s.execute(stmt)

    now = datetime(2026, 11, 10, tzinfo=UTC)
    with Session(engine) as session:
        session.add(
            Document(
                id="DOC-1",
                title="Policy 1",
                policy_family="commercial_quoting_approval",
                authority_tier="policy",
                owner="Owner",
                source_ref="DOC-1",
            )
        )
        session.add(
            DocumentVersion(
                id="VER-1",
                document_id="DOC-1",
                recorded_at=now,
                effective_from=now,
                status="effective",
            )
        )
        session.add(
            Policy(id="POL-1", title="Policy 1", policy_family="commercial_quoting_approval")
        )
        session.add_all(
            [
                PolicyVersion(
                    id="PV-1A",
                    policy_id="POL-1",
                    document_version_id="VER-1",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status="effective",
                    effective_from=now,
                    recorded_at=now,
                    owner="Owner",
                ),
                PolicyVersion(
                    id="PV-1B",
                    policy_id="POL-1",
                    document_version_id="VER-1",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status="effective",
                    effective_from=now,
                    recorded_at=now,
                    owner="Owner",
                ),
            ]
        )
        session.add(
            CriticalField(
                id="CF-1",
                policy_id="POL-1",
                policy_version_id="PV-1A",
                document_version_id="VER-1",
                field_name="Hiệu lực báo giá",
                field_type="duration",
                operator="<=",
                value="15",
                unit="ngày",
                approval_role="sales",
                source_clause="Điều 1",
                scope="company:SN;branch:all",
                audience="reader",
                status="effective",
            )
        )
        session.commit()

        user = AuthenticatedUser(
            user_id="u-dedupe",
            email="u@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )
        cands, cfs = await PolicyService().load_gate_inputs_for_versions(
            _SyncAsAsync(session),  # type: ignore[arg-type]
            user,
            ["VER-1", "VER-1"],
        )

    engine.dispose()
    assert len(cands) == 1
    assert cands[0].version_id == "VER-1"
    assert cands[0].policy_id == "POL-1"
    assert [cf.field_id for cf in cfs] == ["CF-1"]

