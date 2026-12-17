"""CKPA-99 (OPS 02): Automated tests for 5-user/100-request benchmark, limits, and cost."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from src.config import settings

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.benchmark_ops02_p95_5users import (  # noqa: E402
    P4_CONCURRENT_USER_IDS,
    _is_fail_closed_throttling_hold,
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
                    headers={
                        "X-CKPA-Input-Tokens": "0",
                        "X-CKPA-Output-Tokens": "0",
                        "X-CKPA-Stage-Timings-Ms": json.dumps(
                            {
                                "layer1_guard_quota_ms": 1.2,
                                "layer2_policy_gate_ms": 0.4,
                                "layer3_retrieval_ms": 0.0,
                                "layer4_prompt_build_ms": 0.0,
                                "layer4_llm_ms": 0.0,
                                "layer5_validation_ms": 0.0,
                                "layer5_persist_audit_ms": 0.4,
                                "total_ms": 2.0,
                            }
                        ),
                        "X-CKPA-Silent-Truncation": "false",
                    },
                )
            if idx >= 65:
                return httpx.Response(
                    200,
                    json={"status": "hold", "llm_calls_used": 0, "citations": []},
                    headers={
                        "X-CKPA-Input-Tokens": "0",
                        "X-CKPA-Output-Tokens": "0",
                        "X-CKPA-Stage-Timings-Ms": json.dumps(
                            {
                                "layer1_guard_quota_ms": 1.5,
                                "layer2_policy_gate_ms": 0.8,
                                "layer3_retrieval_ms": 3.1,
                                "layer4_prompt_build_ms": 0.0,
                                "layer4_llm_ms": 0.0,
                                "layer5_validation_ms": 0.0,
                                "layer5_persist_audit_ms": 0.6,
                                "total_ms": 6.0,
                            }
                        ),
                        "X-CKPA-Silent-Truncation": "false",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "status": "answered",
                    "llm_calls_used": 1,
                    "citations": [{"quoted_text": "Chiet khau toi da 10%."}],
                },
                headers={
                    "X-CKPA-Input-Tokens": "1850",
                    "X-CKPA-Output-Tokens": "320",
                    "X-CKPA-Stage-Timings-Ms": json.dumps(
                        {
                            "layer1_guard_quota_ms": 1.4,
                            "layer2_policy_gate_ms": 1.0,
                            "layer3_retrieval_ms": 6.8,
                            "layer4_prompt_build_ms": 0.5,
                            "layer4_llm_ms": 14.5,
                            "layer5_validation_ms": 1.1,
                            "layer5_persist_audit_ms": 0.6,
                            "total_ms": 25.9,
                        }
                    ),
                    "X-CKPA-Silent-Truncation": "false",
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
    assert {
        "http_end_to_end",
        "layer1_guard_quota_ms",
        "layer4_llm_ms",
        "total_ms",
    } <= set(summary["stage_times_ms"].keys())
    assert summary["stage_times_ms"]["layer4_llm_ms"]["p95_ms"] == 14.5
    assert summary["stage_times_ms"]["total_ms"]["p95_ms"] == 25.9
    assert summary["cost"]["total_input_tokens_incl_instructions"] > 0
    assert summary["cost"]["total_output_tokens"] > 0
    assert summary["cost"]["estimated_cost_usd"] > 0.0
    assert summary["cost"]["estimated_cost_vnd"] > 0.0
    assert summary["section2_limits"]["telemetry_complete"] is True
    # 5 simulated 503 upstream failures must prevent an OPS 02 PASS verdict in live HTTP mode.
    assert summary["section2_limits"]["all_limits_passed"] is False
    assert summary["ops02_passed"] is False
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


def test_ckpa99_ops02_benchmark_http_mode_passes_clean_telemetry_run(tmp_path: Path) -> None:
    """Verify HTTP mode passes when all responses succeed with valid X-CKPA telemetry headers."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/identity/token":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"access_token": f"jwt-for-{body['id_token']}"})
        if request.url.path == "/api/v1/identity/logout":
            return httpx.Response(200, json={"status": "logged_out"})
        if request.url.path == "/api/v1/answer":
            return httpx.Response(
                200,
                json={
                    "status": "answered",
                    "llm_calls_used": 1,
                    "citations": [{"quoted_text": "Chiet khau toi da 10%."}],
                },
                headers={
                    "X-CKPA-Input-Tokens": "1600",
                    "X-CKPA-Output-Tokens": "280",
                    "X-CKPA-Stage-Timings-Ms": json.dumps(
                        {
                            "layer1_guard_quota_ms": 1.1,
                            "layer4_llm_ms": 12.0,
                            "total_ms": 18.5,
                        }
                    ),
                    "X-CKPA-Silent-Truncation": "false",
                },
            )
        return httpx.Response(404)

    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "ckpa99_clean_http.json",
        md_out=tmp_path / "ckpa99_clean_http.md",
        transport=httpx.MockTransport(_handler),
    )

    assert summary["outcomes"]["failures"] == 0
    assert summary["section2_limits"]["telemetry_complete"] is True
    assert summary["section2_limits"]["all_limits_passed"] is True
    assert summary["ops02_passed"] is True


