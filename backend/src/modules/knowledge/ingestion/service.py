"""UTF-8 CSV validators and DAT 08 quarantine enforcement for Base Scope imports."""

import asyncio
import csv
import hashlib
import inspect
import io
import logging
import re
import time
from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_gateway.local_onnx import evict_loaded_embedder_passages
from src.config import settings
from src.modules.knowledge.change_impact import ChangeImpactService
from src.modules.knowledge.ingestion.models import (
    ImportBatch,
    ImportManifest,
    ImportRecord,
    QuarantineRow,
)
from src.modules.knowledge.ingestion.schemas import (
    CsvValidationReport,
    QuarantineIssue,
    QuarantineItemResponse,
)
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.knowledge.retrieval.cache import get_shared_retrieval_cache
from src.modules.policy.models import (
    AuthorityEntry,
    CriticalField,
    Policy,
    PolicyLifecycleEvent,
    PolicyVersion,
)
from src.shared.callbacks import CallbackManager, PipelineStageEvent
from src.shared.contracts import IndexingDispatchPort
from src.shared.enums import (
    AuthorityTier,
    BatchType,
    ComparisonOperator,
    CriticalFieldType,
    PolicyFamily,
    PolicyLifecycleStatus,
    RecordAction,
    UserRole,
)
from src.shared.exceptions import (
    CorpusCeilingExceeded,
    IdempotencyKeyConflict,
    SourceConflict,
    StaleBatchRejected,
)
from src.shared.scope import parse_scope_6dim
from src.shared.text_utils import normalize_text_nfc

logger = logging.getLogger(__name__)
_NFC_NORMALIZED_COLUMNS: frozenset[str] = frozenset(
    {
        "title",
        "content",
        "clause_ref",
        "field_name",
        "unit",
        "time_limit",
        "exception_condition",
        "required_documents",
        "source_clause",
    }
)

PASSAGES_CSV_COLUMNS: tuple[str, ...] = (
    "passage_id",
    "document_id",
    "document_version_id",
    "title",
    "content",
    "source_ref",
    "page_number",
    "clause_ref",
    "language",
    "owner",
    "approver",
    "recorded_at",
    "published_at",
    "effective_from",
    "effective_to",
    "scope",
    "audience",
    "status",
    "supersedes",
    "has_essential_attachments",
    "record_action",
)

CRITICAL_FIELDS_CSV_COLUMNS: tuple[str, ...] = (
    "field_id",
    "policy_id",
    "policy_version_id",
    "document_version_id",
    "field_name",
    "field_type",
    "operator",
    "value",
    "unit",
    "currency",
    "approval_role",
    "time_limit",
    "exception_condition",
    "required_documents",
    "effective_from",
    "effective_to",
    "scope",
    "audience",
    "source_clause",
    "owner",
    "approver",
    "status",
    "record_action",
)

MANIFEST_CSV_COLUMNS: tuple[str, ...] = (
    "record_type",
    "record_id",
    "document_id",
    "version_id",
    "status",
    "source_ref",
    "source_uri",
    "source_uri_exists",
    "dat08_has_essential_attachments",
    "unicode_char_len",
    "sha256_checksum",
    "reverified_by",
    "reverified_at_vn",
)

_PASSAGE_REQUIRED = (
    "passage_id",
    "document_id",
    "document_version_id",
    "title",
    "content",
    "source_ref",
    "page_number",
    "clause_ref",
    "language",
    "owner",
    "recorded_at",
    "effective_from",
    "scope",
    "audience",
    "status",
    "has_essential_attachments",
    "record_action",
)
_CRITICAL_FIELD_REQUIRED = (
    "field_id",
    "policy_id",
    "policy_version_id",
    "document_version_id",
    "field_name",
    "field_type",
    "operator",
    "value",
    "approval_role",
    "effective_from",
    "scope",
    "audience",
    "source_clause",
    "owner",
    "approver",
    "status",
    "record_action",
)
_NUMERIC_TYPES = {
    CriticalFieldType.NUMBER.value,
    CriticalFieldType.CURRENCY.value,
    CriticalFieldType.DURATION.value,
}
_DATE_FIELDS = ("recorded_at", "published_at", "effective_from", "effective_to")
_REQUIRED_SCOPE_DIMS = ("company", "branch", "role", "product", "transaction_scope")
_CORE_DOC_TO_POLICY_ID: dict[str, str] = {
    "DOC-001": "POL-001",
    "DOC-002": "POL-002",
    "DOC-003": "POL-003",
}
_CORE_POLICY_TO_DOC_ID: dict[str, str] = {
    policy_id: doc_id for doc_id, policy_id in _CORE_DOC_TO_POLICY_ID.items()
}
_EMBEDDED_DOC_ID_RE = re.compile(r"^DOC-?(\d{3})(?:[-:_]|$)", re.IGNORECASE)
_SCOPE_MERGE_DIMS: tuple[str, ...] = (
    "company",
    "branch",
    "role",
    "customer_group",
    "product",
    "transaction_scope",
)
_SCOPE_COLLAPSE_ORDER: tuple[str, ...] = (
    "transaction_scope",
    "product",
    "customer_group",
    "role",
    "branch",
)


def _merge_passage_scopes_bounded(
    raw_scopes: Sequence[str], *, max_length: int = 500
) -> str:
    """Merge 6D scopes into canonical format, collapsing whole dims to 'all' if > max_length."""
    non_empty = [raw.strip() for raw in raw_scopes if raw and raw.strip()]
    if not non_empty:
        return "all"
    parsed = [parse_scope_6dim(raw) for raw in non_empty]
    dim_values: dict[str, str] = {}
    for key in _SCOPE_MERGE_DIMS:
        if any(key not in p or not p[key] for p in parsed):
            dim_values[key] = "all"
        else:
            merged_vals = sorted({val for p in parsed for val in p[key]})
            dim_values[key] = "|".join(merged_vals)
    merged = ";".join(f"{key}:{dim_values[key]}" for key in _SCOPE_MERGE_DIMS)
    if len(merged) > max_length:
        for collapse_key in _SCOPE_COLLAPSE_ORDER:
            if dim_values[collapse_key] != "all":
                dim_values[collapse_key] = "all"
                merged = ";".join(f"{key}:{dim_values[key]}" for key in _SCOPE_MERGE_DIMS)
                if len(merged) <= max_length:
                    break
    if len(merged) > max_length and dim_values["company"] != "all":
        dim_values["company"] = "all"
        merged = ";".join(f"{key}:{dim_values[key]}" for key in _SCOPE_MERGE_DIMS)
    if len(merged) > max_length:
        return "all"[:max_length]
    return merged


@dataclass(frozen=True)
class _ValidatedBatch:
    report: CsvValidationReport
    accepted_rows: tuple[tuple[int, dict[str, str | None]], ...] = ()
    quarantined_rows: tuple[tuple[int, dict[str, str | None], QuarantineIssue], ...] = ()


