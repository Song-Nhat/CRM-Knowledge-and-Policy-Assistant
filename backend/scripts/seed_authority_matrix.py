"""Idempotent CLI seeder for SongNhat 5-tier x 3-family authority matrix (DAT 03 / CKPA-185)."""

from __future__ import annotations

import asyncio
import json

from src.db import AsyncSessionLocal
from src.modules.policy.baseline_authority import seed_baseline_authority_matrix_async


async def _main() -> None:
    async with AsyncSessionLocal() as db:
        result = await seed_baseline_authority_matrix_async(db)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_main())
