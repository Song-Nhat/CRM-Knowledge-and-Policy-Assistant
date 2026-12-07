# Feature Specification: Architecture Hardening & Boundary Cleanup

**Feature Branch**: `feat/g2-architecture-hardening-and-docs`

**Created**: 2026-12-08

**Status**: Draft

**Input**: User description: "Hãy lập kế hoạch chi tiết theo quy trình GitHub Spec-Kit (SDD) rồi triển khai" (grounded in the architecture evaluation of CKPA v0.3.6-g2-rc addressing safe Base Scope G2/G3 architecture gaps: cross-context coupling cycle, retrieval contract leak, direct fallback withdrawal cache-epoch gap, runtime semantic query embedding + search index migration, thin validation adapter, selection contract clarity, and documentation parity).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Decoupled Domain Boundaries & Clean Port Contracts (Priority: P1)

Engineering maintainers and reviewers need clear, acyclic boundaries between the Knowledge, Policy, and Answer domains so that changes in one domain (such as updating Vietnamese CRM terminology, tracking change impact on answers, or substituting a retrieval implementation in tests) do not create circular imports or concrete-class coupling across domain boundaries.

**Why this priority**: Circular domain dependencies and broken port contracts undermine the modular monolith architecture, increase regression risk before Gate G2/G3 release, and complicate isolated domain testing.

**Independent Test**: Can be fully tested by importing and running domain unit tests and static boundary checks confirming zero circular imports between Knowledge and Answer domains, shared Vietnamese vocabulary accessible without Knowledge domain coupling, and any conformant retrieval double invoked cleanly through the shared retrieval port without concrete-type fallback checks.

**Acceptance Scenarios**:

1. **Given** a policy or document version changes or is withdrawn, **When** change impact tracking records the event and invalidates affected answers, **Then** all cited answers are marked stale and counted accurately without the Knowledge domain importing Answer storage models directly.
2. **Given** the Policy selection domain normalizes Vietnamese queries or abbreviations, **When** it resolves CRM synonyms, unaccented mappings, or technical terms, **Then** it reads from a shared domain vocabulary while existing references remain backward-compatible.
3. **Given** the Answer orchestration workflow executes hybrid retrieval via an injected retrieval port (either the production retrieval implementation or a lightweight test double), **When** retrieval is requested with a data session context, **Then** the workflow invokes the retrieval port uniformly without checking for a specific concrete implementation class.

---

### User Story 2 - Fail-Closed Cache Epoch Invalidation During Degraded Withdrawal (Priority: P1)

Policy administrators and compliance auditors need immediate policy withdrawal to invalidate cached retrieval results across all active service processes even when the background job broker is unavailable and synchronous fallback cache purging is used.

**Why this priority**: Immediate authoritative withdrawal within 5 minutes (300 seconds) is a mandatory safety invariant (`INV-06` / `OPS 05`). Missing a cache epoch bump during degraded fallback creates a window where sibling processes could serve pre-withdrawal cached retrieval hits.

**Independent Test**: Can be fully tested by simulating an immediate policy withdrawal when the background job queue is unreachable, verifying that synchronous fallback writes withdrawal tombstones, clears reverse-index entries, and increments the shared retrieval cache epoch in the exact safe order.

**Acceptance Scenarios**:

1. **Given** an active policy version is withdrawn immediately while the background worker broker is unavailable, **When** the synchronous fallback cache purge runs against the shared cache store, **Then** withdrawal tombstones are written first, reverse-index entries are deleted, and the shared retrieval cache epoch is incremented so sibling processes treat prior cached entries as invalid.
2. **Given** both the background worker broker and the shared cache store are unreachable during immediate withdrawal, **When** fallback purging fails, **Then** the system still fails closed, records the authoritative database withdrawal first, activates emergency disable protection, and surfaces an authority-unavailable error to the operator.

---

### User Story 3 - Runtime Semantic Hybrid Search & Deployment Index Readiness (Priority: P2)

Authorized employees searching Vietnamese CRM policies benefit from combined semantic, keyword, and fuzzy trigram matching whenever semantic embeddings are configured, while deployments remain completely resilient and deterministic when semantic embedding credentials are absent or temporarily unreachable. Additionally, fresh database deployments need all required Vietnamese text normalization, trigram, and vector similarity extensions and indexes provisioned automatically via versioned migrations rather than relying solely on initial bootstrap scripts.

**Why this priority**: The indexing pipeline already stores semantic embeddings, and hybrid ranking already supports vector ranks, but runtime query embedding was never wired in and search extensions/indexes were missing from versioned migrations. Wiring optional fail-safe query embedding and migrating search indexes unlocks full hybrid retrieval quality without risking offline/test stability.

