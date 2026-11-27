"""CKPA-98 Pillar 2 (OPS 08): Atomic 1k/2k monthly caps & 6k/900 hard token budget."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.audit.models import UsageCostMeter
from src.modules.audit.service import AuditService
from src.shared.exceptions import QuotaExceeded


class _AsyncSessionAdapter:
    """Async adapter over isolated in-memory SQLite session for deterministic OPS 08 tests."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.bind = session.get_bind()

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self.session.execute(statement, params)
        return self.session.execute(statement)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def commit(self) -> None:
        self.session.commit()


def _create_audit_session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[UsageCostMeter.__table__])
    return Session(engine)


@pytest.mark.asyncio
async def test_ckpa98_p2_monthly_1000_package_cap_counts_holds_and_failures() -> None:
    """Verify <=1,000 packages/month includes answered, hold, and error records."""
    service = AuditService()
    with _create_audit_session() as session:
        # Seed 999 packages: 700 answered + 200 holds + 99 failures
        rows: list[UsageCostMeter] = []
        for idx in range(999):
            rows.append(
                UsageCostMeter(
                    month_key="2026-11",
                    task_id=f"TASK-{idx:04d}",
                    answer_package_id=f"ANS-{idx:04d}",
                    llm_calls=1,
                    input_tokens=500,
                    output_tokens=150,
                    is_hold=700 <= idx < 900,
                    is_error=idx >= 900,
                )
            )
        session.add_all(rows)
        session.commit()

        db = _AsyncSessionAdapter(session)

        # 1000th package (a HOLD) is allowed and recorded
        status_1000 = await service.reserve_and_record_usage_atomic(
            db,  # type: ignore[arg-type]
            task_id="TASK-1000",
            llm_calls=1,
            input_tokens=400,
            instruction_tokens=200,
            output_tokens=100,
            is_hold=True,
            month_key="2026-11",
        )
        assert status_1000.allowed is True
        assert status_1000.packages_used == 1000
        assert status_1000.package_quota == 1000

        # 1001st package MUST be rejected fail-closed
        with pytest.raises(QuotaExceeded, match="monthly package cap reached"):
            await service.reserve_and_record_usage_atomic(
                db,  # type: ignore[arg-type]
                task_id="TASK-1001",
                llm_calls=1,
                input_tokens=400,
                output_tokens=100,
                month_key="2026-11",
            )


@pytest.mark.asyncio
async def test_ckpa98_p2_monthly_2000_llm_calls_and_per_package_cap() -> None:
    """Verify <=2,000 LLM calls/month and <=2 calls/package caps are enforced atomically."""
    service = AuditService()
    with _create_audit_session() as session:
        # Seed 999 packages using 1,998 LLM calls
        session.add_all(
            [
                UsageCostMeter(
                    month_key="2026-12",
                    task_id=f"CALL-{i:04d}",
                    llm_calls=2,
                    input_tokens=300,
                    output_tokens=100,
                )
                for i in range(999)
            ]
        )
        session.commit()

        db = _AsyncSessionAdapter(session)

        # 3 calls in a single package violates LLM_MAX_CALLS_PER_PACKAGE (2)
        with pytest.raises(QuotaExceeded, match="per-package LLM call cap exceeded"):
            await service.reserve_and_record_usage_atomic(
                db,  # type: ignore[arg-type]
                task_id="CALL-OVER-PKG",
                llm_calls=3,
                input_tokens=300,
                output_tokens=100,
                month_key="2026-12",
            )

        # 2 calls brings total to exactly 2,000 -> allowed
        status_2000 = await service.reserve_and_record_usage_atomic(
            db,  # type: ignore[arg-type]
            task_id="CALL-2000",
            llm_calls=2,
            input_tokens=300,
            output_tokens=100,
            month_key="2026-12",
        )
        assert status_2000.allowed is True
        assert status_2000.llm_calls_used == 2000

        # Exceeding 2,000 calls (even if packages < 1000 on another month) -> rejected
        session.add(
            UsageCostMeter(
                month_key="2027-01",
                task_id="BIG-CALL",
                llm_calls=1999,
                input_tokens=300,
                output_tokens=100,
            )
        )
        session.commit()
        with pytest.raises(QuotaExceeded, match="monthly LLM call cap exceeded"):
            await service.reserve_and_record_usage_atomic(
                db,  # type: ignore[arg-type]
                task_id="OVER-2000",
                llm_calls=2,
                input_tokens=300,
                output_tokens=100,
                month_key="2027-01",
            )


def test_ckpa98_p2_token_budget_6000_in_900_out_no_silent_truncation() -> None:
    """Verify <=6000 input (incl. instructions) and <=900 output without silent truncation."""
    service = AuditService()

    ok = service.validate_token_budget(
        input_tokens=5200,
        instruction_tokens=800,
        output_tokens=900,
    )
    assert ok.allowed is True
    assert ok.total_input_tokens == 6000
    assert ok.silent_truncation_permitted is False

    # 5200 + 801 = 6001 > 6000 -> must reject, never silently truncate
    with pytest.raises(QuotaExceeded, match="silent truncation is forbidden"):
        service.validate_token_budget(
            input_tokens=5200,
            instruction_tokens=801,
            output_tokens=100,
        )

    # 901 output > 900 -> must reject, never silently truncate
    with pytest.raises(QuotaExceeded, match="output token cap exceeded"):
        service.validate_token_budget(
            input_tokens=1000,
            instruction_tokens=200,
            output_tokens=901,
        )


def test_ckpa98_p2_atomic_lock_query_compiles_for_update_on_postgresql() -> None:
    """Verify UsageCostMeter lock query emits PostgreSQL SELECT ... FOR UPDATE."""
    stmt: Any = AuditService.build_monthly_lock_query("2026-11")
    compiled = str(stmt.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in compiled.upper()
