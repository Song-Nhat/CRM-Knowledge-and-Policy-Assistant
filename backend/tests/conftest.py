from collections.abc import Iterator
from contextlib import suppress

import pytest
import redis
from httpx import ASGITransport, AsyncClient

from src.config import settings
from src.main import app
from src.modules.policy.admin.router import service as admin_router_service


def _clear_redis_emergency_key() -> None:
    with suppress(redis.RedisError):
        client = redis.from_url(settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
        try:
            client.delete(settings.EMERGENCY_DISABLE_CACHE_KEY, "ckpa:iam:active_sessions")
        finally:
            client.close()


@pytest.fixture(autouse=True)
def _isolate_emergency_disable_state() -> Iterator[None]:
    """Prevent OPS 05 Redis emergency-disable state from leaking across tests on CI."""
    admin_router_service._emergency_disabled = False
    admin_router_service._emergency_disable_reason = None
    _clear_redis_emergency_key()
    yield
    admin_router_service._emergency_disabled = False
    admin_router_service._emergency_disable_reason = None
    _clear_redis_emergency_key()


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
