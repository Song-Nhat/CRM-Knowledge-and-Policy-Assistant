"""Spec 031 (T009 & T025): Worker fail-closed eval, env parsing, stale SQL, and Redis 40d TTL."""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from datetime import time as dt_time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from src.tasks import eval_task, import_task, index_task

REPO_ROOT = Path(__file__).resolve().parents[2]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
G1_CF_CSV = REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
EXPECTED_TTL_SECONDS = 40 * 86400  # 3_456_000 seconds


# ---------------------------------------------------------------------------
# FR-001, FR-003 / SC-001: eval_task zero-usable fail-closed & CF RBAC wiring
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_eval_task_end_to_end_fails_closed_when_dataset_is_100_percent_locked(
    tmp_path: Path,
) -> None:
    """100% [LOCKED] dataset in end_to_end mode must fail closed with ZERO_USABLE_CASES."""
    locked_csv = tmp_path / "all_locked.csv"
    with locked_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Task_ID",
                "Policy_Family",
                "Question_VN",
                "Governing_Date",
                "Matched_Scope",
                "Gold_Clause_IDs",
                "Gold_Version",
                "Gold_Critical_Field_IDs",
                "Expected_Behavior",
            ]
        )
        for idx in (1, 2):
            writer.writerow(
                [
                    f"TASK-LOCK-{idx:03d}",
                    "POL-001",
                    "[SEALED_TASK_HIDDEN_PER_GUARDRAIL_1]",
                    "[LOCKED]",
                    "[LOCKED]",
                    "[LOCKED]",
                    "[LOCKED]",
                    "[LOCKED]",
                    "[LOCKED]",
                ]
            )

    class _UnusedStubLLM:
        async def generate(self, request: Any) -> Any:
            raise AssertionError(f"LLM should not be called on 0 usable cases: {request}")

    result = await eval_task._run_evaluation_async(
        "RUN-LOCKED-ZERO",
        "val_40",
        dataset_path=str(locked_csv),
        corpus_path=str(G1_CORPUS_CSV),
        critical_fields_path=str(G1_CF_CSV),
        mode="end_to_end",
        llm_generator=_UnusedStubLLM(),
    )

    assert result["usable_cases"] == 0
    assert result["skipped_locked_cases"] == 2
    assert result["passed_thresholds"] is False
    failures = result["failed_criteria"]
    assert isinstance(failures, list)
    assert any("ZERO_USABLE_CASES" in str(msg) for msg in failures), (
        f"Expected ZERO_USABLE_CASES failure, got {failures!r}"
    )


@pytest.mark.asyncio
async def test_eval_task_end_to_end_excludes_cf015_for_reader_via_cf_audiences(
    tmp_path: Path,
) -> None:
    """Worker eval_task wires cf_audiences so reader queries never see CF-015 in prompt."""
    from src.modules.answer.schemas import AnswerCitation
    from src.modules.audit.evaluation.harness import load_corpus_passages_csv
    from src.shared.contracts import LLMGenerationRequest, LLMGenerationResult

    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}
    fixture = tmp_path / "reader_margin_probe.json"
    fixture.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "W-RBAC-01",
                        "category": "POL-001",
                        "question": (
                            "Sàn biên lợi nhuận gộp Gross Margin tối thiểu cấp Sales Manager "
                            "và mức chiết khấu tầm trung là bao nhiêu?"
                        ),
                        "governing_date": "2026-11-15",
                        "scope": (
                            "company:SN;branch:all;role:sales;customer_group:b2b;"
                            "product:industrial;transaction_scope:mid_tier_discount"
                        ),
                        "gold_passage_ids": ["PAS-005"],
                        "expected_behavior": "ANSWER",
                        "is_answerable": True,
                        "role": "reader",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    captured_envelopes: list[str] = []

    class _CapturingStubLLM:
        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            captured_envelopes.append(request.user_prompt_envelope)
            pids = re.findall(r'<passage\b[^>]*\bid="([^"]+)"', request.user_prompt_envelope)
            p = corpus[pids[0] if pids else "PAS-005"]
            quote = p.content[:50]
            return LLMGenerationResult(
                guidance_text=f"Theo {p.clause_ref}, mức chiết khấu 5% đến 15%.",
                verbatim_quotes=(quote,),
                citations=(
                    AnswerCitation(
                        document_id=p.document_id,
                        document_version_id=p.document_version_id,
                        passage_id=p.passage_id,
                        title=p.title,
                        page_number=p.page_number,
                        clause_ref=p.clause_ref,
                        quoted_text=quote,
                        evidence_url=p.source_ref,
                    ),
                ),
                input_tokens=80,
                output_tokens=30,
                llm_calls_used=1,
                model_name="stub-worker-rbac",
                prompt_version="stub-v1",
            )

    res = await eval_task._run_evaluation_async(
        "RUN-RBAC-CHECK",
        "val_40",
        dataset_path=str(fixture),
        corpus_path=str(G1_CORPUS_CSV),
        critical_fields_path=str(G1_CF_CSV),
        mode="end_to_end",
        llm_generator=_CapturingStubLLM(),
    )

    assert res["usable_cases"] == 1
    assert captured_envelopes, "Stub LLM should have been invoked"
    for envelope in captured_envelopes:
        assert "CF-015" not in envelope, "CF-015 must be filtered out for reader in eval_task"
        assert "CF-027" not in envelope
        assert "CF-035" not in envelope


