"""Structured application logging configuration."""

import logging

import structlog

from src.config import settings


def _resolve_log_level() -> int:
    raw_name = str(getattr(settings, "LOG_LEVEL", "INFO") or "INFO").strip().upper()
    candidate = getattr(logging, raw_name, None)
    return candidate if isinstance(candidate, int) else logging.INFO


def build_stdlib_formatter() -> logging.Formatter:
    """Build stdlib logging formatter matching staging/production JSON or local text output."""
    env_norm = settings.APP_ENV.strip().lower()
    if env_norm in {"staging", "production"}:
        return structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
            foreign_pre_chain=[
                structlog.contextvars.merge_contextvars,
                structlog.stdlib.ExtraAdder(),
                structlog.stdlib.add_log_level,
                structlog.stdlib.add_logger_name,
                structlog.processors.TimeStamper(fmt="iso"),
            ],
        )
    return logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")


def configure_logging() -> None:
    """Configure structlog renderer and filtering level without mutating root logging."""
    level = _resolve_log_level()
    env_norm = settings.APP_ENV.strip().lower()
    processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
    ]
    if env_norm in {"staging", "production"}:
        processors.extend(
            [
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ]
        )
    else:
        processors.append(structlog.dev.ConsoleRenderer())
    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
    )
