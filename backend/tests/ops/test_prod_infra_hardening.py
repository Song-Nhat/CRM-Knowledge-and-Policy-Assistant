"""Regression and contract tests for production Docker Compose and Nginx hardening."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PROD_COMPOSE_PATH = REPO_ROOT / "docker-compose.prod.yml"
BASE_COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"
NGINX_DEV_CONF_PATH = REPO_ROOT / "infra" / "nginx" / "nginx.conf"
NGINX_PROD_CONF_PATH = REPO_ROOT / "infra" / "nginx" / "nginx.prod.conf"
FRONTEND_MIDDLEWARE_PATH = REPO_ROOT / "frontend" / "src" / "middleware.ts"

API_STRICT_CSP = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none';"
)

IMMUTABLE_PROD_ENV: dict[str, str] = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "ENABLE_ANSWER_STREAMING": "false",
    "ENABLE_O1_CONTEXT_IMPORT": "false",
    "LLM_ALLOW_TRAINING": "false",
    "LLM_ZERO_DATA_RETENTION": "true",
    "LLM_TELEMETRY_ENABLED": "false",
}

HOSTILE_ENV_OVERRIDES: dict[str, str] = {
    "HF_HUB_OFFLINE": "0",
    "TRANSFORMERS_OFFLINE": "0",
    "HF_HUB_DISABLE_TELEMETRY": "0",
    "ENABLE_ANSWER_STREAMING": "true",
    "ENABLE_O1_CONTEXT_IMPORT": "true",
    "LLM_ALLOW_TRAINING": "true",
    "LLM_ZERO_DATA_RETENTION": "false",
    "LLM_TELEMETRY_ENABLED": "true",
}

PYTHON_SERVICES = ("backend", "worker", "beat")
CAP_DROP_SERVICES = ("backend", "worker", "beat", "frontend", "nginx")
NON_NGINX_CAP_DROP_SERVICES = ("backend", "worker", "beat", "frontend")
ALLOWED_NGINX_CAPS = {"NET_BIND_SERVICE", "CHOWN", "SETGID", "SETUID"}
FORBIDDEN_CAPS = {
    "SYS_ADMIN",
    "NET_RAW",
    "NET_ADMIN",
    "SYS_PTRACE",
    "DAC_OVERRIDE",
    "SYS_MODULE",
}

REQUIRED_NON_CSP_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Strict-Transport-Security", "max-age=31536000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "camera=()"),
    ("Cache-Control", "no-store"),
)

REQUIRED_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Strict-Transport-Security", "max-age=31536000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", API_STRICT_CSP),
    ("Permissions-Policy", "camera=()"),
    ("Cache-Control", "no-store"),
)

REQUIRED_PROXY_HIDE_HEADERS: tuple[str, ...] = (
    "Strict-Transport-Security",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Referrer-Policy",
    "Content-Security-Policy",
    "Permissions-Policy",
    "Cache-Control",
)


class _ComposeSafeLoader(yaml.SafeLoader):
    """YAML SafeLoader supporting Docker Compose !override and !reset tags."""


def _construct_compose_tag(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return loader.construct_scalar(node)


_ComposeSafeLoader.add_constructor("!override", _construct_compose_tag)
_ComposeSafeLoader.add_constructor("!reset", _construct_compose_tag)


def _load_prod_compose() -> dict[str, Any]:
    raw = PROD_COMPOSE_PATH.read_text(encoding="utf-8")
    loaded = yaml.load(raw, Loader=_ComposeSafeLoader)
    assert isinstance(loaded, dict), "docker-compose.prod.yml must parse as a YAML mapping"
    return loaded


def _strip_nginx_comments(source: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in source.splitlines())


def _extract_location_block(source: str, location_header: str) -> str:
    """Extract the brace-delimited body for an exact nginx location directive."""
    cleaned = _strip_nginx_comments(source)
    pattern = re.compile(rf"\blocation\s+{re.escape(location_header)}\s*\{{")
    match = pattern.search(cleaned)
    assert match is not None, f"Missing nginx block: location {location_header}"

    start = match.end()
    depth = 1
    idx = start
    while idx < len(cleaned) and depth > 0:
        ch = cleaned[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        idx += 1

    assert depth == 0, f"Unclosed braces in nginx block: location {location_header}"
    return cleaned[start : idx - 1]


def test_prod_compose_pins_all_eight_immutable_env_vars_on_python_services() -> None:
    compose = _load_prod_compose()
    services = compose["services"]

    for service_name in PYTHON_SERVICES:
        env = services[service_name].get("environment", {})
        assert isinstance(env, dict), f"{service_name}.environment must be a mapping"
        for key, expected_value in IMMUTABLE_PROD_ENV.items():
            actual = env.get(key)
            assert actual == expected_value, (
                f"{service_name} must pin {key}={expected_value!r}, got {actual!r}"
            )
            assert "${" not in str(actual), (
                f"{service_name}.{key} must be a literal constant, not interpolated"
            )


def test_prod_compose_drops_all_capabilities_on_app_services() -> None:
    compose = _load_prod_compose()
    services = compose["services"]

    for service_name in CAP_DROP_SERVICES:
        cap_drop = services[service_name].get("cap_drop")
        assert cap_drop == ["ALL"], (
            f"{service_name} must declare cap_drop: ['ALL'], got {cap_drop!r}"
        )

    for service_name in NON_NGINX_CAP_DROP_SERVICES:
        cap_add = services[service_name].get("cap_add") or []
        assert cap_add == [], (
            f"{service_name} must not add Linux capabilities, got {cap_add!r}"
        )


def test_prod_compose_nginx_only_adds_minimal_required_capabilities() -> None:
    compose = _load_prod_compose()
    nginx = compose["services"]["nginx"]
    cap_add = nginx.get("cap_add")
    assert isinstance(cap_add, list), "nginx must declare cap_add as a list"

    cap_set = set(cap_add)
    assert cap_set == ALLOWED_NGINX_CAPS, (
        f"nginx cap_add must equal {sorted(ALLOWED_NGINX_CAPS)}, got {sorted(cap_set)}"
    )
    assert cap_set.isdisjoint(FORBIDDEN_CAPS), (
        f"nginx must not include forbidden capabilities: {sorted(cap_set & FORBIDDEN_CAPS)}"
    )


def test_nginx_prod_conf_has_balanced_braces() -> None:
    cleaned = _strip_nginx_comments(NGINX_PROD_CONF_PATH.read_text(encoding="utf-8"))
    depth = 0
    open_count = 0
    close_count = 0
    for ch in cleaned:
        if ch == "{":
            depth += 1
            open_count += 1
        elif ch == "}":
            depth -= 1
            close_count += 1
            assert depth >= 0, "nginx.prod.conf has an unexpected closing brace '}'"

    assert open_count > 0, "nginx.prod.conf must contain configuration blocks"
    assert open_count == close_count and depth == 0, (
        f"nginx.prod.conf braces are unbalanced: open={open_count}, close={close_count}"
    )


def test_nginx_prod_conf_defines_rate_limit_status_and_zones() -> None:
    cleaned = _strip_nginx_comments(NGINX_PROD_CONF_PATH.read_text(encoding="utf-8"))

    assert re.search(r"\blimit_req_status\s+429\s*;", cleaned), (
        "nginx.prod.conf must set limit_req_status 429;"
    )
    assert re.search(
        r"\blimit_req_zone\s+\$binary_remote_addr\s+zone=answer_limit:[^\s;]+\s+rate=10r/m\s*;",
        cleaned,
    ), "nginx.prod.conf must define answer_limit zone at 10r/m"
    assert re.search(
        r"\blimit_req_zone\s+\$binary_remote_addr\s+zone=api_limit:[^\s;]+\s+rate=60r/m\s*;",
        cleaned,
    ), "nginx.prod.conf must define api_limit zone at 60r/m"


def test_nginx_prod_conf_answer_location_enforces_rate_limit_and_security_headers() -> None:
    source = NGINX_PROD_CONF_PATH.read_text(encoding="utf-8")
    block = _extract_location_block(source, "/api/v1/answer")

    assert re.search(r"\blimit_req\s+zone=answer_limit\b[^;]*;", block), (
        "location /api/v1/answer must apply limit_req zone=answer_limit"
    )
    assert re.search(r"\bproxy_pass\s+http://backend:8000\s*;", block), (
        "location /api/v1/answer must proxy_pass to http://backend:8000"
    )

    for header_name, expected_fragment in REQUIRED_SECURITY_HEADERS:
        header_pattern = re.compile(
            rf'\badd_header\s+{re.escape(header_name)}\s+"[^"]*{re.escape(expected_fragment)}[^"]*"\s+always\s*;'
        )
        assert header_pattern.search(block), (
            f"location /api/v1/answer must preserve add_header {header_name} ... always;"
        )

    for header_name in REQUIRED_PROXY_HIDE_HEADERS:
        hide_pattern = re.compile(rf"\bproxy_hide_header\s+{re.escape(header_name)}\s*;")
        assert hide_pattern.search(block), (
            f"location /api/v1/answer must include proxy_hide_header {header_name};"
        )


def test_nginx_prod_conf_api_location_enforces_rate_limit_and_security_headers() -> None:
    source = NGINX_PROD_CONF_PATH.read_text(encoding="utf-8")
    block = _extract_location_block(source, "/api/")

    assert re.search(r"\blimit_req\s+zone=api_limit\b[^;]*;", block), (
        "location /api/ must apply limit_req zone=api_limit"
    )

    for header_name, expected_fragment in REQUIRED_SECURITY_HEADERS:
        header_pattern = re.compile(
            rf'\badd_header\s+{re.escape(header_name)}\s+"[^"]*{re.escape(expected_fragment)}[^"]*"\s+always\s*;'
        )
        assert header_pattern.search(block), (
            f"location /api/ must preserve add_header {header_name} ... always;"
        )

    for header_name in REQUIRED_PROXY_HIDE_HEADERS:
        hide_pattern = re.compile(rf"\bproxy_hide_header\s+{re.escape(header_name)}\s*;")
        assert hide_pattern.search(block), (
            f"location /api/ must include proxy_hide_header {header_name};"
        )


def test_nginx_prod_conf_forbids_unsafe_inline_anywhere() -> None:
    source = NGINX_PROD_CONF_PATH.read_text(encoding="utf-8")
    assert "unsafe-inline" not in source.lower(), (
        "infra/nginx/nginx.prod.conf must contain zero occurrences of 'unsafe-inline'"
    )


@pytest.mark.parametrize(
    "location_header",
    [
        "= /api/v1/identity/token",
        "/api/v1/answer",
        "/api/",
    ],
)
def test_nginx_prod_conf_api_locations_enforce_exact_strict_csp(
    location_header: str,
) -> None:
    source = NGINX_PROD_CONF_PATH.read_text(encoding="utf-8")
    block = _extract_location_block(source, location_header)

    exact_csp_pattern = re.compile(
        rf'\badd_header\s+Content-Security-Policy\s+"{re.escape(API_STRICT_CSP)}"\s+always\s*;'
    )
    assert exact_csp_pattern.search(block), (
        f"location {location_header} must set exact strict Content-Security-Policy "
        f'"{API_STRICT_CSP}" always;'
    )

    for header_name, expected_fragment in REQUIRED_NON_CSP_SECURITY_HEADERS:
        header_pattern = re.compile(
            rf'\badd_header\s+{re.escape(header_name)}\s+"[^"]*{re.escape(expected_fragment)}[^"]*"\s+always\s*;'
        )
        assert header_pattern.search(block), (
            f"location {location_header} must preserve add_header {header_name} ... always;"
        )


def test_nginx_prod_conf_root_location_passes_through_nextjs_nonce_csp() -> None:
    source = NGINX_PROD_CONF_PATH.read_text(encoding="utf-8")
    block = _extract_location_block(source, "/")

    assert not re.search(r"\badd_header\s+Content-Security-Policy\b", block, re.IGNORECASE), (
        "location / must not set a static add_header Content-Security-Policy so Next.js "
        "per-request nonce CSP passes through untouched"
    )
    assert not re.search(
        r"\bproxy_hide_header\s+Content-Security-Policy\b", block, re.IGNORECASE
    ), "location / must not strip upstream Next.js Content-Security-Policy header"

    for header_name, expected_fragment in REQUIRED_NON_CSP_SECURITY_HEADERS:
        header_pattern = re.compile(
            rf'\badd_header\s+{re.escape(header_name)}\s+"[^"]*{re.escape(expected_fragment)}[^"]*"\s+always\s*;'
        )
        assert header_pattern.search(block), (
            f"location / must preserve add_header {header_name} ... always;"
        )


def test_frontend_middleware_sets_nonce_strict_dynamic_prod_script_src() -> None:
    assert FRONTEND_MIDDLEWARE_PATH.is_file(), (
        f"Missing Next.js CSP middleware: {FRONTEND_MIDDLEWARE_PATH}"
    )
    source = FRONTEND_MIDDLEWARE_PATH.read_text(encoding="utf-8")

    assert re.search(r'response\.headers\.set\(\s*["\']Content-Security-Policy["\']', source), (
        "frontend/src/middleware.ts must set Content-Security-Policy on the response"
    )

    match = re.search(r"isProduction\s*\?\s*`([^`]*)`\s*:\s*`([^`]*)`", source)
    assert match is not None, (
        "frontend/src/middleware.ts must define a production script-src CSP branch"
    )
    prod_script_src = match.group(1)

    assert "script-src" in prod_script_src, (
        f"Production CSP branch must define script-src, got: {prod_script_src!r}"
    )
    assert "'nonce-" in prod_script_src, (
        f"Production script-src must include a per-request 'nonce-...', got: {prod_script_src!r}"
    )
    assert "'strict-dynamic'" in prod_script_src, (
        f"Production script-src must include 'strict-dynamic', got: {prod_script_src!r}"
    )
    assert "'unsafe-inline'" not in prod_script_src, (
        f"Production script-src must not allow 'unsafe-inline', got: {prod_script_src!r}"
    )
    assert "'unsafe-eval'" not in prod_script_src, (
        f"Production script-src must not allow 'unsafe-eval', got: {prod_script_src!r}"
    )


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_merged_prod_compose_resists_hostile_env_overrides(tmp_path: Path) -> None:
    hostile_env_file = tmp_path / "hostile.env"
    hostile_env_file.write_text(
        "\n".join(f"{k}={v}" for k, v in HOSTILE_ENV_OVERRIDES.items()) + "\n",
        encoding="utf-8",
    )
    env_file_overlay = tmp_path / "hostile_env_file_overlay.yml"
    env_file_overlay.write_text(
        "services:\n"
        f"  backend:\n    env_file: !override [{hostile_env_file.as_posix()}]\n"
        f"  worker:\n    env_file: !override [{hostile_env_file.as_posix()}]\n"
        f"  beat:\n    env_file: !override [{hostile_env_file.as_posix()}]\n"
        f"  frontend:\n    env_file: !override [{hostile_env_file.as_posix()}]\n",
        encoding="utf-8",
    )

    proc_env = os.environ.copy()
    proc_env.update(
        {
            "APP_SECRET_KEY": "test-secret-key-for-compose-config-only",
            "POSTGRES_PASSWORD": "test-postgres-password-only",
            "REDIS_PASSWORD": "test-redis-password-only",
            "CORS_ORIGINS": "https://ckpa.songnhat.local",
        }
    )
    proc_env.update(HOSTILE_ENV_OVERRIDES)

    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(BASE_COMPOSE_PATH),
            "-f",
            str(PROD_COMPOSE_PATH),
            "-f",
            str(env_file_overlay),
            "--profile",
            "app",
            "config",
            "--format",
            "json",
        ],
        cwd=REPO_ROOT,
        env=proc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            f"docker compose config failed (exit {result.returncode}): {result.stderr.strip()}",
            pytrace=False,
        )

    config = json.loads(result.stdout)
    services = config["services"]

    for service_name in PYTHON_SERVICES:
        env = services[service_name]["environment"]
        for key, expected_value in IMMUTABLE_PROD_ENV.items():
            assert env.get(key) == expected_value, (
                f"Merged prod config for {service_name} failed to pin {key}={expected_value!r}, "
                f"got {env.get(key)!r}"
            )

    for service_name in CAP_DROP_SERVICES:
        assert services[service_name].get("cap_drop") == ["ALL"], service_name

    nginx_caps = set(services["nginx"].get("cap_add", []))
    assert nginx_caps == ALLOWED_NGINX_CAPS
    assert nginx_caps.isdisjoint(FORBIDDEN_CAPS)


def test_prod_compose_pins_frontend_dev_login_build_arg_false() -> None:
    compose = _load_prod_compose()
    frontend = compose["services"]["frontend"]
    build_args = frontend.get("build", {}).get("args", {})
    assert isinstance(build_args, dict), "frontend.build.args must be a mapping"

    actual = build_args.get("NEXT_PUBLIC_ENABLE_DEV_LOGIN")
    assert actual == "false", (
        "frontend.build.args.NEXT_PUBLIC_ENABLE_DEV_LOGIN must be pinned to 'false', "
        f"got {actual!r}"
    )
    assert "${" not in str(actual), (
        "frontend.build.args.NEXT_PUBLIC_ENABLE_DEV_LOGIN must be a literal constant"
    )


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_merged_prod_compose_resists_hostile_dev_login_override(tmp_path: Path) -> None:
    hostile_env_file = tmp_path / "hostile_frontend.env"
    hostile_env_file.write_text("NEXT_PUBLIC_ENABLE_DEV_LOGIN=true\n", encoding="utf-8")
    env_file_overlay = tmp_path / "hostile_frontend_overlay.yml"
    env_file_overlay.write_text(
        "services:\n"
        f"  backend:\n    env_file: !override [{hostile_env_file.as_posix()}]\n"
        f"  worker:\n    env_file: !override [{hostile_env_file.as_posix()}]\n"
        f"  beat:\n    env_file: !override [{hostile_env_file.as_posix()}]\n"
        f"  frontend:\n    env_file: !override [{hostile_env_file.as_posix()}]\n",
        encoding="utf-8",
    )

    proc_env = os.environ.copy()
    proc_env.update(
        {
            "APP_SECRET_KEY": "test-secret-key-for-compose-config-only",
            "POSTGRES_PASSWORD": "test-postgres-password-only",
            "REDIS_PASSWORD": "test-redis-password-only",
            "CORS_ORIGINS": "https://ckpa.songnhat.local",
            "NEXT_PUBLIC_ENABLE_DEV_LOGIN": "true",
        }
    )

    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(BASE_COMPOSE_PATH),
            "-f",
            str(PROD_COMPOSE_PATH),
            "-f",
            str(env_file_overlay),
            "--profile",
            "app",
            "config",
            "--format",
            "json",
        ],
        cwd=REPO_ROOT,
        env=proc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            f"docker compose config failed (exit {result.returncode}): {result.stderr.strip()}",
            pytrace=False,
        )

    config = json.loads(result.stdout)
    frontend_build_args = config["services"]["frontend"]["build"]["args"]
    assert frontend_build_args.get("NEXT_PUBLIC_ENABLE_DEV_LOGIN") == "false", (
        "Merged prod config failed to keep frontend.build.args.NEXT_PUBLIC_ENABLE_DEV_LOGIN "
        f"pinned to 'false', got {frontend_build_args.get('NEXT_PUBLIC_ENABLE_DEV_LOGIN')!r}"
    )


# ---------------------------------------------------------------------------
# Spec 031 (T009 / FR-004, SC-002): Dev Nginx (infra/nginx/nginx.conf) CSP parity
# ---------------------------------------------------------------------------


def test_nginx_dev_conf_has_balanced_braces_and_forbids_unsafe_inline() -> None:
    source = NGINX_DEV_CONF_PATH.read_text(encoding="utf-8")
    cleaned = _strip_nginx_comments(source)

    assert "unsafe-inline" not in source.lower(), (
        "infra/nginx/nginx.conf must contain zero occurrences of 'unsafe-inline'"
    )

    depth = 0
    open_count = 0
    close_count = 0
    for ch in cleaned:
        if ch == "{":
            depth += 1
            open_count += 1
        elif ch == "}":
            depth -= 1
            close_count += 1
            assert depth >= 0, "nginx.conf has an unexpected closing brace '}'"

    assert open_count > 0
    assert open_count == close_count and depth == 0


def test_nginx_dev_conf_root_location_passes_through_nextjs_nonce_csp() -> None:
    """location / must emit neither static CSP nor proxy_hide_header CSP."""
    source = NGINX_DEV_CONF_PATH.read_text(encoding="utf-8")
    block = _extract_location_block(source, "/")

    assert not re.search(r"\badd_header\s+Content-Security-Policy\b", block, re.IGNORECASE), (
        "dev nginx location / must not set add_header Content-Security-Policy so Next.js "
        "per-request nonce CSP passes through untouched"
    )
    assert not re.search(
        r"\bproxy_hide_header\s+Content-Security-Policy\b", block, re.IGNORECASE
    ), "dev nginx location / must not hide upstream Next.js Content-Security-Policy header"

    for header_name, expected_fragment in (
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "no-referrer"),
        ("Cache-Control", "no-store"),
    ):
        header_pattern = re.compile(
            rf'\badd_header\s+{re.escape(header_name)}\s+"[^"]*{re.escape(expected_fragment)}[^"]*"\s+always\s*;'
        )
        assert header_pattern.search(block), (
            f"dev nginx location / must preserve add_header {header_name} ... always;"
        )


@pytest.mark.parametrize(
    "location_header",
    [
        "= /api/v1/identity/token",
        "/api/",
    ],
)
def test_nginx_dev_conf_api_locations_enforce_strict_csp_and_hide_upstream_csp(
    location_header: str,
) -> None:
    """API routes in dev Nginx must enforce exact API_STRICT_CSP and hide upstream CSP."""
    source = NGINX_DEV_CONF_PATH.read_text(encoding="utf-8")
    block = _extract_location_block(source, location_header)

    exact_csp_pattern = re.compile(
        rf'\badd_header\s+Content-Security-Policy\s+"{re.escape(API_STRICT_CSP)}"\s+always\s*;'
    )
    assert exact_csp_pattern.search(block), (
        f"dev nginx location {location_header} must enforce exact API_STRICT_CSP"
    )
    assert re.search(r"\bproxy_hide_header\s+Content-Security-Policy\s*;", block), (
        f"dev nginx location {location_header} must include "
        "proxy_hide_header Content-Security-Policy;"
    )


def test_nginx_dev_conf_health_location_hides_upstream_csp_and_server_sets_strict_csp() -> None:
    """location /health must hide upstream CSP so server-level strict API CSP governs it."""
    source = NGINX_DEV_CONF_PATH.read_text(encoding="utf-8")
    cleaned = _strip_nginx_comments(source)

    health_block = _extract_location_block(source, "/health")
    assert re.search(r"\bproxy_hide_header\s+Content-Security-Policy\s*;", health_block), (
        "dev nginx location /health must include proxy_hide_header Content-Security-Policy;"
    )

    server_strict_csp = re.compile(
        rf'\badd_header\s+Content-Security-Policy\s+"{re.escape(API_STRICT_CSP)}"\s+always\s*;'
    )
    assert server_strict_csp.search(cleaned), (
        "dev nginx must define API_STRICT_CSP at server/API scope"
    )