# ---------------------------------------------------------------------------
# FR-010: Safe _env_int & _parse_hhmm parsing on empty/whitespace/malformed values
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw_value", ["", "   ", "bad", "12.5", "NaN"])
def test_worker_env_int_helpers_fall_back_safely_on_empty_or_malformed_values(
    monkeypatch: pytest.MonkeyPatch,
    raw_value: str,
) -> None:
    """Both import_task._env_int and index_task._env_int fall back safely without ValueError."""
    monkeypatch.setenv("IMPORT_MAX_ROWS_PER_BATCH", raw_value)
    monkeypatch.setenv("CACHE_WITHDRAWAL_MAX_SECONDS", raw_value)

    assert import_task._env_int("IMPORT_MAX_ROWS_PER_BATCH", 500) == 500
    assert index_task._env_int("CACHE_WITHDRAWAL_MAX_SECONDS", 300) == 300


def test_worker_env_int_parses_trimmed_valid_integers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMPORT_SNAPSHOT_STALENESS_HOURS", " 48 ")
    monkeypatch.setenv("EMBEDDING_BATCH_SIZE", " 32 ")

    assert import_task._env_int("IMPORT_SNAPSHOT_STALENESS_HOURS", 25) == 48
    assert index_task._env_int("EMBEDDING_BATCH_SIZE", 64) == 32


@pytest.mark.parametrize(
    "raw_hhmm",
    ["", "   ", "bad", "08", "25:00", "08:75", "08:xx", "08:00:00"],
)
def test_index_task_parse_hhmm_falls_back_safely_on_malformed_support_hours(
    monkeypatch: pytest.MonkeyPatch,
    raw_hhmm: str,
) -> None:
    """Empty, whitespace, or malformed HH:MM values fall back to default support hours."""
    assert index_task._parse_hhmm(raw_hhmm, (8, 0)) == dt_time(8, 0)
    assert index_task._parse_hhmm(raw_hhmm, (17, 0)) == dt_time(17, 0)

    monkeypatch.setenv("SUPPORT_HOURS_START", raw_hhmm)
    monkeypatch.setenv("SUPPORT_HOURS_END", raw_hhmm)
    assert index_task._within_vn_support_hours(datetime(2026, 12, 28, 10, 0, tzinfo=VN_TZ)) is True
    assert index_task._within_vn_support_hours(datetime(2026, 12, 28, 22, 0, tzinfo=VN_TZ)) is False


def test_index_task_parse_hhmm_accepts_valid_trimmed_hours() -> None:
    assert index_task._parse_hhmm(" 09 : 30 ", (8, 0)) == dt_time(9, 30)


# ---------------------------------------------------------------------------
# FR-006 / SC-004: _activate_scheduled_policies sets BOTH is_stale=true & status='stale'
# ---------------------------------------------------------------------------


class _FakeResult:
    def __init__(self, rows: list[dict[str, object]] | None = None, rowcount: int = 1) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> _FakeResult:
        return self

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows


