"""CKPA-114 (G2-AC03, G2-AC08): Automated tests for Pre-G3 OPS 06 & OPS 08 readiness."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.verify_ckpa114_ops06_ops08_readiness import (  # noqa: E402
    TARGET_SUPERVISED_TAG,
    run_readiness_check,
)


def test_ckpa114_local_readiness_verifies_ops08_1k_2k_hold_and_ops06_probe(tmp_path: Path) -> None:
    """Verify OPS 08 (1k/2k, 6k/900, HOLD on cap) & OPS 06 (60s Beat, >=99.5% VN) smoke checks."""
    json_out = tmp_path / "ckpa114_log.json"
    md_out = tmp_path / "ckpa114_report.md"

    summary = run_readiness_check(mode="local", json_out=json_out, md_out=md_out)

    assert summary["ticket"] == "CKPA-114"
    assert summary["target_supervised_tag"] == TARGET_SUPERVISED_TAG
    assert summary["tag_created"] is False
    assert summary["all_passed"] is True
    assert summary["passed_checks"] == summary["total_checks"] == 4
    assert "local_pre_pilot_smoke" in summary["execution_scope"]

    checks = {c["check_id"]: c for c in summary["checks"]}
    pkg_metrics = checks["ops08_monthly_1000_package_cap"]["metrics"]
    assert pkg_metrics["orchestrator_status_on_cap"] == "hold"
    assert checks["ops08_monthly_2000_call_cap"]["metrics"]["llm_calls_used_at_cap"] == 2000
    tok_metrics = checks["ops08_token_budget_and_atomic_lock"]["metrics"]
    assert tok_metrics["postgres_for_update_lock"] is True
    assert checks["ops06_uptime_probe_60s_and_sla_995"]["metrics"]["probe_interval_seconds"] == 60.0

    assert json_out.exists()
    assert md_out.exists()
    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    assert parsed["all_passed"] is True
    md_text = md_out.read_text(encoding="utf-8")
    assert "CKPA-114" in md_text
    assert "v0.3.0-g2-supervised" in md_text


def test_ckpa114_http_mode_verifies_live_endpoints_logout_and_failure_handling(
    tmp_path: Path,
) -> None:
    """Verify --mode http calls token, ops-summary, cost-meter, uptime-probe, and logout."""
    called_paths: list[str] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        called_paths.append(request.url.path)
        if request.url.path == "/api/v1/identity/token":
            return httpx.Response(200, json={"access_token": "jwt-admin-s5"})
        if request.url.path == "/api/v1/admin/ops-summary":
            assert request.headers.get("authorization") == "Bearer jwt-admin-s5"
            return httpx.Response(
                200,
                json={"timezone": "Asia/Ho_Chi_Minh", "answer_streaming_enabled": False},
            )
        if request.url.path == "/api/v1/audit/cost-meter":
            return httpx.Response(
                200,
                json={"package_quota": 1000, "llm_call_quota": 2000, "total_packages": 10},
            )
        if request.url.path == "/api/v1/admin/uptime-probe":
            return httpx.Response(
                200,
                json={
                    "target_sla_percent": 99.5,
                    "support_hours_start": "08:00",
                    "support_hours_end": "17:00",
                    "healthy": True,
                    "sla_met": True,
                    "uptime_percent": 100.0,
                },
            )
        if request.url.path == "/api/v1/identity/logout":
            return httpx.Response(200, json={"status": "logged_out"})
        return httpx.Response(404)

    ok_summary = run_readiness_check(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "http_ok.json",
        md_out=tmp_path / "http_ok.md",
        transport=httpx.MockTransport(_ok_handler),
    )
    assert ok_summary["all_passed"] is True
    assert "live_http_stack" in ok_summary["execution_scope"]
    assert called_paths == [
        "/api/v1/identity/token",
        "/api/v1/admin/ops-summary",
        "/api/v1/audit/cost-meter",
        "/api/v1/admin/uptime-probe",
        "/api/v1/identity/logout",
    ]

    def _fail_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/identity/token":
            return httpx.Response(200, json={"access_token": "jwt-admin-s5"})
        if request.url.path == "/api/v1/identity/logout":
            return httpx.Response(200, json={"status": "logged_out"})
        return httpx.Response(503, text="service unavailable")

    fail_summary = run_readiness_check(
        mode="http",
        base_url="http://isolated-test.local:8000",
        transport=httpx.MockTransport(_fail_handler),
    )
    assert fail_summary["all_passed"] is False
    assert fail_summary["passed_checks"] == 0