def test_ckpa99_ops02_benchmark_http_mode_fails_when_token_headers_omitted(tmp_path: Path) -> None:
    """Verify HTTP mode cannot pass OPS 02 when LLM calls occur without token telemetry headers."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/identity/token":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"access_token": f"jwt-for-{body['id_token']}"})
        if request.url.path == "/api/v1/identity/logout":
            return httpx.Response(200, json={"status": "logged_out"})
        if request.url.path == "/api/v1/answer":
            return httpx.Response(
                200,
                json={
                    "status": "answered",
                    "llm_calls_used": 1,
                    "citations": [{"quoted_text": "Chiet khau toi da 10%."}],
                },
            )
        return httpx.Response(404)

    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "ckpa99_missing_tel.json",
        md_out=tmp_path / "ckpa99_missing_tel.md",
        transport=httpx.MockTransport(_handler),
    )

    assert summary["cost"]["total_llm_calls"] == 100
    assert summary["cost"]["total_input_tokens_incl_instructions"] == 0
    assert summary["cost"]["total_output_tokens"] == 0
    assert summary["section2_limits"]["telemetry_complete"] is False
    assert summary["section2_limits"]["all_limits_passed"] is False
    assert summary["ops02_passed"] is False


def test_ckpa99_ops02_benchmark_http_mode_fails_on_401_and_404_responses(tmp_path: Path) -> None:
    """Verify HTTP 401/404 responses count as failures and fail OPS 02 (never disguised HOLD)."""
    for status_code in (401, 404):

        def _handler(request: httpx.Request, code: int = status_code) -> httpx.Response:
            if request.url.path == "/api/v1/identity/token":
                body = json.loads(request.content.decode("utf-8"))
                return httpx.Response(200, json={"access_token": f"jwt-for-{body['id_token']}"})
            if request.url.path == "/api/v1/identity/logout":
                return httpx.Response(200, json={"status": "logged_out"})
            if request.url.path == "/api/v1/answer":
                return httpx.Response(code, json={"detail": f"HTTP {code}"})
            return httpx.Response(404)

        summary = run_benchmark(
            mode="http",
            base_url="http://isolated-test.local:8000",
            json_out=tmp_path / f"ckpa99_http_{status_code}.json",
            md_out=tmp_path / f"ckpa99_http_{status_code}.md",
            transport=httpx.MockTransport(_handler),
        )

        assert summary["outcomes"]["failures"] == 100
        assert summary["section2_limits"]["all_limits_passed"] is False
        assert summary["ops02_passed"] is False


def _make_http_answer_transport(
    response_for_index: Callable[[int], httpx.Response],
) -> httpx.MockTransport:
    """Build an isolated MockTransport serving auth endpoints and custom /answer responses."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/identity/token":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"access_token": f"jwt-for-{body['id_token']}"})
        if request.url.path == "/api/v1/identity/logout":
            return httpx.Response(200, json={"status": "logged_out"})
        if request.url.path == "/api/v1/answer":
            body = json.loads(request.content.decode("utf-8"))
            tid = str(body.get("task_id", ""))
            idx = int(tid.split("-")[1]) - 1
            return response_for_index(idx)
        return httpx.Response(404)

    return httpx.MockTransport(_handler)