@pytest.mark.asyncio
async def test_activate_scheduled_policies_updates_both_is_stale_and_stale_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Superseded and activated answer_packages UPDATE SQL set is_stale and status='stale'."""
    now_vn = datetime(2026, 12, 28, 9, 0, tzinfo=VN_TZ)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            assert tz == VN_TZ
            return now_vn

    executed_sql: list[tuple[str, dict[str, object]]] = []

    class _RecordingConnection:
        async def execute(
            self,
            statement: object,
            parameters: dict[str, object] | None = None,
        ) -> _FakeResult:
            sql = str(statement)
            params = dict(parameters or {})
            executed_sql.append((sql, params))
            if "SELECT pv.id, pv.document_version_id" in sql:
                return _FakeResult(
                    [
                        {
                            "id": "PVER-NEW",
                            "document_version_id": "DVER-NEW",
                            "policy_id": "POL-001",
                            "supersedes_version_id": "PVER-OLD",
                            "source_supersedes_version_id": "DVER-OLD",
                        }
                    ]
                )
            if "UPDATE policy_versions" in sql and "SET status = 'superseded'" in sql:
                return _FakeResult([{"id": "PVER-OLD", "document_version_id": "DVER-OLD"}])
            if "SELECT DISTINCT answer_package_id" in sql:
                return _FakeResult([{"answer_package_id": "ANS-MATCH-1"}])
            return _FakeResult()

    class _FakeEngine:
        def __init__(self, conn: _RecordingConnection) -> None:
            self._conn = conn

        async def __aenter__(self) -> _RecordingConnection:
            return self._conn

        async def __aexit__(self, *_args: object) -> None:
            return None

        def begin(self) -> _FakeEngine:
            return self

        async def dispose(self) -> None:
            return None

    monkeypatch.setattr(index_task, "datetime", _FrozenDateTime)
    monkeypatch.setattr(
        index_task, "create_async_engine", lambda _url: _FakeEngine(_RecordingConnection())
    )
    monkeypatch.setattr(index_task, "_bump_retrieval_cache_epoch", lambda: 1)

    res = await index_task._activate_scheduled_policies("postgresql+asyncpg://unit-test")
    assert res["activated_count"] == 1
    assert res["status"] == "completed"

    answer_updates = [
        (sql, params) for sql, params in executed_sql if "UPDATE answer_packages" in sql
    ]
    assert len(answer_updates) == 2, (
        f"Expected 2 UPDATE answer_packages statements (superseded + newly-activated), "
        f"got {len(answer_updates)}"
    )

    targeted_dvs = {str(params.get("document_version_id")) for _, params in answer_updates}
    assert targeted_dvs == {"DVER-OLD", "DVER-NEW"}

    for sql, params in answer_updates:
        normalized_sql = re.sub(r"\s+", " ", sql.lower())
        assert "is_stale = true" in normalized_sql, f"Missing is_stale = true in {sql!r}"
        assert "status = 'stale'" in normalized_sql, (
            f"Missing status = 'stale' for {params}: {sql!r}"
        )


# ---------------------------------------------------------------------------
# FR-013 / SC-006: withdraw_and_purge_cache & probe_ops06_uptime 40-day TTL
# ---------------------------------------------------------------------------


class _TtlAwareWorkerRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.set_ex: dict[str, int | None] = {}
        self.expired: dict[str, int] = {}
        self.sets: dict[str, set[str]] = {}
        self.hashes: dict[str, dict[str, int]] = {}
        self.closed = False

    def ping(self) -> bool:
        return True

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = value
        self.set_ex[key] = ex
        return True

    def expire(self, key: str, seconds: int) -> bool:
        self.expired[key] = seconds
        return True

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> int:
        deleted = 0
        for k in keys:
            if k in self.kv:
                del self.kv[k]
                deleted += 1
            if k in self.sets:
                del self.sets[k]
                deleted += 1
        return deleted

    def incr(self, key: str, amount: int = 1) -> int:
        val = int(self.kv.get(key, "0")) + amount
        self.kv[key] = str(val)
        return val

    def hincrby(self, key: str, field: str, amount: int) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount
        return bucket[field]

    def hget(self, key: str, field: str) -> str | None:
        bucket = self.hashes.get(key)
        if not bucket or field not in bucket:
            return None
        return str(bucket[field])

    def close(self) -> None:
        self.closed = True


class _MinimalWorkerRedis:
    """Minimal 2-arg Redis fake without ex= or expire() to verify zero TypeError fallback."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.hashes: dict[str, dict[str, int]] = {}
        self.closed = False

    def ping(self) -> bool:
        return True

    def set(self, key: str, value: str) -> bool:
        self.kv[key] = value
        return True

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> int:
        return 0

    def incr(self, key: str, amount: int = 1) -> int:
        val = int(self.kv.get(key, "0")) + amount
        self.kv[key] = str(val)
        return val

    def hincrby(self, key: str, field: str, amount: int) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount
        return bucket[field]

    def hget(self, key: str, field: str) -> str | None:
        bucket = self.hashes.get(key)
        if not bucket or field not in bucket:
            return None
        return str(bucket[field])

    def close(self) -> None:
        self.closed = True


