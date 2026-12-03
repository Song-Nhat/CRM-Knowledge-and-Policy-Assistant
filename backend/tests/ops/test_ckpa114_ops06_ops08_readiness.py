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
    _evaluate_ops06_sla_with_exclusions,
    _inspect_celery_beat_ops06_schedule,
    run_readiness_check,
)


def test_ckpa114_local_readiness_verifies_ops08_1k_2k_hold_and_ops06_probe(tmp_path: Path) -> None:
    """Verify OPS 08 (1k/2k distinct caps, 6k/900, HOLD) & OPS 06 (60s AST, >=99.5% VN)."""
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
    assert "quota" in pkg_metrics["orchestrator_hold_reason"].lower()

    call_metrics = checks["ops08_monthly_2000_call_cap"]["metrics"]
    assert call_metrics["packages_used_at_call_cap"] == 501
    assert call_metrics["llm_calls_used_at_cap"] == 2000
    assert "llm call cap exceeded" in call_metrics["blocked_2001_reason"].lower()
    assert "per-package llm call cap exceeded" in call_metrics["blocked_3_calls_reason"].lower()

    tok_metrics = checks["ops08_token_budget_and_atomic_lock"]["metrics"]
    assert tok_metrics["postgres_for_update_lock"] is True

    ops06_metrics = checks["ops06_uptime_probe_60s_and_sla_995"]["metrics"]
    assert ops06_metrics["probe_interval_seconds"] == 60.0
    assert ops06_metrics["sla_with_planned_maintenance_exclusion"]["uptime_percent"] == 99.623
    assert ops06_metrics["sla_zero_effective_probes_fail_closed"]["sla_met"] is False

    assert json_out.exists()
    assert md_out.exists()
    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    assert parsed["all_passed"] is True
    md_text = md_out.read_text(encoding="utf-8")
    assert "CKPA-114" in md_text
    assert "v0.3.0-g2-supervised" in md_text


def test_ckpa114_ast_beat_inspector_and_sla_formula_reject_false_positives(
    tmp_path: Path,
) -> None:
    """Verify AST inspector catches wrong interval/missing file and SLA formula fails closed."""
    fake_probe = tmp_path / "ops06_uptime_probe.py"
    fake_probe.write_text("print('ok')\n", encoding="utf-8")

    # Missing celery file should report probe_script_exists=True accurately
    ok_missing, info_missing = _inspect_celery_beat_ops06_schedule(
        celery_file=tmp_path / "missing_celery.py",
        probe_script=fake_probe,
    )
    assert ok_missing is False
    assert info_missing["celery_file_exists"] is False
    assert info_missing["probe_script_exists"] is True

    # Another task has 60.0, but probe-ops06-uptime was altered to 3600.0 -> MUST FAIL
    altered_celery = tmp_path / "celery_app.py"
    altered_celery.write_text(
        'app.conf.timezone = "Asia/Ho_Chi_Minh"\n'
        "app.conf.enable_utc = False\n"
        "app.conf.beat_schedule = {\n"
        '    "activate-scheduled-policies": {"task": "x", "schedule": 60.0},\n'
        '    "probe-ops06-uptime": {\n'
        '        "task": "src.tasks.index_task.probe_ops06_uptime",\n'
        '        "schedule": 3600.0,\n'
        "    },\n"
        "}\n",
        encoding="utf-8",
    )
    ok_altered, info_altered = _inspect_celery_beat_ops06_schedule(
        celery_file=altered_celery,
        probe_script=fake_probe,
    )
    assert ok_altered is False
    assert info_altered["probe_interval_seconds"] == 3600.0

    # SLA formula: 0 effective probes must fail closed (never 100.0%)
    zero_res = _evaluate_ops06_sla_with_exclusions(
        total_probes=10,
        planned_maintenance_probes=10,
        unplanned_outage_probes=0,
        provider_impact_probes=0,
    )
    assert zero_res["uptime_percent"] == 0.0
    assert zero_res["sla_met"] is False


def test_ckpa114_http_mode_verifies_live_endpoints_tokens_and_edge_cases(
    tmp_path: Path,
) -> None:
    """Verify --mode http handles token mint/logout, --access-token, missing token, and 503."""
    called_paths: list[str] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        called_paths.append(request.url.path)
        if request.url.path == "/api/v1/identity/token":
            return httpx.Response(200, json={"access_token": "jwt-admin-s5"})
        if request.url.path == "/api/v1/admin/ops-summary":
            assert request.headers.get("authorization", "").startswith("Bearer ")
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

    # Pre-issued --access-token (for staging/prod) must skip /identity/token and /identity/logout
    called_paths.clear()
    ext_summary = run_readiness_check(
        mode="http",
        base_url="http://staging.local:8000",
        access_token="preissued-oidc-jwt",
        transport=httpx.MockTransport(_ok_handler),
    )
    assert ext_summary["all_passed"] is True
    assert called_paths == [
        "/api/v1/admin/ops-summary",
        "/api/v1/audit/cost-meter",
        "/api/v1/admin/uptime-probe",
    ]

    # Missing access_token in 200 response must fail cleanly without crashing
    def _bad_token_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/identity/token":
            return httpx.Response(200, json={"access_token": None})
        return httpx.Response(503)

    bad_tok_summary = run_readiness_check(
        mode="http",
        base_url="http://isolated-test.local:8000",
        transport=httpx.MockTransport(_bad_token_handler),
    )
    assert bad_tok_summary["all_passed"] is False

    # HTTP 503 outage must fail cleanly and still call logout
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
