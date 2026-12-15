from collections.abc import Iterator

import pytest
import redis
from httpx import ASGITransport, AsyncClient

from src.config import settings
from src.main import app
from src.modules.knowledge.retrieval.cache import get_shared_retrieval_cache
from src.modules.policy.admin.router import service as admin_router_service

_TEST_REDIS_KEY_PATTERNS: tuple[str, ...] = (
    "ckpa:withdrawn:*",
    "ret:*",
    "doc_cache_keys:*",
    "policy_cache_keys:*",
    "search_index_keys:*",
)


_REDIS_UNREACHABLE_URLS: set[str] = set()


def _clear_redis_test_state() -> None:
    url = settings.REDIS_URL
    if url in _REDIS_UNREACHABLE_URLS:
        return
    try:
        client = redis.from_url(url, socket_connect_timeout=0.2, socket_timeout=0.5)
        try:
            client.delete(
                settings.EMERGENCY_DISABLE_CACHE_KEY,
                "ckpa:iam:active_sessions",
                "ckpa:retrieval_cache:epoch",
            )
            batch: list[object] = []
            for pattern in _TEST_REDIS_KEY_PATTERNS:
                for key in client.scan_iter(match=pattern, count=200):
                    batch.append(key)
                    if len(batch) >= 200:
                        client.delete(*batch)
                        batch.clear()
            if batch:
                client.delete(*batch)
        finally:
            client.close()
    except (redis.ConnectionError, redis.TimeoutError, OSError):
        # Cache unreachable Redis URLs for the pytest session so offline runs do not
        # pay 2x socket timeouts on every test setup and teardown.
        _REDIS_UNREACHABLE_URLS.add(url)
    except redis.RedisError:
        pass


@pytest.fixture(autouse=True)
def _isolate_emergency_disable_state() -> Iterator[None]:
    """Prevent OPS 05 emergency-disable & retrieval-cache Redis state from leaking across tests."""
    admin_router_service._emergency_disabled = False
    admin_router_service._emergency_disable_reason = None
    get_shared_retrieval_cache().reset_for_tests()
    _clear_redis_test_state()
    yield
    admin_router_service._emergency_disabled = False
    admin_router_service._emergency_disable_reason = None
    get_shared_retrieval_cache().reset_for_tests()
    _clear_redis_test_state()


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