class IngestionService:
    """Validates, isolates, and stages Base Scope 2-CSV imports."""

    def __init__(
        self,
        *,
        indexing_dispatcher: IndexingDispatchPort | None = None,
        callback_manager: CallbackManager | None = None,
    ) -> None:
        self._change_impact = ChangeImpactService()
        self._indexing_dispatcher = indexing_dispatcher
        self._callback_manager = callback_manager

    def validate_csv_bytes(
        self,
        raw_bytes: bytes,
        *,
        source_type: str,
        batch_type: BatchType,
        expected_rows: int | None = None,
        manifest_bytes: bytes | None = None,
    ) -> CsvValidationReport:
        """Dry-run validate one UTF-8 CSV, optionally checking its SHA-256 manifest."""
        return self._validate_batch(
            raw_bytes,
            source_type=source_type,
            batch_type=batch_type,
            expected_rows=expected_rows,
            manifest_bytes=manifest_bytes,
        ).report

    async def import_csv_bytes(
        self,
        db: AsyncSession,
        raw_bytes: bytes,
        *,
        source_type: str,
        batch_type: BatchType,
        expected_rows: int | None,
        manifest_bytes: bytes,
        idempotency_key: str,
        submitted_by: str,
        batch_timestamp: datetime | None = None,
        enforce_corpus_ceiling: bool = False,
    ) -> CsvValidationReport:
        """Persist accepted rows, manifest counts, and quarantined raw rows as one batch."""
        validated = self._validate_batch(
            raw_bytes,
            source_type=source_type,
            batch_type=batch_type,
            expected_rows=expected_rows,
            manifest_bytes=manifest_bytes,
        )
        content_sha256 = hashlib.sha256(raw_bytes + b"\0" + manifest_bytes).hexdigest()
        existing = (
            await db.execute(
                select(ImportBatch).where(ImportBatch.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            manifest = await db.get(ImportManifest, existing.id)
            existing_digest = (
                manifest.summary_json.get("content_sha256") if manifest is not None else None
            )
            if existing_digest != content_sha256:
                raise IdempotencyKeyConflict(
                    "This idempotency_key already belongs to a different CSV/manifest pair."
                )
            return validated.report.model_copy(
                update={
                    "batch_id": existing.id,
                    "imported_rows": manifest.accepted_rows if manifest else 0,
                }
            )

        effective_batch_timestamp = self._normalize_timestamp(batch_timestamp)
        latest_batch = (
            await db.execute(
                select(ImportBatch)
                .where(
                    ImportBatch.source_type == source_type,
                    ImportBatch.status != "rejected",
                )
                .order_by(ImportBatch.batch_timestamp.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if latest_batch is not None:
            latest_utc = self._as_utc(latest_batch.batch_timestamp)
            if effective_batch_timestamp < latest_utc:
                raise StaleBatchRejected(
                    "Incoming batch_timestamp is older than the latest committed batch."
                )
        if enforce_corpus_ceiling and validated.accepted_rows:
            await self._check_corpus_ceiling(
                db,
                source_type=source_type,
                batch_type=batch_type,
                validated=validated,
            )
        batch_id = uuid4().hex
        indexed_doc_versions: set[str] = set()
        evicted_passage_ids: set[str] = set()
        applied_rows, changed_sources = await self._apply_authoritative_rows(
            db,
            source_type=source_type,
            batch_type=batch_type,
            batch_id=batch_id,
            batch_timestamp=effective_batch_timestamp,
            validated=validated,
            indexed_doc_versions_out=indexed_doc_versions,
            evicted_passage_ids_out=evicted_passage_ids,
            submitted_by=submitted_by,
        )
        for document_version_id, policy_version_id in changed_sources:
            await self._change_impact.record_impact(
                db,
                event_type="source_updated",
                source_type=f"ingestion_{source_type}",
                source_id=batch_id,
                document_version_id=document_version_id,
                policy_version_id=policy_version_id,
                actor_id=submitted_by,
                reason="An accepted authoritative record changed in this import batch.",
            )
        report = validated.report.model_copy(
            update={"batch_id": batch_id, "imported_rows": applied_rows}
        )
        batch = ImportBatch(
            id=batch_id,
            source_type=source_type,
            batch_type=batch_type.value,
            batch_timestamp=effective_batch_timestamp,
            idempotency_key=idempotency_key,
            submitted_by=submitted_by,
            status="completed" if report.rejected_rows == 0 else "rejected",
        )
        summary = {
            "content_sha256": content_sha256,
            "quarantine_issue_count": report.quarantined_rows,
            "reason_codes": sorted({issue.reason_code for issue in report.quarantine_issues}),
        }
        manifest = ImportManifest(
            batch_id=batch_id,
            expected_rows=report.expected_rows,
            received_rows=report.received_rows,
            accepted_rows=report.accepted_rows,
            rejected_rows=report.rejected_rows,
            quarantined_rows=report.quarantined_rows,
            summary_json=summary,
        )
        if report.rejected_rows == 0:
            await self._resolve_superseded_quarantine_rows(
                db,
                source_type=source_type,
                batch_type=batch_type,
                batch_id=batch_id,
                accepted_ids={
                    self._record_id(row, source_type) for _, row in validated.accepted_rows
                },
                quarantined_ids={
                    issue.record_id
                    for _, _, issue in validated.quarantined_rows
                    if issue.record_id
                },
            )
        db.add(batch)
        db.add(manifest)
        db.add_all(
            [
                ImportRecord(
                    batch_id=batch_id,
                    source_type=source_type,
                    record_id=self._record_id(row, source_type),
                    row_number=row_number,
                    raw_payload=self._json_payload(row),
                )
                for row_number, row in validated.accepted_rows
            ]
        )
        db.add_all(
            [
                QuarantineRow(
                    batch_id=batch_id,
                    row_number=row_number,
                    record_id=issue.record_id,
                    reason_code=issue.reason_code,
                    reason_detail=issue.reason_detail,
                    raw_payload=self._json_payload(row),
                )
                for row_number, row, issue in validated.quarantined_rows
            ]
        )
        await db.commit()
        await asyncio.to_thread(get_shared_retrieval_cache().invalidate_all)
        if evicted_passage_ids:
            evict_loaded_embedder_passages(evicted_passage_ids)
        self._dispatch_delta_indexing(
            source_type=source_type,
            changed_sources=changed_sources,
            batch_id=batch_id,
            applied_rows=applied_rows,
            quarantined_rows=report.quarantined_rows,
            indexed_document_version_ids=indexed_doc_versions,
        )
        return report

    def _dispatch_delta_indexing(
        self,
        *,
        source_type: str,
        changed_sources: Iterable[tuple[str | None, str | None]],
        batch_id: str,
        applied_rows: int,
        quarantined_rows: int,
        indexed_document_version_ids: Iterable[str] = (),
    ) -> int:
        """Best-effort enqueue semantic delta indexing for changed passage document versions."""
        t0 = time.perf_counter()
        dispatched = 0
        doc_version_ids = (
            list(
                dict.fromkeys(
                    dv_id
                    for dv_id in (
                        *(dv_id for dv_id, _ in changed_sources),
                        *indexed_document_version_ids,
                    )
                    if dv_id and dv_id.strip()
                )
            )
            if source_type == "passages"
            else []
        )
        if (
            doc_version_ids
            and settings.INGESTION_AUTO_INDEX_ENABLED
            and self._indexing_dispatcher is not None
        ):
            try:
                dispatched = int(
                    self._indexing_dispatcher.enqueue_document_versions(doc_version_ids)
                )
            except Exception as exc:
                logger.warning(
                    "ingestion_delta_index_dispatch_failed batch_id=%s error=%s",
                    batch_id,
                    exc,
                )
        if self._callback_manager is not None:
            self._callback_manager.emit(
                PipelineStageEvent(
                    event_type="on_ingest_complete",
                    stage="ingestion",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    outcome="ok",
                    metadata={
                        "batch_id": batch_id,
                        "source_type": source_type,
                        "applied_rows": applied_rows,
                        "quarantined_rows": quarantined_rows,
                        "indexed_versions_dispatched": dispatched,
                    },
                )
            )
        return dispatched

    async def process_staged_batch(
        self,
        db: AsyncSession,
        batch_id: str,
        *,
        max_rows: int | None = None,
        expected_source_type: str | None = None,
        expected_batch_type: str | None = None,
    ) -> dict[str, object]:
        """Apply one previously validated batch atomically from its durable staged rows."""
        batch = (
            await db.execute(
                select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()
            )
        ).scalar_one_or_none()
        if batch is None:
            return {
                "batch_id": batch_id,
                "status": "not_found",
                "processed_rows": 0,
                "quarantined_rows": 0,
            }

        manifest = await db.get(ImportManifest, batch_id)
        if batch.status == "completed":
            return {
                "batch_id": batch_id,
                "source_type": batch.source_type,
                "batch_type": batch.batch_type,
                "status": "already_completed",
                "processed_rows": manifest.accepted_rows if manifest is not None else 0,
                "quarantined_rows": manifest.quarantined_rows if manifest is not None else 0,
            }
        if batch.status == "rejected":
            return {
                "batch_id": batch_id,
                "source_type": batch.source_type,
                "batch_type": batch.batch_type,
                "status": "already_rejected",
                "processed_rows": 0,
                "quarantined_rows": manifest.quarantined_rows if manifest is not None else 0,
            }
        if batch.status != "validated":
            return {
                "batch_id": batch_id,
                "source_type": batch.source_type,
                "batch_type": batch.batch_type,
                "status": "not_ready",
                "processed_rows": 0,
                "quarantined_rows": manifest.quarantined_rows if manifest is not None else 0,
            }
        if expected_source_type is not None and batch.source_type != expected_source_type:
            raise ValueError(
                f"Import batch {batch_id} source_type is {batch.source_type!r}, "
                f"not {expected_source_type!r}."
            )
        if expected_batch_type is not None and batch.batch_type != expected_batch_type:
            raise ValueError(
                f"Import batch {batch_id} batch_type is {batch.batch_type!r}, "
                f"not {expected_batch_type!r}."
            )
        if manifest is None:
            raise ValueError(f"Validated import batch {batch_id} has no manifest.")
        if batch.source_type not in {"passages", "critical_fields"}:
            raise ValueError(f"Unsupported staged import source_type: {batch.source_type}.")

        accepted_records = (
            await db.execute(
                select(ImportRecord)
                .where(ImportRecord.batch_id == batch_id)
                .order_by(ImportRecord.row_number)
            )
        ).scalars().all()
        quarantined_records = (
            await db.execute(
                select(QuarantineRow)
                .where(QuarantineRow.batch_id == batch_id)
                .order_by(QuarantineRow.row_number)
            )
        ).scalars().all()
        quarantined_count = len(quarantined_records)
        if (
            manifest.accepted_rows != len(accepted_records)
            or manifest.quarantined_rows != quarantined_count
            or manifest.expected_rows != manifest.received_rows
            or manifest.received_rows
            != len(accepted_records) + quarantined_count + manifest.rejected_rows
        ):
            raise ValueError(f"Import batch {batch_id} does not reconcile with its manifest.")
        if manifest.rejected_rows:
            batch.status = "rejected"
            return {
                "batch_id": batch_id,
                "source_type": batch.source_type,
                "batch_type": batch.batch_type,
                "status": "rejected",
                "processed_rows": 0,
                "quarantined_rows": quarantined_count,
            }

        row_cap = (
            max_rows
            if max_rows is not None
            else settings.IMPORT_MAX_ROWS_PER_BATCH
        )
        if row_cap < 1:
            raise ValueError("max_rows must be greater than zero.")
        if manifest.received_rows > row_cap:
            batch.status = "rejected"
            return {
                "batch_id": batch_id,
                "source_type": batch.source_type,
                "batch_type": batch.batch_type,
                "status": "rejected_cap_exceeded",
                "processed_rows": 0,
                "quarantined_rows": quarantined_count,
            }

        newer_batch = (
            await db.execute(
                select(ImportBatch.id)
                .where(
                    ImportBatch.source_type == batch.source_type,
                    ImportBatch.status == "completed",
                    ImportBatch.batch_timestamp > batch.batch_timestamp,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if newer_batch is not None:
            batch.status = "rejected"
            return {
                "batch_id": batch_id,
                "source_type": batch.source_type,
                "batch_type": batch.batch_type,
                "status": "rejected_stale",
                "processed_rows": 0,
                "quarantined_rows": quarantined_count,
            }

        try:
            batch_type = BatchType(batch.batch_type)
        except ValueError as exc:
            raise ValueError(f"Unsupported staged import batch_type: {batch.batch_type}.") from exc

        accepted_rows = tuple(
            (
                record.row_number,
                {
                    str(key): value if value is None or isinstance(value, str) else str(value)
                    for key, value in record.raw_payload.items()
                },
            )
            for record in accepted_records
        )
        quarantined_rows = tuple(
            (
                record.row_number,
                {
                    str(key): value if value is None or isinstance(value, str) else str(value)
                    for key, value in record.raw_payload.items()
                },
                QuarantineIssue(
                    row_number=record.row_number,
                    record_id=record.record_id,
                    reason_code=record.reason_code,
                    reason_detail=record.reason_detail,
                ),
            )
            for record in quarantined_records
        )
        report = CsvValidationReport(
            batch_type=batch_type,
            source_type=batch.source_type,
            expected_rows=manifest.expected_rows,
            received_rows=manifest.received_rows,
            accepted_rows=manifest.accepted_rows,
            rejected_rows=manifest.rejected_rows,
            quarantined_rows=manifest.quarantined_rows,
            quarantine_issues=[issue for _, _, issue in quarantined_rows],
            batch_id=batch_id,
        )
        validated = _ValidatedBatch(
            report=report,
            accepted_rows=accepted_rows,
            quarantined_rows=quarantined_rows,
        )
        if accepted_rows:
            try:
                await self._check_corpus_ceiling(
                    db,
                    source_type=batch.source_type,
                    batch_type=batch_type,
                    validated=validated,
                )
            except CorpusCeilingExceeded as exc:
                batch.status = "rejected"
                return {
                    "batch_id": batch_id,
                    "source_type": batch.source_type,
                    "batch_type": batch.batch_type,
                    "status": "rejected_corpus_ceiling",
                    "processed_rows": 0,
                    "quarantined_rows": quarantined_count,
                    "rejection_reason": str(exc),
                }

        evicted_passage_ids: set[str] = set()
        applied_rows, changed_sources = await self._apply_authoritative_rows(
            db,
            source_type=batch.source_type,
            batch_type=batch_type,
            batch_id=batch_id,
            batch_timestamp=self._as_utc(batch.batch_timestamp),
            validated=validated,
            evicted_passage_ids_out=evicted_passage_ids,
            submitted_by=batch.submitted_by,
        )
        for document_version_id, policy_version_id in changed_sources:
            await self._change_impact.record_impact(
                db,
                event_type="source_updated",
                source_type=f"ingestion_{batch.source_type}",
                source_id=batch_id,
                document_version_id=document_version_id,
                policy_version_id=policy_version_id,
                actor_id=batch.submitted_by,
                reason="An accepted authoritative record changed in this import batch.",
            )
        await self._resolve_superseded_quarantine_rows(
            db,
            source_type=batch.source_type,
            batch_type=batch_type,
            batch_id=batch_id,
            accepted_ids={
                self._record_id(row, batch.source_type) for _, row in validated.accepted_rows
            },
            quarantined_ids={
                issue.record_id
                for _, _, issue in validated.quarantined_rows
                if issue.record_id
            },
        )
        batch.status = "completed"
        if evicted_passage_ids:
            evict_loaded_embedder_passages(evicted_passage_ids)
        return {
            "batch_id": batch_id,
            "source_type": batch.source_type,
            "batch_type": batch.batch_type,
            "status": "completed",
            "processed_rows": applied_rows,
            "quarantined_rows": quarantined_count,
        }

    def _validate_batch(
        self,
        raw_bytes: bytes,
        *,
        source_type: str,
        batch_type: BatchType,
        expected_rows: int | None,
        manifest_bytes: bytes | None,
    ) -> _ValidatedBatch:
        if source_type not in {"passages", "critical_fields"}:
            raise ValueError(f"Unsupported source_type: {source_type}")
        expected_columns = (
            PASSAGES_CSV_COLUMNS if source_type == "passages" else CRITICAL_FIELDS_CSV_COLUMNS
        )
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            return self._batch_failure(
                batch_type,
                source_type,
                expected_rows if expected_rows is not None else 0,
                "INVALID_UTF8_ENCODING",
                "The uploaded CSV is not valid UTF-8 or UTF-8-SIG.",
            )

        try:
            reader = csv.DictReader(io.StringIO(text), strict=True)
            actual_columns = tuple(reader.fieldnames or ())
            rows = list(reader)
        except csv.Error as exc:
            return self._batch_failure(
                batch_type,
                source_type,
                expected_rows if expected_rows is not None else 0,
                "MALFORMED_CSV",
                str(exc),
            )
        if actual_columns != expected_columns:
            return self._batch_failure(
                batch_type,
                source_type,
                expected_rows if expected_rows is not None else 0,
                "SCHEMA_HEADER_MISMATCH",
                f"Header mismatch for {source_type}: expected {len(expected_columns)} columns, "
                f"got {len(actual_columns)}.",
            )

        received = len(rows)
        expected = received if expected_rows is None else expected_rows
        if received > settings.IMPORT_MAX_ROWS_PER_BATCH:
            issue = QuarantineIssue(
                row_number=0,
                reason_code="BATCH_LIMIT_EXCEEDED",
                reason_detail=(
                    f"Received {received} rows exceeding limit "
                    f"{settings.IMPORT_MAX_ROWS_PER_BATCH}."
                ),
            )
            return _ValidatedBatch(
                CsvValidationReport(
                    batch_type=batch_type,
                    source_type=source_type,
                    expected_rows=expected,
                    received_rows=received,
                    accepted_rows=0,
                    rejected_rows=received,
                    quarantined_rows=0,
                    quarantine_issues=[issue],
                )
            )

        checksums: dict[str, str] | None = None
        if manifest_bytes is not None:
            checksums, manifest_error = self._parse_checksums(manifest_bytes, source_type)
            if manifest_error is not None:
                return _ValidatedBatch(
                    CsvValidationReport(
                        batch_type=batch_type,
                        source_type=source_type,
                        expected_rows=expected,
                        received_rows=received,
                        accepted_rows=0,
                        rejected_rows=received or 1,
                        quarantined_rows=0,
                        quarantine_issues=[manifest_error],
                    )
                )

        accepted_rows: list[tuple[int, dict[str, str | None]]] = []
        quarantined_rows: list[tuple[int, dict[str, str | None], QuarantineIssue]] = []
        seen_ids: set[str] = set()
        for row_number, raw_row in enumerate(rows, start=2):
            row = self._normalize_row(raw_row)
            record_id = self._record_id(row, source_type)
            reason: tuple[str, str, str | None] | None = None
            if None in raw_row:
                reason = (
                    "CSV_ROW_COLUMN_COUNT_MISMATCH",
                    "CSV row has more values than the declared header.",
                    record_id,
                )
            elif record_id and record_id in seen_ids:
                reason = (
                    "DUPLICATE_RECORD_ID",
                    f"Duplicate {self._id_column(source_type)} {record_id} in this batch.",
                    record_id,
                )
            else:
                if record_id:
                    seen_ids.add(record_id)
                reason = self._validate_row(row, source_type=source_type)
                if reason is None and checksums is not None:
                    expected_hash = checksums.get(record_id or "")
                    if expected_hash is None:
                        reason = (
                            "CHECKSUM_MISSING",
                            "No matching SHA-256 checksum was provided in the manifest.",
                            record_id,
                        )
                    elif (
                        self._row_checksum(row, source_type).casefold() != expected_hash.casefold()
                    ):
                        reason = (
                            "CHECKSUM_MISMATCH",
                            "CSV row content does not match the manifest SHA-256 checksum.",
                            record_id,
                        )
            if reason is None:
                accepted_rows.append((row_number, row))
            else:
                code, detail, issue_record_id = reason
                quarantined_rows.append(
                    (
                        row_number,
                        row,
                        QuarantineIssue(
                            row_number=row_number,
                            record_id=issue_record_id,
                            reason_code=code,
                            reason_detail=detail,
                        ),
                    )
                )

        quarantined_issues = [entry[2] for entry in quarantined_rows]
        if expected != received:
            mismatch = QuarantineIssue(
                row_number=0,
                reason_code="EXPECTED_ROW_COUNT_MISMATCH",
                reason_detail=f"Expected {expected} rows, received {received}.",
            )
            return _ValidatedBatch(
                CsvValidationReport(
                    batch_type=batch_type,
                    source_type=source_type,
                    expected_rows=expected,
                    received_rows=received,
                    accepted_rows=0,
                    rejected_rows=received or 1,
                    quarantined_rows=0,
                    quarantine_issues=[mismatch],
                )
            )

        return _ValidatedBatch(
            CsvValidationReport(
                batch_type=batch_type,
                source_type=source_type,
                expected_rows=expected,
                received_rows=received,
                accepted_rows=len(accepted_rows),
                rejected_rows=0,
                quarantined_rows=len(quarantined_rows),
                quarantine_issues=quarantined_issues,
            ),
            tuple(accepted_rows),
            tuple(quarantined_rows),
        )

    def _batch_failure(
        self,
        batch_type: BatchType,
        source_type: str,
        expected_rows: int,
        reason_code: str,
        detail: str,
    ) -> _ValidatedBatch:
        return _ValidatedBatch(
            CsvValidationReport(
                batch_type=batch_type,
                source_type=source_type,
                expected_rows=expected_rows,
                received_rows=0,
                accepted_rows=0,
                rejected_rows=1,
                quarantined_rows=0,
                quarantine_issues=[
                    QuarantineIssue(
                        row_number=1,
                        reason_code=reason_code,
                        reason_detail=detail,
                    )
                ],
            )
        )

    def _parse_checksums(
        self, raw_bytes: bytes, source_type: str
    ) -> tuple[dict[str, str] | None, QuarantineIssue | None]:
        try:
            text = raw_bytes.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text), strict=True)
            if tuple(reader.fieldnames or ()) != MANIFEST_CSV_COLUMNS:
                return None, QuarantineIssue(
                    row_number=1,
                    reason_code="CHECKSUM_MANIFEST_SCHEMA_MISMATCH",
                    reason_detail="Checksum manifest header does not match the G1 manifest schema.",
                )
            record_type = "passage" if source_type == "passages" else "critical_field"
            checksums: dict[str, str] = {}
            for entry in reader:
                record_id = (entry.get("record_id") or "").strip()
                checksum = (entry.get("sha256_checksum") or "").strip()
                if entry.get("record_type") != record_type or not record_id or not checksum:
                    continue
                if record_id in checksums:
                    return None, QuarantineIssue(
                        row_number=0,
                        record_id=record_id,
                        reason_code="DUPLICATE_CHECKSUM_ENTRY",
                        reason_detail=(
                            f"Manifest contains duplicate checksum entry for {record_id}."
                        ),
                    )
                checksums[record_id] = checksum
            return checksums, None
        except (UnicodeDecodeError, csv.Error) as exc:
            return None, QuarantineIssue(
                row_number=1,
                reason_code="INVALID_CHECKSUM_MANIFEST",
                reason_detail=f"Checksum manifest could not be parsed: {exc}",
            )

    def _validate_row(
        self, row: dict[str, str | None], *, source_type: str
    ) -> tuple[str, str, str | None] | None:
        id_column = self._id_column(source_type)
        record_id = (row.get(id_column) or "").strip() or None
        required_fields = (
            _PASSAGE_REQUIRED if source_type == "passages" else _CRITICAL_FIELD_REQUIRED
        )
        missing = [field for field in required_fields if not (row.get(field) or "").strip()]
        if missing:
            return (
                "MISSING_REQUIRED_FIELD",
                f"Required field(s) are empty: {', '.join(missing)}.",
                record_id,
            )

        action = (row.get("record_action") or "").strip().lower()
        if action not in {item.value for item in RecordAction}:
            return (
                "INVALID_RECORD_ACTION",
                "record_action must be upsert or tombstone.",
                record_id,
            )

        status = (row.get("status") or "").strip()
        if status not in {
            item.value
            for item in PolicyLifecycleStatus
            if item
            not in {PolicyLifecycleStatus.FEEDBACK_CANDIDATE, PolicyLifecycleStatus.QUARANTINED}
        }:
            return ("INVALID_STATUS", f"Unsupported lifecycle status: {status}.", record_id)

        if source_type == "passages":
            content = row.get("content") or ""
            if len(content) > settings.PASSAGE_MAX_CHARS:
                return (
                    "PASSAGE_TOO_LONG",
                    f"Content length {len(content)} exceeds "
                    f"{settings.PASSAGE_MAX_CHARS} Unicode chars.",
                    record_id,
                )
            if (row.get("language") or "").strip() not in {"vi", "en"}:
                return ("INVALID_LANGUAGE", "language must be vi or en.", record_id)
            page_number = row.get("page_number") or ""
            if not page_number.isdecimal() or int(page_number) < 1:
                return ("INVALID_PAGE_NUMBER", "page_number must be an integer >= 1.", record_id)
            attachments = (row.get("has_essential_attachments") or "").strip().lower()
            if attachments not in {"true", "false"}:
                return (
                    "INVALID_BOOLEAN",
                    "has_essential_attachments must be true or false.",
                    record_id,
                )
            if attachments != "true":
                return (
                    "MISSING_ESSENTIAL_ATTACHMENTS",
                    "DAT 08 Quarantine: missing essential table, diagram, or footnote.",
                    record_id,
                )
        else:
            field_type = (row.get("field_type") or "").strip()
            if field_type not in {item.value for item in CriticalFieldType}:
                return ("INVALID_FIELD_TYPE", f"Unsupported field_type: {field_type}.", record_id)
            operator = (row.get("operator") or "").strip()
            if operator not in {item.value for item in ComparisonOperator}:
                return ("INVALID_OPERATOR", f"Unsupported operator: {operator}.", record_id)
            if (
                field_type == CriticalFieldType.CURRENCY.value
                and not (row.get("currency") or "").strip()
            ):
                return (
                    "MISSING_CURRENCY_UNIT",
                    "Currency fields require an explicit currency code.",
                    record_id,
                )
            if field_type in _NUMERIC_TYPES:
                if not (row.get("unit") or "").strip():
                    return (
                        "MISSING_REQUIRED_UNIT",
                        "Numeric fields require an explicit unit.",
                        record_id,
                    )
                value = (row.get("value") or "").strip()
                try:
                    if operator == ComparisonOperator.BETWEEN.value:
                        bounds = [part.strip() for part in value.split(";")]
                        if len(bounds) != 2 or any(not part for part in bounds):
                            raise ValueError("between requires two semicolon-separated numbers")
                        for bound in bounds:
                            parsed_bound = Decimal(bound)
                            if not parsed_bound.is_finite():
                                raise ValueError("numeric bounds must be finite")
                    elif operator not in {
                        ComparisonOperator.IN.value,
                        ComparisonOperator.REQUIRED.value,
                    }:
                        parsed_value = Decimal(value)
                        if not parsed_value.is_finite():
                            raise ValueError("numeric values must be finite")
                except (InvalidOperation, ValueError):
                    return (
                        "INVALID_NUMERIC_VALUE",
                        f"Invalid numeric value for {field_type}/{operator}: {value}.",
                        record_id,
                    )

        for field in _DATE_FIELDS:
            value = (row.get(field) or "").strip()
            if value and not self._is_timezone_datetime(value):
                return (
                    "INVALID_TIMESTAMP",
                    f"{field} must be an ISO-8601 datetime with timezone.",
                    record_id,
                )
        if not self._has_required_scope_dimensions(row.get("scope") or ""):
            return (
                "INVALID_SCOPE",
                "scope must include company, branch, role, customer_group/customer_category, "
                "product, and transaction_scope.",
                record_id,
            )
        allowed_roles = {role.value for role in UserRole}
        audience = (row.get("audience") or "").split(",")
        if any(role.strip() not in allowed_roles for role in audience):
            return (
                "INVALID_AUDIENCE_ROLE",
                "audience contains an unsupported user role.",
                record_id,
            )
        return None

    @staticmethod
    def _has_required_scope_dimensions(scope: str) -> bool:
        dimensions: dict[str, str] = {}
        for pair in scope.split(";"):
            key, separator, value = pair.partition(":")
            if separator and value.strip():
                dimensions[key.strip()] = value.strip()
        return all(dimension in dimensions for dimension in _REQUIRED_SCOPE_DIMS) and (
            "customer_group" in dimensions or "customer_category" in dimensions
        )

    @staticmethod
    def _is_timezone_datetime(value: str) -> bool:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return False
        return parsed.tzinfo is not None and parsed.utcoffset() is not None

    @staticmethod
    def _row_checksum(row: dict[str, str | None], source_type: str) -> str:
        parts: tuple[str | None, ...]
        if source_type == "passages":
            parts = (
                row.get("passage_id"),
                row.get("document_id"),
                row.get("document_version_id"),
                row.get("clause_ref"),
                row.get("content"),
                row.get("scope"),
                row.get("status"),
            )
        else:
            parts = (
                row.get("field_id"),
                row.get("policy_id"),
                row.get("policy_version_id"),
                row.get("field_type"),
                row.get("operator"),
                row.get("value"),
                row.get("unit"),
                row.get("currency"),
                row.get("approval_role"),
                row.get("status"),
            )
        canonical = "|".join(part or "" for part in parts)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _normalize_row(row: dict[str | None, str | None]) -> dict[str, str | None]:
        normalized: dict[str, str | None] = {}
        for key, value in row.items():
            if key is None:
                continue
            if value is not None and key in _NFC_NORMALIZED_COLUMNS:
                normalized[key] = normalize_text_nfc(value)
            else:
                normalized[key] = value
        if None in row:
            normalized["_extra_columns"] = "|".join(value or "" for value in row[None] or [])
        return normalized

    @staticmethod
    def _id_column(source_type: str) -> str:
        return "passage_id" if source_type == "passages" else "field_id"

    def _record_id(self, row: dict[str, str | None], source_type: str) -> str:
        return (row.get(self._id_column(source_type)) or "").strip()

    @staticmethod
    def _json_payload(row: dict[str, str | None]) -> dict[str, object]:
        return {key: value for key, value in row.items()}

    async def _check_corpus_ceiling(
        self,
        db: AsyncSession,
        *,
        source_type: str,
        batch_type: BatchType,
        validated: _ValidatedBatch,
    ) -> None:
        """Reject imports that would exceed Base Scope document/passage/field ceilings."""
        quarantined_ids = {
            issue.record_id for _, _, issue in validated.quarantined_rows if issue.record_id
        }
        present_ids = {
            self._record_id(row, source_type) for _, row in validated.accepted_rows
        } | quarantined_ids

        if source_type == "passages":
            rows = (
                await db.execute(
                    select(Passage.id, Passage.document_id).where(Passage.is_tombstoned.is_(False))
                )
            ).all()
            active_passages: dict[str, str] = {pid: doc_id for pid, doc_id in rows}
            if batch_type == BatchType.FULL_SNAPSHOT:
                active_passages = {
                    pid: doc_id for pid, doc_id in active_passages.items() if pid in present_ids
                }
            for _, row in validated.accepted_rows:
                pid = self._record_id(row, "passages")
                action = (row.get("record_action") or "").strip().lower()
                if action in {RecordAction.TOMBSTONE.value, RecordAction.DELETE.value}:
                    active_passages.pop(pid, None)
                else:
                    active_passages[pid] = row.get("document_id") or ""
            if len(active_passages) > settings.CORPUS_MAX_PASSAGES:
                raise CorpusCeilingExceeded(
                    f"Post-import active passages ({len(active_passages)}) exceeds Base Scope "
                    f"ceiling ({settings.CORPUS_MAX_PASSAGES})."
                )
            active_docs = {doc_id for doc_id in active_passages.values() if doc_id}
            if len(active_docs) > settings.CORPUS_MAX_DOCUMENTS:
                raise CorpusCeilingExceeded(
                    f"Post-import active documents ({len(active_docs)}) exceeds Base Scope "
                    f"ceiling ({settings.CORPUS_MAX_DOCUMENTS})."
                )
        else:
            existing_ids = (
                await db.execute(
                    select(CriticalField.id).where(CriticalField.is_tombstoned.is_(False))
                )
            ).scalars().all()
            active_fields: set[str] = set(existing_ids)
            if batch_type == BatchType.FULL_SNAPSHOT:
                active_fields &= present_ids
            for _, row in validated.accepted_rows:
                fid = self._record_id(row, "critical_fields")
                action = (row.get("record_action") or "").strip().lower()
                if action in {RecordAction.TOMBSTONE.value, RecordAction.DELETE.value}:
                    active_fields.discard(fid)
                else:
                    active_fields.add(fid)
            if len(active_fields) > settings.CORPUS_MAX_CRITICAL_FIELDS:
                raise CorpusCeilingExceeded(
                    f"Post-import active critical fields ({len(active_fields)}) exceeds Base Scope "
                    f"ceiling ({settings.CORPUS_MAX_CRITICAL_FIELDS})."
                )

    @staticmethod
    async def _execute_optional_query(db: AsyncSession, stmt: Any) -> Any | None:
        """Execute a query against an optional table safely inside a PG SAVEPOINT."""
        begin_nested = getattr(db, "begin_nested", None)
        try:
            if callable(begin_nested) and not inspect.iscoroutinefunction(begin_nested):
                async with begin_nested():
                    return await db.execute(stmt)
            return await db.execute(stmt)
        except (OperationalError, ProgrammingError) as exc:
            message = str(exc).lower()
            if "no such table" in message or "does not exist" in message:
                return None
            raise

    async def _resolve_superseded_quarantine_rows(
        self,
        db: AsyncSession,
        *,
        source_type: str,
        batch_type: BatchType,
        batch_id: str,
        accepted_ids: set[str],
        quarantined_ids: set[str],
    ) -> None:
        """Mark prior unresolved QuarantineRows superseded by a successful newer batch."""
        covered_ids = accepted_ids | quarantined_ids
        if not covered_ids:
            return
        q_stmt = (
            select(QuarantineRow)
            .join(ImportBatch, QuarantineRow.batch_id == ImportBatch.id)
            .where(
                ImportBatch.source_type == source_type,
                QuarantineRow.resolved.is_(False),
                QuarantineRow.batch_id != batch_id,
            )
        )
        if batch_type != BatchType.FULL_SNAPSHOT:
            q_stmt = q_stmt.where(QuarantineRow.record_id.in_(covered_ids))
        q_res = await self._execute_optional_query(db, q_stmt)
        prior_quarantined = (
            q_res.scalars().all() if q_res is not None and hasattr(q_res, "scalars") else ()
        )
        for qrow in prior_quarantined:
            qrow.resolved = True

    async def _apply_authoritative_rows(
        self,
        db: AsyncSession,
        *,
        source_type: str,
        batch_type: BatchType,
        batch_id: str,
        batch_timestamp: datetime,
        validated: _ValidatedBatch,
        indexed_doc_versions_out: set[str] | None = None,
        evicted_passage_ids_out: set[str] | None = None,
        submitted_by: str = "csv_import",
    ) -> tuple[int, set[tuple[str, str | None]]]:
        """Apply accepted rows, preserve quarantined LKG, and reconcile full-snapshot omissions."""
        quarantined_ids = {
            issue.record_id for _, _, issue in validated.quarantined_rows if issue.record_id
        }
        applied = 0
        changed_sources: set[tuple[str, str | None]] = set()
        local_evicted_passage_ids: set[str] = set()
        touched_passage_dv_ids: set[str] = set()
        known_document_versions: dict[str, DocumentVersion] = {}
        known_documents: dict[str, Document] = {}
        known_passage_versions: dict[str, str] = {}
        if source_type == "critical_fields":
            known_document_versions = {
                version.id: version
                for version in (
                    await db.execute(select(DocumentVersion))
                ).scalars().all()
            }
            if known_document_versions:
                known_documents = {
                    doc.id: doc
                    for doc in (await db.execute(select(Document))).scalars().all()
                }
            if len(known_document_versions) > 1:
                passage_res = await self._execute_optional_query(
                    db, select(Passage.id, Passage.document_version_id)
                )
                if passage_res is not None:
                    known_passage_versions = {
                        passage_id.upper(): doc_ver_id
                        for passage_id, doc_ver_id in passage_res.all()
                    }
        # Batch-prefetch existing authoritative rows and parent IDs to avoid N+1 round-trips.
        record_ids = {self._record_id(row, source_type) for _, row in validated.accepted_rows}
        existing_by_id: dict[str, Passage | CriticalField] = {}
        if record_ids:
            if source_type == "passages":
                prefetched_passages = (
                    await db.execute(select(Passage).where(Passage.id.in_(record_ids)))
                ).scalars().all()
                existing_by_id = {obj.id: obj for obj in prefetched_passages}
            else:
                prefetched_fields = (
                    await db.execute(select(CriticalField).where(CriticalField.id.in_(record_ids)))
                ).scalars().all()
                existing_by_id = {obj.id: obj for obj in prefetched_fields}

        seen_documents: set[str] = set()
        existing_documents: dict[str, Document] = {}
        seen_doc_versions: set[str] = set()
        existing_doc_versions: dict[str, DocumentVersion] = {}
        seen_policies: set[str] = set()
        existing_policies: dict[str, Policy] = {}
        seen_policy_versions: set[str] = set()
        existing_policy_versions: dict[str, PolicyVersion] = {}
        policy_authority_by_family: dict[str, str] = {}
        doc_ids: set[str] = set()
        touched_policy_ids: set[str] = set()
        resolved_versions: list[tuple[str, str]] = []
        batch_pv_targets: dict[str, set[tuple[str, str]]] = {}
        batch_policy_pv_docs: dict[tuple[str, str], set[str]] = {}

        if validated.accepted_rows:
            if source_type == "passages":
                doc_ids = {row.get("document_id") or "" for _, row in validated.accepted_rows}
                doc_ver_pks = {
                    self._compose_document_version_id(
                        row.get("document_id") or "", row.get("document_version_id") or ""
                    )
                    for _, row in validated.accepted_rows
                }
            else:
                resolved_versions = [
                    self._resolve_critical_field_document_version(
                        row,
                        known_document_versions,
                        known_documents=known_documents,
                        known_passage_versions=known_passage_versions,
                    )
                    for _, row in validated.accepted_rows
                ]
                for (_, row), (_, doc_ver_pk) in zip(
                    validated.accepted_rows, resolved_versions, strict=True
                ):
                    raw_pv_id = (row.get("policy_version_id") or "").strip()
                    policy_id = (row.get("policy_id") or "").strip()
                    batch_pv_targets.setdefault(raw_pv_id, set()).add((policy_id, doc_ver_pk))
                    batch_policy_pv_docs.setdefault((policy_id, raw_pv_id), set()).add(doc_ver_pk)

                doc_ids = {document_id for document_id, _ in resolved_versions}
                doc_ver_pks = {version_id for _, version_id in resolved_versions}
                policy_ids = {row.get("policy_id") or "" for _, row in validated.accepted_rows}
                touched_policy_ids = set(policy_ids)
                if policy_ids:
                    existing_policy_rows = (
                        await db.execute(select(Policy).where(Policy.id.in_(policy_ids)))
                    ).scalars().all()
                    for policy_item in existing_policy_rows:
                        if isinstance(policy_item, Policy):
                            existing_policies[policy_item.id] = policy_item
                            seen_policies.add(policy_item.id)
                        elif isinstance(policy_item, str):
                            seen_policies.add(policy_item)
                existing_pv_rows = (await db.execute(select(PolicyVersion))).scalars().all()
                for pv_item in existing_pv_rows:
                    if isinstance(pv_item, PolicyVersion):
                        existing_policy_versions[pv_item.id] = pv_item
                        seen_policy_versions.add(pv_item.id)
                    elif isinstance(pv_item, str):
                        seen_policy_versions.add(pv_item)
                auth_res = await self._execute_optional_query(
                    db,
                    select(AuthorityEntry)
                    .where(AuthorityEntry.authority_tier == AuthorityTier.POLICY.value)
                    .order_by(AuthorityEntry.id),
                )
                auth_rows = (
                    auth_res.scalars().all()
                    if auth_res is not None and hasattr(auth_res, "scalars")
                    else ()
                )
                for entry in auth_rows:
                    if isinstance(entry, AuthorityEntry):
                        policy_authority_by_family.setdefault(entry.policy_family, entry.id)

            if doc_ids:
                existing_doc_rows = (
                    await db.execute(select(Document).where(Document.id.in_(doc_ids)))
                ).scalars().all()
                for doc_item in existing_doc_rows:
                    if isinstance(doc_item, Document):
                        existing_documents[doc_item.id] = doc_item
                        seen_documents.add(doc_item.id)
                    elif isinstance(doc_item, str):
                        seen_documents.add(doc_item)
            if doc_ver_pks:
                existing_dv_rows = (
                    await db.execute(
                        select(DocumentVersion).where(DocumentVersion.id.in_(doc_ver_pks))
                    )
                ).scalars().all()
                for dv_item in existing_dv_rows:
                    if isinstance(dv_item, DocumentVersion):
                        existing_doc_versions[dv_item.id] = dv_item
                        seen_doc_versions.add(dv_item.id)
                    elif isinstance(dv_item, str):
                        seen_doc_versions.add(dv_item)

        no_autoflush_ctx = getattr(db, "no_autoflush", nullcontext())
        with no_autoflush_ctx:
            for row_idx, (_, row) in enumerate(validated.accepted_rows):
                record_id = self._record_id(row, source_type)
                action = (row.get("record_action") or "").strip().lower()
                current = existing_by_id.get(record_id)

                resolved_document_id = ""
                resolved_version_id = ""
                resolved_policy_version_id: str | None = None
                if source_type == "passages":
                    incoming_version: str | None = self._compose_document_version_id(
                        row.get("document_id") or "", row.get("document_version_id") or ""
                    )
                else:
                    resolved_document_id, resolved_version_id = resolved_versions[row_idx]
                    resolved_policy_version_id = self._resolve_policy_version_id(
                        raw_pv_id=(row.get("policy_version_id") or "").strip(),
                        policy_id=(row.get("policy_id") or "").strip(),
                        doc_ver_pk=resolved_version_id,
                        existing_policy_versions=existing_policy_versions,
                        batch_pv_targets=batch_pv_targets,
                        batch_policy_pv_docs=batch_policy_pv_docs,
                    )
                    incoming_version = resolved_policy_version_id

                if current is not None:
                    current_timestamp = current.last_batch_timestamp
                    if current_timestamp is not None:
                        current_utc = self._as_utc(current_timestamp)
                        if batch_timestamp < current_utc:
                            continue
                        if batch_timestamp == current_utc:
                            current_version = (
                                current.document_version_id
                                if source_type == "passages"
                                else (
                                    current.policy_version_id
                                    if isinstance(current, CriticalField)
                                    else None
                                )
                            )
                            if not self._higher_version(incoming_version, current_version):
                                continue

                if action in {RecordAction.TOMBSTONE.value, RecordAction.DELETE.value}:
                    if source_type == "passages":
                        local_evicted_passage_ids.add(record_id)
                    if current is not None:
                        changed_sources.add(
                            (
                                current.document_version_id,
                                current.policy_version_id
                                if isinstance(current, CriticalField)
                                else None,
                            )
                        )
                        current.is_tombstoned = True
                        current.status = PolicyLifecycleStatus.WITHDRAWN.value
                        current.tombstoned_at = batch_timestamp
                        current.tombstone_batch_id = batch_id
                        current.last_batch_id = batch_id
                        current.last_batch_timestamp = batch_timestamp
                        applied += 1
                    continue

                if source_type == "passages":
                    previous_document_version_id = (
                        current.document_version_id if current is not None else None
                    )
                    previous_values = (
                        self._authoritative_source_values(current)
                        if current is not None
                        else None
                    )
                    updated_row: Passage | CriticalField = self._upsert_passage(
                        db,
                        row,
                        record_id,
                        batch_id,
                        batch_timestamp,
                        current=cast(Passage | None, current),
                        seen_documents=seen_documents,
                        seen_doc_versions=seen_doc_versions,
                        existing_documents=existing_documents,
                        existing_doc_versions=existing_doc_versions,
                        submitted_by=submitted_by,
                    )
                    existing_by_id[record_id] = updated_row
                    touched_passage_dv_ids.add(updated_row.document_version_id)
                    if updated_row.status == PolicyLifecycleStatus.WITHDRAWN.value:
                        local_evicted_passage_ids.add(updated_row.id)
                else:
                    previous_document_version_id = (
                        current.document_version_id if current is not None else None
                    )
                    previous_values = (
                        self._authoritative_source_values(current)
                        if current is not None
                        else None
                    )
                    updated_row = await self._upsert_critical_field(
                        db,
                        row,
                        record_id,
                        batch_id,
                        batch_timestamp,
                        current=cast(CriticalField | None, current),
                        seen_documents=seen_documents,
                        seen_doc_versions=seen_doc_versions,
                        seen_policies=seen_policies,
                        seen_policy_versions=seen_policy_versions,
                        document_id=resolved_document_id,
                        resolved_document_version_id=resolved_version_id,
                        resolved_policy_version_id=resolved_policy_version_id,
                        existing_documents=existing_documents,
                        existing_doc_versions=existing_doc_versions,
                        existing_policies=existing_policies,
                        existing_policy_versions=existing_policy_versions,
                        policy_authority_by_family=policy_authority_by_family,
                        known_document_versions=known_document_versions,
                        submitted_by=submitted_by,
                    )
                    existing_by_id[record_id] = updated_row
                updated_values = self._authoritative_source_values(updated_row)
                if (
                    indexed_doc_versions_out is not None
                    and source_type == "passages"
                    and (previous_values is None or previous_values != updated_values)
                    and isinstance(updated_row.document_version_id, str)
                    and updated_row.document_version_id.strip()
                ):
                    indexed_doc_versions_out.add(updated_row.document_version_id)
                if previous_values is not None and previous_values != updated_values:
                    if previous_document_version_id:
                        changed_sources.add(
                            (
                                previous_document_version_id,
                                current.policy_version_id
                                if isinstance(current, CriticalField)
                                else None,
                            )
                        )
                    changed_sources.add(
                        (
                            updated_row.document_version_id,
                            updated_row.policy_version_id
                            if isinstance(updated_row, CriticalField)
                            else None,
                        )
                    )
                applied += 1

            if source_type == "passages" and doc_ids:
                all_dvs: dict[str, DocumentVersion] = dict(existing_doc_versions)
                db_dv_rows = (
                    await db.execute(
                        select(DocumentVersion).where(DocumentVersion.document_id.in_(doc_ids))
                    )
                ).scalars().all()
                for dv in db_dv_rows:
                    if isinstance(dv, DocumentVersion) and dv.id not in all_dvs:
                        all_dvs[dv.id] = dv
                dvs_by_doc: dict[str, list[DocumentVersion]] = {}
                for dv in all_dvs.values():
                    dvs_by_doc.setdefault(dv.document_id, []).append(dv)
                for doc_dvs in dvs_by_doc.values():
                    superseded_dvs = [
                        dv
                        for dv in doc_dvs
                        if dv.status == PolicyLifecycleStatus.SUPERSEDED.value
                    ]
                    if not superseded_dvs:
                        continue
                    for eff_dv in doc_dvs:
                        if (
                            eff_dv.status != PolicyLifecycleStatus.EFFECTIVE.value
                            or eff_dv.supersedes_version_id is not None
                        ):
                            continue
                        eff_from = self._as_utc(eff_dv.effective_from)
                        older_sup = [
                            sup
                            for sup in superseded_dvs
                            if sup.id != eff_dv.id
                            and self._as_utc(sup.effective_from) < eff_from
                        ]
                        if older_sup:
                            prev_sup = max(
                                older_sup,
                                key=lambda sup: (
                                    self._as_utc(sup.effective_to or sup.effective_from),
                                    self._as_utc(sup.effective_from),
                                    sup.id,
                                ),
                            )
                            eff_dv.supersedes_version_id = prev_sup.id

                await self._synthesize_passage_policy_versions(
                    db,
                    touched_dv_ids=touched_passage_dv_ids,
                    all_dvs=all_dvs,
                    existing_documents=existing_documents,
                    existing_by_id=existing_by_id,
                    submitted_by=submitted_by,
                )

            if source_type == "critical_fields" and touched_policy_ids:
                pv_by_policy_and_dv: dict[tuple[str, str], PolicyVersion] = {
                    (pv.policy_id, pv.document_version_id): pv
                    for pv in existing_policy_versions.values()
                    if pv.policy_id in touched_policy_ids
                }
                for pv in existing_policy_versions.values():
                    if (
                        pv.policy_id not in touched_policy_ids
                        or pv.supersedes_version_id is not None
                    ):
                        continue
                    pv_dv = known_document_versions.get(pv.document_version_id)
                    if pv_dv is None or not pv_dv.supersedes_version_id:
                        continue
                    prev_pv = pv_by_policy_and_dv.get((pv.policy_id, pv_dv.supersedes_version_id))
                    if prev_pv is not None and prev_pv.id != pv.id:
                        pv.supersedes_version_id = prev_pv.id

        if batch_type == BatchType.FULL_SNAPSHOT and validated.accepted_rows:
            present_ids = {
                self._record_id(row, source_type) for _, row in validated.accepted_rows
            } | quarantined_ids
            existing_rows: list[Passage | CriticalField] = (
                list((await db.execute(select(Passage))).scalars().all())
                if source_type == "passages"
                else list((await db.execute(select(CriticalField))).scalars().all())
            )
            for existing_row in existing_rows:
                if existing_row.id in present_ids or existing_row.is_tombstoned:
                    continue
                changed_sources.add(
                    (
                        existing_row.document_version_id,
                        existing_row.policy_version_id
                        if isinstance(existing_row, CriticalField)
                        else None,
                    )
                )
                existing_row.is_tombstoned = True
                existing_row.status = PolicyLifecycleStatus.WITHDRAWN.value
                existing_row.tombstoned_at = batch_timestamp
                existing_row.tombstone_batch_id = batch_id
                existing_row.last_batch_id = batch_id
                existing_row.last_batch_timestamp = batch_timestamp
                if source_type == "passages":
                    local_evicted_passage_ids.add(existing_row.id)
                applied += 1

        if local_evicted_passage_ids:
            if evicted_passage_ids_out is not None:
                evicted_passage_ids_out.update(local_evicted_passage_ids)
            else:
                evict_loaded_embedder_passages(local_evicted_passage_ids)

        return applied, changed_sources

    async def _synthesize_passage_policy_versions(
        self,
        db: AsyncSession,
        *,
        touched_dv_ids: set[str],
        all_dvs: dict[str, DocumentVersion],
        existing_documents: dict[str, Document],
        existing_by_id: dict[str, Passage | CriticalField],
        submitted_by: str,
    ) -> None:
        """Ensure every passage-only DocumentVersion has a 1:1 PolicyVersion (KNW 03)."""
        if not touched_dv_ids:
            return
        pv_res = await self._execute_optional_query(db, select(PolicyVersion))
        if pv_res is None or not hasattr(pv_res, "scalars"):
            return
        policy_res = await self._execute_optional_query(db, select(Policy))
        if policy_res is None or not hasattr(policy_res, "scalars"):
            return

        if hasattr(db, "flush"):
            await db.flush()

        all_pvs = [pv for pv in pv_res.scalars().all() if isinstance(pv, PolicyVersion)]
        pv_by_id: dict[str, PolicyVersion] = {pv.id: pv for pv in all_pvs}
        pvs_by_dv_id: dict[str, list[PolicyVersion]] = {}
        for pv in all_pvs:
            pvs_by_dv_id.setdefault(pv.document_version_id, []).append(pv)

        policies_by_id: dict[str, Policy] = {
            pol.id: pol for pol in policy_res.scalars().all() if isinstance(pol, Policy)
        }

        auth_by_family_tier: dict[tuple[str, str], str] = {}
        auth_by_family_policy: dict[str, str] = {}
        auth_res = await self._execute_optional_query(
            db, select(AuthorityEntry).order_by(AuthorityEntry.id)
        )
        if auth_res is not None and hasattr(auth_res, "scalars"):
            for entry in auth_res.scalars().all():
                if isinstance(entry, AuthorityEntry):
                    auth_by_family_tier.setdefault(
                        (entry.policy_family, entry.authority_tier), entry.id
                    )
                    if entry.authority_tier == AuthorityTier.POLICY.value:
                        auth_by_family_policy.setdefault(entry.policy_family, entry.id)

        passages_by_id: dict[str, Passage] = {}
        db_passage_rows = (
            await db.execute(
                select(Passage).where(Passage.document_version_id.in_(touched_dv_ids))
            )
        ).scalars().all()
        for passage in db_passage_rows:
            if isinstance(passage, Passage):
                passages_by_id[passage.id] = passage
        for item in existing_by_id.values():
            if isinstance(item, Passage) and item.document_version_id in touched_dv_ids:
                passages_by_id[item.id] = item

        active_passages_by_dv: dict[str, list[Passage]] = {}
        for passage in passages_by_id.values():
            if not passage.is_tombstoned and passage.document_version_id in touched_dv_ids:
                active_passages_by_dv.setdefault(passage.document_version_id, []).append(passage)

        synthesized_pairs: list[tuple[PolicyVersion, DocumentVersion]] = []
        for dv_id in sorted(touched_dv_ids):
            dv = all_dvs.get(dv_id)
            if dv is None:
                continue
            dv_pvs = pvs_by_dv_id.get(dv_id, [])
            if any(not pv.id.startswith("PV-DOC:") for pv in dv_pvs):
                continue
            dv_passages = active_passages_by_dv.get(dv_id, [])
            if not dv_passages:
                continue

            doc = existing_documents.get(dv.document_id)
            if doc is None:
                fetched_doc = await db.get(Document, dv.document_id)
                if isinstance(fetched_doc, Document):
                    doc = fetched_doc
                    existing_documents[doc.id] = doc
            if doc is None:
                continue

            # Pass empty prefix so ':' inside dv.id/doc.id never strips the POL-DOC:/PV-DOC: tag.
            policy_id = _CORE_DOC_TO_POLICY_ID.get(doc.id) or self._compose_document_version_id(
                "", f"POL-DOC:{doc.id}"
            )
            synth_pv_id = self._compose_document_version_id("", f"PV-DOC:{dv.id}")

            existing_synth = pv_by_id.get(synth_pv_id) or next(
                (pv for pv in dv_pvs if pv.id.startswith("PV-DOC:")), None
            )
            if (
                existing_synth is not None
                and existing_synth.status == PolicyLifecycleStatus.WITHDRAWN.value
            ):
                continue

            authority_entry_id = auth_by_family_tier.get(
                (doc.policy_family, doc.authority_tier)
            ) or auth_by_family_policy.get(doc.policy_family)
            if policy_id not in policies_by_id:
                policy = Policy(
                    id=policy_id,
                    title=(doc.title or policy_id)[:500],
                    policy_family=doc.policy_family,
                    authority_entry_id=authority_entry_id,
                )
                db.add(policy)
                if hasattr(db, "flush"):
                    await db.flush()
                policies_by_id[policy_id] = policy
            elif (
                policies_by_id[policy_id].authority_entry_id is None
                and authority_entry_id is not None
            ):
                policies_by_id[policy_id].authority_entry_id = authority_entry_id

            merged_scope = _merge_passage_scopes_bounded(
                [p.scope for p in dv_passages], max_length=500
            )
            union_roles = sorted(
                {
                    role.strip()
                    for p in dv_passages
                    for role in (p.audience or "").split(",")
                    if role.strip()
                }
            )
            merged_audience = (
                ",".join(union_roles) or "policy_owner,steward,administrator"
            )[:255]
            owner = (doc.owner or submitted_by or "csv_import").strip()[:128] or "csv_import"
            approver = dv.approver[:128] if dv.approver else None

            if existing_synth is None:
                synth_pv = PolicyVersion(
                    id=synth_pv_id,
                    policy_id=policy_id,
                    document_version_id=dv.id,
                    scope=merged_scope,
                    audience=merged_audience,
                    status=dv.status,
                    effective_from=dv.effective_from,
                    effective_to=dv.effective_to,
                    recorded_at=dv.recorded_at,
                    owner=owner,
                    approver=approver,
                )
                db.add(synth_pv)
                pv_by_id[synth_pv_id] = synth_pv
                pvs_by_dv_id.setdefault(dv.id, []).append(synth_pv)
                synthesized_pairs.append((synth_pv, dv))
            else:
                existing_synth.policy_id = policy_id
                existing_synth.scope = merged_scope
                existing_synth.audience = merged_audience
                existing_synth.status = dv.status
                existing_synth.effective_from = dv.effective_from
                existing_synth.effective_to = dv.effective_to
                existing_synth.recorded_at = dv.recorded_at
                existing_synth.owner = owner
                existing_synth.approver = approver
                synthesized_pairs.append((existing_synth, dv))

        for synth_pv, dv in synthesized_pairs:
            if synth_pv.supersedes_version_id is not None or not dv.supersedes_version_id:
                continue
            candidates = [
                pred
                for pred in pvs_by_dv_id.get(dv.supersedes_version_id, [])
                if pred.policy_id == synth_pv.policy_id and pred.id != synth_pv.id
            ]
            if candidates:
                pred = next(
                    (c for c in candidates if not c.id.startswith("PV-DOC:")),
                    candidates[0],
                )
                synth_pv.supersedes_version_id = pred.id

        # Backfill PolicyVersion supersedes lineage for pre-existing CF-backed PVs when
        # passages arrive after critical_fields (Order B) and populate DV supersedes links.
        for dv_id in sorted(touched_dv_ids):
            dv = all_dvs.get(dv_id)
            if dv is None or not dv.supersedes_version_id:
                continue
            for pv in pvs_by_dv_id.get(dv_id, []):
                if pv.supersedes_version_id is not None:
                    continue
                candidates = [
                    pred
                    for pred in pvs_by_dv_id.get(dv.supersedes_version_id, [])
                    if pred.policy_id == pv.policy_id and pred.id != pv.id
                ]
                if candidates:
                    pred = next(
                        (c for c in candidates if not c.id.startswith("PV-DOC:")),
                        candidates[0],
                    )
                    pv.supersedes_version_id = pred.id

    async def _deduplicate_synthetic_policy_versions(
        self,
        db: AsyncSession,
        *,
        real_pv_id: str,
        real_policy_id: str,
        doc_ver_pk: str,
        existing_policy_versions: dict[str, PolicyVersion],
        seen_policy_versions: set[str],
        existing_policies: dict[str, Policy] | None = None,
        seen_policies: set[str] | None = None,
    ) -> None:
        """Replace any synthetic PV-DOC:* row for doc_ver_pk with the authoritative CF-backed PV."""
        if real_pv_id.startswith("PV-DOC:"):
            return
        synths = [
            pv
            for pv in list(existing_policy_versions.values())
            if pv.id.startswith("PV-DOC:")
            and pv.document_version_id == doc_ver_pk
            and pv.id != real_pv_id
        ]
        if not synths:
            return

        if hasattr(db, "flush"):
            await db.flush()

        real_pv = existing_policy_versions.get(real_pv_id)
        for synth_pv in synths:
            if (
                synth_pv.status == PolicyLifecycleStatus.WITHDRAWN.value
                and real_pv is not None
            ):
                real_pv.status = PolicyLifecycleStatus.WITHDRAWN.value
            synth_pv_id = synth_pv.id
            synth_policy_id = synth_pv.policy_id
            if (
                real_pv is not None
                and real_pv.supersedes_version_id is None
                and synth_pv.supersedes_version_id
                and synth_pv.supersedes_version_id != real_pv_id
                and synth_policy_id == real_policy_id
            ):
                real_pv.supersedes_version_id = synth_pv.supersedes_version_id

            await db.execute(
                update(PolicyVersion)
                .where(PolicyVersion.supersedes_version_id == synth_pv_id)
                .values(supersedes_version_id=real_pv_id)
            )
            for other_pv in existing_policy_versions.values():
                if other_pv.supersedes_version_id == synth_pv_id:
                    other_pv.supersedes_version_id = real_pv_id

            await self._execute_optional_query(
                db,
                update(PolicyLifecycleEvent)
                .where(PolicyLifecycleEvent.policy_version_id == synth_pv_id)
                .values(policy_version_id=real_pv_id),
            )
            await self._execute_optional_query(
                db,
                update(ChangeImpactReport)
                .where(ChangeImpactReport.policy_version_id == synth_pv_id)
                .values(policy_version_id=real_pv_id),
            )
            # Raw SQL avoids importing src.modules.answer from knowledge (boundary contract).
            await self._execute_optional_query(
                db,
                text(
                    "UPDATE answer_citations "
                    "SET policy_version_id = :real_pv_id "
                    "WHERE policy_version_id = :synth_pv_id"
                ).bindparams(real_pv_id=real_pv_id, synth_pv_id=synth_pv_id),
            )
            await self._execute_optional_query(
                db,
                update(CriticalField)
                .where(CriticalField.policy_version_id == synth_pv_id)
                .values(policy_version_id=real_pv_id),
            )
            await db.execute(delete(PolicyVersion).where(PolicyVersion.id == synth_pv_id))
            existing_policy_versions.pop(synth_pv_id, None)
            seen_policy_versions.discard(synth_pv_id)

            if synth_policy_id.startswith("POL-DOC:") and synth_policy_id != real_policy_id:
                still_referenced = any(
                    pv.policy_id == synth_policy_id
                    for pv in existing_policy_versions.values()
                )
                if not still_referenced:
                    rem_res = await self._execute_optional_query(
                        db,
                        select(PolicyVersion.id)
                        .where(PolicyVersion.policy_id == synth_policy_id)
                        .limit(1),
                    )
                    if rem_res is not None and rem_res.scalar_one_or_none() is None:
                        await self._execute_optional_query(
                            db, delete(Policy).where(Policy.id == synth_policy_id)
                        )
                        if existing_policies is not None:
                            existing_policies.pop(synth_policy_id, None)
                        if seen_policies is not None:
                            seen_policies.discard(synth_policy_id)

        if hasattr(db, "flush"):
            await db.flush()

    def _resolve_critical_field_document_version(
        self,
        row: dict[str, str | None],
        known_document_versions: dict[str, DocumentVersion],
        *,
        known_documents: dict[str, Document] | None = None,
        known_passage_versions: dict[str, str] | None = None,
    ) -> tuple[str, str]:
        """Resolve a critical-field version alias to its canonical passage document version."""
        raw_version_id = (row.get("document_version_id") or "").strip()
        row_doc_id = (row.get("document_id") or "").strip()
        policy_id = (row.get("policy_id") or "").strip()

        exact_version = known_document_versions.get(raw_version_id)
        if exact_version is not None:
            return exact_version.document_id, exact_version.id

        for prefix in (row_doc_id, policy_id):
            if not prefix:
                continue
            composed = self._compose_document_version_id(prefix, raw_version_id)
            direct_match = known_document_versions.get(composed)
            if direct_match is not None:
                return direct_match.document_id, direct_match.id

        candidates = [
            version
            for version in known_document_versions.values()
            if version.id.endswith(f":{raw_version_id}")
        ]
        if len(candidates) > 1:
            if row_doc_id:
                candidates = [
                    version for version in candidates if version.document_id == row_doc_id
                ]
            elif policy_id:
                if known_documents:
                    candidates = [
                        version
                        for version in candidates
                        if version.document_id == policy_id
                        or self._document_matches_policy(
                            known_documents.get(version.document_id), policy_id
                        )
                    ]
                else:
                    direct_doc_matches = [
                        version for version in candidates if version.document_id == policy_id
                    ]
                    if direct_doc_matches:
                        candidates = direct_doc_matches

            if len(candidates) > 1 and known_passage_versions:
                source_clause = row.get("source_clause") or ""
                cited_passages = re.findall(r"\bPAS-\d+\b", source_clause, flags=re.IGNORECASE)
                cited_version_ids = {
                    known_passage_versions[pid.upper()]
                    for pid in cited_passages
                    if pid.upper() in known_passage_versions
                }
                if cited_version_ids:
                    passage_matches = [
                        version for version in candidates if version.id in cited_version_ids
                    ]
                    if passage_matches:
                        candidates = passage_matches

        if len(candidates) > 1:
            raise SourceConflict(
                f"Critical-field document_version_id {raw_version_id!r} (policy_id={policy_id!r}) "
                "matches multiple authoritative document versions; import must be reconciled "
                "before apply."
            )
        if candidates:
            return candidates[0].document_id, candidates[0].id

        inferred_doc_id = self._infer_document_id_for_critical_field(
            row_doc_id=row_doc_id,
            raw_version_id=raw_version_id,
            policy_id=policy_id,
        )
        fallback_prefix = inferred_doc_id or raw_version_id
        return (
            fallback_prefix,
            self._compose_document_version_id(fallback_prefix, raw_version_id),
        )

    @staticmethod
    def _infer_document_id_for_critical_field(
        *,
        row_doc_id: str,
        raw_version_id: str,
        policy_id: str,
    ) -> str:
        """Infer canonical Document ID when critical_fields arrive before passages (Order B)."""
        if row_doc_id:
            return row_doc_id
        embedded_match = _EMBEDDED_DOC_ID_RE.match(raw_version_id)
        if embedded_match is not None:
            return f"DOC-{embedded_match.group(1)}"
        core_doc_id = _CORE_POLICY_TO_DOC_ID.get(policy_id.upper())
        if core_doc_id is not None:
            return core_doc_id
        return policy_id

    def _document_matches_policy(self, doc: Document | None, policy_id: str) -> bool:
        if doc is None or not policy_id:
            return False
        if doc.id == policy_id or doc.policy_family == policy_id:
            return True
        if doc.policy_family == self._infer_policy_family(identifier=policy_id):
            return True
        return policy_id.upper() in (doc.source_ref or "").upper()

    @staticmethod
    def _authoritative_source_values(row: Passage | CriticalField) -> tuple[object, ...]:
        if isinstance(row, Passage):
            return (
                row.document_id,
                row.document_version_id,
                row.title,
                row.content,
                row.source_ref,
                row.page_number,
                row.clause_ref,
                row.language,
                row.scope,
                row.audience,
                row.status,
                row.has_essential_attachments,
                row.is_tombstoned,
            )
        return (
            row.policy_id,
            row.policy_version_id,
            row.document_version_id,
            row.field_name,
            row.field_type,
            row.operator,
            row.value,
            row.unit,
            row.currency,
            row.approval_role,
            row.time_limit,
            row.exception_condition,
            row.required_documents,
            row.source_clause,
            row.scope,
            row.audience,
            row.status,
            row.is_tombstoned,
        )

    @staticmethod
    def _compose_document_version_id(prefix: str, document_version_id: str) -> str:
        composed_id = (
            document_version_id
            if ":" in document_version_id or not prefix
            else f"{prefix}:{document_version_id}"
        )
        if len(composed_id) <= 64:
            return composed_id
        digest = hashlib.sha256(composed_id.encode("utf-8")).hexdigest()[:32]
        return f"{composed_id[:31]}-{digest}"

    @classmethod
    def _resolve_policy_version_id(
        cls,
        *,
        raw_pv_id: str,
        policy_id: str,
        doc_ver_pk: str,
        existing_policy_versions: dict[str, PolicyVersion],
        batch_pv_targets: dict[str, set[tuple[str, str]]],
        batch_policy_pv_docs: dict[tuple[str, str], set[str]],
    ) -> str:
        """Disambiguate PolicyVersion PKs that collide across policies or document versions."""
        target = (policy_id, doc_ver_pk)
        existing_raw = existing_policy_versions.get(raw_pv_id)
        if existing_raw is not None and (
            existing_raw.policy_id,
            existing_raw.document_version_id,
        ) == target:
            return raw_pv_id

        composed = cls._compose_document_version_id(policy_id, raw_pv_id)
        existing_composed = existing_policy_versions.get(composed)
        if existing_composed is not None and (
            existing_composed.policy_id,
            existing_composed.document_version_id,
        ) == target:
            return composed

        third = cls._compose_document_version_id("", f"{composed}:{doc_ver_pk}")
        existing_third = existing_policy_versions.get(third)
        if existing_third is not None and (
            existing_third.policy_id,
            existing_third.document_version_id,
        ) == target:
            return third

        raw_collides = (existing_raw is not None) or len(
            batch_pv_targets.get(raw_pv_id, set())
        ) > 1
        if not raw_collides:
            return raw_pv_id

        composed_collides = (existing_composed is not None) or len(
            batch_policy_pv_docs.get((policy_id, raw_pv_id), set())
        ) > 1
        if not composed_collides and composed != raw_pv_id:
            return composed

        return third

    @staticmethod
    def _infer_policy_family(
        *,
        identifier: str = "",
        title: str = "",
        scope: str = "",
        source_ref: str = "",
    ) -> str:
        explicit_hints = f"{identifier} {source_ref} {scope}".lower()
        if any(
            token in explicit_hints
            for token in (
                "pol-002",
                "doc-002",
                "doc-005",
                "doc-008",
                "customer_info_handling",
                "customer_info",
                "family2",
                "sop-crm-kh",
                "dpa-b2b",
            )
        ):
            return PolicyFamily.CUSTOMER_INFO_HANDLING.value
        if any(
            token in explicit_hints
            for token in (
                "pol-003",
                "doc-003",
                "doc-009",
                "doc-010",
                "doc-011",
                "service_warranty_routing",
                "service_warranty",
                "family3",
                "sop-crm-bh",
                "oem-terms",
            )
        ):
            return PolicyFamily.SERVICE_WARRANTY_ROUTING.value
        if any(
            token in explicit_hints
            for token in (
                "pol-001",
                "doc-001",
                "doc-004",
                "doc-006",
                "doc-007",
                "commercial_quoting_approval",
                "family1",
                "sop-crm-qbg",
                "hdnt-b2b",
            )
        ):
            return PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value

        hints = f"{identifier} {title} {scope} {source_ref}".lower()
        if any(
            token in hints
            for token in (
                "customer_info",
                "privacy",
                "pii",
                "bảo mật",
                "thông tin khách hàng",
                "dữ liệu cá nhân",
            )
        ):
            return PolicyFamily.CUSTOMER_INFO_HANDLING.value
        if any(
            token in hints
            for token in (
                "service_warranty",
                "warranty",
                "bảo hành",
                "dịch vụ",
                "kỹ thuật",
                "sự cố",
            )
        ):
            return PolicyFamily.SERVICE_WARRANTY_ROUTING.value
        return PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value

    @staticmethod
    def _infer_authority_tier(
        identifier: str = "", title: str = "", source_ref: str = ""
    ) -> str:
        """Infer DAT 03 authority tier from document identifier, title, and source_ref."""
        id_upper = identifier.upper()
        if any(token in id_upper for token in ("DOC-001", "DOC-002", "DOC-003")):
            return AuthorityTier.POLICY.value
        hints = f"{identifier} {title} {source_ref}".upper()
        if any(token in hints for token in ("DOC-010", "OEM-TERMS", "OEM_TERMS")):
            return AuthorityTier.MANUFACTURER_TERMS.value
        if any(token in hints for token in ("DOC-006", "DOC-008", "HDNT", "DPA")):
            return AuthorityTier.CUSTOMER_CONTRACT.value
        if any(token in hints for token in ("DOC-004", "DOC-005", "DOC-009", "SOP-")):
            return AuthorityTier.SOP.value
        if any(token in hints for token in ("DOC-007", "DOC-011", "STAFF-NOTES", "STAFF_NOTE")):
            return AuthorityTier.STAFF_NOTE.value
        return AuthorityTier.POLICY.value

    @staticmethod
    def _normalize_timestamp(value: datetime | None) -> datetime:
        tz = ZoneInfo(settings.APP_TIMEZONE)
        ts = value or datetime.now(tz)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=tz)
        return ts.astimezone(UTC)

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @staticmethod
    def _higher_version(incoming: str | None, current: str | None) -> bool:
        if not incoming or not current:
            return False
        incoming_ver = incoming.rsplit(":", 1)[-1]
        current_ver = current.rsplit(":", 1)[-1]
        incoming_nums = tuple(int(n) for n in re.findall(r"\d+", incoming_ver))
        current_nums = tuple(int(n) for n in re.findall(r"\d+", current_ver))
        if incoming_nums and current_nums:
            return incoming_nums > current_nums
        return incoming_ver > current_ver

    def _upsert_passage(
        self,
        db: AsyncSession,
        row: dict[str, str | None],
        record_id: str,
        batch_id: str,
        batch_timestamp: datetime,
        *,
        current: Passage | None,
        seen_documents: set[str],
        seen_doc_versions: set[str],
        existing_documents: dict[str, Document] | None = None,
        existing_doc_versions: dict[str, DocumentVersion] | None = None,
        submitted_by: str = "csv_import",
    ) -> Passage:
        recorded_at = self._parse_datetime(row.get("recorded_at")) or batch_timestamp
        effective_from = self._parse_datetime(row.get("effective_from")) or batch_timestamp
        effective_to = self._parse_datetime(row.get("effective_to"))
        published_at = self._parse_datetime(row.get("published_at"))
        document_id = row.get("document_id") or ""
        raw_doc_ver_id = row.get("document_version_id") or ""
        doc_ver_pk = self._compose_document_version_id(document_id, raw_doc_ver_id)
        raw_supersedes_id = row.get("supersedes") or None
        supersedes_version_id = (
            self._compose_document_version_id(document_id, raw_supersedes_id)
            if raw_supersedes_id
            else None
        )
        source_ref = row.get("source_ref") or ""
        status = row.get("status") or "draft"
        inferred_family = self._infer_policy_family(
            identifier=document_id,
            title=row.get("title") or "",
            scope=row.get("scope") or "",
            source_ref=source_ref,
        )
        inferred_tier = self._infer_authority_tier(
            identifier=document_id,
            title=row.get("title") or "",
            source_ref=source_ref,
        )
        if document_id not in seen_documents:
            doc = Document(
                id=document_id,
                title=(row.get("title") or "")[:500],
                policy_family=inferred_family,
                authority_tier=inferred_tier,
                owner=row.get("owner") or "",
                source_ref=source_ref,
            )
            db.add(doc)
            if existing_documents is not None:
                existing_documents[document_id] = doc
            seen_documents.add(document_id)
        elif existing_documents is not None and document_id in existing_documents:
            existing_doc = existing_documents[document_id]
            if (
                existing_doc.authority_tier == AuthorityTier.POLICY.value
                and inferred_tier != AuthorityTier.POLICY.value
            ):
                existing_doc.authority_tier = inferred_tier
            if (
                existing_doc.policy_family == PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value
                and inferred_family != PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value
            ):
                existing_doc.policy_family = inferred_family
            # Enrich placeholder Document stubs created when critical_fields arrived first.
            existing_ref_lower = (existing_doc.source_ref or "").lower()
            has_doc_file_ref = any(
                ext in existing_ref_lower for ext in (".pdf", ".docx", ".md", ".txt")
            )
            if source_ref and not has_doc_file_ref:
                if row.get("title"):
                    existing_doc.title = (row.get("title") or "")[:500]
                existing_doc.source_ref = source_ref
                if row.get("owner"):
                    existing_doc.owner = row.get("owner") or existing_doc.owner
        existing_dv = (
            existing_doc_versions.get(doc_ver_pk)
            if existing_doc_versions is not None
            else None
        )
        is_locked_withdrawn = (
            existing_dv is not None
            and existing_dv.status == PolicyLifecycleStatus.WITHDRAWN.value
        ) or (
            current is not None
            and current.status == PolicyLifecycleStatus.WITHDRAWN.value
        )
        effective_status = (
            PolicyLifecycleStatus.WITHDRAWN.value if is_locked_withdrawn else status
        )

        if doc_ver_pk not in seen_doc_versions:
            doc_version = DocumentVersion(
                id=doc_ver_pk,
                document_id=document_id,
                approver=row.get("approver"),
                recorded_at=recorded_at,
                published_at=published_at,
                effective_from=effective_from,
                effective_to=effective_to,
                status=effective_status,
                supersedes_version_id=supersedes_version_id,
            )
            db.add(doc_version)
            if existing_doc_versions is not None:
                existing_doc_versions[doc_ver_pk] = doc_version
            seen_doc_versions.add(doc_ver_pk)
        elif existing_dv is not None:
            if existing_dv.status != PolicyLifecycleStatus.WITHDRAWN.value:
                if supersedes_version_id is not None and existing_dv.supersedes_version_id is None:
                    existing_dv.supersedes_version_id = supersedes_version_id
                if published_at is not None and existing_dv.published_at is None:
                    existing_dv.published_at = published_at
                if row.get("approver") and not existing_dv.approver:
                    existing_dv.approver = row.get("approver")
                existing_dv.status = status
                existing_dv.effective_from = effective_from
                existing_dv.effective_to = effective_to
                existing_dv.recorded_at = recorded_at

        if is_locked_withdrawn and current is not None:
            current.status = PolicyLifecycleStatus.WITHDRAWN.value
            if current.withdrawn_at is None:
                current.withdrawn_at = effective_to or recorded_at or batch_timestamp
            if not (current.withdrawn_by or "").strip():
                raw_withdrawn_by = (
                    row.get("approver") or row.get("owner") or submitted_by or "csv_import"
                ).strip()
                current.withdrawn_by = (raw_withdrawn_by or "csv_import")[:64]
            if not (current.withdrawal_reason or "").strip():
                current.withdrawal_reason = (
                    f"Imported with withdrawn lifecycle status in batch {batch_id}."
                )
            return current

        if effective_status == PolicyLifecycleStatus.WITHDRAWN.value:
            withdrawn_at: datetime | None = (
                current.withdrawn_at
                if current is not None and current.withdrawn_at is not None
                else (effective_to or recorded_at or batch_timestamp)
            )
            raw_withdrawn_by = (
                row.get("approver") or row.get("owner") or submitted_by or "csv_import"
            ).strip()
            withdrawn_by: str | None = (
                current.withdrawn_by
                if current is not None and current.withdrawn_by
                else (raw_withdrawn_by or "csv_import")[:64]
            )
            withdrawal_reason: str | None = (
                current.withdrawal_reason
                if current is not None and current.withdrawal_reason
                else f"Imported with withdrawn lifecycle status in batch {batch_id}."
            )
        else:
            withdrawn_at = None
            withdrawn_by = None
            withdrawal_reason = None

        payload = dict(
            document_id=document_id,
            document_version_id=doc_ver_pk,
            title=row.get("title") or "",
            content=row.get("content") or "",
            source_ref=source_ref,
            page_number=int(row.get("page_number") or "1"),
            clause_ref=row.get("clause_ref") or "",
            language=row.get("language") or "vi",
            scope=row.get("scope") or "",
            audience=row.get("audience") or "",
            status=effective_status,
            has_essential_attachments=(row.get("has_essential_attachments") or "").lower()
            == "true",
            is_tombstoned=False,
            tombstoned_at=None,
            tombstone_batch_id=None,
            withdrawn_at=withdrawn_at,
            withdrawn_by=withdrawn_by,
            withdrawal_reason=withdrawal_reason,
            last_batch_id=batch_id,
            last_batch_timestamp=batch_timestamp,
            source_recorded_at=recorded_at,
        )
        if current is None:
            passage = Passage(id=record_id, **payload)
            db.add(passage)
            return passage
        for key, value in payload.items():
            setattr(current, key, value)
        return current

    async def _upsert_critical_field(
        self,
        db: AsyncSession,
        row: dict[str, str | None],
        record_id: str,
        batch_id: str,
        batch_timestamp: datetime,
        *,
        current: CriticalField | None,
        seen_documents: set[str],
        seen_doc_versions: set[str],
        seen_policies: set[str],
        seen_policy_versions: set[str],
        document_id: str,
        resolved_document_version_id: str,
        resolved_policy_version_id: str | None = None,
        existing_documents: dict[str, Document] | None = None,
        existing_doc_versions: dict[str, DocumentVersion] | None = None,
        existing_policies: dict[str, Policy] | None = None,
        existing_policy_versions: dict[str, PolicyVersion] | None = None,
        policy_authority_by_family: dict[str, str] | None = None,
        known_document_versions: dict[str, DocumentVersion] | None = None,
        submitted_by: str = "csv_import",
    ) -> CriticalField:
        policy_id = row.get("policy_id") or ""
        policy_version_id = resolved_policy_version_id or (row.get("policy_version_id") or "")
        doc_id = document_id
        doc_ver_pk = resolved_document_version_id
        effective_from = self._parse_datetime(row.get("effective_from")) or batch_timestamp
        effective_to = self._parse_datetime(row.get("effective_to"))
        recorded_at = self._parse_datetime(row.get("recorded_at")) or effective_from
        scope = row.get("scope") or ""
        audience = row.get("audience") or ""
        status = row.get("status") or "draft"
        owner = row.get("owner") or ""
        approver = row.get("approver") or None
        source_clause = row.get("source_clause") or ""
        policy_family = self._infer_policy_family(
            identifier=policy_id,
            title=row.get("field_name") or "",
            scope=scope,
            source_ref=source_clause,
        )
        inferred_tier = self._infer_authority_tier(
            identifier=doc_id,
            title=row.get("field_name") or "",
            source_ref=source_clause,
        )

        if doc_id not in seen_documents:
            doc = Document(
                id=doc_id,
                title=(row.get("field_name") or doc_id)[:500],
                policy_family=policy_family,
                authority_tier=inferred_tier,
                owner=owner,
                source_ref=source_clause,
            )
            db.add(doc)
            if hasattr(db, "flush"):
                await db.flush()
            if existing_documents is not None:
                existing_documents[doc_id] = doc
            seen_documents.add(doc_id)
        elif existing_documents is not None and doc_id in existing_documents:
            existing_doc = existing_documents[doc_id]
            if (
                existing_doc.authority_tier == AuthorityTier.POLICY.value
                and inferred_tier != AuthorityTier.POLICY.value
            ):
                existing_doc.authority_tier = inferred_tier
            if (
                existing_doc.policy_family == PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value
                and policy_family != PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value
            ):
                existing_doc.policy_family = policy_family

        existing_dv = (
            existing_doc_versions.get(doc_ver_pk)
            if existing_doc_versions is not None
            else None
        ) or (
            known_document_versions.get(doc_ver_pk)
            if known_document_versions is not None
            else None
        )
        existing_pv_for_guard = (
            existing_policy_versions.get(policy_version_id)
            if existing_policy_versions is not None
            else None
        )
        is_locked_withdrawn = (
            (
                existing_pv_for_guard is not None
                and existing_pv_for_guard.status == PolicyLifecycleStatus.WITHDRAWN.value
            )
            or (
                existing_dv is not None
                and existing_dv.status == PolicyLifecycleStatus.WITHDRAWN.value
            )
            or (
                current is not None
                and current.status == PolicyLifecycleStatus.WITHDRAWN.value
            )
        )
        effective_status = (
            PolicyLifecycleStatus.WITHDRAWN.value if is_locked_withdrawn else status
        )

        if doc_ver_pk not in seen_doc_versions:
            doc_version = DocumentVersion(
                id=doc_ver_pk,
                document_id=doc_id,
                approver=approver,
                recorded_at=recorded_at,
                published_at=None,
                effective_from=effective_from,
                effective_to=effective_to,
                status=effective_status,
                supersedes_version_id=None,
            )
            db.add(doc_version)
            if hasattr(db, "flush"):
                await db.flush()
            if existing_doc_versions is not None:
                existing_doc_versions[doc_ver_pk] = doc_version
            if known_document_versions is not None:
                known_document_versions[doc_ver_pk] = doc_version
            seen_doc_versions.add(doc_ver_pk)

        if policy_id not in seen_policies:
            authority_entry_id = (
                policy_authority_by_family.get(policy_family)
                if policy_authority_by_family
                else None
            )
            policy = Policy(
                id=policy_id,
                title=(row.get("field_name") or policy_id)[:500],
                policy_family=policy_family,
                authority_entry_id=authority_entry_id,
            )
            db.add(policy)
            if hasattr(db, "flush"):
                await db.flush()
            if existing_policies is not None:
                existing_policies[policy_id] = policy
            seen_policies.add(policy_id)
        elif existing_policies is not None and policy_id in existing_policies:
            existing_policy = existing_policies[policy_id]
            if existing_policy.authority_entry_id is None and policy_authority_by_family:
                linked_entry_id = policy_authority_by_family.get(existing_policy.policy_family)
                if linked_entry_id is not None:
                    existing_policy.authority_entry_id = linked_entry_id

        if policy_version_id not in seen_policy_versions:
            policy_version = PolicyVersion(
                id=policy_version_id,
                policy_id=policy_id,
                document_version_id=doc_ver_pk,
                scope=_merge_passage_scopes_bounded([scope], max_length=500),
                audience=audience,
                status=effective_status,
                effective_from=effective_from,
                effective_to=effective_to,
                recorded_at=recorded_at,
                owner=owner,
                approver=approver,
            )
            db.add(policy_version)
            if hasattr(db, "flush"):
                await db.flush()
            if existing_policy_versions is not None:
                existing_policy_versions[policy_version_id] = policy_version
            seen_policy_versions.add(policy_version_id)
        elif (
            existing_policy_versions is not None
            and policy_version_id in existing_policy_versions
        ):
            existing_pv = existing_policy_versions[policy_version_id]
            if existing_pv.status != PolicyLifecycleStatus.WITHDRAWN.value:
                existing_pv.scope = _merge_passage_scopes_bounded(
                    [existing_pv.scope, scope], max_length=500
                )
                existing_roles = [
                    r.strip() for r in (existing_pv.audience or "").split(",") if r.strip()
                ]
                for role in (audience or "").split(","):
                    cleaned_role = role.strip()
                    if cleaned_role and cleaned_role not in existing_roles:
                        existing_roles.append(cleaned_role)
                if existing_roles:
                    existing_pv.audience = ",".join(existing_roles)[:255]
                if not is_locked_withdrawn:
                    existing_pv.status = status
                    existing_pv.effective_from = effective_from
                    existing_pv.effective_to = effective_to
                existing_pv.owner = owner
                existing_pv.approver = approver

        if existing_policy_versions is not None and not policy_version_id.startswith("PV-DOC:"):
            await self._deduplicate_synthetic_policy_versions(
                db,
                real_pv_id=policy_version_id,
                real_policy_id=policy_id,
                doc_ver_pk=doc_ver_pk,
                existing_policy_versions=existing_policy_versions,
                seen_policy_versions=seen_policy_versions,
                existing_policies=existing_policies,
                seen_policies=seen_policies,
            )

        if is_locked_withdrawn and current is not None:
            current.status = PolicyLifecycleStatus.WITHDRAWN.value
            if current.withdrawn_at is None:
                current.withdrawn_at = effective_to or recorded_at or batch_timestamp
            if not (current.withdrawn_by or "").strip():
                raw_withdrawn_by = (approver or owner or submitted_by or "csv_import").strip()
                current.withdrawn_by = (raw_withdrawn_by or "csv_import")[:64]
            if not (current.withdrawal_reason or "").strip():
                current.withdrawal_reason = (
                    f"Imported with withdrawn lifecycle status in batch {batch_id}."
                )
            return current

        if effective_status == PolicyLifecycleStatus.WITHDRAWN.value:
            withdrawn_at: datetime | None = (
                current.withdrawn_at
                if current is not None and current.withdrawn_at is not None
                else (effective_to or recorded_at or batch_timestamp)
            )
            raw_withdrawn_by = (approver or owner or submitted_by or "csv_import").strip()
            withdrawn_by: str | None = (
                current.withdrawn_by
                if current is not None and current.withdrawn_by
                else (raw_withdrawn_by or "csv_import")[:64]
            )
            withdrawal_reason: str | None = (
                current.withdrawal_reason
                if current is not None and current.withdrawal_reason
                else f"Imported with withdrawn lifecycle status in batch {batch_id}."
            )
        else:
            withdrawn_at = None
            withdrawn_by = None
            withdrawal_reason = None

        payload = dict(
            policy_id=policy_id,
            policy_version_id=policy_version_id,
            document_version_id=doc_ver_pk,
            field_name=row.get("field_name") or "",
            field_type=row.get("field_type") or "",
            operator=row.get("operator") or "",
            value=row.get("value") or "",
            unit=row.get("unit") or None,
            currency=row.get("currency") or None,
            approval_role=row.get("approval_role") or "",
            time_limit=row.get("time_limit") or None,
            exception_condition=row.get("exception_condition") or None,
            required_documents=row.get("required_documents") or None,
            source_clause=source_clause,
            scope=scope,
            audience=audience,
            status=effective_status,
            is_tombstoned=False,
            tombstoned_at=None,
            tombstone_batch_id=None,
            withdrawn_at=withdrawn_at,
            withdrawn_by=withdrawn_by,
            withdrawal_reason=withdrawal_reason,
            last_batch_id=batch_id,
            last_batch_timestamp=batch_timestamp,
            source_recorded_at=effective_from,
        )
        if current is None:
            field = CriticalField(id=record_id, **payload)
            db.add(field)
            return field
        for key, value in payload.items():
            setattr(current, key, value)
        return current

    @staticmethod
    def _parse_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    async def list_quarantine(
        self, db: AsyncSession, *, unresolved_only: bool = True
    ) -> list[QuarantineItemResponse]:
        """List quarantined CSV records awaiting steward remediation."""
        stmt = select(QuarantineRow)
        if unresolved_only:
            stmt = stmt.where(QuarantineRow.resolved.is_(False))
        rows = (await db.execute(stmt.order_by(QuarantineRow.id.desc()))).scalars().all()
        return [
            QuarantineItemResponse(
                id=row.id,
                batch_id=row.batch_id,
                row_number=row.row_number,
                record_id=row.record_id,
                reason_code=row.reason_code,
                reason_detail=row.reason_detail,
                resolved=row.resolved,
            )
            for row in rows
        ]
