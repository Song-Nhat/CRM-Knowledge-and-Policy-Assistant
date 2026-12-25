from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlparse

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_ROOT.parent
_DEFAULT_OPT_MODELS_DIR = Path("/opt/ckpa/models")
_MODEL_SUBDIRS = ("vietnamese-embedding", "bge-reranker-v2-m3")


def _has_model_artifacts(path: Path) -> bool:
    return path.is_dir() and (path / "tokenizer.json").is_file() and any(path.glob("*.onnx"))


def _models_candidates() -> tuple[Path, ...]:
    return (Path("models"), _BACKEND_ROOT / "models", _REPO_ROOT / "models")


def _models_cache_candidates() -> tuple[Path, ...]:
    return (Path("models_cache"), _BACKEND_ROOT / "models_cache", _REPO_ROOT / "models_cache")


def _resolve_default_models_root() -> str:
    """Resolve default local models root (/opt/ckpa/models, models/, then models_cache/)."""
    if any(_has_model_artifacts(_DEFAULT_OPT_MODELS_DIR / sub) for sub in _MODEL_SUBDIRS):
        return "/opt/ckpa/models"
    for base in _models_candidates():
        if any(_has_model_artifacts(base / sub) for sub in _MODEL_SUBDIRS):
            return str(base.resolve())
    for cache_dir in _models_cache_candidates():
        if any(_has_model_artifacts(cache_dir / sub) for sub in _MODEL_SUBDIRS):
            return str(cache_dir.resolve())
    if _DEFAULT_OPT_MODELS_DIR.is_dir():
        return "/opt/ckpa/models"
    for base in _models_candidates():
        if any((base / sub).is_dir() for sub in _MODEL_SUBDIRS):
            return str(base.resolve())
    for cache_dir in _models_cache_candidates():
        if cache_dir.is_dir():
            return str(cache_dir.resolve())
    return "/opt/ckpa/models"


def _resolve_default_model_dir(subdir: str) -> str:
    """Resolve default subdir, falling back to models_cache/ when models/ is absent."""
    models_candidates = tuple(base / subdir for base in _models_candidates())
    opt_candidate = _DEFAULT_OPT_MODELS_DIR / subdir
    cache_candidates = tuple(cache_dir / subdir for cache_dir in _models_cache_candidates())

    if any(_has_model_artifacts(cand) for cand in models_candidates):
        return f"models/{subdir}"
    if _has_model_artifacts(opt_candidate):
        return str(opt_candidate)
    for cand in cache_candidates:
        if _has_model_artifacts(cand):
            return str(cand.resolve())

    if any(cand.is_dir() for cand in models_candidates):
        return f"models/{subdir}"
    if _DEFAULT_OPT_MODELS_DIR.is_dir():
        return f"models/{subdir}"
    for cand in cache_candidates:
        if cand.is_dir():
            return str(cand.resolve())
    return f"models/{subdir}"


