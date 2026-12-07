# Interface & Port Contracts: Architecture Hardening & Boundary Cleanup

**Feature**: `001-architecture-hardening`
**Date**: 2026-12-08

## 1. Internal Port Contracts (`backend/src/shared/contracts.py`)

### 1.1 `AnswerStalePort` (New Shared Port)

```python
@runtime_checkable
class AnswerStalePort(Protocol):
    """Port for marking stored answer packages stale on KNW 04 source/policy changes."""

    async def mark_answers_stale(
        self,
        db: AsyncSession,
        *,
        document_version_id: str | None = None,
        policy_version_id: str | None = None,
    ) -> int: ...
```

- **Default Registration**:
  - `register_default_answer_stale_port(port: AnswerStalePort) -> None`
  - `get_default_answer_stale_port() -> AnswerStalePort | None`
  - `backend/src/modules/answer/stale.py` implements `AnswerStaleService` and registers itself on module load; `backend/src/modules/answer/models.py` (or `backend/src/modules/answer/__init__.py`) imports `stale` so any process/test importing Answer models or app startup automatically wires the default port without `knowledge` ever importing `answer`.

### 1.2 `RetrievalPort.search_hybrid` (Updated Contract)

```python
@runtime_checkable
class RetrievalPort(Protocol):
    def compute_rrf_score(
        self,
        vector_rank: int | None,
        fts_rank: int | None,
        trgm_rank: int | None = None,
        *,
        k: int = 60,
    ) -> float: ...

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        db: object | None = None,
        query_embedding: Sequence[float] | None = None,
    ) -> list[PassageSummary]: ...

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: object | None = None,
    ) -> dict[str, PassageSummary]: ...
```

- **Backward Compatibility Guarantee**: `AnswerService` dispatches via signature-aware helper `_invoke_retrieval_search` so both full `RetrievalPort` implementations (`db`, `query_embedding`) and legacy 2-arg test stubs `(user, spec)` work seamlessly with zero `isinstance(..., RetrievalService)` checks.

### 1.3 `QueryEmbeddingPort` / `embed_query_safe` (`backend/src/ai_gateway/embeddings.py`)

```python
async def embed_query_safe(
    query: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[float] | None: ...
```

- **Fail-Safe Contract**:
  - Returns `None` without network I/O when `not settings.EMBEDDING_RUNTIME_ENABLED`, when no API key is configured, or when `query.strip()` is empty.
  - Enforces timeout `settings.EMBEDDING_TIMEOUT_SECONDS`, exact dimension `settings.EMBEDDING_DIM`, finite floats (`math.isfinite`), and non-zero L2 norm.
  - Never raises exceptions to caller; logs structured warning and returns `None` on failure so retrieval degrades cleanly to lexical + trigram RRF.

## 2. Service & HTTP Contracts

### 2.1 `ValidationService.verify_stored_answer_state` (`POST /api/v1/validation/verify`)

- **HTTP Contract**: Unchanged (`FinalValidationRequest` -> `FinalValidationResponse`, auth required via `get_current_user`, raises `403 AccessDenied` when `stored_package.user_id != current_user.user_id`).
- **Service Method**:
  ```python
  async def verify_stored_answer_state(
      self,
      db: AsyncSession,
      current_user: AuthenticatedUser,
      payload: FinalValidationRequest,
      *,
      knowledge_service: KnowledgeService | None = None,
  ) -> FinalValidationResponse: ...
  ```
- **Router Constraint**: `backend/src/modules/answer/validation/router.py` contains zero `sqlalchemy` imports and delegates directly to `validation_service.verify_stored_answer_state(...)`.

### 2.2 `POST /api/v1/selection/run` (`SelectionRequest`)

- **HTTP Contract**: Unchanged request/response payload structure.
- **Schema Metadata Update**: `SelectionRequest.gate_decision` adds `deprecated=True` and clarifies description: `"Deprecated and ignored server-side for INV-01 safety; server always evaluates Layer-2 PolicyGateDecision deterministically."`
