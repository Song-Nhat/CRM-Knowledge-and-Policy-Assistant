"""Spec 005 regression tests: Unified CKPAError hierarchy, DB classification & error envelopes."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import APIRouter, HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field
from sqlalchemy.exc import (
    DataError,
    DBAPIError,
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
)

import src.db as db_module
from src.main import _is_authority_connectivity_error, create_app
from src.modules.answer.router import _resolve_snapshot_age_hours
from src.modules.knowledge.ingestion.service import (
    CorpusCeilingExceeded as IngestionCorpusCeilingExceeded,
)
from src.modules.knowledge.ingestion.service import (
    IdempotencyKeyConflict as IngestionIdempotencyKeyConflict,
)
from src.modules.knowledge.ingestion.service import (
    StaleBatchRejected as IngestionStaleBatchRejected,
)
from src.modules.knowledge.retrieval.service import RetrievalService
from src.shared.auth import AuthenticatedUser, create_access_token
from src.shared.enums import UserRole
from src.shared.exceptions import (
    AccessDenied,
    AuthorityUnavailable,
    CitationValidationFailed,
    CKPAError,
    ConfigurationError,
    CorpusCeilingExceeded,
    CriticalFieldMissing,
    DataConflictError,
    ExternalServiceError,
    IdempotencyKeyConflict,
    InsufficientEvidence,
    InvalidInputError,
    O1OptionDisabledError,
    PolicyNotFound,
    PolicyWithdrawn,
    QuotaExceeded,
    SourceConflict,
    StaleAnswerBlocked,
    StaleBatchRejected,
)


class _StrictPayload(BaseModel):
    question: str = Field(..., min_length=5)
    top_k: int = Field(..., ge=1, le=8)


def test_ckpa_error_hierarchy_and_ingestion_reexports() -> None:
    """All domain exceptions inherit from CKPAError and ingestion re-exports stay identical."""
    assert IngestionIdempotencyKeyConflict is IdempotencyKeyConflict
    assert IngestionStaleBatchRejected is StaleBatchRejected
    assert IngestionCorpusCeilingExceeded is CorpusCeilingExceeded
    assert issubclass(O1OptionDisabledError, AccessDenied)

    for exc_cls, expected_status, expected_code in (
        (PolicyNotFound, 404, "POLICY_NOT_FOUND"),
        (AccessDenied, 403, "ACCESS_DENIED"),
        (O1OptionDisabledError, 403, "O1_OPTION_DISABLED_IN_BASE_SCOPE"),
        (PolicyWithdrawn, 409, "POLICY_WITHDRAWN"),
        (StaleAnswerBlocked, 409, "STALE_ANSWER_BLOCKED"),
        (SourceConflict, 409, "SOURCE_CONFLICT"),
        (DataConflictError, 409, "DATA_CONFLICT"),
        (IdempotencyKeyConflict, 409, "IDEMPOTENCY_CONFLICT"),
        (StaleBatchRejected, 409, "STALE_BATCH_REJECTED"),
        (InsufficientEvidence, 422, "INSUFFICIENT_EVIDENCE"),
        (CitationValidationFailed, 422, "CITATION_INVALID"),
        (CriticalFieldMissing, 422, "CRITICAL_FIELD_MISSING"),
        (CorpusCeilingExceeded, 422, "CORPUS_CEILING_EXCEEDED"),
        (InvalidInputError, 422, "INVALID_INPUT"),
        (QuotaExceeded, 429, "QUOTA_EXCEEDED"),
        (AuthorityUnavailable, 503, "AUTHORITY_UNAVAILABLE"),
        (ExternalServiceError, 503, "EXTERNAL_SERVICE_UNAVAILABLE"),
        (ConfigurationError, 500, "CONFIGURATION_ERROR"),
    ):
        err = exc_cls("safe detail")
        assert isinstance(err, CKPAError)
        assert err.http_status == expected_status
        assert err.error_code == expected_code
        assert err.detail == "safe detail"
        assert str(err) == "safe detail"

    with pytest.raises(ValueError, match="Invalid canonical error_code"):
        CKPAError("bad", error_code="invalid code!")
    with pytest.raises(ValueError, match="http_status must be within 400..599"):
        CKPAError("bad", http_status=200)


def test_authority_connectivity_classifier_excludes_integrity_and_data_errors() -> None:
    """IntegrityError and DataError are never misclassified as 503 DB connectivity outages."""
    integrity = IntegrityError("INSERT", {}, Exception("duplicate key value violates unique"))
    data_err = DataError("INSERT", {}, Exception("invalid input syntax for type integer"))
    op_err = OperationalError("SELECT 1", {}, Exception("connection reset"))
    iface_err = InterfaceError("SELECT 1", {}, Exception("connection closed"))
    disc_err = DisconnectionError("pool invalidated")
    inv_dbapi = DBAPIError("SELECT 1", {}, Exception("broken pipe"), connection_invalidated=True)
    ok_dbapi = DBAPIError("SELECT 1", {}, Exception("other"), connection_invalidated=False)

    assert _is_authority_connectivity_error(integrity) is False
    assert _is_authority_connectivity_error(data_err) is False
    assert _is_authority_connectivity_error(ok_dbapi) is False
    assert _is_authority_connectivity_error(op_err) is True
    assert _is_authority_connectivity_error(iface_err) is True
    assert _is_authority_connectivity_error(disc_err) is True
    assert _is_authority_connectivity_error(inv_dbapi) is True


@pytest.mark.asyncio
async def test_uniform_error_envelope_across_db_validation_http_and_domain_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every 4xx/5xx error path returns StandardErrorEnvelope with SEC 06 headers & log code."""
    test_app = create_app(app_env="production")
    fault_router = APIRouter()

    @fault_router.post("/api/v1/_test/validate")
    async def _validate(body: _StrictPayload) -> dict[str, Any]:
        return body.model_dump()

    @fault_router.get("/api/v1/_test/integrity")
    async def _integrity() -> dict[str, str]:
        raise IntegrityError("INSERT INTO users (email='secret@vn.vn')", {}, Exception("unique"))

    @fault_router.get("/api/v1/_test/data-error")
    async def _data_error() -> dict[str, str]:
        raise DataError("INSERT INTO t VALUES ('0912345678')", {}, Exception("bad syntax"))

    @fault_router.get("/api/v1/_test/idempotency")
    async def _idempotency() -> dict[str, str]:
        raise IdempotencyKeyConflict("Idempotency key already used with different payload.")

    @fault_router.get("/api/v1/_test/stale-batch")
    async def _stale_batch() -> dict[str, str]:
        raise StaleBatchRejected("Batch timestamp older than authoritative snapshot.")

    @fault_router.get("/api/v1/_test/ceiling")
    async def _ceiling() -> dict[str, str]:
        raise CorpusCeilingExceeded("Corpus ceiling of 500 passages exceeded.")

    @fault_router.get("/api/v1/_test/permission")
    async def _permission() -> dict[str, str]:
        raise PermissionError("O1_OPTION_DISABLED_IN_BASE_SCOPE: Cannot apply O1 context.")

    @fault_router.get("/api/v1/_test/config-missing")
    async def _config_missing() -> dict[str, str]:
        raise ConfigurationError("Prompt missing at C:/secret/internal/prompt.txt")

    @fault_router.get("/api/v1/_test/http-401")
    async def _http_401() -> dict[str, str]:
        raise HTTPException(
            status_code=401,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @fault_router.get("/api/v1/_test/http-prefix")
    async def _http_prefix() -> dict[str, str]:
        raise HTTPException(
            status_code=403,
            detail="FUTURE_PREVIEW_FORBIDDEN: Chỉ policy_owner mới được xem trước.",
        )

    test_app.include_router(fault_router)
    caplog.set_level(logging.INFO, logger="ckpa.http")

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        r_val = await client.post(
            "/api/v1/_test/validate",
            json={"question": "0912", "top_k": 99},
            headers={"X-Request-ID": "req-val-422"},
        )
        r_int = await client.get(
            "/api/v1/_test/integrity", headers={"X-Request-ID": "req-int-409"}
        )
        r_dat = await client.get(
            "/api/v1/_test/data-error", headers={"X-Request-ID": "req-dat-422"}
        )
        r_idm = await client.get("/api/v1/_test/idempotency")
        r_stb = await client.get("/api/v1/_test/stale-batch")
        r_cel = await client.get("/api/v1/_test/ceiling")
        r_prm = await client.get("/api/v1/_test/permission")
        r_cfg = await client.get("/api/v1/_test/config-missing")
        r_401 = await client.get("/api/v1/_test/http-401", headers={"X-Request-ID": "req-401"})
        r_pfx = await client.get("/api/v1/_test/http-prefix")
        r_404 = await client.get("/api/v1/_test/does-not-exist")
        r_405 = await client.delete("/api/v1/_test/integrity")

    cases = (
        (r_val, 422, "VALIDATION_ERROR"),
        (r_int, 409, "DATA_CONFLICT"),
        (r_dat, 422, "INVALID_INPUT"),
        (r_idm, 409, "IDEMPOTENCY_CONFLICT"),
        (r_stb, 409, "STALE_BATCH_REJECTED"),
        (r_cel, 422, "CORPUS_CEILING_EXCEEDED"),
        (r_prm, 403, "O1_OPTION_DISABLED_IN_BASE_SCOPE"),
        (r_cfg, 500, "CONFIGURATION_ERROR"),
        (r_401, 401, "UNAUTHORIZED"),
        (r_pfx, 403, "FUTURE_PREVIEW_FORBIDDEN"),
        (r_404, 404, "NOT_FOUND"),
        (r_405, 405, "METHOD_NOT_ALLOWED"),
    )
    for resp, expected_status, expected_code in cases:
        assert resp.status_code == expected_status
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert resp.headers["Referrer-Policy"] == "no-referrer"
        assert resp.headers["Cache-Control"] == "no-store"
        body = resp.json()
        assert body["error_code"] == expected_code
        assert body["request_id"] == resp.headers["X-Request-ID"]
        assert body["detail"]

    # Sanitization & preservation guarantees
    assert r_401.headers.get("WWW-Authenticate") == "Bearer"
    assert isinstance(r_val.json()["detail"], list)
    for item in r_val.json()["detail"]:
        assert set(item.keys()) == {"loc", "msg", "type"}
        assert "0912" not in str(item)
    assert "secret@vn.vn" not in r_int.json()["detail"]
    assert "0912345678" not in r_dat.json()["detail"]
    assert "C:/secret/internal" not in r_cfg.json()["detail"]

    # Structured http_request logs record non-empty error_code for every failed route
    http_logs = [rec.getMessage() for rec in caplog.records if "http_request" in rec.getMessage()]
    assert any("req-val-422" in m and "error_code=VALIDATION_ERROR" in m for m in http_logs)
    assert any("req-int-409" in m and "error_code=DATA_CONFLICT" in m for m in http_logs)
    assert any("req-dat-422" in m and "error_code=INVALID_INPUT" in m for m in http_logs)
    assert any("req-401" in m and "error_code=UNAUTHORIZED" in m for m in http_logs)
    assert not any("error_code=none" in m for m in http_logs)


@pytest.mark.asyncio
async def test_retrieval_future_preview_for_reader_returns_uniform_403_envelope() -> None:
    """POST /api/v1/retrieval/search returns 403 FUTURE_PREVIEW_FORBIDDEN envelope for reader."""
    test_app = create_app(app_env="development")
    reader = AuthenticatedUser(
        user_id="u-reader-403",
        email="reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )
    token = create_access_token(reader)
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/retrieval/search",
            json={"query": "chiết khấu", "allow_future_preview": True},
            headers={"Authorization": f"Bearer {token}", "X-Request-ID": "req-future-403"},
        )
    assert resp.status_code == 403
    assert resp.headers["X-Request-ID"] == "req-future-403"
    body = resp.json()
    assert body["error_code"] == "FUTURE_PREVIEW_FORBIDDEN"
    assert body["request_id"] == "req-future-403"
    assert "FUTURE_PREVIEW_FORBIDDEN" in body["detail"]


@pytest.mark.asyncio
async def test_get_db_rolls_back_session_on_unhandled_exception() -> None:
    """get_db() explicitly rolls back uncommitted DB state when an error escapes a request."""
    fake_session = AsyncMock()

    class _FakeSessionCtx:
        async def __aenter__(self) -> AsyncMock:
            return fake_session

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
            _ = (exc_type, exc, tb)
            return False

    with patch.object(db_module, "AsyncSessionLocal", return_value=_FakeSessionCtx()):
        gen = db_module.get_db()
        yielded = await gen.__anext__()
        assert yielded is fake_session
        with pytest.raises(RuntimeError, match="boom"):
            await gen.athrow(RuntimeError("boom"))

    fake_session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_non_fatal_fallbacks_emit_pii_free_warning_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Best-effort fallbacks log warning error_type without leaking query text or crashing."""
    caplog.set_level(logging.WARNING)

    with patch(
        "src.modules.answer.router.knowledge_service.get_latest_snapshot_age",
        side_effect=RuntimeError("db down with 0912345678"),
    ):
        age = await _resolve_snapshot_age_hours(AsyncMock())
    assert age is None
    assert any(
        "snapshot_age_lookup_failed" in rec.getMessage() and "RuntimeError" in rec.getMessage()
        for rec in caplog.records
    )
    assert not any("0912345678" in rec.getMessage() for rec in caplog.records)

    class _BrokenDb:
        bind = type("_Bind", (), {"dialect": type("_Dial", (), {"name": "postgresql"})()})()

        async def execute(self, stmt: Any) -> Any:
            _ = stmt
            raise RuntimeError("pg_trgm extension unavailable")

    ranks = await RetrievalService()._compute_pg_trgm_ranks(
        _BrokenDb(),
        [],
        "chiết khấu khách hàng 0912345678",
    )
    assert ranks == {}
    assert any(
        "retrieval_auxiliary_rank_fallback" in rec.getMessage()
        and "mode=pg_trgm" in rec.getMessage()
        for rec in caplog.records
    )
    assert not any("0912345678" in rec.getMessage() for rec in caplog.records)


@pytest.mark.asyncio
async def test_ready_and_degraded_health_503_include_standard_error_envelope(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GET /ready and hardened /health 503 include StandardErrorEnvelope + logged error_code."""
    test_app = create_app(app_env="production")
    monkeypatch.setattr("src.main.settings.APP_ENV", "production")
    caplog.set_level(logging.INFO, logger="ckpa.http")

    with patch(
        "src.main._probe_runtime_dependencies",
        new=AsyncMock(return_value={"database": "unavailable", "redis": "unavailable"}),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=test_app), base_url="http://test"
        ) as client:
            r_ready = await client.get("/ready", headers={"X-Request-ID": "req-ready-503"})
            r_health = await client.get("/health", headers={"X-Request-ID": "req-health-503"})

    for resp, req_id in ((r_ready, "req-ready-503"), (r_health, "req-health-503")):
        assert resp.status_code == 503
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["dependencies"] == {"database": "unavailable", "redis": "unavailable"}
        assert body["error_code"] == "AUTHORITY_UNAVAILABLE"
        assert body["request_id"] == req_id
        assert body["detail"]

    http_logs = [rec.getMessage() for rec in caplog.records if "http_request" in rec.getMessage()]
    assert any("req-ready-503" in m and "error_code=AUTHORITY_UNAVAILABLE" in m for m in http_logs)
    assert any("req-health-503" in m and "error_code=AUTHORITY_UNAVAILABLE" in m for m in http_logs)
    assert not any("error_code=none" in m for m in http_logs)


