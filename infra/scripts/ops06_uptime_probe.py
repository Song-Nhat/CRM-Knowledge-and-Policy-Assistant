#!/usr/bin/env python3
"""Standalone OPS 06 uptime SLA probe for 08:00-17:00 Asia/Ho_Chi_Minh (>=99.5%)."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo


def main() -> int:
    base_url = os.getenv("CKPA_BASE_URL", "http://localhost:8000").rstrip("/")
    admin_token = os.getenv("CKPA_ADMIN_TOKEN", "").strip()
    now_vn = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat()

    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=5) as resp:
            health_ok = resp.status == 200
    except (urllib.error.URLError, TimeoutError) as exc:
        print(json.dumps({"healthy": False, "error": str(exc), "checked_at_vn": now_vn}))
        return 1

    if not admin_token:
        print(json.dumps({"healthy": health_ok, "checked_at_vn": now_vn}))
        return 0 if health_ok else 1

    req = urllib.request.Request(
        f"{base_url}/api/v1/admin/uptime-probe",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            print(json.dumps(payload, ensure_ascii=False))
            return 0 if payload.get("sla_met") else 1
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(json.dumps({"healthy": False, "error": str(exc), "checked_at_vn": now_vn}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