def _resolve_default_manifest_path() -> str:
    """Resolve default manifest path, falling back to /opt/ckpa/models or models_cache if needed."""
    default_candidates = tuple(base / "model_manifest.json" for base in _models_candidates())
    if any(cand.is_file() for cand in default_candidates):
        return "models/model_manifest.json"
    for cand in (
        _DEFAULT_OPT_MODELS_DIR / "model_manifest.json",
        *(cache_dir / "model_manifest.json" for cache_dir in _models_cache_candidates()),
    ):
        if cand.is_file():
            return str(cand.resolve())
    return "models/model_manifest.json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=[".env", "../.env"], extra="ignore")

    APP_ENV: str = "development"
    APP_SECRET_KEY: str = "change-me"
    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    DATABASE_URL: str = "postgresql+asyncpg://ckpa:ckpa_pass@localhost:5432/ckpa_db"
    DATABASE_POOL_SIZE: int = 10
    SQL_ECHO: bool = False

    REDIS_URL: str = "redis://localhost:6379/0"

    LLM_PROVIDER: str = "openai"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4o"
    LLM_BASE_URL: str = ""
    LLM_REASONING_EFFORT: str = ""
    LLM_MAX_INPUT_TOKENS: int = 6000
    LLM_MAX_OUTPUT_TOKENS: int = 900
    LLM_MAX_CALLS_PER_MONTH: int = 2000
    LLM_REQUEST_TIMEOUT_SECONDS: int = 20
    LLM_ALLOW_TRAINING: bool = False
    LLM_ZERO_DATA_RETENTION: bool = True
    LLM_TELEMETRY_ENABLED: bool = False

    # --- SEC 06 Dev/Test vs Production Isolation Boundaries (VPC/DB/Storage/Keys) ---
    ISOLATED_VPC_NETWORK: str = "ckpa_g1_isolated_net"
    PROD_DATABASE_HOST_DENYLIST: tuple[str, ...] = (
        "prod-db.songnhat.vn",
        "rds.prod.songnhat.internal",
    )
    PROD_STORAGE_PATH_DENYLIST: tuple[str, ...] = (
        "s3://songnhat-prod",
        "/var/lib/ckpa-prod",
        "prod_storage",
    )
    INSECURE_DEFAULT_SECRETS: tuple[str, ...] = (
        "change-me",
        "change-me-in-production",
        "",
    )

    # --- RFP / SRS Runtime Bounds (Base Scope Only) ---
    APP_TIMEZONE: str = "Asia/Ho_Chi_Minh"
    ENABLE_ANSWER_STREAMING: bool = False

    LLM_MAX_CALLS_PER_PACKAGE: int = 2
    LLM_REPAIR_ENABLED: bool = True
    LLM_REPAIR_MAX_ELAPSED_MS: int = 12000
    LLM_CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = 5
    LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS: float = 30.0
    LLM_INPUT_COST_PER_1M_VND: float = 63500.0
    LLM_OUTPUT_COST_PER_1M_VND: float = 254000.0
    ANSWER_SYSTEM_PROMPT_PATH: str = "prompts/answer_system_vi.txt"
    ANSWER_MAX_PASSAGES: int = 8
    ANSWER_MAX_PACKAGES_PER_MONTH: int = 1000
    PASSAGE_MAX_CHARS: int = 6000

    CORPUS_MAX_DOCUMENTS: int = 30
    CORPUS_MAX_PASSAGES: int = 300
    CORPUS_MAX_CRITICAL_FIELDS: int = 50

    IMPORT_OUTPUT_DIR: str = "data/output"
    IMPORT_MAX_ROWS_PER_BATCH: int = 500
    IMPORT_SNAPSHOT_STALENESS_HOURS: int = 25
    INGESTION_AUTO_INDEX_ENABLED: bool = True
    ENABLE_O1_CONTEXT_IMPORT: bool = False

    CACHE_WITHDRAWAL_MAX_SECONDS: int = 300
    EMERGENCY_DISABLE_CACHE_KEY: str = "ckpa:emergency_disable"
    OPS_LATENCY_P95_SECONDS: int = 25
    PILOT_MAX_NAMED_USERS: int = 20
    PILOT_MAX_CONCURRENT_SESSIONS: int = 5
    SUPPORT_HOURS_START: str = "08:00"
    SUPPORT_HOURS_END: str = "17:00"

    EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_DIM: int = 1536
    EMBEDDING_RUNTIME_ENABLED: bool = False
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_BASE_URL: str = ""
    EMBEDDING_TIMEOUT_SECONDS: float = 3.0

    # --- Local Offline ONNX Hybrid Retrieval & Pluggable Cross-Encoder Reranking (Spec 021) ---
    LOCAL_ONNX_RETRIEVAL_ENABLED: bool = True
    LOCAL_RERANKER_ENABLED: bool = False
    LOCAL_ONNX_STRICT_STARTUP: bool = False
    LOCAL_ONNX_EXECUTION_PROVIDER: Literal["cpu", "cuda"] = "cpu"
    LOCAL_MODEL_MANIFEST_PATH: str = "models/model_manifest.json"
    LOCAL_MODELS_DIR: str = "/opt/ckpa/models"
    LOCAL_EMBEDDING_MODEL_DIR: str = "models/vietnamese-embedding"
    LOCAL_RERANKER_MODEL_DIR: str = "models/bge-reranker-v2-m3"
    LOCAL_ONNX_INTRA_THREADS: int = 4
    LOCAL_GPU_MEM_LIMIT_MB: int = 2560
    LOCAL_EMBEDDING_MIN_COSINE: float | None = None
    LOCAL_RERANKER_MIN_LOGIT: float | None = None
    LOCAL_RERANKER_MAX_LENGTH: int | None = None
    LOCAL_EMBEDDING_PREWARM_ENABLED: bool = True
    LOCAL_RERANKER_QUEUE_TIMEOUT_SECONDS: float = 5.0
    RETRIEVAL_RERANK_CANDIDATES: int = 25
    RETRIEVAL_RERANK_FUSION_MODE: Literal["pure_rerank", "hybrid_calibrated"] = "pure_rerank"
    RETRIEVAL_RERANK_LOGIT_TEMP: float = 2.0

    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    OIDC_ISSUER: str = ""
    OIDC_AUDIENCE: str = ""
    OIDC_SHARED_SECRET: str = ""
    OIDC_JWKS_JSON: str = ""
    OIDC_ALGORITHMS: list[str] = ["RS256", "HS256"]

    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    @model_validator(mode="after")
    def _apply_local_model_fallbacks(self) -> Self:
        """Preserve explicit env/arg overrides while falling back to models_cache/ on local dev."""
        explicit_fields = set(self.model_fields_set)
        if "LOCAL_MODEL_MANIFEST_PATH" not in explicit_fields:
            self.LOCAL_MODEL_MANIFEST_PATH = _resolve_default_manifest_path()
        if "LOCAL_MODELS_DIR" not in explicit_fields:
            self.LOCAL_MODELS_DIR = _resolve_default_models_root()
            if "LOCAL_EMBEDDING_MODEL_DIR" not in explicit_fields:
                self.LOCAL_EMBEDDING_MODEL_DIR = _resolve_default_model_dir("vietnamese-embedding")
            if "LOCAL_RERANKER_MODEL_DIR" not in explicit_fields:
                self.LOCAL_RERANKER_MODEL_DIR = _resolve_default_model_dir("bge-reranker-v2-m3")
        return self

    def verify_sec06_test_prod_isolation(self) -> dict[str, object]:
        """Enforce SEC 04 training lock and SEC 06 100% Dev/Test vs Prod isolation."""
        env_norm = self.APP_ENV.strip().lower()
        if env_norm not in {"development", "test", "isolated-test", "staging", "production"}:
            raise ValueError(f"Unsupported APP_ENV={self.APP_ENV!r} (SEC 06).")

        if self.LLM_ALLOW_TRAINING:
            raise ValueError("SEC 04 violation: LLM_ALLOW_TRAINING must be strictly False.")
        if not self.LLM_ZERO_DATA_RETENTION:
            raise ValueError("SEC 04 violation: LLM_ZERO_DATA_RETENTION must be True.")
        if self.LLM_TELEMETRY_ENABLED:
            raise ValueError("SEC 04 violation: LLM_TELEMETRY_ENABLED must be False.")
        if self.ENABLE_ANSWER_STREAMING:
            raise ValueError("INV-03 violation: pre-verification answer streaming is forbidden.")

        db_lower = self.DATABASE_URL.lower()
        storage_lower = self.IMPORT_OUTPUT_DIR.lower()
        vpc_norm = self.ISOLATED_VPC_NETWORK.strip()
        if not vpc_norm or (env_norm != "production" and "prod" in vpc_norm.lower()):
            raise ValueError("SEC 06 violation: VPC network must be isolated from production.")

        if env_norm in {"production", "staging"}:
            if (
                self.APP_SECRET_KEY.strip() in self.INSECURE_DEFAULT_SECRETS
                or len(self.APP_SECRET_KEY.strip()) < 16
            ):
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment cannot use default/weak secret key."
                )
            if "ckpa_pass@" in db_lower or "localhost" in db_lower or "ckpa_test" in db_lower:
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment cannot connect to dev/test database."
                )
            if not urlparse(self.REDIS_URL).password:
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment requires authenticated REDIS_URL."
                )
            for field_name, celery_url in (
                ("CELERY_BROKER_URL", self.CELERY_BROKER_URL),
                ("CELERY_RESULT_BACKEND", self.CELERY_RESULT_BACKEND),
            ):
                parsed_celery = urlparse(celery_url)
                if (
                    parsed_celery.scheme.lower() in {"redis", "rediss"}
                    and not parsed_celery.password
                ):
                    raise ValueError(
                        f"SEC 06 violation: {env_norm} environment requires "
                        f"authenticated {field_name}."
                    )
            for origin in self.CORS_ORIGINS:
                origin_norm = origin.strip().lower()
                if "*" in origin_norm or "localhost" in origin_norm or "127.0.0.1" in origin_norm:
                    raise ValueError(
                        f"SEC 06 violation: {env_norm} environment cannot allow "
                        f"CORS origin {origin!r}."
                    )
            if not self.OIDC_ISSUER.strip():
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment requires non-empty OIDC_ISSUER."
                )
            if not self.OIDC_AUDIENCE.strip():
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment requires non-empty OIDC_AUDIENCE."
                )
            if not (self.OIDC_JWKS_JSON.strip() or self.OIDC_SHARED_SECRET.strip()):
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment requires "
                    "OIDC_JWKS_JSON or OIDC_SHARED_SECRET."
                )
            if self.LOCAL_ONNX_RETRIEVAL_ENABLED and not self.LOCAL_ONNX_STRICT_STARTUP:
                raise ValueError(
                    f"SEC 06 violation: {env_norm} environment requires "
                    "LOCAL_ONNX_STRICT_STARTUP=True when LOCAL_ONNX_RETRIEVAL_ENABLED=True."
                )
        if env_norm != "production":
            for prod_host in self.PROD_DATABASE_HOST_DENYLIST:
                if prod_host.lower() in db_lower:
                    raise ValueError(
                        f"SEC 06 violation: {env_norm} environment cannot connect to "
                        f"production DB host {prod_host!r}."
                    )
            for prod_storage in self.PROD_STORAGE_PATH_DENYLIST:
                if prod_storage.lower() in storage_lower:
                    raise ValueError(
                        f"SEC 06 violation: {env_norm} environment cannot mount "
                        f"production storage {prod_storage!r}."
                    )

        return {
            "app_env": env_norm,
            "isolated_from_production": env_norm
            in {"development", "test", "isolated-test", "staging"},
            "isolation_layers": {
                "vpc": True,
                "db": True,
                "storage": True,
                "keys": True,
            },
            "llm_allow_training": self.LLM_ALLOW_TRAINING,
            "llm_zero_data_retention": self.LLM_ZERO_DATA_RETENTION,
            "llm_telemetry_enabled": self.LLM_TELEMETRY_ENABLED,
            "pilot_max_named_users": self.PILOT_MAX_NAMED_USERS,
            "pilot_max_concurrent_sessions": self.PILOT_MAX_CONCURRENT_SESSIONS,
        }


settings = Settings()
