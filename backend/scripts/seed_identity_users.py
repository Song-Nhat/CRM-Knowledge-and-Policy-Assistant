"""Idempotent CLI seeder for SongNhat 20 Pilot named users & 7-role RBAC grants (T010)."""

from __future__ import annotations

import asyncio
import json

from src.db import AsyncSessionLocal
from src.modules.identity.baseline_users import seed_baseline_identity_users_async


async def _main() -> None:
    async with AsyncSessionLocal() as db:
        result = await seed_baseline_identity_users_async(db)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_main())