def _clean_answered_http_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "status": "answered",
            "llm_calls_used": 1,
            "citations": [{"quoted_text": "Chiet khau toi da 10%."}],
        },
        headers={
            "X-CKPA-Input-Tokens": "1600",
            "X-CKPA-Output-Tokens": "280",
            "X-CKPA-Stage-Timings-Ms": json.dumps(
                {
                    "layer1_guard_quota_ms": 1.1,
                    "layer4_llm_ms": 12.0,
                    "total_ms": 18.5,
                }
            ),
            "X-CKPA-Silent-Truncation": "false",
        },
    )


@pytest.mark.parametrize(
    ("status_val", "hold_reason", "expected"),
    [
        (
            "hold",
            "LLM_GATEWAY_ERROR: rate_limited HTTP 429 "
            "(rate_limit_exceeded, model=qwen/qwen3.8-27b).",
            True,
        ),
        (
            "hold_and_refer",
            "llm_gateway_error: Too Many Requests from upstream",
            True,
        ),
        (
            "hold",
            "LLM_CIRCUIT_OPEN: upstream provider temporarily paused "
            "after repeated transient errors.",
            True,
        ),
        (
            "hold_and_refer",
            "llm_circuit_open: paused",
            True,
        ),
        ("hold", "DAT 04: thiếu tài liệu", False),
        ("hold", "LLM_GATEWAY_ERROR: upstream_unavailable HTTP 503 (ConnectError).", False),
        ("hold", None, False),
        ("answered", "LLM_CIRCUIT_OPEN: upstream provider temporarily paused...", False),
    ],
)
def test_is_fail_closed_throttling_hold_classification(
    status_val: str, hold_reason: object, expected: bool
) -> None:
    """Verify helper detects gateway 429/circuit-open holds without misclassifying normal holds."""
    assert _is_fail_closed_throttling_hold(status_val, hold_reason) is expected


@pytest.mark.parametrize(
    ("hold_reason", "llm_calls_used"),
    [
        (
            "LLM_GATEWAY_ERROR: rate_limited HTTP 429 "
            "(rate_limit_exceeded, model=qwen/qwen3.8-27b).",
            1,
        ),
        (
            "LLM_CIRCUIT_OPEN: upstream provider temporarily paused...",
            0,
        ),
    ],
)
def test_ckpa99_ops02_http_mode_fails_on_fail_closed_throttling_hold(
    tmp_path: Path,
    hold_reason: str,
    llm_calls_used: int,
) -> None:
    """HTTP 200 fail-closed throttling holds must increment provider_throttling and fail OPS 02."""

    def _resp_for_idx(idx: int) -> httpx.Response:
        if idx >= 95:
            return httpx.Response(
                200,
                json={
                    "status": "hold",
                    "hold_reason": hold_reason,
                    "llm_calls_used": llm_calls_used,
                    "citations": [],
                },
                headers={
                    "X-CKPA-Input-Tokens": "0",
                    "X-CKPA-Output-Tokens": "0",
                    "X-CKPA-Silent-Truncation": "false",
                },
            )
        return _clean_answered_http_response()

    md_out = tmp_path / "ckpa99_throttled_hold.md"
    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "ckpa99_throttled_hold.json",
        md_out=md_out,
        transport=_make_http_answer_transport(_resp_for_idx),
    )

    assert summary["outcomes"]["answered"] == 95
    assert summary["outcomes"]["holds"] == 5
    assert summary["outcomes"]["failures"] == 0
    assert summary["outcomes"]["provider_throttling"] == 5
    assert summary["section2_limits"]["telemetry_complete"] is True
    assert summary["section2_limits"]["http_failures_ok"] is True
    assert summary["section2_limits"]["http_throttling_ok"] is False
    assert summary["section2_limits"]["all_limits_passed"] is False
    assert summary["ops02_passed"] is False
    assert "HTTP throttling OK: `False` -> **FAIL**" in md_out.read_text(encoding="utf-8")