**Independent Test**: Can be fully tested by (a) verifying hybrid retrieval produces vector-boosted ranking when an embedding provider is active and gracefully falls back to lexical + trigram ranking when the provider is unconfigured, times out, or fails; and (b) running the versioned migration upgrade and downgrade path cleanly.

**Acceptance Scenarios**:

1. **Given** semantic query embedding is configured and reachable, **When** an authorized user queries the answer or retrieval workflow, **Then** the system requests a bounded-timeout query embedding and passes it into hybrid ranking alongside lexical and trigram signals without relaxing any RBAC, scope, or lifecycle pre-filters.
2. **Given** semantic query embedding is unconfigured, disabled, slow beyond its short timeout, or returns an error/invalid dimension, **When** an authorized user runs a query, **Then** the query completes cleanly using lexical and trigram hybrid ranking with zero request failure and no leakage of unauthorized or withdrawn content.
3. **Given** a fresh or existing production database upgraded via versioned migrations, **When** migrations run to head, **Then** required accent-insensitive search, trigram search, and vector similarity capabilities and indexes are provisioned idempotently, and downgrade reverses the newly added indexes cleanly.

---

### User Story 4 - Thin Verification Adapter, Explicit Gate Contract & Documentation Parity (Priority: P2)

Backend engineers and security reviewers need post-generation verification logic encapsulated inside the Verification domain service rather than embedded in the HTTP endpoint handler, clear contract documentation on the Selection endpoint confirming client-supplied gate decisions are ignored server-side, and up-to-date repository overview and architecture documentation matching the live system.

**Why this priority**: Keeping stateful database queries out of HTTP route adapters improves maintainability, direct testability, and security audit clarity; keeping contract descriptions and repository documentation aligned prevents operator and reviewer confusion during Gate G2/G3 audits.

**Independent Test**: Can be fully tested by calling the verification domain service directly against stored answer packages without HTTP scaffolding, confirming existing HTTP verification and selection security tests still pass, and running automated documentation link and consistency checks.

**Acceptance Scenarios**:

1. **Given** an existing stored answer package with citations and authoritative policy/critical-field state, **When** verification is invoked directly through the Verification service or via the verification endpoint, **Then** both paths return identical stale, access-denied, withdrawn, invalid-citation, or valid outcomes while the HTTP route delegates all stateful validation work to the service.
2. **Given** a client sends a forged pre-computed gate decision to the Selection endpoint, **When** the request is processed, **Then** the endpoint remains backward-compatible in schema parsing, explicitly documents the field as deprecated and ignored for safety, and always computes the gate decision deterministically server-side.
3. **Given** all architecture hardening changes are implemented, **When** engineers inspect the root overview and technical documentation, **Then** table counts, migration counts, boundary coupling audits, port contracts, and retrieval/withdrawal behaviors match the codebase with zero broken links.

---

### Edge Cases

