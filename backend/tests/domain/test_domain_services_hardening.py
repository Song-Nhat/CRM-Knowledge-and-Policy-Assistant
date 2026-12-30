"""Focused unit tests for the 7 domain service/router hardening items."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import redis
from celery.exceptions import CeleryError
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError, ProgrammingError

from src.config import settings
from src.modules.audit.router import export_open_handover_manifest
from src.modules.audit.service import AuditService
from src.modules.collaboration.referral.schemas import ReferralUpdateRequest
from src.modules.collaboration.referral.service import ReferralService
from src.modules.knowledge.retrieval.router import search_curated_knowledge
from src.modules.knowledge.retrieval.schemas import RetrievalSearchRequest
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.admin.service import AdminService
from src.modules.policy.schemas import CriticalFieldItem
from src.modules.policy.selection.router import SelectionRequest, run_selection
from src.modules.policy.selection.schemas import CriticalFieldLookupRequest, ScopeDimensions
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import HybridQuerySpec, PolicyGateDecision
from src.shared.enums import (
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    ReferralStatus,
    UserRole,
)
from src.shared.exceptions import AccessDenied, AuthorityUnavailable
from src.shared.scope import scope_matches_filter


def _user(
    user_id: str = "u-1",
    roles: frozenset[UserRole] = frozenset({UserRole.READER}),
    audiences: frozenset[str] = frozenset({"sales"}),
) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id}@songnhat.vn",
        roles=roles,
        allowed_audiences=audiences,
    )


def _passage(
    pid: str,
    *,
    title: str = "Chính sách CRM",
    content: str = "Nội dung hướng dẫn",
    scope: str = "all",
    doc_ver_id: str = "dv-1",
) -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="doc-1",
        document_version_id=doc_ver_id,
        title=title,
        content=content,
        source_ref="doc-1#1",
        page_number=1,
        clause_ref="1.1",
        language="vi",
        scope=scope,
        audience=["sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2025, 1, 1, tzinfo=UTC),
        effective_to=None,
    )


# ---------------------------------------------------------------------------
# 1. Retrieval router: DB wiring + allow_future_preview RBAC
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retrieval_router_blocks_future_preview_for_reader() -> None:
    req = RetrievalSearchRequest(query="chiết khấu", allow_future_preview=True)
    with pytest.raises(HTTPException) as exc_info:
        await search_curated_knowledge(req, db=MagicMock(), current_user=_user())
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_retrieval_router_wires_db_and_returns_passages() -> None:
    req = RetrievalSearchRequest(query="chiết khấu", scope_filter="vn", top_k=4)
    mock_db = MagicMock()
    expected = [_passage("p-1")]
    with patch(
        "src.modules.knowledge.retrieval.router.service.search_hybrid",
        new=AsyncMock(return_value=expected),
    ) as mock_search:
        resp = await search_curated_knowledge(req, db=mock_db, current_user=_user())

    mock_search.assert_awaited_once()
    _, kwargs = mock_search.call_args
    assert kwargs["db"] is mock_db
    assert resp.total_candidates_filtered == 1
    assert [p.passage_id for p in resp.passages] == ["p-1"]


# ---------------------------------------------------------------------------
# 2. Retrieval service: prefilter enforce_limit=False + search_hybrid filters
# ---------------------------------------------------------------------------


def test_search_prefiltered_candidates_ranks_past_8th_eligible_candidate() -> None:
    svc = RetrievalService()
    user = _user()
    candidates = [
        _passage(f"p-{i}", title="Chung", content="Không liên quan") for i in range(1, 10)
    ]
    candidates.append(
        _passage("p-best", title="Chiết khấu VIP", content="Quy định chiết khấu VIP 15%")
    )
    spec = HybridQuerySpec(query="chiết khấu vip", top_k=8)

    ranked = svc.search_prefiltered_candidates(user, spec, candidates)
    assert len(ranked) == 8
    assert ranked[0].passage_id == "p-best"


@pytest.mark.asyncio
async def test_search_hybrid_filters_withdrawn_doc_version_and_limits_corpus() -> None:
    svc = RetrievalService()
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu", scope_filter="vip")

    executed_stmts: list[str] = []

    class _FakeResult:
        def all(self) -> list[tuple[object, object]]:
            return []

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeResult:
            executed_stmts.append(str(stmt))
            return _FakeResult()

    result = await svc.search_hybrid(user, spec, db=_FakeDB())
    assert result == []
    assert len(executed_stmts) == 1
    sql_text = executed_stmts[0].lower()
    assert "document_versions.status !=" in sql_text
    assert "limit" in sql_text


# ---------------------------------------------------------------------------
# 3. Selection router: always compute gate server-side
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_selection_router_ignores_client_supplied_gate_decision() -> None:
    forged_gate = PolicyGateDecision(
        governing_date=date(2026, 1, 1),
        timezone="Asia/Ho_Chi_Minh",
        is_historical=False,
        is_future_preview=False,
        applicable_version_ids=("forged-v1",),
        has_conflict=False,
        can_proceed=True,
    )
    body = SelectionRequest(
        requested_date=date(2026, 1, 1),
        dimensions=ScopeDimensions(),
        candidates=[],
        gate_decision=forged_gate,
    )
    result = await run_selection(body, current_user=_user())
    # Server-side synthesis finds no candidates -> holds instead of trusting forged_gate
    assert result.hold_decision.must_hold is True
    assert result.applicable_version_ids == []


# ---------------------------------------------------------------------------
# 4. PolicyService batch load & SelectionService document_version_id match
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_load_gate_inputs_queries_all_doc_versions_and_batch_loads_cfs() -> None:
    svc = PolicyService()
    user = _user(roles=frozenset({UserRole.POLICY_OWNER}), audiences=frozenset({"sales"}))

    pv1 = SimpleNamespace(
        id="pv-1",
        policy_id="pol-1",
        document_version_id="dv-1",
        audience="sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
        effective_from=datetime(2025, 1, 1, tzinfo=UTC),
        effective_to=None,
        scope="all",
    )
    pv2 = SimpleNamespace(
        id="pv-2",
        policy_id="pol-2",
        document_version_id="dv-2",
        audience="sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
        effective_from=datetime(2025, 1, 1, tzinfo=UTC),
        effective_to=None,
        scope="all",
    )
    cf1 = SimpleNamespace(
        id="cf-1",
        policy_id="pol-1",
        policy_version_id="pv-1",
        document_version_id="dv-1",
        field_name="max_discount",
        field_type=CriticalFieldType.NUMBER.value,
        operator=ComparisonOperator.LE.value,
        value="10",
        unit="%",
        currency=None,
        approval_role="policy_owner",
        time_limit=None,
        exception_condition=None,
        required_documents=None,
        source_clause="1.1",
        audience="sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
    )

    call_count = 0

    class _FakeScalarResult:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def scalars(self) -> _FakeScalarResult:
            return self

        def all(self) -> list[object]:
            return self._rows

    class _FakeDB:
        async def execute(self, _stmt: object) -> _FakeScalarResult:
            nonlocal call_count
            call_count += 1
            if call_count in {1, 2}:
                return _FakeScalarResult([pv1, pv2])
            return _FakeScalarResult([cf1])

    candidates, cfs = await svc.load_gate_inputs_for_versions(
        _FakeDB(),  # type: ignore[arg-type]
        user,
        ["dv-1", "dv-2"],
    )
    assert call_count == 3  # 1: matched PVs, 2: all PVs for policy_ids, 3: batch CFs
    assert {c.version_id for c in candidates} == {"dv-1", "dv-2"}
    assert len(cfs) == 1 and cfs[0].field_id == "cf-1"


def test_selection_lookup_critical_fields_matches_document_version_id() -> None:
    svc = SelectionService()
    cf = CriticalFieldItem(
        field_id="cf-1",
        policy_id="pol-1",
        policy_version_id="pv-1",
        document_version_id="dv-1",
        field_name="max_discount",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="10",
        unit="%",
        approval_role="policy_owner",
        source_clause="1.1",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    req = CriticalFieldLookupRequest(version_ids=["dv-1"], governing_date=date(2026, 1, 1))
    results = svc.lookup_critical_fields(req, [cf])
    assert len(results) == 1
    assert len(results[0].fields) == 1
    assert results[0].fields[0]["field_id"] == "cf-1"


# ---------------------------------------------------------------------------
# 5. AdminService: purge fallback, CSV fail-closed, Redis to_thread + env
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_trigger_cache_purge_falls_back_on_celery_error_and_raises_on_redis_error() -> None:
    svc = AdminService()
    fake_async_res = MagicMock()
    fake_async_res.get.side_effect = CeleryError("worker down")
    fake_celery = MagicMock()
    fake_celery.send_task.return_value = fake_async_res

    with (
        patch("src.modules.policy.admin.service.Celery", return_value=fake_celery),
        patch.object(
            svc,
            "_direct_redis_purge_fallback",
            side_effect=redis.RedisError("redis down"),
        ),
        pytest.raises(AuthorityUnavailable),
    ):
        await svc._trigger_cache_purge("pv-1", "dv-1", None)


def test_filter_manual_csv_skips_empty_audience_fail_closed() -> None:
    csv_bytes = (
        b"id,audience,status\n"
        b"1,,effective\n"
        b"2,sales,effective\n"
        b"3,finance,effective\n"
    )
    filtered = AdminService._filter_manual_csv_for_user(
        csv_bytes,
        _user(roles=frozenset({UserRole.ADMINISTRATOR}), audiences=frozenset({"sales"})),
    ).decode("utf-8")
    assert "1,,effective" not in filtered
    assert "2,sales,effective" in filtered
    assert "3,finance,effective" not in filtered


@pytest.mark.asyncio
async def test_emergency_disable_state_fails_closed_in_production() -> None:
    svc = AdminService()
    with (
        patch(
            "src.modules.policy.admin.service.redis.from_url",
            side_effect=redis.RedisError("down"),
        ),
        patch.object(settings, "APP_ENV", "production"),
    ):
        state = await svc.get_emergency_disable_state()
    assert state["disabled"] is True
    assert state["source"] == "redis_unavailable_fail_closed"


@pytest.mark.asyncio
async def test_emergency_disable_state_uses_memory_fallback_in_test() -> None:
    svc = AdminService()
    with (
        patch(
            "src.modules.policy.admin.service.redis.from_url",
            side_effect=redis.RedisError("down"),
        ),
        patch.object(settings, "APP_ENV", "test"),
    ):
        state = await svc.get_emergency_disable_state()
    assert state["disabled"] is False
    assert state["source"] == "memory_fallback"


# ---------------------------------------------------------------------------
# 6. ReferralService: 0% self-approval
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_referral_blocks_self_approval() -> None:
    svc = ReferralService()
    user = _user(user_id="owner-1", roles=frozenset({UserRole.POLICY_OWNER}))
    fake_ref = SimpleNamespace(
        id="ref-1",
        requester_id="owner-1",
        status=ReferralStatus.REFERRED.value,
    )
    fake_db = MagicMock()
    fake_db.get = AsyncMock(return_value=fake_ref)

    payload = ReferralUpdateRequest(
        status=ReferralStatus.OWNER_RESPONDED,
        owner_response="Approved by myself",
    )
    with pytest.raises(AccessDenied, match="Self-approval"):
        await svc.update_referral(fake_db, "ref-1", payload, user)


# ---------------------------------------------------------------------------
# 7. AuditService & router: async open export manifest with live counts
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_audit_open_export_manifest_async_queries_counts() -> None:
    svc = AuditService()
    table_counts = {
        "passages": 12,
        "critical_fields": 5,
        "local_referrals": 3,
        "policy_lifecycle_events": 7,
    }
    queried_tables: list[str] = []

    class _FakeScalar:
        def __init__(self, value: int) -> None:
            self._value = value

        def scalar_one(self) -> int:
            return self._value

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeScalar:
            sql = str(stmt).lower()
            for table, count in table_counts.items():
                if table in sql:
                    queried_tables.append(table)
                    return _FakeScalar(count)
            raise AssertionError(f"Unexpected SQL statement: {sql}")

    expected_counts = {
        "passages": 12,
        "critical_fields": 5,
        "referrals": 3,
        "policy_lifecycle_events": 7,
    }
    manifest = await svc.build_open_export_manifest_async(_FakeDB())  # type: ignore[arg-type]
    assert manifest.record_counts == expected_counts
    assert set(queried_tables) == set(table_counts)

    queried_tables.clear()
    sec_manifest = await svc.build_open_export_manifest_async(
        _FakeDB(),  # type: ignore[arg-type]
        current_user=_user(roles=frozenset({UserRole.PRIVACY_SECURITY_OWNER})),
    )
    assert sec_manifest.record_counts == expected_counts
    assert set(queried_tables) == set(table_counts)

    empty_manifest = await svc.build_open_export_manifest_async(None)
    assert empty_manifest.record_counts == {
        "passages": 0,
        "critical_fields": 0,
        "referrals": 0,
        "policy_lifecycle_events": 0,
    }

    with patch(
        "src.modules.audit.router.service.build_open_export_manifest_async",
        new=AsyncMock(return_value=manifest),
    ) as mock_build:
        router_resp = await export_open_handover_manifest(
            db=_FakeDB(),  # type: ignore[arg-type]
            current_user=_user(roles=frozenset({UserRole.ADMINISTRATOR})),
        )
    mock_build.assert_awaited_once()
    assert router_resp.record_counts == expected_counts


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing_exc",
    [
        OperationalError(
            "SELECT count(policy_lifecycle_events.id) FROM policy_lifecycle_events",
            {},
            Exception("no such table: policy_lifecycle_events"),
        ),
        ProgrammingError(
            "SELECT count(policy_lifecycle_events.id) FROM policy_lifecycle_events",
            {},
            Exception('relation "policy_lifecycle_events" does not exist'),
        ),
    ],
)
async def test_audit_open_export_manifest_missing_lifecycle_table_returns_zero(
    missing_exc: Exception,
) -> None:
    svc = AuditService()

    class _FakeScalar:
        def __init__(self, value: int) -> None:
            self._value = value

        def scalar_one(self) -> int:
            return self._value

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeScalar:
            sql = str(stmt).lower()
            if "policy_lifecycle_events" in sql:
                raise missing_exc
            if "passages" in sql:
                return _FakeScalar(12)
            if "critical_fields" in sql:
                return _FakeScalar(5)
            if "local_referrals" in sql:
                return _FakeScalar(3)
            raise AssertionError(f"Unexpected SQL statement: {sql}")

    manifest = await svc.build_open_export_manifest_async(_FakeDB())  # type: ignore[arg-type]
    assert manifest.record_counts == {
        "passages": 12,
        "critical_fields": 5,
        "referrals": 3,
        "policy_lifecycle_events": 0,
    }


@pytest.mark.asyncio
async def test_audit_open_export_manifest_reraises_non_missing_table_db_error() -> None:
    svc = AuditService()

    class _FakeScalar:
        def __init__(self, value: int) -> None:
            self._value = value

        def scalar_one(self) -> int:
            return self._value

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeScalar:
            sql = str(stmt).lower()
            if "policy_lifecycle_events" in sql:
                raise OperationalError(
                    "SELECT count(policy_lifecycle_events.id) FROM policy_lifecycle_events",
                    {},
                    Exception("connection refused"),
                )
            return _FakeScalar(1)

    with pytest.raises(OperationalError, match="connection refused"):
        await svc.build_open_export_manifest_async(_FakeDB())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_audit_open_export_manifest_non_full_exit_k_anonymity_and_audience_filter() -> None:
    svc = AuditService()
    referral_rows: list[tuple[str | None, str | None]] = [
        # k = 1 (< 5): single requester submits 6 times -> 0 counted
        *[("single_user_spam", "u-spam") for _ in range(6)],
        # k = 4 (< 5): 4 distinct users + case/space/zero-width/NFD duplicates + blanks -> 0 counted
        ("near_threshold", "u-1"),
        ("near_threshold", "  U-1  "),
        ("near_threshold", "u\u200b-1"),
        ("near_threshold", "u-2"),
        ("near_threshold", "u-3"),
        ("near_threshold", "nguy\u1ec5n"),
        ("near_threshold", "NGUY\u0045\u0302\u0303N "),
        ("near_threshold", ""),
        ("near_threshold", "   "),
        ("near_threshold", None),
        # k = 5 (== 5): 5 distinct users across 6 rows (mixed-case/whitespace family) -> 6 counted
        ("Discount_Policy", "r-1"),
        (" discount_policy ", "r-1"),
        ("discount_policy", "r-2"),
        ("DISCOUNT_POLICY", "r-3"),
        ("discount_policy", "r-4"),
        ("discount_policy", "r-5"),
        # k = 6 (> 5): 6 distinct users -> 6 counted
        *[("above_threshold", f"a-{idx}") for idx in range(1, 7)],
    ]

    class _FakeScalars:
        def __init__(self, items: list[str]) -> None:
            self._items = items

        def all(self) -> list[str]:
            return list(self._items)

    class _FakeResult:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def scalars(self) -> _FakeScalars:
            return _FakeScalars([str(r) for r in self._rows])

        def all(self) -> list[object]:
            return list(self._rows)

    class _FakeNonFullDB:
        def __init__(self, *, missing_lifecycle_table: bool = False) -> None:
            self._missing_lifecycle_table = missing_lifecycle_table

        async def execute(self, stmt: object) -> _FakeResult:
            sql = str(stmt).lower()
            if "policy_lifecycle_events" in sql:
                if self._missing_lifecycle_table:
                    raise ProgrammingError(
                        sql,
                        {},
                        Exception('relation "policy_lifecycle_events" does not exist'),
                    )
                return _FakeResult(["sales", "policy_owner", "finance", ""])
            if "passages" in sql:
                return _FakeResult(["sales", "all", "finance", ""])
            if "critical_fields" in sql:
                return _FakeResult(["sales,hr", "finance", "public"])
            if "local_referrals" in sql:
                return _FakeResult(list(referral_rows))
            raise AssertionError(f"Unexpected SQL statement: {sql}")

    po_user = _user(
        user_id="po-1",
        roles=frozenset({UserRole.POLICY_OWNER}),
        audiences=frozenset({"sales"}),
    )
    manifest = await svc.build_open_export_manifest_async(
        _FakeNonFullDB(),  # type: ignore[arg-type]
        current_user=po_user,
    )
    assert manifest.record_counts == {
        "passages": 2,
        "critical_fields": 2,
        "referrals": 12,
        "policy_lifecycle_events": 2,
    }

    steward_user = _user(
        user_id="st-1",
        roles=frozenset({UserRole.STEWARD}),
        audiences=frozenset({"sales"}),
    )
    fallback_manifest = await svc.build_open_export_manifest_async(
        _FakeNonFullDB(missing_lifecycle_table=True),  # type: ignore[arg-type]
        current_user=steward_user,
    )
    assert fallback_manifest.record_counts == {
        "passages": 2,
        "critical_fields": 2,
        "referrals": 12,
        "policy_lifecycle_events": 0,
    }


def test_retrieval_scope_matches_6dim_wildcard_and_rejects_mismatch() -> None:
    passage_scope = (
        "company:SN;branch:all;role:sales;customer_group:b2b;"
        "product:industrial;transaction_scope:standard_discount"
    )
    default_scope = (
        "company:SN;branch:all;role:all;customer_category:all;"
        "product:all;transaction_scope:all"
    )
    hard_mismatch_scope = (
        "company:SN;branch:all;role:sales;customer_category:b2c;"
        "product:all;transaction_scope:all"
    )
    role_diff_scope = (
        "company:SN;branch:all;role:cskh;customer_category:all;"
        "product:all;transaction_scope:all"
    )
    assert RetrievalService._scope_matches(passage_scope, default_scope) is True
    assert RetrievalService._scope_matches(passage_scope, hard_mismatch_scope) is False
    # Department role is soft-boosted in Layer 3 retrieval while Layer 2 strict matching rejects it
    assert RetrievalService._scope_matches(passage_scope, role_diff_scope) is True
    assert scope_matches_filter(passage_scope, role_diff_scope) is False
