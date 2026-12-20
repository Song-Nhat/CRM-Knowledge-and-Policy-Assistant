"""Regression & static boundary tests for 001-architecture-hardening (US1–US4)."""

from __future__ import annotations

import ast
import builtins
import importlib.util
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from src.ai_gateway.embeddings import embed_query_safe, validate_embedding_vector
from src.bootstrap import register_default_ports
from src.config import settings
from src.db import Base
from src.modules.answer import schemas as answer_schemas
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService, _invoke_retrieval_search
from src.modules.answer.validation.schemas import CitationCheckInput, FinalValidationRequest
from src.modules.answer.validation.service import ValidationService
from src.modules.evaluation.cli import _ensure_local_or_private_endpoint
from src.modules.knowledge import schemas as knowledge_schemas
from src.modules.knowledge.change_impact import (
    ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS as CHANGE_IMPACT_REFRESH_INTERVAL,
)
from src.modules.knowledge.change_impact import ChangeImpactService
from src.modules.knowledge.ingestion.service import IngestionService
from src.modules.knowledge.models import ChangeImpactReport
from src.modules.knowledge.retrieval import models as retrieval_models
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy import schemas as policy_schemas
from src.modules.policy.admin.service import AdminService
from src.modules.policy.schemas import ApplicabilityCandidate
from src.modules.policy.selection.router import SelectionRequest
from src.shared import constants as shared_constants
from src.shared import contracts as shared_contracts
from src.shared import dto as shared_dto
from src.shared import vn_glossary
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import (
    AnswerStalePort,
    AuditMeterPort,
    CriticalFieldReadPort,
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    PolicyIngestionPort,
    QuotaStatus,
    UptimeProbeAuditPort,
    get_default_answer_stale_port,
    get_default_audit_meter_port,
    get_default_critical_field_read_port,
    get_default_policy_ingestion_port,
)
from src.shared.enums import (
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.exceptions import AccessDenied, AuthorityUnavailable, ConfigurationError

BACKEND_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = BACKEND_ROOT / "src"


def _collect_imports(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


def _file_to_module(py_file: Path) -> str:
    parts = list(py_file.relative_to(BACKEND_ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _is_type_checking_if(node: ast.AST) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _resolve_relative_module(py_file: Path, level: int, module: str | None) -> str:
    cur_mod = _file_to_module(py_file)
    pkg_parts = cur_mod.split(".") if py_file.name == "__init__.py" else cur_mod.split(".")[:-1]
    base = pkg_parts[: len(pkg_parts) - (level - 1)] if level > 1 else pkg_parts
    return ".".join([*base, module] if module else base)


def _collect_import_records(
    py_file: Path,
    *,
    include_type_checking: bool = True,
) -> list[tuple[str, tuple[str, ...]]]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    records: list[tuple[str, tuple[str, ...]]] = []

    def _walk(node: ast.AST) -> None:
        if not include_type_checking and _is_type_checking_if(node):
            assert isinstance(node, ast.If)
            for child in node.orelse:
                _walk(child)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                records.append((alias.name, ()))
        elif isinstance(node, ast.ImportFrom):
            base = (
                _resolve_relative_module(py_file, node.level, node.module)
                if node.level
                else (node.module or "")
            )
            records.append((base, tuple(alias.name for alias in node.names)))
        for child in ast.iter_child_nodes(node):
            _walk(child)

    _walk(tree)
    return records


def _targets_with_prefix(base: str, names: tuple[str, ...], prefix: str) -> list[str]:
    hits: list[str] = []
    if base == prefix or base.startswith(f"{prefix}."):
        hits.append(base)
    for name in names:
        full = f"{base}.{name}" if base else name
        if full == prefix or full.startswith(f"{prefix}."):
            hits.append(full)
    return hits


def _resolve_target_modules(
    cur_mod: str,
    base: str,
    names: tuple[str, ...],
    known_modules: set[str],
) -> list[str]:
    targets: list[str] = []
    if base in known_modules and (not names or base != cur_mod):
        targets.append(base)
    for name in names:
        candidate = f"{base}.{name}" if base else name
        if candidate in known_modules:
            targets.append(candidate)
    return targets


def _module_bucket(mod_name: str) -> str:
    parts = mod_name.split(".")
    if len(parts) == 1:
        return "src"
    if parts[1] == "shared":
        return "shared"
    if parts[1] == "ai_gateway":
        return "ai_gateway"
    if parts[1] == "modules":
        return f"mod:{parts[2]}" if len(parts) >= 3 else "modules"
    return f"{parts[1]}.py"


def _tarjan_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycles: list[list[str]] = []

    def _strongconnect(vertex: str) -> None:
        nonlocal index
        indices[vertex] = lowlink[vertex] = index
        index += 1
        stack.append(vertex)
        on_stack.add(vertex)

        for neighbor in sorted(graph.get(vertex, ())):
            if neighbor not in indices:
                _strongconnect(neighbor)
                lowlink[vertex] = min(lowlink[vertex], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[vertex] = min(lowlink[vertex], indices[neighbor])

        if lowlink[vertex] == indices[vertex]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == vertex:
                    break
            if len(component) > 1 or (len(component) == 1 and vertex in graph.get(vertex, ())):
                cycles.append(sorted(component))

    for node in sorted(graph):
        if node not in indices:
            _strongconnect(node)
    return cycles


class _SessionAdapter:
    """Expose sync SQLite Session through the AsyncSession subset used by services."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def get(self, entity: type, identity: str) -> object | None:
        return self.session.get(entity, identity)

    async def execute(self, statement: object) -> object:
        return self.session.execute(statement)  # type: ignore[call-overload]

    def add(self, entity: object) -> None:
        self.session.add(entity)

    async def commit(self) -> None:
        self.session.commit()


def _create_sqlite_adapter(tables: list[object]) -> tuple[object, Session, _SessionAdapter]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=tables)  # type: ignore[arg-type]
    session = Session(engine)
    return engine, session, _SessionAdapter(session)


def _reader_user(user_id: str = "USR-READER-1") -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id.lower()}@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"sales", "internal"}),
    )


# ---------------------------------------------------------------------------
# US1: Decoupled Domain Boundaries & Clean Port Contracts (SC-001, SC-002)
# ---------------------------------------------------------------------------


def test_knowledge_module_has_zero_answer_imports() -> None:
    violations: list[str] = []
    for py_file in (SRC_ROOT / "modules" / "knowledge").rglob("*.py"):
        for mod in _collect_imports(py_file):
            if mod == "src.modules.answer" or mod.startswith("src.modules.answer."):
                violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {mod}")
    assert violations == []


def test_policy_module_has_zero_retrieval_models_imports() -> None:
    violations: list[str] = []
    for py_file in (SRC_ROOT / "modules" / "policy").rglob("*.py"):
        for mod in _collect_imports(py_file):
            if mod == "src.modules.knowledge.retrieval.models":
                violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {mod}")
    assert violations == []


def test_ai_gateway_has_no_audit_or_citation_ux_module_imports() -> None:
    """US4: ai_gateway must not import from any src.modules.* package."""
    violations: list[str] = []
    for py_file in (SRC_ROOT / "ai_gateway").rglob("*.py"):
        for mod in _collect_imports(py_file):
            if mod == "src.modules" or mod.startswith("src.modules."):
                violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {mod}")
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "src":
                for alias in node.names:
                    if alias.name == "modules":
                        violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> src.modules")
    assert violations == []


def test_shared_vn_glossary_and_constants_reexports_match_canonical() -> None:
    assert retrieval_models.VIETNAMESE_CRM_SYNONYMS is vn_glossary.VIETNAMESE_CRM_SYNONYMS
    assert retrieval_models.VIETNAMESE_NEGATIONS is vn_glossary.VIETNAMESE_NEGATIONS
    assert (
        retrieval_models.VIETNAMESE_UNACCENT_MAPPINGS
        is vn_glossary.VIETNAMESE_UNACCENT_MAPPINGS
    )
    assert retrieval_models.VIETNAMESE_TECHNICAL_TERMS is vn_glossary.VIETNAMESE_TECHNICAL_TERMS
    assert (
        CHANGE_IMPACT_REFRESH_INTERVAL
        == shared_constants.ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS
        == 60
    )


def test_answer_service_has_no_concrete_retrieval_isinstance_check() -> None:
    service_path = SRC_ROOT / "modules" / "answer" / "service.py"
    tree = ast.parse(service_path.read_text(encoding="utf-8"), filename=str(service_path))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "isinstance"
            and len(node.args) == 2
            and isinstance(node.args[1], ast.Name)
            and node.args[1].id == "RetrievalService"
        ):
            pytest.fail("Concrete isinstance(..., RetrievalService) check found in answer/service")


@pytest.mark.asyncio
async def test_change_impact_service_injected_and_default_answer_stale_port() -> None:
    class _FakeStalePort:
        def __init__(self) -> None:
            self.calls: list[tuple[str | None, str | None]] = []

        async def mark_answers_stale(
            self,
            db: AsyncSession,
            *,
            document_version_id: str | None = None,
            policy_version_id: str | None = None,
        ) -> int:
            self.calls.append((document_version_id, policy_version_id))
            return 3

    engine, session, db = _create_sqlite_adapter(
        [
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
            ChangeImpactReport.__table__,
        ]
    )
    try:
        fake_port = _FakeStalePort()
        report_injected = await ChangeImpactService(answer_stale_port=fake_port).record_impact(
            db,  # type: ignore[arg-type]
            event_type="manual_test",
            source_type="policy_lifecycle",
            source_id="PV-1",
            document_version_id="DV-1",
            policy_version_id="PV-1",
            actor_id="ADM-1",
            reason="Port injection test",
        )
        assert report_injected.stale_answers_marked == 3
        assert fake_port.calls == [("DV-1", "PV-1")]

        db.add(
            AnswerPackageRecord(
                id="ANS-STALE-1",
                task_id="TSK-1",
                user_id="USR-1",
                original_question="Chiết khấu tối đa?",
                governing_date=date(2026, 12, 8),
                scope="all",
                status="answered",
                guidance_text="Tối đa 5%.",
                is_stale=False,
                llm_calls_used=1,
                package_payload={"citations": []},
            )
        )
        db.add(
            AnswerCitationRecord(
                answer_package_id="ANS-STALE-1",
                passage_id="PAS-1",
                document_version_id="DV-DEFAULT",
                policy_version_id="PV-DEFAULT",
                page_number=1,
                clause_ref="Điều 1",
            )
        )
        await db.commit()

        # Zero-arg ChangeImpactService() resolves registered default AnswerStalePort transparently.
        report_default = await ChangeImpactService().record_impact(
            db,  # type: ignore[arg-type]
            event_type="immediate_withdrawal",
            source_type="policy_lifecycle",
            source_id="PV-DEFAULT",
            document_version_id="DV-DEFAULT",
            policy_version_id="PV-DEFAULT",
            actor_id="ADM-1",
            reason="Default port resolution test",
        )
        await db.commit()
        refreshed = session.get(AnswerPackageRecord, "ANS-STALE-1")
        assert report_default.stale_answers_marked == 1
        assert refreshed is not None and refreshed.is_stale is True
    finally:
        session.close()
        engine.dispose()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_invoke_retrieval_search_supports_full_port_and_legacy_stub() -> None:
    user = _reader_user()
    spec = HybridQuerySpec(query="chính sách chiết khấu")

    class _LegacyStub:
        def compute_rrf_score(self, *args: object, **kwargs: object) -> float:
            return 0.0

        async def search_hybrid(
            self, u: AuthenticatedUser, s: HybridQuerySpec
        ) -> list[PassageSummary]:
            assert u.user_id == user.user_id
            assert s.query == spec.query
            return []

        async def fetch_authoritative_passages(self, *args: object, **kwargs: object) -> dict:
            return {}

    class _FullPort:
        def __init__(self) -> None:
            self.seen_db: object | None = None
            self.seen_embedding: Sequence[float] | None = None

        def compute_rrf_score(self, *args: object, **kwargs: object) -> float:
            return 0.0

        async def search_hybrid(
            self,
            u: AuthenticatedUser,
            s: HybridQuerySpec,
            *,
            db: object | None = None,
            query_embedding: Sequence[float] | None = None,
        ) -> list[PassageSummary]:
            self.seen_db = db
            self.seen_embedding = query_embedding
            return []

        async def fetch_authoritative_passages(self, *args: object, **kwargs: object) -> dict:
            return {}

    sentinel_db = SimpleNamespace(marker="db")
    vec = [0.25, 0.75]

    assert (
        await _invoke_retrieval_search(
            _LegacyStub(), user, spec, db=sentinel_db, query_embedding=vec  # type: ignore[arg-type]
        )
        == []
    )
    full_port = _FullPort()
    assert (
        await _invoke_retrieval_search(
            full_port, user, spec, db=sentinel_db, query_embedding=vec  # type: ignore[arg-type]
        )
        == []
    )
    assert full_port.seen_db is sentinel_db
    assert full_port.seen_embedding == vec


# ---------------------------------------------------------------------------
# US2: Degraded Direct Redis Fallback Cache Epoch Invalidation (SC-003)
# ---------------------------------------------------------------------------


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.ops: list[tuple[str, tuple[object, ...]]] = []

    def get(self, key: str) -> str | None:
        return self.kv.get(key)

    def mget(self, keys: Sequence[str]) -> list[str | None]:
        return [self.kv.get(k) for k in keys]

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.ops.append(("set", (key,)))
        self.kv[key] = str(value)
        return True

    def setex(self, key: str, _ttl: int, value: str) -> bool:
        self.ops.append(("setex", (key,)))
        self.kv[key] = str(value)
        return True

    def sadd(self, key: str, *values: str) -> int:
        self.sets.setdefault(key, set()).update(values)
        return len(values)

    def smembers(self, key: str) -> builtins.set[str]:
        return set(self.sets.get(key, set()))

    def expire(self, _key: str, _ttl: int) -> bool:
        return True

    def delete(self, *keys: str) -> int:
        self.ops.append(("delete", tuple(keys)))
        removed = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                removed += 1
            if key in self.sets:
                del self.sets[key]
        return removed

    def incr(self, key: str) -> int:
        self.ops.append(("incr", (key,)))
        current = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(current)
        return current

    def pipeline(self, transaction: bool = True) -> _FakeRedis:
        _ = transaction
        return self

    def execute(self) -> list[object]:
        return []

    def close(self) -> None:
        return None


def test_direct_redis_purge_fallback_writes_tombstones_deletes_and_bumps_epoch() -> None:
    fake_redis = _FakeRedis()
    fake_redis.set("ckpa:retrieval:cached_entry_1", "[]")
    fake_redis.sadd("doc_cache_keys:DV-WD-1", "ckpa:retrieval:cached_entry_1")
    fake_redis.ops.clear()

    with patch("src.modules.policy.admin.service.redis.from_url", return_value=fake_redis):
        telemetry = AdminService._direct_redis_purge_fallback("PV-WD-1", "DV-WD-1")

    assert telemetry["source"] == "direct_redis_fallback"
    assert telemetry["purged_keys"] == 1
    assert telemetry["cache_epoch"] == 1
    assert fake_redis.get("ckpa:withdrawn:pv:PV-WD-1") is not None
    assert fake_redis.get("ckpa:withdrawn:dv:DV-WD-1") is not None
    assert fake_redis.get("ckpa:retrieval_cache:epoch") == "1"

    op_names = [op for op, _ in fake_redis.ops]
    first_delete_idx = op_names.index("delete")
    incr_idx = op_names.index("incr")
    assert op_names[0] == "set"
    assert op_names[1] == "set"
    assert first_delete_idx > 1
    assert incr_idx > first_delete_idx


def test_direct_redis_fallback_invalidates_shared_retrieval_cache_immediately() -> None:
    fake_redis = _FakeRedis()
    cache = PermissionScopedRetrievalCache(redis_client=fake_redis, use_redis=True)
    user = _reader_user()
    spec = HybridQuerySpec(query="chiết khấu")
    passage = PassageSummary(
        passage_id="PAS-C1",
        document_id="DOC-C1",
        document_version_id="DV-C1",
        title="Chiết khấu",
        content="Tối đa 5%",
        source_ref="POL-01",
        page_number=1,
        clause_ref="Điều 1",
        language="vi",
        scope="all",
        audience=["sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
    )
    cache.put(user, spec, [passage])
    assert cache.get(user, spec) is not None

    with patch("src.modules.policy.admin.service.redis.from_url", return_value=fake_redis):
        AdminService._direct_redis_purge_fallback("PV-C1", "DV-C1")

    assert cache.get(user, spec) is None


# ---------------------------------------------------------------------------
# US3: Fail-Safe Runtime Query Embedding & PostgreSQL Migration (SC-004)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_embed_query_safe_disabled_and_validation_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def _fail_if_called(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    # Disabled by default -> zero network calls.
    monkeypatch.setattr(settings, "EMBEDDING_RUNTIME_ENABLED", False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_if_called)) as client:
        assert await embed_query_safe("chính sách bảo hành", client=client) is None
    assert called is False

    # Valid vector check.
    monkeypatch.setattr(settings, "EMBEDDING_RUNTIME_ENABLED", True)
    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "test-embed-key")
    monkeypatch.setattr(settings, "EMBEDDING_DIM", 4)
    assert validate_embedding_vector([0.1, 0.2, 0.3, 0.4], expected_dim=4) == [0.1, 0.2, 0.3, 0.4]
    assert validate_embedding_vector([0.1, 0.2], expected_dim=4) is None
    assert validate_embedding_vector([float("nan"), 0.2, 0.3, 0.4], expected_dim=4) is None
    assert validate_embedding_vector([0.0, 0.0, 0.0, 0.0], expected_dim=4) is None

    def _ok_transport(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [0.5, 0.5, 0.5, 0.5]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport)) as client:
        vec = await embed_query_safe("chính sách bảo hành", client=client)
    assert vec == [0.5, 0.5, 0.5, 0.5]

    def _bad_dim_transport(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [0.5, 0.5]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_bad_dim_transport)) as client:
        assert await embed_query_safe("chính sách bảo hành", client=client) is None

    def _error_transport(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_error_transport)) as client:
        assert await embed_query_safe("chính sách bảo hành", client=client) is None


@pytest.mark.asyncio
async def test_answer_service_passes_runtime_embedding_and_degrades_on_failure() -> None:
    recorded_embeddings: list[Sequence[float] | None] = []

    class _RecordingRetrieval:
        def compute_rrf_score(self, *args: object, **kwargs: object) -> float:
            return 0.0

        async def search_hybrid(
            self,
            user: AuthenticatedUser,
            spec: HybridQuerySpec,
            *,
            db: object | None = None,
            query_embedding: Sequence[float] | None = None,
        ) -> list[PassageSummary]:
            recorded_embeddings.append(query_embedding)
            return []

        async def fetch_authoritative_passages(self, *args: object, **kwargs: object) -> dict:
            return {}

    async def _good_embedder(_query: str) -> list[float]:
        return [0.2, 0.4, 0.6, 0.8]

    async def _failing_embedder(_query: str) -> list[float]:
        raise RuntimeError("embedding provider timeout")

    class _AllowAuditMeter:
        async def check_monthly_quota(
            self, db: object | None = None, month_key: str | None = None
        ) -> QuotaStatus:
            _ = db
            return QuotaStatus(
                month_key=month_key or "2026-12",
                packages_used=0,
                package_quota=1000,
                llm_calls_used=0,
                llm_call_quota=2000,
                allowed=True,
            )

        async def record_usage_meter(self, *args: object, **kwargs: object) -> None:
            _ = args, kwargs

        async def record_audit_event(self, *args: object, **kwargs: object) -> None:
            _ = args, kwargs

    scope_6dim = (
        "company:SN;branch:all;role:sales;customer_category:all;product:all;transaction_scope:all"
    )
    candidate = ApplicabilityCandidate(
        version_id="DV-1",
        policy_id="POL-1",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        scope=scope_6dim,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
    )
    req = AnswerQueryRequest(
        question="Mức chiết khấu bán hàng tối đa là bao nhiêu?",
        scope=scope_6dim,
    )
    user = _reader_user()

    svc_ok = AnswerOrchestratorService(
        retrieval_port=_RecordingRetrieval(),  # type: ignore[arg-type]
        audit_meter=_AllowAuditMeter(),  # type: ignore[arg-type]
        query_embedder=_good_embedder,
    )
    await svc_ok.execute_pipeline(user, req, candidates=[candidate])
    assert recorded_embeddings[-1] == [0.2, 0.4, 0.6, 0.8]

    svc_fail = AnswerOrchestratorService(
        retrieval_port=_RecordingRetrieval(),  # type: ignore[arg-type]
        audit_meter=_AllowAuditMeter(),  # type: ignore[arg-type]
        query_embedder=_failing_embedder,
    )
    await svc_fail.execute_pipeline(user, req, candidates=[candidate])
    assert recorded_embeddings[-1] is None


def test_retrieval_migration_20261208_01_dialect_guarded_and_reversible() -> None:
    migration_path = (
        BACKEND_ROOT
        / "migrations"
        / "versions"
        / "20261208_01_retrieval_extensions_and_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("mig_20261208_01", migration_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.revision == "20261208_01"
    assert module.down_revision == "20261207_01"

    sqlite_sql: list[str] = []
    with (
        patch.object(
            module.op,
            "get_bind",
            return_value=SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
        ),
        patch.object(module.op, "execute", side_effect=sqlite_sql.append),
    ):
        module.upgrade()
        module.downgrade()
    assert sqlite_sql == []

    pg_upgrade_sql: list[str] = []
    pg_downgrade_sql: list[str] = []
    with (
        patch.object(
            module.op,
            "get_bind",
            return_value=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        ),
        patch.object(module.op, "execute", side_effect=pg_upgrade_sql.append),
    ):
        module.upgrade()
    with (
        patch.object(
            module.op,
            "get_bind",
            return_value=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        ),
        patch.object(module.op, "execute", side_effect=pg_downgrade_sql.append),
    ):
        module.downgrade()

    joined_up = "\n".join(pg_upgrade_sql)
    assert "CREATE EXTENSION IF NOT EXISTS unaccent" in joined_up
    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm" in joined_up
    assert "ix_passages_title_trgm" in joined_up
    assert "ix_passages_content_trgm" in joined_up
    assert "ix_passage_embeddings_embedding_hnsw" in joined_up

    joined_down = "\n".join(pg_downgrade_sql)
    assert "DROP INDEX IF EXISTS ix_passage_embeddings_embedding_hnsw" in joined_down
    assert "DROP INDEX IF EXISTS ix_passages_content_trgm" in joined_down
    assert "DROP INDEX IF EXISTS ix_passages_title_trgm" in joined_down


# ---------------------------------------------------------------------------
# US4: Thin Validation Adapter & Explicit Selection Gate Contract (SC-005)
# ---------------------------------------------------------------------------


def test_validation_router_is_thin_adapter_with_zero_sqlalchemy_queries() -> None:
    router_path = SRC_ROOT / "modules" / "answer" / "validation" / "router.py"
    source = router_path.read_text(encoding="utf-8")
    assert len(source.splitlines()) < 50

    tree = ast.parse(source, filename=str(router_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "sqlalchemy":
            pytest.fail("validation/router.py must not import SQLAlchemy query builders directly.")
    assert "verify_stored_answer_state" in source


@pytest.mark.asyncio
async def test_validation_service_verify_stored_answer_state_direct_call() -> None:
    engine, session, db = _create_sqlite_adapter(
        [AnswerPackageRecord.__table__, AnswerCitationRecord.__table__]
    )
    svc = ValidationService()
    citation = CitationCheckInput(
        document_id="DOC-1",
        document_version_id="DV-1",
        passage_id="PAS-1",
        quoted_text="Bảo hành 12 tháng.",
    )

    try:
        missing_resp = await svc.verify_stored_answer_state(
            db,  # type: ignore[arg-type]
            _reader_user("USR-OWNER"),
            FinalValidationRequest(answer_id="ANS-MISSING", citations=[citation]),
        )
        assert missing_resp.is_valid is False
        assert missing_resp.stale is True

        db.add(
            AnswerPackageRecord(
                id="ANS-OWNED",
                task_id="TSK-2",
                user_id="USR-OWNER",
                original_question="Bảo hành?",
                governing_date=date(2026, 12, 8),
                scope="all",
                status="answered",
                guidance_text="12 tháng.",
                is_stale=True,
                llm_calls_used=1,
                package_payload={"citations": [citation.model_dump()]},
            )
        )
        await db.commit()

        with pytest.raises(AccessDenied):
            await svc.verify_stored_answer_state(
                db,  # type: ignore[arg-type]
                _reader_user("USR-OTHER"),
                FinalValidationRequest(answer_id="ANS-OWNED", citations=[citation]),
            )

        stale_resp = await svc.verify_stored_answer_state(
            db,  # type: ignore[arg-type]
            _reader_user("USR-OWNER"),
            FinalValidationRequest(answer_id="ANS-OWNED", citations=[citation]),
        )
        assert stale_resp.is_valid is False
        assert stale_resp.stale is True
        assert stale_resp.active_view_refresh_interval_seconds == 60
    finally:
        session.close()
        engine.dispose()  # type: ignore[attr-defined]


def test_selection_request_gate_decision_marked_deprecated_for_inv01() -> None:
    field_info = SelectionRequest.model_fields["gate_decision"]
    assert field_info.deprecated is True
    assert field_info.description is not None
    assert "INV-01" in field_info.description


@pytest.mark.asyncio
async def test_answer_pipeline_propagates_snapshot_age_and_non_empty_hold_guidance() -> None:
    """Phase 9 live contract parity: HOLD never returns empty guidance_text and preserves age."""

    class _EmptyHoldLLM:
        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            _ = request
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="OPS_08_TOKEN_BUDGET_EXCEEDED: input exceeds budget.",
                llm_calls_used=0,
            )

    class _StaticRetrieval:
        async def search(
            self,
            user: AuthenticatedUser,
            spec: HybridQuerySpec,
            *,
            db: AsyncSession | None = None,
            query_embedding: Sequence[float] | None = None,
        ) -> list[PassageSummary]:
            _ = (user, spec, db, query_embedding)
            return [
                PassageSummary(
                    passage_id="PSG-LIVE-1",
                    document_id="DOC-LIVE-1",
                    document_version_id="DV-LIVE-1",
                    title="Chính sách bảo hành",
                    content="Bảo hành đổi mới trong 7 ngày đầu.",
                    source_ref="BH-01",
                    page_number=1,
                    clause_ref="Điều 1",
                    language="vi",
                    scope="company:SN",
                    audience=["sales"],
                    status=PolicyLifecycleStatus.EFFECTIVE,
                    has_essential_attachments=False,
                    effective_from=datetime(2026, 1, 1, tzinfo=UTC),
                    effective_to=None,
                    is_tombstoned=False,
                )
            ]

        async def fetch_authoritative_passages(
            self,
            user: AuthenticatedUser,
            passage_ids: Sequence[str],
            db: AsyncSession | None = None,
        ) -> dict[str, PassageSummary]:
            _ = (user, passage_ids, db)
            return {}

    svc = AnswerOrchestratorService(
        retrieval_port=_StaticRetrieval(),  # type: ignore[arg-type]
        llm_generator=_EmptyHoldLLM(),
    )
    pkg = await svc.execute_pipeline(
        _reader_user(),
        AnswerQueryRequest(question="Quy trình bảo hành 7 ngày cần chứng từ gì?"),
        snapshot_age_hours=12.5,
    )
    assert pkg.status.value == "hold"
    assert pkg.snapshot_age_hours == 12.5
    assert pkg.guidance_text.strip() != ""


# ---------------------------------------------------------------------------
# Architectural DAG, Boundary & Port Decoupling Regression Guards
# ---------------------------------------------------------------------------


def test_shared_package_has_zero_runtime_module_imports() -> None:
    """No file under backend/src/shared/ may import src.modules.* outside TYPE_CHECKING."""
    shared_files = sorted((SRC_ROOT / "shared").rglob("*.py"))
    assert shared_files
    violations: list[str] = []
    for py_file in shared_files:
        for base, names in _collect_import_records(py_file, include_type_checking=False):
            for hit in _targets_with_prefix(base, names, "src.modules"):
                violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {hit}")
    assert violations == []


def test_backend_has_zero_file_level_import_cycles() -> None:
    """All .py files under backend/src/ form a cycle-free import graph (incl. TYPE_CHECKING)."""
    py_files = sorted(SRC_ROOT.rglob("*.py"))
    assert py_files
    mod_to_file = {_file_to_module(py_file): py_file for py_file in py_files}
    known_modules = set(mod_to_file)

    file_graph: dict[str, set[str]] = {mod: set() for mod in known_modules}
    for mod, py_file in mod_to_file.items():
        for base, names in _collect_import_records(py_file, include_type_checking=True):
            for target in _resolve_target_modules(mod, base, names, known_modules):
                file_graph[mod].add(target)

    assert _tarjan_cycles(file_graph) == []


def test_backend_modules_form_acyclic_runtime_dag() -> None:
    """Runtime dependencies across shared/ai_gateway/mod:*/top-level files form a strict DAG."""
    py_files = sorted(SRC_ROOT.rglob("*.py"))
    assert py_files
    mod_to_file = {_file_to_module(py_file): py_file for py_file in py_files}
    known_modules = set(mod_to_file)

    module_graph: dict[str, set[str]] = {}
    for mod, py_file in mod_to_file.items():
        src_bucket = _module_bucket(mod)
        module_graph.setdefault(src_bucket, set())
        for base, names in _collect_import_records(py_file, include_type_checking=False):
            for target in _resolve_target_modules(mod, base, names, known_modules):
                dst_bucket = _module_bucket(target)
                if dst_bucket != src_bucket:
                    module_graph[src_bucket].add(dst_bucket)
                    module_graph.setdefault(dst_bucket, set())

    expected_buckets = {
        "shared",
        "ai_gateway",
        "config.py",
        "db.py",
        "bootstrap.py",
        "main.py",
        "mod:answer",
        "mod:audit",
        "mod:collaboration",
        "mod:evaluation",
        "mod:identity",
        "mod:knowledge",
        "mod:policy",
    }
    assert expected_buckets.issubset(module_graph.keys())
    assert _tarjan_cycles(module_graph) == []


def test_knowledge_module_has_zero_policy_imports() -> None:
    """Knowledge BC must stay decoupled from Policy BC (ports/DTOs only)."""
    knowledge_files = sorted((SRC_ROOT / "modules" / "knowledge").rglob("*.py"))
    assert knowledge_files
    violations: list[str] = []
    for py_file in knowledge_files:
        for base, names in _collect_import_records(py_file, include_type_checking=True):
            for hit in _targets_with_prefix(base, names, "src.modules.policy"):
                violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {hit}")
    assert violations == []


def test_identity_and_policy_and_answer_have_zero_audit_imports() -> None:
    """Identity, Policy, and Answer BCs must never import src.modules.audit*."""
    violations: list[str] = []
    for bc in ("identity", "policy", "answer"):
        bc_files = sorted((SRC_ROOT / "modules" / bc).rglob("*.py"))
        assert bc_files
        for py_file in bc_files:
            for base, names in _collect_import_records(py_file, include_type_checking=True):
                for hit in _targets_with_prefix(base, names, "src.modules.audit"):
                    violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {hit}")
    assert violations == []


def test_routers_have_zero_router_to_router_imports() -> None:
    """No module router.py may import another *.router module directly."""
    router_files = sorted((SRC_ROOT / "modules").rglob("router.py"))
    assert router_files
    violations: list[str] = []
    for py_file in router_files:
        cur_mod = _file_to_module(py_file)
        for base, names in _collect_import_records(py_file, include_type_checking=True):
            candidates = [base, *(f"{base}.{name}" if base else name for name in names)]
            for cand in candidates:
                if cand != cur_mod and (cand.endswith(".router") or ".router." in cand):
                    violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {cand}")
    assert violations == []


def test_no_cross_module_private_symbol_imports() -> None:
    """Bounded contexts may not import _private symbols or modules from sibling BCs."""
    modules_root = SRC_ROOT / "modules"
    bc_files = [
        py_file
        for py_file in sorted(modules_root.rglob("*.py"))
        if len(py_file.relative_to(modules_root).parts) >= 2
    ]
    assert bc_files
    violations: list[str] = []
    for py_file in bc_files:
        bc_a = py_file.relative_to(modules_root).parts[0]
        for base, names in _collect_import_records(py_file, include_type_checking=True):
            if not base.startswith("src.modules."):
                continue
            parts = base.split(".")
            if len(parts) < 3 or parts[2] == bc_a:
                continue
            if any(segment.startswith("_") for segment in parts[3:]):
                violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {base}")
            for name in names:
                if name.startswith("_"):
                    violations.append(f"{py_file.relative_to(BACKEND_ROOT)} -> {base}.{name}")
    assert violations == []


def test_shared_dto_reexports_preserve_identity_and_extra_forbid() -> None:
    """BC schema modules re-export canonical shared.dto classes and preserve extra='forbid'."""
    assert policy_schemas.CriticalFieldItem is shared_dto.CriticalFieldItem
    assert policy_schemas.ApplicabilityCandidate is shared_dto.ApplicabilityCandidate
    assert knowledge_schemas.PassageSummary is shared_dto.PassageSummary
    assert answer_schemas.AnswerCitation is shared_dto.AnswerCitation

    assert shared_dto.AnswerCitation.model_config.get("extra") == "forbid"
    assert shared_dto.CriticalFieldItem.model_config.get("extra") == "forbid"

    with pytest.raises(ValidationError):
        answer_schemas.AnswerCitation.model_validate(
            {
                "document_id": "DOC-1",
                "document_version_id": "DV-1",
                "passage_id": "PAS-1",
                "title": "Chiết khấu",
                "page_number": 1,
                "clause_ref": "Điều 1",
                "quoted_text": "Tối đa 5%",
                "evidence_url": "docs/pol.md",
                "unexpected_field": "forbidden",
            }
        )

    with pytest.raises(ValidationError):
        policy_schemas.CriticalFieldItem.model_validate(
            {
                "field_id": "CF-1",
                "policy_id": "POL-1",
                "policy_version_id": "PV-1",
                "document_version_id": "DV-1",
                "field_name": "max_discount",
                "field_type": CriticalFieldType.NUMBER,
                "operator": ComparisonOperator.LE,
                "value": "5",
                "approval_role": "sales_manager",
                "source_clause": "Điều 1",
                "status": PolicyLifecycleStatus.EFFECTIVE,
                "unexpected_field": "forbidden",
            }
        )


def test_bootstrap_registers_all_default_ports() -> None:
    """register_default_ports() idempotently wires all 4 cross-BC ports conforming to Protocols."""
    register_default_ports()
    register_default_ports()

    answer_stale_port = get_default_answer_stale_port()
    audit_meter_port = get_default_audit_meter_port()
    critical_field_port = get_default_critical_field_read_port()
    policy_ingestion_port = get_default_policy_ingestion_port()

    assert answer_stale_port is not None
    assert audit_meter_port is not None
    assert critical_field_port is not None
    assert policy_ingestion_port is not None

    assert isinstance(answer_stale_port, AnswerStalePort)
    assert isinstance(audit_meter_port, AuditMeterPort)
    assert isinstance(audit_meter_port, UptimeProbeAuditPort)
    assert isinstance(critical_field_port, CriticalFieldReadPort)
    assert isinstance(policy_ingestion_port, PolicyIngestionPort)


def test_ingestion_service_fails_closed_when_policy_ingestion_port_missing() -> None:
    """Missing default PolicyIngestionPort raises ConfigurationError instead of silent fallback."""
    shared_contracts._DEFAULT_POLICY_INGESTION_PORT = None
    try:
        assert get_default_policy_ingestion_port() is None
        with pytest.raises(ConfigurationError, match="PolicyIngestionPort"):
            IngestionService()._require_policy_ingestion_port()
    finally:
        register_default_ports()
    assert get_default_policy_ingestion_port() is not None


@pytest.mark.asyncio
async def test_answer_orchestrator_fails_closed_when_audit_meter_unregistered() -> None:
    """Unregistered AuditMeterPort fails closed on quota without leaking internals."""
    shared_contracts._DEFAULT_AUDIT_METER_PORT = None
    try:
        assert get_default_audit_meter_port() is None
        quota = await AnswerOrchestratorService()._audit_meter.check_monthly_quota()
        assert quota.allowed is False
        assert quota.reason is not None
        assert "OPS 08" in quota.reason
        assert "AuditMeterPort" not in quota.reason
    finally:
        register_default_ports()
    assert get_default_audit_meter_port() is not None


@pytest.mark.asyncio
async def test_retrieval_and_admin_uptime_fail_closed_when_ports_unregistered() -> None:
    """Unregistered CriticalFieldReadPort and UptimeProbeAuditPort fail closed cleanly."""
    passage = PassageSummary(
        passage_id="PAS-PORT-1",
        document_id="DOC-1",
        document_version_id="DV-1",
        title="Policy",
        content="Chiết khấu tối đa 5%",
        source_ref="POL-01",
        page_number=1,
        clause_ref="Điều 1",
        scope="all",
        audience=["sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )
    fake_db = SimpleNamespace(bind=SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))

    shared_contracts._DEFAULT_CRITICAL_FIELD_READ_PORT = None
    try:
        with pytest.raises(ConfigurationError, match="CriticalFieldReadPort"):
            await RetrievalService()._load_eligible_critical_fields_from_db(
                fake_db,
                _reader_user(),
                [passage],
                scope_filter=None,
                allow_historical=False,
                allow_future_preview=False,
                status_filter=None,
            )
    finally:
        register_default_ports()

    shared_contracts._DEFAULT_AUDIT_METER_PORT = None
    try:
        with pytest.raises(AuthorityUnavailable, match="UptimeProbeAuditPort"):
            await AdminService()._read_database_uptime_counts(
                fake_db,  # type: ignore[arg-type]
                "2026-12-19",
                record_sample=True,
                healthy=True,
            )
    finally:
        register_default_ports()


def test_eval_cli_no_egress_guard_blocks_imds_and_dotless_numeric_ips() -> None:
    """Offline eval endpoint guard allows local/Docker names and blocks IMDS/egress."""
    assert (
        _ensure_local_or_private_endpoint("http://localhost:8000/v1")
        == "http://localhost:8000/v1"
    )
    assert (
        _ensure_local_or_private_endpoint("http://127.0.0.1:8000/v1")
        == "http://127.0.0.1:8000/v1"
    )
    assert _ensure_local_or_private_endpoint("http://vllm:8000/v1") == "http://vllm:8000/v1"
    assert _ensure_local_or_private_endpoint("http://backend:8000") == "http://backend:8000"

    for forbidden in (
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://0.0.0.0:8000/v1",
        "http://134744072/v1",
        "http://0x08080808/v1",
        "https://api.openai.com/v1",
    ):
        with pytest.raises(PermissionError, match="NO_EGRESS_BLOCKED"):
            _ensure_local_or_private_endpoint(forbidden)
