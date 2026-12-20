"""Policy bounded context package — registers Knowledge->Policy read/ingestion ports."""

from src.modules.policy import (
    knowledge_adapter as _policy_knowledge_port_registration,  # noqa: F401
)
