"""Audit bounded context package — registers default AuditMeterPort on import."""

from src.modules.audit import service as _audit_port_registration  # noqa: F401