def test_withdraw_and_purge_cache_sets_40_day_ttl_on_tombstones_and_supports_minimal_fake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """withdraw_and_purge_cache writes ex=3_456_000 on live Redis and handles 2-arg fakes."""
    ttl_fake = _TtlAwareWorkerRedis()
    monkeypatch.setattr(index_task.redis, "from_url", lambda *_a, **_kw: ttl_fake)

    res = index_task.withdraw_and_purge_cache("PV-W-1", "DV-W-1")
    assert res["fail_closed_enforced"] is True
    assert ttl_fake.set_ex["ckpa:withdrawn:pv:PV-W-1"] == EXPECTED_TTL_SECONDS
    assert ttl_fake.set_ex["ckpa:withdrawn:dv:DV-W-1"] == EXPECTED_TTL_SECONDS
    assert ttl_fake.closed is True

    minimal_fake = _MinimalWorkerRedis()
    monkeypatch.setattr(index_task.redis, "from_url", lambda *_a, **_kw: minimal_fake)
    res_min = index_task.withdraw_and_purge_cache("PV-W-2", "DV-W-2")
    assert res_min["fail_closed_enforced"] is True
    assert "ckpa:withdrawn:pv:PV-W-2" in minimal_fake.kv
    assert "ckpa:withdrawn:dv:DV-W-2" in minimal_fake.kv


def test_probe_ops06_uptime_sets_40_day_ttl_on_daily_uptime_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """probe_ops06_uptime calls expire(day_key, 3_456_000) during VN support hours."""
    in_window = datetime(2026, 12, 28, 10, 30, tzinfo=VN_TZ)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            return in_window

    class _FakeSyncConn:
        def execute(self, _stmt: object) -> None:
            return None

        def __enter__(self) -> _FakeSyncConn:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    class _FakeSyncEngine:
        def connect(self) -> _FakeSyncConn:
            return _FakeSyncConn()

        def dispose(self) -> None:
            return None

    ttl_fake = _TtlAwareWorkerRedis()
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://unit-test/ckpa")
    monkeypatch.setattr(index_task, "datetime", _FrozenDateTime)
    monkeypatch.setattr(index_task, "create_engine", lambda *_a, **_kw: _FakeSyncEngine())
    monkeypatch.setattr(index_task.redis, "from_url", lambda *_a, **_kw: ttl_fake)

    res = index_task.probe_ops06_uptime()
    assert res["within_support_window"] is True
    assert res["healthy"] is True
    assert ttl_fake.expired["ckpa:ops06:uptime:2026-12-28"] == EXPECTED_TTL_SECONDS
    assert ttl_fake.closed is True

    # Minimal fake without expire() must also succeed cleanly.
    minimal_fake = _MinimalWorkerRedis()
    monkeypatch.setattr(index_task.redis, "from_url", lambda *_a, **_kw: minimal_fake)
    res_min = index_task.probe_ops06_uptime()
    assert res_min["healthy"] is True
    assert minimal_fake.hashes["ckpa:ops06:uptime:2026-12-28"]["total"] == 1
