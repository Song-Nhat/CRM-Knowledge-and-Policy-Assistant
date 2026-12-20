"""CORS Access-Control-Expose-Headers contract tests for CKPA telemetry & handover headers."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.config import settings
from src.main import create_app

EXPECTED_EXPOSED_HEADERS: frozenset[str] = frozenset(
    {
        "X-CKPA-Input-Tokens",
        "X-CKPA-Output-Tokens",
        "X-CKPA-Stage-Timings-Ms",
        "X-CKPA-Silent-Truncation",
        "X-CKPA-Prompt-Version",
        "X-CKPA-Dropped-Passages",
        "X-CKPA-Guidance-Length-Status",
        "X-CKPA-Repair-Attempted",
        "X-CKPA-Estimated-Cost-Vnd",
        "X-Request-ID",
        "X-CKPA-Export-SHA256",
    }
)


def test_cors_exposes_all_ckpa_telemetry_and_correlation_headers() -> None:
    """Cross-origin responses expose all 9 X-CKPA-* telemetry, Request-ID & Export SHA256."""
    allowed_origin = settings.CORS_ORIGINS[0]
    test_app = create_app(app_env="development")
    client = TestClient(test_app)

    response = client.get("/health", headers={"Origin": allowed_origin})
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == allowed_origin

    raw_exposed = response.headers.get("access-control-expose-headers", "")
    exposed_headers = {h.strip() for h in raw_exposed.split(",") if h.strip()}
    assert EXPECTED_EXPOSED_HEADERS.issubset(exposed_headers)
