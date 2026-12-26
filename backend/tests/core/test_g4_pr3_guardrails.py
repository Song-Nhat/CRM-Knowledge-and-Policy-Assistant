"""Gate G4 PR3 regression tests for security, privacy, boundary, scope, cache & Celery guards."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import logging
import sys
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = _BACKEND_DIR.parent
_WORKER_DIR = _REPO_ROOT / "worker"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.ops08_open_exit_export import _EXPORT_TABLES, _AsyncSessionAdapter  # noqa: E402
from src.config import Settings  # noqa: E402
from src.db import Base, get_db  # noqa: E402
from src.main import app  # noqa: E402
from src.modules.audit.models import AuditLog  # noqa: E402
from src.modules.collaboration.feedback.models import FeedbackCandidate  # noqa: E402
from src.modules.collaboration.referral.models import LocalReferral  # noqa: E402
from src.modules.knowledge.models import Document, DocumentVersion, Passage  # noqa: E402
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache  # noqa: E402
from src.modules.knowledge.schemas import PassageSummary  # noqa: E402
from src.modules.policy.models import (  # noqa: E402
    AuthorityEntry,
    Policy,
    PolicyLifecycleEvent,
    PolicyVersion,
)
from src.shared.auth import (  # noqa: E402
    DEV_ROLE_USERS_DIRECTORY,
    AuthenticatedUser,
    create_access_token,
)
from src.shared.contracts import HybridQuerySpec  # noqa: E402
from src.shared.enums import PolicyLifecycleStatus, UserRole  # noqa: E402
from src.shared.injection_guard import scan_llm_output_for_leaks  # noqa: E402
from src.shared.scope import scope_matches_filter  # noqa: E402


def _load_worker_modules() -> tuple[Any, Any]:
    """Load worker celery_app.py and index_task.py cleanly without mutating backend sys.modules."""
    celery_app_path = _WORKER_DIR / "src" / "celery_app.py"
    index_task_path = _WORKER_DIR / "src" / "tasks" / "index_task.py"

    saved_src = sys.modules.get("src")
    saved_celery = sys.modules.get("src.celery_app")
    saved_tasks = sys.modules.get("src.tasks")
    try:
        celery_spec = importlib.util.spec_from_file_location("src.celery_app", celery_app_path)
        assert celery_spec is not None and celery_spec.loader is not None
        celery_mod = importlib.util.module_from_spec(celery_spec)
        sys.modules["src.celery_app"] = celery_mod
        celery_spec.loader.exec_module(celery_mod)

        idx_spec = importlib.util.spec_from_file_location("worker_index_task_g4", index_task_path)
        assert idx_spec is not None and idx_spec.loader is not None
        idx_mod = importlib.util.module_from_spec(idx_spec)
        idx_spec.loader.exec_module(idx_mod)
        return celery_mod, idx_mod
    finally:
        if saved_src is not None:
            sys.modules["src"] = saved_src
        if saved_celery is not None:
            sys.modules["src.celery_app"] = saved_celery
        else:
            sys.modules.pop("src.celery_app", None)
        if saved_tasks is not None:
            sys.modules["src.tasks"] = saved_tasks


def test_g4_05_scan_llm_output_for_leaks_never_logs_raw_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    synthetic_secret = "sk-SyntheticLeakKey9876543210ABCDEF"
    leaked_output = f"Internal leak payload with token {synthetic_secret} in response."

    with caplog.at_level(logging.ERROR):
        res = scan_llm_output_for_leaks(leaked_output)

    assert res.is_clean is False
    assert "api-key-in-output" in res.leak_signals
    assert len(caplog.records) == 1
    record = caplog.records[0]
    rendered = f"{record.getMessage()} {record.__dict__}"
    assert synthetic_secret not in rendered
    assert "output_preview" not in record.__dict__
    assert record.__dict__.get("output_length") == len(leaked_output)
    assert isinstance(record.__dict__.get("output_sha256"), str)
    assert len(record.__dict__["output_sha256"]) == 64


@pytest.mark.asyncio
async def test_g4_06_open_exit_bundle_enforces_steward_k5_anonymity_and_pii_redaction() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=_EXPORT_TABLES)
    session = Session(engine)
    now = datetime.now(UTC)

    session.add(
        AuthorityEntry(
            id="AUTH-G4",
            authority_tier="policy",
            policy_family="commercial_quoting_approval",
            owner_name="Huu Tai",
            owner_role="policy_owner",
            escalation_sla_hours=24,
        )
    )
    session.add(
        Document(
            id="DOC-G4",
            title="Policy G4",
            policy_family="commercial_quoting_approval",
            authority_tier="policy",
            owner="policy_owner",
            source_ref="docs/POL-G4.pdf",
        )
    )
    session.add(
        DocumentVersion(
            id="DV-G4",
            document_id="DOC-G4",
            approver="director",
            recorded_at=now - timedelta(days=2),
            published_at=now - timedelta(days=1),
            effective_from=now - timedelta(days=1),
            status="effective",
        )
    )
    session.add(
        Policy(
            id="POL-G4",
            title="Policy G4",
            policy_family="commercial_quoting_approval",
            authority_entry_id="AUTH-G4",
        )
    )
    session.add(
        PolicyVersion(
            id="PV-G4",
            policy_id="POL-G4",
            document_version_id="DV-G4",
            scope="company:SN",
            audience="all",
            status="effective",
            effective_from=now - timedelta(days=1),
            recorded_at=now - timedelta(days=2),
            owner="policy_owner",
            approver="director",
        )
    )
    session.add(
        PolicyLifecycleEvent(
            policy_version_id="PV-G4",
            from_status="approved",
            to_status="effective",
            actor_id="policy_owner",
            actor_role="policy_owner",
            reason="Approved after phone call 0901234567 and email khach.le@example.com",
        )
    )
    session.add(
        Passage(
            id="PSG-G4",
            document_id="DOC-G4",
            document_version_id="DV-G4",
            title="Clause G4",
            content="Chiet khau chuan 5%.",
            source_ref="docs/POL-G4.pdf",
            page_number=1,
            clause_ref="1.1",
            language="vi",
            scope="company:SN",
            audience="all",
            status="effective",
            has_essential_attachments=True,
            is_tombstoned=False,
        )
    )
    # Cohort A (>= 5 rows) vs Cohort B (2 rows < 5, must be suppressed for steward)
    for idx in range(5):
        session.add(
            LocalReferral(
                id=f"REF-COHORT5-{idx}",
                task_id=f"T-5-{idx}",
                requester_id=f"reader-{idx}",
                owner_role="policy_owner",
                target_owner="policy_owner@songnhat.vn",
                policy_family="commercial_quoting_approval",
                question_summary="Xac nhan chiet khau B2B.",
                minimal_context={"scope": "company:SN"},
                status="referred",
            )
        )
        session.add(
            FeedbackCandidate(
                id=f"FB-COHORT5-{idx}",
                task_id=f"T-5-{idx}",
                reporter_id=f"reporter-{idx}",
                reason="missing_source",
                unanswered_topic="Chiet khau B2B",
                comment="Bo sung bang gia.",
            )
        )
    for idx in range(2):
        session.add(
            LocalReferral(
                id=f"REF-SMALL-{idx}",
                task_id=f"T-2-{idx}",
                requester_id=f"rare-reader-{idx}",
                owner_role="policy_owner",
                target_owner="policy_owner@songnhat.vn",
                policy_family="service_warranty_routing",
                question_summary="Ca hiem bao hanh.",
                minimal_context={"scope": "company:SN"},
                status="referred",
            )
        )
        session.add(
            FeedbackCandidate(
                id=f"FB-SMALL-{idx}",
                task_id=f"T-2-{idx}",
                reporter_id=f"rare-reporter-{idx}",
                reason="wrong_scope",
                unanswered_topic="Chu de hiem <5",
                comment="Chi 2 nguoi gui.",
            )
        )
    session.add(
        AuditLog(
            actor_id="administrator",
            actor_role="administrator",
            action="manual_note",
            resource_type="policy",
            resource_id="POL-G4",
            outcome="success",
            detail="Contacted 0912345678 and audit.leak@example.com",
            metadata_json={"contact_phone": "0987654321"},
        )
    )
    session.commit()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield _AsyncSessionAdapter(session)

    def _headers(role: UserRole) -> dict[str, str]:
        token = create_access_token(DEV_ROLE_USERS_DIRECTORY[role.value])
        return {"Authorization": f"Bearer {token}"}

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1) Steward export: omits requester/reporter IDs, enforces k>=5, redacts reason
            st_resp = await client.get(
                "/api/v1/audit/export-open/bundle", headers=_headers(UserRole.STEWARD)
            )
            assert st_resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(st_resp.content), "r") as zf:
                ple_text = zf.read("policy_lifecycle_events.jsonl").decode("utf-8")
                assert "0901234567" not in ple_text
                assert "khach.le@example.com" not in ple_text

                ref_rows = [
                    json.loads(line)
                    for line in zf.read("referrals.jsonl").decode("utf-8").splitlines()
                ]
                assert len(ref_rows) == 5
                assert all(
                    "requester_id" not in row or row["requester_id"] is None for row in ref_rows
                )
                assert all("reader-" not in json.dumps(row) for row in ref_rows)
                assert all(
                    row["policy_family"] == "commercial_quoting_approval" for row in ref_rows
                )

                fb_rows = [
                    json.loads(line)
                    for line in zf.read("feedback_candidates.jsonl").decode("utf-8").splitlines()
                ]
                assert len(fb_rows) == 5
                assert all(
                    "reporter_id" not in row or row["reporter_id"] is None for row in fb_rows
                )
                assert all("reporter-" not in json.dumps(row) for row in fb_rows)
                assert all(row["unanswered_topic"] == "Chiet khau B2B" for row in fb_rows)

            # 2) Privacy/Security Owner full exit: retains all 7 rows & IDs, redacts audit_logs
            p5_resp = await client.get(
                "/api/v1/audit/export-open/bundle",
                headers=_headers(UserRole.PRIVACY_SECURITY_OWNER),
            )
            assert p5_resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(p5_resp.content), "r") as zf:
                ref_rows_full = [
                    json.loads(line)
                    for line in zf.read("referrals.jsonl").decode("utf-8").splitlines()
                ]
                fb_rows_full = [
                    json.loads(line)
                    for line in zf.read("feedback_candidates.jsonl").decode("utf-8").splitlines()
                ]
                assert len(ref_rows_full) == 7
                assert len(fb_rows_full) == 7
                assert any(row.get("requester_id") == "rare-reader-0" for row in ref_rows_full)

                audit_raw = zf.read("audit_logs.jsonl").decode("utf-8")
                assert "0912345678" not in audit_raw
                assert "audit.leak@example.com" not in audit_raw
                assert "0987654321" not in audit_raw
    finally:
        app.dependency_overrides.clear()
        session.close()


def test_g4_10_shared_package_has_zero_runtime_upward_module_imports() -> None:
    shared_root = _BACKEND_DIR / "src" / "shared"
    violations: list[str] = []

    def _collect_runtime_imports(nodes: list[ast.stmt], rel_file: str) -> None:
        for node in nodes:
            if isinstance(node, ast.If):
                # Skip `if TYPE_CHECKING:` blocks which do not execute at runtime.
                test_expr = node.test
                is_type_checking = (
                    isinstance(test_expr, ast.Name) and test_expr.id == "TYPE_CHECKING"
                ) or (isinstance(test_expr, ast.Attribute) and test_expr.attr == "TYPE_CHECKING")
                if is_type_checking:
                    _collect_runtime_imports(node.orelse, rel_file)
                    continue
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("src.modules"):
                    violations.append(f"{rel_file}:{node.lineno} imports {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("src.modules"):
                        violations.append(f"{rel_file}:{node.lineno} imports {alias.name}")
            for child_attr in ("body", "orelse", "finalbody", "handlers"):
                children = getattr(node, child_attr, None)
                if isinstance(children, list) and children:
                    if child_attr == "handlers":
                        for handler in children:
                            _collect_runtime_imports(handler.body, rel_file)
                    else:
                        _collect_runtime_imports(children, rel_file)

    for py_file in sorted(shared_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        _collect_runtime_imports(tree.body, py_file.relative_to(_BACKEND_DIR).as_posix())

    assert violations == [], f"Runtime upward imports in src/shared: {violations}"


def test_g4_11_scope_matches_filter_fails_closed_on_malformed_delimited_candidates() -> None:
    req_filter = "company:SN;branch:HCM;customer_group:b2b"
    assert scope_matches_filter("company:", req_filter) is False
    assert scope_matches_filter("role=", req_filter) is False
    assert scope_matches_filter("company:   ", req_filter) is False
    assert scope_matches_filter("branch: ; role:   ", req_filter) is False
    assert scope_matches_filter("company:SN;branch:", req_filter) is False
    # Wildcards and valid 6D strings retain existing contract
    assert scope_matches_filter("all", req_filter) is True
    assert scope_matches_filter("company:all;branch:all", req_filter) is True
    assert scope_matches_filter("company:SN;branch:HCM;customer_group:b2b", req_filter) is True


def test_g4_12_pv_only_withdrawal_invalidates_cache_hit_and_bumps_epoch() -> None:
    class _FakeRedis:
        def __init__(self) -> None:
            self.kv: dict[str, str] = {}
            self.sets: dict[str, set[str]] = {}

        def get(self, key: str) -> str | None:
            return self.kv.get(key)

        def mget(self, keys: list[str]) -> list[str | None]:
            return [self.kv.get(k) for k in keys]

        def set(self, key: str, value: str, ex: int | None = None) -> bool:
            _ = ex
            self.kv[key] = str(value)
            return True

        def setex(self, key: str, ttl: int, value: str) -> bool:
            _ = ttl
            self.kv[key] = str(value)
            return True

        def sadd(self, key: str, *values: str) -> int:
            bucket = self.sets.setdefault(key, set())
            before = len(bucket)
            bucket.update(values)
            return len(bucket) - before

        def smembers(self, key: str) -> set[str]:
            return set(self.sets.get(key, set()))

        def expire(self, _key: str, _ttl: int) -> bool:
            return True

        def delete(self, *keys: str) -> int:
            removed = 0
            for k in keys:
                if k in self.kv:
                    del self.kv[k]
                    removed += 1
                if k in self.sets:
                    del self.sets[k]
                    removed += 1
            return removed

        def incr(self, key: str) -> int:
            nxt = int(self.kv.get(key, "0")) + 1
            self.kv[key] = str(nxt)
            return nxt

        def close(self) -> None:
            pass

    fake_redis = _FakeRedis()
    cache = PermissionScopedRetrievalCache(redis_client=fake_redis, use_redis=True)
    user = AuthenticatedUser(
        user_id="reader-1",
        email="reader1@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )
    spec = HybridQuerySpec(
        query="chiet khau B2B",
        governing_date=date(2026, 12, 25),
        applicable_version_ids=("PV-ONLY-1",),
    )
    passage = PassageSummary(
        passage_id="PSG-PV-1",
        document_id="DOC-PV-1",
        document_version_id="DV-PV-1",
        title="Clause PV",
        content="Muc chiet khau toi da 10%.",
        source_ref="doc.md",
        page_number=1,
        clause_ref="1.1",
        language="vi",
        scope="company:SN",
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
    )
    cache.put(user, spec, [passage])
    assert cache.get(user, spec) is not None

    # 1) Direct pv-only tombstone check invalidates Redis hit before TTL expiry
    fake_redis.set("ckpa:withdrawn:pv:PV-ONLY-1", "2026-12-25T11:30:00+07:00")
    assert cache.get(user, spec) is None

    # 2) Worker withdraw_and_purge_cache with document_version_id=None writes pv tombstone & epoch
    _, idx_mod = _load_worker_modules()
    fake_redis_worker = _FakeRedis()
    with patch.object(idx_mod.redis, "from_url", return_value=fake_redis_worker):
        result = idx_mod.withdraw_and_purge_cache.run(
            "PV-WORKER-ONLY",
            None,
            purge_db_search_index=False,
        )
    assert result["within_sla"] is True
    assert "ckpa:withdrawn:pv:PV-WORKER-ONLY" in fake_redis_worker.kv
    assert fake_redis_worker.kv.get("ckpa:retrieval_cache:epoch") == "1"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_g4_13_prod_and_staging_require_local_onnx_strict_startup_when_onnx_enabled(
    env: str,
) -> None:
    kwargs: dict[str, Any] = {
        "APP_ENV": env,
        "APP_SECRET_KEY": "s" * 32,
        "ISOLATED_VPC_NETWORK": "songnhat-prod-vpc" if env == "production" else "ckpa_staging_net",
        "DATABASE_URL": "postgresql+asyncpg://ckpa_svc:StrongPass99!@db.internal:5432/ckpa_app",
        "REDIS_URL": "redis://:StrongRedis99!@redis.internal:6379/0",
        "CELERY_BROKER_URL": "redis://:StrongRedis99!@redis.internal:6379/1",
        "CELERY_RESULT_BACKEND": "redis://:StrongRedis99!@redis.internal:6379/2",
        "CORS_ORIGINS": ["https://crm.songnhat.vn"],
        "OIDC_ISSUER": "https://sso.songnhat.vn/oauth2",
        "OIDC_AUDIENCE": "ckpa-crm-api",
        "OIDC_JWKS_JSON": '{"keys":[{"kty":"RSA","kid":"k1"}]}',
        "LOCAL_ONNX_RETRIEVAL_ENABLED": True,
        "LOCAL_ONNX_STRICT_STARTUP": False,
    }
    bad_cfg = Settings(**kwargs)
    with pytest.raises(ValueError, match="LOCAL_ONNX_STRICT_STARTUP"):
        bad_cfg.verify_sec06_test_prod_isolation()

    good_cfg = Settings(**{**kwargs, "LOCAL_ONNX_STRICT_STARTUP": True})
    assert good_cfg.verify_sec06_test_prod_isolation()["app_env"] == env


def test_g4_14_celery_config_enforces_acks_late_time_limits_and_failure_hook() -> None:
    celery_mod, idx_mod = _load_worker_modules()
    celery_app = celery_mod.app

    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.task_soft_time_limit == 180
    assert celery_app.conf.task_time_limit == 240

    purge_task = idx_mod.withdraw_and_purge_cache
    assert purge_task.soft_time_limit == 60
    assert purge_task.time_limit == 90
    assert callable(getattr(celery_mod, "_on_celery_task_failure", None))


def test_g4_02_release_version_parity_is_1_0_0() -> None:
    assert app.version == "1.0.0"
    pyproject_txt = (_BACKEND_DIR / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "1.0.0"' in pyproject_txt
    fe_pkg = json.loads((_REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert fe_pkg["version"] == "1.0.0"
    assert (_REPO_ROOT / "CHANGELOG.md").is_file()