def test_ckpa99_ops02_http_mode_fails_on_direct_429_without_503(tmp_path: Path) -> None:
    """Direct HTTP 429 responses alone (without 503 failures) must fail OPS 02 in HTTP mode."""

    def _resp_for_idx(idx: int) -> httpx.Response:
        if idx >= 95:
            return httpx.Response(429, text="rate limited")
        return _clean_answered_http_response()

    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "ckpa99_http_429.json",
        md_out=tmp_path / "ckpa99_http_429.md",
        transport=_make_http_answer_transport(_resp_for_idx),
    )

    assert summary["outcomes"]["answered"] == 95
    assert summary["outcomes"]["failures"] == 0
    assert summary["outcomes"]["provider_throttling"] == 5
    assert summary["section2_limits"]["telemetry_complete"] is True
    assert summary["section2_limits"]["http_failures_ok"] is True
    assert summary["section2_limits"]["http_throttling_ok"] is False
    assert summary["section2_limits"]["all_limits_passed"] is False
    assert summary["ops02_passed"] is False


def test_ckpa99_ops02_http_mode_normal_hold_not_counted_as_throttling(tmp_path: Path) -> None:
    """Normal non-throttled hold reasons (e.g. DAT 04) must not increment provider_throttling."""

    def _resp_for_idx(idx: int) -> httpx.Response:
        if idx >= 95:
            return httpx.Response(
                200,
                json={
                    "status": "hold",
                    "hold_reason": "DAT 04: thiếu tài liệu",
                    "llm_calls_used": 0,
                    "citations": [],
                },
                headers={
                    "X-CKPA-Input-Tokens": "0",
                    "X-CKPA-Output-Tokens": "0",
                    "X-CKPA-Silent-Truncation": "false",
                },
            )
        return _clean_answered_http_response()

    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "ckpa99_normal_hold.json",
        md_out=tmp_path / "ckpa99_normal_hold.md",
        transport=_make_http_answer_transport(_resp_for_idx),
    )

    assert summary["outcomes"]["answered"] == 95
    assert summary["outcomes"]["holds"] == 5
    assert summary["outcomes"]["failures"] == 0
    assert summary["outcomes"]["provider_throttling"] == 0
    assert summary["section2_limits"]["telemetry_complete"] is True
    assert summary["section2_limits"]["http_throttling_ok"] is True
    assert summary["section2_limits"]["all_limits_passed"] is True
    assert summary["ops02_passed"] is True


def test_ckpa99_ops02_benchmark_http_mode_fails_when_zero_answered_and_zero_llm_calls(
    tmp_path: Path,
) -> None:
    """Verify HTTP mode fails closed when 90 holds + 10 refusals leave 0 answered & 0 LLM calls."""

    def _resp_for_zero_llm_idx(idx: int) -> httpx.Response:
        status_val = "refused_out_of_scope" if 80 <= idx < 90 else "hold"
        return httpx.Response(
            200,
            json={"status": status_val, "llm_calls_used": 0, "citations": []},
            headers={
                "X-CKPA-Input-Tokens": "0",
                "X-CKPA-Output-Tokens": "0",
                "X-CKPA-Silent-Truncation": "false",
            },
        )

    md_out = tmp_path / "ckpa99_zero_llm.md"
    summary = run_benchmark(
        mode="http",
        base_url="http://isolated-test.local:8000",
        json_out=tmp_path / "ckpa99_zero_llm.json",
        md_out=md_out,
        transport=_make_http_answer_transport(_resp_for_zero_llm_idx),
    )

    assert summary["latency_s"]["p95"] < 1.0
    assert summary["latency_s"]["p95_passed"] is True
    assert summary["outcomes"]["answered"] == 0
    assert summary["outcomes"]["holds"] == 90
    assert summary["outcomes"]["refused_out_of_scope"] == 10
    assert summary["cost"]["total_llm_calls"] == 0
    assert summary["section2_limits"]["live_llm_exercised"] is False
    assert summary["section2_limits"]["all_limits_passed"] is False
    assert summary["ops02_passed"] is False
    assert "Live LLM exercised: `False`" in md_out.read_text(encoding="utf-8")
