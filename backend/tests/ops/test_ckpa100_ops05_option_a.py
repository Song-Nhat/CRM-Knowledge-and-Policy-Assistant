"""CKPA-100 Option A: Live withdraw telemetry, raw CSV fallback endpoint, & Docker deps."""

from __future__ import annotations

import csv
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.modules.policy.admin.service import AdminService
from src.shared.auth import AuthenticatedUser, create_access_token, get_current_user
from src.shared.enums import UserRole
from src.shared.exceptions import AccessDenied

_REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.asyncio
async def test_ckpa100_withdraw_propagates_real_celery_task_telemetry() -> None:
    """Verify _trigger_cache_purge propagates exact Celery worker duration & timestamp."""
    svc = AdminService()
    fake_async_result = MagicMock()
    fake_async_result.get.return_value = {
        "policy_version_id": "OPS05-TEST-PV-001",
        "purged_keys": 3,
        "elapsed_seconds": 0.123456,
        "completed_at_vn": "2026-12-02T18:12:00+07:00",
    }
    fake_celery = MagicMock()
    fake_celery.send_task.return_value = fake_async_result

    with patch("src.modules.policy.admin.service.Celery", return_value=fake_celery):
        telemetry = await svc._trigger_cache_purge(
            "OPS05-TEST-PV-001", "OPS05-TEST-DV-001", None
        )

    assert telemetry["source"] == "celery_worker"
    assert telemetry["worker_duration_seconds"] == 0.123456
    assert telemetry["completed_at"] == "2026-12-02T18:12:00+07:00"
    assert telemetry["purged_keys"] == 3


def test_ckpa100_manual_csv_fallback_endpoint_rbac_and_csv_contract() -> None:
    """Verify GET /api/v1/admin/manual-csv-fallback enforces RBAC, status, & env allowlist."""
    client = TestClient(app)

    unauth = client.get("/api/v1/admin/manual-csv-fallback")
    assert unauth.status_code == 401

    reader_token = create_access_token(
        AuthenticatedUser(
            user_id="p4-tra-my",
            email="tra.my@songnhat.vn",
            roles=frozenset({UserRole.READER}),
        )
    )
    for dataset, expected_cols in (("passages", 21), ("critical_fields", 23)):
        resp = client.get(
            f"/api/v1/admin/manual-csv-fallback?dataset={dataset}",
            headers={"Authorization": f"Bearer {reader_token}"},
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/csv")
        rows = list(csv.DictReader(resp.content.decode("utf-8-sig").splitlines()))
        assert len(rows) >= 1
        assert len(rows[0]) == expected_cols
        for row in rows:
            audiences = {a.strip().lower() for a in row["audience"].split(",") if a.strip()}
            assert "reader" in audiences
            assert row["status"].strip().lower() == "effective"

    admin_token = create_access_token(
        AuthenticatedUser(
            user_id="s5-ngoc-duy",
            email="ngoc.duy@supplier.songnhat.vn",
            roles=frozenset({UserRole.ADMINISTRATOR}),
        )
    )
    admin_resp = client.get(
        "/api/v1/admin/manual-csv-fallback?dataset=passages",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_resp.status_code == 200
    admin_rows = list(csv.DictReader(admin_resp.content.decode("utf-8-sig").splitlines()))
    reader_resp = client.get(
        "/api/v1/admin/manual-csv-fallback?dataset=passages",
        headers={"Authorization": f"Bearer {reader_token}"},
    )
    reader_rows = list(csv.DictReader(reader_resp.content.decode("utf-8-sig").splitlines()))
    assert len(admin_rows) > len(reader_rows)

    reader_user = AuthenticatedUser(
        user_id="p4-tra-my",
        email="tra.my@songnhat.vn",
        roles=frozenset({UserRole.READER}),
    )
    app.dependency_overrides[get_current_user] = lambda: reader_user
    try:
        for blocked_env in ("production", "pilot"):
            with patch("src.modules.policy.admin.service.settings.APP_ENV", blocked_env):
                blocked = client.get("/api/v1/admin/manual-csv-fallback?dataset=passages")
                assert blocked.status_code == 403
                with pytest.raises(AccessDenied):
                    AdminService.load_approved_manual_csv("passages", user=reader_user)
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    invalid = client.get(
        "/api/v1/admin/manual-csv-fallback?dataset=sealed_100",
        headers={"Authorization": f"Bearer {reader_token}"},
    )
    assert invalid.status_code == 422


def test_ckpa100_docker_manifests_and_iam_status_ready() -> None:
    """Verify packaging & psycopg[binary] exist in manifests and iam-status is isolated."""
    pyproject_text = (_REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    worker_req_text = (_REPO_ROOT / "worker" / "requirements.txt").read_text(encoding="utf-8")
    assert "packaging>=24.0" in pyproject_text
    assert "psycopg[binary]>=3.1" in pyproject_text
    assert "packaging>=24.0" in worker_req_text
    assert "psycopg[binary]>=3.1" in worker_req_text

    admin_token = create_access_token(
        AuthenticatedUser(
            user_id="s5-ngoc-duy",
            email="ngoc.duy@supplier.songnhat.vn",
            roles=frozenset({UserRole.ADMINISTRATOR}),
        )
    )
    client = TestClient(app)
    iam = client.get(
        "/api/v1/identity/iam-status",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert iam.status_code == 200
    body = iam.json()
    assert body["isolated_from_production"] is True
    assert body["llm_allow_training"] is False
