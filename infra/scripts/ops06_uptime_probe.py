#!/usr/bin/env python3
"""Standalone OPS 06 uptime SLA probe for 08:00-17:00 Asia/Ho_Chi_Minh (>=99.5%)."""

from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo


def _safe_error_label(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTPError:{exc.code}"
    return type(exc).__name__


def main() -> int:
    base_url = (os.getenv("CKPA_BASE_URL") or "").strip().rstrip("/") or "http://localhost:8000"
    admin_token = os.getenv("CKPA_ADMIN_TOKEN", "").strip()
    now_vn = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat()

    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        print(
            json.dumps(
                {
                    "healthy": False,
                    "error": "InvalidBaseUrlScheme",
                    "checked_at_vn": now_vn,
                }
            )
        )
        return 1

    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=5) as resp:
            health_ok = resp.status == 200
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        ValueError,
    ) as exc:
        print(
            json.dumps(
                {"healthy": False, "error": _safe_error_label(exc), "checked_at_vn": now_vn}
            )
        )
        return 1

    if not admin_token:
        print(json.dumps({"healthy": health_ok, "checked_at_vn": now_vn}))
        return 0 if health_ok else 1

    try:
        req = urllib.request.Request(
            f"{base_url}/api/v1/admin/uptime-probe",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
    ) as exc:
        print(
            json.dumps(
                {"healthy": False, "error": _safe_error_label(exc), "checked_at_vn": now_vn}
            )
        )
        return 1

    if not isinstance(payload, dict):
        print(
            json.dumps(
                {
                    "healthy": False,
                    "error": "Invalid uptime-probe response payload",
                    "checked_at_vn": now_vn,
                }
            )
        )
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if bool(payload.get("sla_met")) else 1


if __name__ == "__main__":
    sys.exit(main())
