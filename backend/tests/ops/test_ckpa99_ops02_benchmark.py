"""CKPA-99 (OPS 02): Automated tests for 5-user/100-request benchmark, limits, and cost."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from src.config import settings

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.benchmark_ops02_p95_5users import (  # noqa: E402
    P4_CONCURRENT_USER_IDS,
    build_100_representative_cases,
    run_benchmark,
)


def test_ckpa99_100_cases_use_5_p4_users_and_zero_sealed() -> None:
    """Verify workload uses 5 P4 representative accounts, 100 cases, and 0 Sealed cases."""
    cases = build_100_representative_cases()
    assert len(cases) == 100
    assert len(P4_CONCURRENT_USER_IDS) == settings.PILOT_MAX_CONCURRENT_SESSIONS == 5
    assert all(uid.startswith("p4-") for uid in P4_CONCURRENT_USER_IDS)
    assert all("sealed" not in c.question.lower() for c in cases)


def test_ckpa99_ops02_benchmark_p95_limits_and_cost_reporting(tmp_path: Path) -> None:
    """Verify p95 <= 25s, 100% Section 2 bounds, and full holds/failures/throttling/cost."""
    json_out = tmp_path / "ckpa99_log.json"
    md_out = tmp_path / "ckpa99_report.md"

    summary = run_benchmark(mode="pipeline", json_out=json_out, md_out=md_out)

    assert summary["total_requests"] == 100
    assert summary["sealed_cases_used"] == 0
    assert summary["latency_s"]["p95"] <= 25.0
    assert summary["latency_s"]["p95_passed"] is True

    limits = summary["section2_limits"]
    assert limits["max_passages_observed"] == 8
    assert limits["max_passage_chars_observed"] <= 6000
    assert limits["max_calls_per_pkg_observed"] <= 2
    assert limits["max_input_tokens_observed"] <= 6000
    assert limits["max_output_tokens_observed"] <= 900
    assert limits["silent_truncation_count"] == 0
    assert limits["all_limits_passed"] is True
    assert "in_memory_pipeline_simulation" in summary["execution_scope"]

    outcomes = summary["outcomes"]
    assert outcomes["answered"] == 65
    assert outcomes["holds"] == 25
    assert outcomes["refused_out_of_scope"] == 10
    assert outcomes["failures"] == 5
    assert outcomes["provider_throttling"] == 5

    assert set(summary["stage_times_ms"].keys()) == {
        "auth_and_quota",
        "policy_and_selection_gate",
        "retrieval",
        "llm_generation",
        "validation_and_audit",
    }
    assert summary["cost"]["total_llm_calls"] > 0
    assert summary["cost"]["estimated_cost_usd"] > 0.0
    assert summary["cost"]["estimated_cost_vnd"] > 0.0

    assert json_out.exists()
    assert md_out.exists()
    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    assert len(parsed["requests"]) == 100
    for req in parsed["requests"]:
        if req["scenario"] == "refused_out_of_scope":
            assert req["stage_times_ms"]["retrieval"] == 0.0
            assert req["stage_times_ms"]["llm_generation"] == 0.0
            assert req["llm_calls_used"] == 0
        elif req["scenario"] == "hold_insufficient":
            assert req["stage_times_ms"]["llm_generation"] == 0.0
            assert req["llm_calls_used"] == 0
    md_text = md_out.read_text(encoding="utf-8")
    assert "CKPA-99 (OPS 02)" in md_text
    assert "in_memory_pipeline_simulation" in md_text


def test_ckpa99_ops02_benchmark_http_mode_token_logout_and_summary(tmp_path: Path) -> None:
    """Verify --mode http exchanges/revokes tokens over HTTP and summarizes dynamic stages."""
    token_calls: list[str] = []
    logout_calls: list[str] = []
    answer_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal answer_calls
        if request.url.path == "/api/v1/identity/token":
            body = json.loads(request.content.decode("utf-8"))
            id_tok = str(body["id_token"])
            token_calls.append(id_tok)
            return httpx.Response(200, json={"access_token": f"jwt-for-{id_tok}"})
        if request.url.path == "/api/v1/identity/logout":
            logout_calls.append(request.headers.get("authorization", ""))
            return httpx.Response(200, json={"status": "logged_out"})
        if request.url.path == "/api/v1/answer":
            assert request.headers.get("authorization", "").startswith("Bearer jwt-for-")
            answer_calls += 1
            body = json.loads(request.content.decode("utf-8"))
            tid = str(body.get("task_id", ""))
            idx = int(tid.split("-")[1]) - 1
            if idx >= 95:
                return httpx.Response(503, text="upstream timeout")
            if idx >= 90:
                return httpx.Response(429, text="rate limited")
            if idx >= 80:
                return httpx.Response(
                    200,
                    json={"status": "refused_out_of_scope", "llm_calls_used": 0, "citations": []},
                )
            if idx >= 65:
                return httpx.Response(
                    200,
                    json={"status": "hold", "llm_calls_used": 0, "citations": []},
                )
            return httpx.Response(
                200,
                json={
                    "status": "answered",
                    "llm_calls_used": 1,
                    "citations": [{"quoted_text": "Chiet khau toi da 10%."}],
                },
            )
        return httpx.Response(404)

    json_out = tmp_path / "ckpa99_http_log.json"
    md_out = tmp_path / "ckpa99_http_report.md"
    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=json_out,
        md_out=md_out,
        transport=httpx.MockTransport(_handler),
    )

    assert len(token_calls) == 5
    assert len(logout_calls) == 5
    assert answer_calls == 100
    assert summary["mode"] == "http"
    assert "live_http_stack" in summary["execution_scope"]
    assert set(summary["stage_times_ms"].keys()) == {"http_end_to_end"}
    assert summary["outcomes"] == {
        "answered": 65,
        "holds": 25,
        "refused_out_of_scope": 10,
        "failures": 5,
        "provider_throttling": 5,
    }
    assert json_out.exists()
    assert md_out.exists()
    assert "live_http_stack" in md_out.read_text(encoding="utf-8")
