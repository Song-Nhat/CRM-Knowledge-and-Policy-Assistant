"""Composition-root port registration for cross-bounded-context contracts."""

from __future__ import annotations

from src.shared.contracts import (
    register_default_answer_stale_port,
    register_default_audit_meter_port,
    register_default_critical_field_read_port,
    register_default_policy_ingestion_port,
)


def register_default_ports() -> None:
    """Register all default cross-BC ports at the composition root (idempotent)."""
    from src.modules.answer.stale import AnswerStaleService
    from src.modules.audit.service import AuditService
    from src.modules.policy.knowledge_adapter import get_default_policy_knowledge_adapter

    register_default_answer_stale_port(AnswerStaleService())
    register_default_audit_meter_port(AuditService())
    adapter = get_default_policy_knowledge_adapter()
    register_default_critical_field_read_port(adapter)
    register_default_policy_ingestion_port(adapter)


__all__ = ["register_default_ports"]
