"""SEC-06 Infrastructure & Runtime Security Hardening tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from jose import jwt
from redis.exceptions import RedisError

import src.shared.auth as auth_module
from src.config import Settings, settings
from src.main import _build_app_docs_urls, app, create_app
from src.shared.auth import is_token_revoked, revoke_access_token, verify_access_token

REPO_ROOT = Path(__file__).resolve().parents[3]


def _hardened_settings_kwargs(env: str, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "APP_ENV": env,
        "APP_SECRET_KEY": "s" * 32,
        "ISOLATED_VPC_NETWORK": "songnhat-prod-vpc" if env == "production" else "ckpa_staging_net",
        "DATABASE_URL": "postgresql+asyncpg://ckpa_svc:StrongPass99!@db.internal:5432/ckpa_app",
        "REDIS_URL": "redis://:StrongRedis99!@redis.internal:6379/0",
        "CELERY_BROKER_URL": "redis://:StrongRedis99!@redis.internal:6379/1",
        "CELERY_RESULT_BACKEND": "redis://:StrongRedis99!@redis.internal:6379/2",
        "CORS_ORIGINS": ["https://crm.songnhat.vn"],
        "OIDC_ISSUER": "https://sso.songnhat.vn/oauth2",
        "OIDC_AUDIENCE": "ckpa-crm-api",
        "OIDC_JWKS_JSON": '{"keys":[{"kty":"RSA","kid":"k1"}]}',
        "LOCAL_ONNX_STRICT_STARTUP": True,
    }
    base.update(overrides)
    return base


def test_production_accepts_prod_vpc_and_hardened_settings() -> None:
    cfg = Settings(**_hardened_settings_kwargs("production"))
    report = cfg.verify_sec06_test_prod_isolation()
    assert report["app_env"] == "production"
    assert report["isolated_from_production"] is False


def test_production_rejects_empty_vpc_network() -> None:
    cfg = Settings(**_hardened_settings_kwargs("production", ISOLATED_VPC_NETWORK="   "))
    with pytest.raises(ValueError, match="SEC 06 violation"):
        cfg.verify_sec06_test_prod_isolation()


def test_staging_accepts_hardened_non_prod_settings() -> None:
    cfg = Settings(**_hardened_settings_kwargs("staging"))
    report = cfg.verify_sec06_test_prod_isolation()
    assert report["app_env"] == "staging"
    assert report["isolated_from_production"] is True


def test_staging_still_rejects_prod_vpc_and_prod_db_host() -> None:
    bad_vpc = Settings(**_hardened_settings_kwargs("staging", ISOLATED_VPC_NETWORK="songnhat-prod"))
    with pytest.raises(ValueError, match="SEC 06 violation"):
        bad_vpc.verify_sec06_test_prod_isolation()

    bad_db = Settings(
        **_hardened_settings_kwargs(
            "staging",
            DATABASE_URL="postgresql+asyncpg://u:StrongPass99!@prod-db.songnhat.vn:5432/ckpa",
        )
    )
    with pytest.raises(ValueError, match="SEC 06 violation"):
        bad_db.verify_sec06_test_prod_isolation()


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize(
    "bad_db_url",
    [
        "postgresql+asyncpg://ckpa:ckpa_pass@db.internal:5432/ckpa_app",
        "postgresql+asyncpg://ckpa_svc:StrongPass99!@localhost:5432/ckpa_app",
        "postgresql+asyncpg://ckpa_svc:StrongPass99!@db.internal:5432/ckpa_test",
    ],
)
def test_staging_and_production_reject_dev_db_urls(env: str, bad_db_url: str) -> None:
    cfg = Settings(**_hardened_settings_kwargs(env, DATABASE_URL=bad_db_url))
    with pytest.raises(ValueError, match="SEC 06 violation"):
        cfg.verify_sec06_test_prod_isolation()


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize(
    "bad_redis_url",
    [
        "redis://redis.internal:6379/0",
        "redis://:@redis.internal:6379/0",
    ],
)
def test_staging_and_production_reject_unauthenticated_redis(env: str, bad_redis_url: str) -> None:
    cfg = Settings(**_hardened_settings_kwargs(env, REDIS_URL=bad_redis_url))
    with pytest.raises(ValueError, match="SEC 06 violation"):
        cfg.verify_sec06_test_prod_isolation()


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize("field_name", ["CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"])
@pytest.mark.parametrize(
    "bad_celery_url",
    [
        "redis://redis.internal:6379/1",
        "rediss://redis.internal:6379/1",
        "redis://:@redis.internal:6379/1",
    ],
)
def test_staging_and_production_reject_unauthenticated_celery_redis(
    env: str, field_name: str, bad_celery_url: str
) -> None:
    cfg = Settings(**_hardened_settings_kwargs(env, **{field_name: bad_celery_url}))
    with pytest.raises(ValueError, match="SEC 06 violation"):
        cfg.verify_sec06_test_prod_isolation()


def test_staging_and_production_allow_non_redis_celery_urls() -> None:
    cfg = Settings(
        **_hardened_settings_kwargs(
            "production",
            CELERY_BROKER_URL="amqp://rabbit.internal:5672//",
            CELERY_RESULT_BACKEND="rpc://",
        )
    )
    report = cfg.verify_sec06_test_prod_isolation()
    assert report["app_env"] == "production"


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize(
    "bad_cors",
    [
        ["*"],
        ["https://*.songnhat.vn"],
        ["http://localhost:3000"],
        ["http://127.0.0.1:3000"],
    ],
)
def test_staging_and_production_reject_unsafe_cors_origins(
    env: str, bad_cors: list[str]
) -> None:
    cfg = Settings(**_hardened_settings_kwargs(env, CORS_ORIGINS=bad_cors))
    with pytest.raises(ValueError, match="SEC 06 violation"):
        cfg.verify_sec06_test_prod_isolation()


    for field_name, bad_val in (
        ("OIDC_ISSUER", "   "),
        ("OIDC_AUDIENCE", ""),
    ):
        cfg = Settings(**_hardened_settings_kwargs("production", **{field_name: bad_val}))
        with pytest.raises(ValueError, match="SEC 06 violation"):
            cfg.verify_sec06_test_prod_isolation()

    cfg_no_verifier = Settings(
        **_hardened_settings_kwargs("staging", OIDC_JWKS_JSON="", OIDC_SHARED_SECRET="")
    )
    with pytest.raises(ValueError, match="SEC 06 violation"):
        cfg_no_verifier.verify_sec06_test_prod_isolation()


def test_security_headers_middleware_and_api_no_store() -> None:
    client = TestClient(app)

    health_res = client.get("/health")
    assert health_res.status_code == 200
    assert health_res.headers["X-Content-Type-Options"] == "nosniff"
    assert health_res.headers["X-Frame-Options"] == "DENY"
    assert health_res.headers["Referrer-Policy"] == "no-referrer"
    assert "Strict-Transport-Security" not in health_res.headers
    assert health_res.headers.get("Cache-Control") != "no-store"

    api_res = client.get("/api/v1/identity/me")
    assert api_res.status_code == 401
    assert api_res.headers["X-Content-Type-Options"] == "nosniff"
    assert api_res.headers["X-Frame-Options"] == "DENY"
    assert api_res.headers["Referrer-Policy"] == "no-referrer"
    assert api_res.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_hsts_and_disabled_docs_in_staging_and_production(env: str) -> None:
    assert _build_app_docs_urls(env) == {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }
    assert _build_app_docs_urls("development") == {
        "docs_url": "/docs",
        "redoc_url": "/redoc",
        "openapi_url": "/openapi.json",
    }

    hardened_app = create_app(app_env=env)
    client = TestClient(hardened_app)

    health_res = client.get("/health")
    assert health_res.status_code == 200
    assert health_res.headers["Strict-Transport-Security"] == (
        "max-age=31536000; includeSubDomains"
    )

    for doc_path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(doc_path).status_code == 404

    dev_client = TestClient(create_app(app_env="development"))
    assert dev_client.get("/openapi.json").status_code == 200


class _FailingRedis:
    def exists(self, _key: str) -> int:
        raise RedisError("Redis unavailable")

    def set(self, _key: str, _value: str, ex: int | None = None) -> bool:
        _ = ex
        raise RedisError("Redis unavailable")


def test_staging_enforces_fail_closed_jwt_revocation_and_jti(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "s" * 32)
    monkeypatch.setattr(auth_module, "get_iam_redis_client", lambda: _FailingRedis())

    with pytest.raises(HTTPException) as revoke_check_exc:
        is_token_revoked("jti-staging-1")
    assert revoke_check_exc.value.status_code == 503

    with pytest.raises(HTTPException) as revoke_set_exc:
        revoke_access_token("jti-staging-1", None)
    assert revoke_set_exc.value.status_code == 503

    token_without_jti = jwt.encode(
        {
            "sub": "u-staging",
            "email": "u.staging@songnhat.vn",
            "roles": ["reader"],
            "env": "staging",
        },
        settings.APP_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    with pytest.raises(HTTPException) as missing_jti_exc:
        verify_access_token(token_without_jti)
    assert missing_jti_exc.value.status_code == 401


def test_dockerfiles_use_non_root_users() -> None:
    for rel_path in ("backend/Dockerfile", "worker/Dockerfile"):
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert "appuser" in text
        assert "chown -R appuser:appuser /app" in text
        assert re.search(r"(?m)^USER\s+appuser\s*$", text)

    fe_text = (REPO_ROOT / "frontend/Dockerfile").read_text(encoding="utf-8")
    assert "chown -R node:node /app" in fe_text
    assert re.search(r"(?m)^USER\s+node\s*$", fe_text)


def test_docker_compose_loopback_and_prod_overlay_contracts() -> None:
    dev_compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    # Every published port mapping must bind strictly to 127.0.0.1 in local dev.
    port_mappings = re.findall(r'^\s*-\s*"?([^"\n]+:\d+)"?\s*$', dev_compose, flags=re.M)
    assert len(port_mappings) >= 5
    for mapping in port_mappings:
        assert mapping.startswith("127.0.0.1:"), f"Non-loopback port mapping: {mapping}"
    assert "${POSTGRES_PASSWORD:-ckpa_pass}" in dev_compose
    assert "REDIS_PASSWORD" in dev_compose
    assert "redis://${REDIS_PASSWORD:+:${REDIS_PASSWORD}@}redis:6379/0" in dev_compose
    assert "redis://${REDIS_PASSWORD:+:${REDIS_PASSWORD}@}redis:6379/1" in dev_compose
    assert "redis://${REDIS_PASSWORD:+:${REDIS_PASSWORD}@}redis:6379/2" in dev_compose
    assert "-s /tmp/celerybeat-schedule" in dev_compose

    prod_compose = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert prod_compose.count("ports: !reset []") >= 4
    assert "80:80" in prod_compose
    assert "443:443" in prod_compose
    assert "POSTGRES_PASSWORD:?" in prod_compose
    assert "REDIS_PASSWORD:?" in prod_compose
    assert "APP_SECRET_KEY:?" in prod_compose
    assert "CORS_ORIGINS:?" in prod_compose
    assert prod_compose.count('NEXT_PUBLIC_API_URL: "${NEXT_PUBLIC_API_URL:-}"') == 2
    assert "--requirepass" in prod_compose
    assert "nginx.prod.conf:" in prod_compose
    assert ":/etc/nginx/certs:ro" in prod_compose
    assert prod_compose.count("${CKPA_MODELS_HOST_DIR:-./models_cache}:/opt/ckpa/models:ro") == 2

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "vietnamese-embedding" in env_example
    assert "multilingual-e5-small" not in env_example
    assert "mmarco-minilm-reranker" not in env_example
    assert "NGINX_SERVER_NAME=" in env_example


def test_nginx_configs_enforce_security_headers_and_tls() -> None:
    dev_nginx = (REPO_ROOT / "infra/nginx/nginx.conf").read_text(encoding="utf-8")
    assert "server_tokens off;" in dev_nginx
    assert 'X-Content-Type-Options "nosniff"' in dev_nginx
    assert 'X-Frame-Options "DENY"' in dev_nginx
    assert 'Referrer-Policy "no-referrer"' in dev_nginx

    prod_nginx = (REPO_ROOT / "infra/nginx/nginx.prod.conf").read_text(encoding="utf-8")
    assert "server_tokens off;" in prod_nginx
    assert "return 301 https://$host$request_uri;" in prod_nginx
    assert "listen 443 ssl;" in prod_nginx
    assert "TLSv1.2 TLSv1.3" in prod_nginx
    assert "/etc/nginx/certs/fullchain.pem" in prod_nginx
    assert "/etc/nginx/certs/privkey.pem" in prod_nginx
    assert 'Strict-Transport-Security "max-age=31536000; includeSubDomains"' in prod_nginx
    assert 'X-Content-Type-Options "nosniff"' in prod_nginx
    assert 'X-Frame-Options "DENY"' in prod_nginx
    assert 'Referrer-Policy "no-referrer"' in prod_nginx
    assert 'Cache-Control "no-store"' in prod_nginx
    assert "X-Forwarded-Proto $scheme;" in prod_nginx

    for cfg_text in (dev_nginx, prod_nginx):
        for header in (
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
            "Strict-Transport-Security",
            "Cache-Control",
        ):
            assert f"proxy_hide_header {header};" in cfg_text