- What happens when a test instantiates the Change Impact service with no explicit stale-answer collaborator? The service MUST still resolve the default Answer stale-marking behavior transparently while keeping zero direct Knowledge-to-Answer persistence dependencies.
- What happens when a custom test double implements the Retrieval Port with only the legacy two-argument call contract (user and query specification)? The Answer workflow MUST pass session and query vector inputs when supported and degrade cleanly for minimal test doubles without crashing.
- What happens when the embedding provider returns a vector whose dimension does not match the configured embedding dimension or contains non-finite values? The runtime embedding helper MUST reject the vector and fall back to lexical + trigram search.
- What happens when versioned database migrations execute in a lightweight non-production test database or on a production database where extensions and indexes already exist? Database-specific extension and index statements MUST run idempotently so neither production re-runs nor unit test suites break.
- What happens when optional context import or pre-verification answer streaming settings are checked after all changes? Both MUST remain disabled in Base Scope (`M`), and zero `SEC 06` production hardening checks may regress.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The Knowledge Change Impact workflow MUST mark affected stored answers as stale through a shared contract abstraction rather than importing Answer persistence models directly, eliminating circular Knowledge ↔ Answer dependencies.
- **FR-002**: Shared Vietnamese CRM domain glossaries (approved synonyms, negations, unaccented mappings, technical terms) and the active-view refresh interval constant MUST reside in the shared layer with backward-compatible re-exports from their previous locations so no existing callers or tests break.
- **FR-003**: The shared Retrieval Port contract MUST accept optional data session and query embedding inputs consistently across callers, removing concrete implementation class checks from the Answer orchestration workflow.
- **FR-004**: Synchronous fallback cache purging during immediate policy withdrawal MUST write withdrawal tombstones, purge reverse-index cache keys, and increment the shared retrieval cache epoch in safe order before completing.
- **FR-005**: The system MUST provide a bounded-timeout, fail-safe runtime query embedding capability that generates semantic vectors when configured and silently falls back to non-vector ranking whenever credentials are missing, disabled, timed out, errored, or produce malformed vectors.
- **FR-006**: Both the Answer orchestration workflow and the Retrieval search workflow MUST pass runtime query embeddings (when available) into hybrid retrieval without weakening RBAC, 6-dimension scope, attachment completeness, or `7+2` lifecycle pre-filtering.
- **FR-007**: A reversible, idempotent versioned database migration MUST ensure Vietnamese accent-insensitive and trigram search extensions plus trigram and vector similarity search indexes are present on PostgreSQL deployments without breaking non-PostgreSQL test environments.
- **FR-008**: Stateful stored-answer revalidation (checking ownership, stale flags, stored citation parity, authoritative policy version lifecycle, critical field tombstones, and authoritative passage state) MUST reside in the Verification domain service so the HTTP validation adapter remains a thin delegation layer.
- **FR-009**: The Selection endpoint request schema MUST preserve backward compatibility for existing callers while explicitly documenting that client-supplied gate decisions are deprecated and ignored server-side in favor of deterministic server-side evaluation.
- **FR-010**: All Base Scope invariants (`INV-01` through `INV-06`), `ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`, Chinese Wall boundaries, and `SEC 06` staging/production hardening checks MUST remain strictly satisfied.
- **FR-011**: Root repository overview documentation and architecture/database/operations/compliance documentation MUST be synchronized with the hardened architecture (boundary counts, port contracts, migrations, runtime embedding fallback, and withdrawal epoch behavior).

### Key Entities *(include if feature involves data)*

- **Answer Stale Marker Contract**: Shared domain boundary contract responsible for locating stored answers citing a changed document or policy version and marking them stale atomically within the active transaction.
- **Shared Vietnamese Domain Glossary**: Canonical, owner-approved collection of CRM synonyms, unaccented phrase mappings, technical bilingual terms, and protected negation markers shared across Policy Selection and Knowledge Retrieval.
- **Retrieval Query Vector**: Optional fixed-dimension normalized numerical representation of a user's normalized Vietnamese query used solely as one ranking signal after permission and lifecycle pre-filtering.
- **Retrieval Cache Epoch**: Monotonically increasing shared cache generation counter incremented whenever authoritative policy withdrawal or lifecycle changes occur, guaranteeing cross-process cache invalidation.
- **Stored Answer Verification Result**: Authoritative revalidation outcome confirming whether a previously generated answer package remains valid, unwithdrawn, owned by the caller, and free of stale or tampered citations.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Static domain boundary inspection detects `0` imports from the Answer domain inside the Knowledge domain and `0` imports from Knowledge retrieval internals inside the Policy domain.
- **SC-002**: Automated verification confirms `0` concrete retrieval-implementation type checks remain in the Answer orchestration workflow while all existing and new port-contract tests pass.
- **SC-003**: Automated degraded-withdrawal tests verify 100% of synchronous fallback withdrawal purges write tombstones first and increment the shared cache epoch, causing subsequent cached reads to miss immediately.
- **SC-004**: Automated hybrid retrieval tests confirm vector similarity improves ranking when a valid query vector is provided, and 100% of queries degrade cleanly with zero errors when the embedding provider is unconfigured, slow, or failing.
- **SC-005**: The HTTP validation adapter contains zero direct database query calls and stays under 50 lines while 100% of existing and new validation tests pass.
- **SC-006**: Full automated quality gates (linting, static type checking, unit/integration/security/domain/worker test suites, CSV template validation, Chinese Wall check, and documentation link validation) pass with zero regressions.

## Assumptions

- Scope is intentionally bounded to safe Base Scope (`M`) architecture hardening suitable for Gate G2/G3 readiness; large UI/service file decompositions, transactional outbox infrastructure, row-level database security policies, and Optional `O1` features are explicitly excluded to minimize release risk and follow minimal-change discipline.
- Existing uncommitted WIP changes on the active branch (Issue #78 conflict-hold fix, benchmark reports, and prior documentation updates) will be preserved untouched unless directly part of this specification's scope.
- Existing `SEC 06` production reverse-proxy configuration tests assert the current configuration mount contract, so production proxy topology remains intact without breaking those assertions.
- Offline batch evaluation scaffolding remains outside this scope because sealed evaluation datasets reside strictly outside the main build repository per the Chinese Wall.