@pytest.mark.asyncio
async def test_threshold_check_rejects_non_finite_inverted_and_sanitizes_repr() -> None:
    """Policy & Selection threshold checks reject NaN/Infinity/low>high with clean 422."""
    from decimal import Decimal

    from src.modules.policy.selection.service import SelectionService
    from src.modules.policy.service import PolicyService
    from src.shared.enums import ComparisonOperator

    policy_svc = PolicyService()
    selection_svc = SelectionService()
    for bad_op, bad_actual, bad_target in (
        (ComparisonOperator.LE, Decimal("15"), "Infinity"),
        (ComparisonOperator.LE, Decimal("15"), "-Infinity"),
        (ComparisonOperator.LE, Decimal("15"), "NaN"),
        (ComparisonOperator.LE, Decimal("NaN"), "15"),
        (ComparisonOperator.BETWEEN, Decimal("15"), "-Infinity;Infinity"),
        (ComparisonOperator.BETWEEN, Decimal("15"), "20;10"),
        (ComparisonOperator.BETWEEN, Decimal("15"), "no-semicolon"),
    ):
        with pytest.raises(ValueError):
            policy_svc.evaluate_numeric_threshold(bad_op, bad_actual, bad_target)
        with pytest.raises(ValueError):
            selection_svc.evaluate_numeric_threshold(bad_op, bad_actual, bad_target)

    # REQUIRED operator remains non-raising for NaN/Infinity
    assert (
        policy_svc.evaluate_numeric_threshold(
            ComparisonOperator.REQUIRED, Decimal("NaN"), "1"
        )
        is False
    )

    test_app = create_app(app_env="development")
    reader = AuthenticatedUser(
        user_id="u-thresh-01",
        email="reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )
    token = create_access_token(reader)
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        for payload in (
            {"operator": "<=", "actual_value": 15, "threshold_value": "NaN"},
            {"operator": "<=", "actual_value": 15, "threshold_value": "Infinity"},
            {"operator": "between", "actual_value": 15, "threshold_value": "-Infinity;Infinity"},
            {"operator": "between", "actual_value": 15, "threshold_value": "20;10"},
        ):
            resp = await client.post(
                "/api/v1/policy/threshold-check",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 422
            body = resp.json()
            assert body["error_code"] == "VALIDATION_ERROR"
            assert "<class" not in str(body["detail"])


@pytest.mark.asyncio
async def test_whitespace_and_boundary_validation_reject_before_services() -> None:
    """Blank inputs, invalid calendar months, inverted dates, and eval error overflow return 422."""
    test_app = create_app(app_env="development")
    admin = AuthenticatedUser(
        user_id="u-admin-val",
        email="admin@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"administrator", "reader"}),
    )
    evaluator = AuthenticatedUser(
        user_id="u-eval-val",
        email="eval@songnhat.vn",
        roles=frozenset({UserRole.INDEPENDENT_EVALUATOR}),
        allowed_audiences=frozenset({"independent_evaluator"}),
    )
    admin_tok = create_access_token(admin)
    eval_tok = create_access_token(evaluator)

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        responses = [
            await client.post(
                "/api/v1/answer",
                json={"question": "   "},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.post(
                "/api/v1/retrieval/search",
                json={"query": "   "},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.post(
                "/api/v1/feedback",
                json={"task_id": "TASK-1", "reason": "missing_source", "comment": "     "},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.post(
                "/api/v1/referral",
                json={
                    "task_id": "TASK-1",
                    "target_owner": "owner-1",
                    "policy_family": "commercial_quoting_approval",
                    "question_summary": "      ",
                },
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.get(
                "/api/v1/audit/cost-meter?month_key=2026-99",
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.get(
                "/api/v1/audit/cost-meter?month_key=2026-00",
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.get(
                "/api/v1/audit/effort-logs?date_from=2026-12-10&date_to=2026-12-01",
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.get(
                "/api/v1/audit/effort-logs/export.csv?date_from=2026-12-10&date_to=2026-12-01",
                headers={"Authorization": f"Bearer {admin_tok}"},
            ),
            await client.post(
                "/api/v1/evaluation/runs",
                json={
                    "release_gate": "G2",
                    "partition": "dev_60",
                    "total_cases": 10,
                    "critical_control_errors": 11,
                    "applicability_rate": 0.99,
                    "grounding_rate": 0.99,
                    "completeness_rate": 0.98,
                    "recall_at_5": 0.97,
                    "usefulness_rate": 0.96,
                    "fabrication_on_unanswerable_rate": 0.0,
                },
                headers={"Authorization": f"Bearer {eval_tok}"},
            ),
        ]

    for resp in responses:
        assert resp.status_code == 422
        body = resp.json()
        assert body["error_code"] == "VALIDATION_ERROR"
        assert body["request_id"] == resp.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_answer_o1_rejects_before_io_and_snapshot_propagates_connectivity() -> None:
    """POST /api/v1/answer blocks O1 before probes and propagates DB connectivity errors."""
    from sqlalchemy.exc import OperationalError

    test_app = create_app(app_env="development")
    reader = AuthenticatedUser(
        user_id="u-o1-fast",
        email="reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )
    token = create_access_token(reader)

    with patch(
        "src.modules.answer.router.admin_service.is_emergency_disabled",
        new=AsyncMock(side_effect=AssertionError("Redis probe should not run for disabled O1")),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=test_app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/v1/answer",
                json={
                    "question": "Chính sách chiết khấu doanh nghiệp?",
                    "o1_context": {"customer_id": "CUST-01", "customer_tier": "b2b"},
                },
                headers={"Authorization": f"Bearer {token}"},
            )
    assert resp.status_code == 403
    assert resp.json()["error_code"] == "O1_OPTION_DISABLED_IN_BASE_SCOPE"

    with patch(
        "src.modules.answer.router.knowledge_service.get_latest_snapshot_age",
        side_effect=OperationalError("SELECT 1", {}, RuntimeError("connection refused")),
    ):
        with pytest.raises(OperationalError):
            await _resolve_snapshot_age_hours(AsyncMock())


@pytest.mark.asyncio
async def test_missing_eval_run_and_policy_version_critical_fields_enforce_404_409_403() -> None:
    """Missing eval run returns 404; critical-fields enforces 404/409/403 lifecycle RBAC."""
    from src.modules.audit.evaluation.service import EvaluationService
    from src.modules.policy.service import PolicyService

    reader = AuthenticatedUser(
        user_id="u-cf-reader",
        email="reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )

    class _EmptyExecuteDb:
        async def execute(self, stmt: Any) -> Any:
            _ = stmt
            return type("_Res", (), {"scalar_one_or_none": lambda self: None})()

    with pytest.raises(PolicyNotFound):
        await EvaluationService().list_run_cases(
            _EmptyExecuteDb(),  # type: ignore[arg-type]
            reader,
            "EVAL-NOPE",
        )

    class _MockPolicyDb:
        def __init__(self, pv: object | None) -> None:
            self._pv = pv

        async def get(self, model: Any, pk: str) -> object | None:
            _ = (model, pk)
            return self._pv

    policy_svc = PolicyService()
    with pytest.raises(PolicyNotFound):
        await policy_svc.list_critical_fields(
            _MockPolicyDb(None),  # type: ignore[arg-type]
            reader,
            "PV-NOPE",
        )
    with pytest.raises(PolicyWithdrawn):
        await policy_svc.list_critical_fields(
            _MockPolicyDb(type("_PV", (), {"status": "withdrawn"})()),  # type: ignore[arg-type]
            reader,
            "PV-WD",
        )
    with pytest.raises(AccessDenied):
        await policy_svc.list_critical_fields(
            _MockPolicyDb(type("_PV", (), {"status": "superseded"})()),  # type: ignore[arg-type]
            reader,
            "PV-OLD",
            allow_historical=False,
        )


@pytest.mark.asyncio
async def test_admin_redis_oserror_and_iam_audit_failure_handled_cleanly(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Admin Redis OSError/TimeoutError and IAM audit persistence timeout fail cleanly."""
    from src.modules.identity.service import IdentityService
    from src.modules.policy.admin.service import AdminService

    caplog.set_level(logging.WARNING)
    admin = AuthenticatedUser(
        user_id="u-adm-os",
        email="admin@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"administrator"}),
    )

    # set_emergency_disable(disabled=False) converts bare OSError to AuthorityUnavailable
    admin_svc = AdminService()
    with patch(
        "src.modules.policy.admin.service.redis.from_url",
        side_effect=OSError("network unreachable"),
    ):
        with pytest.raises(AuthorityUnavailable):
            await admin_svc.set_emergency_disable(admin, False, "clear test")

    # IdentityService._persist_sec08_audit emits structured warning without crashing
    class _SlowCommitDb:
        def add(self, obj: Any) -> None:
            _ = obj

        async def commit(self) -> None:
            raise TimeoutError("db commit timed out")

        async def rollback(self) -> None:
            return None

    await IdentityService()._persist_sec08_audit(
        _SlowCommitDb(),  # type: ignore[arg-type]
        actor_id="u-adm-os",
        actor_role="administrator",
        action="iam.token_issued",
        resource_id="u-adm-os",
        outcome="success",
        detail="test",
    )
    assert any("iam_audit_persist_failed" in rec.getMessage() for rec in caplog.records)
