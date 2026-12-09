"""Lightweight PII-free pipeline stage telemetry callbacks (adapted from RAG-Anything)."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PipelineStageEvent:
    """Immutable non-PII record emitted for a RAG pipeline stage."""

    event_type: str
    stage: str
    duration_ms: float = 0.0
    outcome: str = "ok"
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_vnd: float = 0.0
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.duration_ms < 0.0:
            raise ValueError("duration_ms must be >= 0.0")
        if self.input_tokens < 0 or self.output_tokens < 0:
            raise ValueError("token counts must be >= 0")
        if self.estimated_cost_vnd < 0.0:
            raise ValueError("estimated_cost_vnd must be >= 0.0")

    def to_dict(self) -> dict[str, object]:
        return {
            "event_type": self.event_type,
            "stage": self.stage,
            "duration_ms": round(self.duration_ms, 2),
            "outcome": self.outcome,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_cost_vnd": round(self.estimated_cost_vnd, 2),
            "timestamp": self.timestamp,
            "metadata": dict(self.metadata),
        }


class PipelineCallback:
    """Base observer hook for RAG pipeline stages; subclasses override on_event."""

    def on_event(self, event: PipelineStageEvent) -> None:
        """Handle a non-PII pipeline stage event."""


class MetricsCollectorCallback(PipelineCallback):
    """In-memory thread-safe callback collecting stage events for telemetry and tests."""

    def __init__(self, *, max_events: int = 1000) -> None:
        self._lock = threading.Lock()
        self._max_events = max(1, max_events)
        self._events: list[PipelineStageEvent] = []

    def on_event(self, event: PipelineStageEvent) -> None:
        with self._lock:
            self._events.append(event)
            if len(self._events) > self._max_events:
                del self._events[: len(self._events) - self._max_events]

    @property
    def events(self) -> tuple[PipelineStageEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class CallbackManager:
    """Thread-safe observer registry that never lets callback errors break RAG execution."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._callbacks: list[PipelineCallback] = []

    def register(self, callback: PipelineCallback) -> None:
        with self._lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

    def unregister(self, callback: PipelineCallback) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def emit(self, event: PipelineStageEvent) -> None:
        with self._lock:
            listeners = tuple(self._callbacks)
        for listener in listeners:
            try:
                listener.on_event(event)
            except Exception as exc:  # pragma: no cover - defensive isolation
                logger.warning("pipeline_callback_error: %s", exc)
