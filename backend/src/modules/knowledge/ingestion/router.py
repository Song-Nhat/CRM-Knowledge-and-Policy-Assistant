"""Ingestion HTTP router (/api/v1/ingestion/*) for Base Scope 2-CSV validation & quarantine."""

import logging
from collections.abc import Sequence
from datetime import datetime

from celery import Celery
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db import get_db
from src.modules.knowledge.ingestion.schemas import CsvValidationReport, QuarantineItemResponse
from src.modules.knowledge.ingestion.service import (
    CorpusCeilingExceeded,
    IdempotencyKeyConflict,
    IngestionService,
    StaleBatchRejected,
)
from src.shared.auth import AuthenticatedUser, require_roles
from src.shared.enums import BatchType, UserRole

logger = logging.getLogger(__name__)


class _CeleryIndexingDispatcher:
    """Thin IndexingDispatchPort adapter enqueueing worker index_passages without worker import."""

    def __init__(self) -> None:
        self._celery: Celery | None = None

    def _client(self) -> Celery:
        if self._celery is None:
            self._celery = Celery(
                "ckpa_backend_dispatch",
                broker=settings.CELERY_BROKER_URL,
                backend=settings.CELERY_RESULT_BACKEND,
            )
        return self._celery

    def enqueue_document_versions(self, document_version_ids: Sequence[str]) -> int:
        if not document_version_ids:
            return 0
        count = 0
        client = self._client()
        for dv_id in dict.fromkeys(document_version_ids):
            try:
                client.send_task("src.tasks.index_task.index_passages", args=[dv_id])
                count += 1
            except Exception as exc:  # pragma: no cover - broker unavailable in offline env
                logger.warning("celery_index_dispatch_failed dv_id=%s error=%s", dv_id, exc)
        return count


router = APIRouter()
service = IngestionService(indexing_dispatcher=_CeleryIndexingDispatcher())
MAX_CSV_UPLOAD_BYTES = 10 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 64 * 1024


async def _read_bounded_upload(
    upload: UploadFile, *, max_bytes: int | None = None
) -> bytes:
    """Read an UploadFile in bounded chunks, failing closed with HTTP 413 if > max_bytes."""
    limit = MAX_CSV_UPLOAD_BYTES if max_bytes is None else max_bytes
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds maximum allowed size of {limit} bytes.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/csv/validate", response_model=CsvValidationReport)
async def validate_csv_batch(
    source_type: str = Query(..., pattern="^(passages|critical_fields)$"),
    batch_type: BatchType = Query(default=BatchType.DELTA),
    expected_rows: int | None = Query(default=None, ge=0),
    file: UploadFile = File(...),
    manifest_file: UploadFile | None = File(default=None),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> CsvValidationReport:
    """Dry-run validate a UTF-8 passages or critical_fields CSV batch with DAT 08 quarantine."""
    _ = current_user
    raw_bytes = await _read_bounded_upload(file)
    manifest_bytes = (
        await _read_bounded_upload(manifest_file) if manifest_file is not None else None
    )
    return service.validate_csv_bytes(
        raw_bytes,
        source_type=source_type,
        batch_type=batch_type,
        expected_rows=expected_rows,
        manifest_bytes=manifest_bytes,
    )


@router.post("/csv/import", response_model=CsvValidationReport)
async def import_csv_batch(
    source_type: str = Query(..., pattern="^(passages|critical_fields)$"),
    idempotency_key: str = Query(..., min_length=1, max_length=128),
    batch_type: BatchType = Query(default=BatchType.DELTA),
    expected_rows: int | None = Query(default=None, ge=0),
    file: UploadFile = File(...),
    manifest_file: UploadFile = File(...),
    batch_timestamp: datetime | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> CsvValidationReport:
    """Validate and durably stage accepted rows and quarantine issues for one CSV batch."""
    try:
        raw_bytes = await _read_bounded_upload(file)
        manifest_bytes = await _read_bounded_upload(manifest_file)
        return await service.import_csv_bytes(
            db,
            raw_bytes,
            source_type=source_type,
            batch_type=batch_type,
            expected_rows=expected_rows,
            manifest_bytes=manifest_bytes,
            idempotency_key=idempotency_key,
            submitted_by=current_user.user_id,
            batch_timestamp=batch_timestamp,
            enforce_corpus_ceiling=True,
        )
    except IdempotencyKeyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except StaleBatchRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CorpusCeilingExceeded as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/o1/context/import")
async def import_o1_context(
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> dict[str, str]:
    """Fail closed unless the optional O1 feature has been purchased and enabled."""
    _ = current_user
    if not settings.ENABLE_O1_CONTEXT_IMPORT:
        raise HTTPException(
            status_code=403,
            detail="O1_OPTION_DISABLED_IN_BASE_SCOPE",
        )
    raise HTTPException(
        status_code=501,
        detail="O1_CONTEXT_IMPORTER_NOT_IMPLEMENTED",
    )


@router.get("/quarantine", response_model=list[QuarantineItemResponse])
async def list_quarantined_rows(
    unresolved_only: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> list[QuarantineItemResponse]:
    """Inspect quarantined rows awaiting steward correction."""
    _ = current_user
    return await service.list_quarantine(db, unresolved_only=unresolved_only)
