"""Celery application — background jobs for import, indexing, evaluation."""

import os
from typing import Any

import structlog
from celery import Celery
from celery.signals import task_failure

logger = structlog.get_logger(__name__)

app = Celery(
    "ckpa-worker",
    broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/1"),
    backend=os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/2"),
    include=["src.tasks.import_task", "src.tasks.index_task", "src.tasks.eval_task"],
)

app.conf.timezone = "Asia/Ho_Chi_Minh"
app.conf.enable_utc = False
app.conf.task_acks_late = True
app.conf.task_reject_on_worker_lost = True
app.conf.task_soft_time_limit = 180
app.conf.task_time_limit = 240


@task_failure.connect
def _on_celery_task_failure(
    sender: Any = None,
    task_id: str | None = None,
    exception: BaseException | None = None,
    **_kwargs: Any,
) -> None:
    """Dead-letter structured fault hook logging safe metadata only (zero raw args/secrets)."""
    task_name = getattr(sender, "name", None) or str(sender or "unknown_task")
    logger.error(
        "celery_task_dead_letter_failure",
        task_name=task_name,
        task_id=task_id or "",
        exception_type=type(exception).__name__ if exception is not None else "UnknownError",
    )

app.conf.beat_schedule = {
    # Chạy snapshot staleness check mỗi giờ
    "check-snapshot-staleness": {
        "task": "src.tasks.import_task.check_staleness",
        "schedule": 3600.0,
    },
    # Kích hoạt chính sách scheduled khi tới thời điểm hiệu lực Asia/Ho_Chi_Minh
    "activate-scheduled-policies": {
        "task": "src.tasks.index_task.activate_scheduled_policies",
        "schedule": 60.0,
    },
    # Giám sát uptime OPS 06 (>=99.5%, 08:00-17:00 Asia/Ho_Chi_Minh)
    "probe-ops06-uptime": {
        "task": "src.tasks.index_task.probe_ops06_uptime",
        "schedule": 60.0,
    },
}
