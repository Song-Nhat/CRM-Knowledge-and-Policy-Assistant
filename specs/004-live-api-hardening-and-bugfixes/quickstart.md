# Quickstart Validation Guide: Live API Hardening (`004`)

## 1. Lint Postman Collection & Environment

```powershell
postman collection lint postman/collections/ckpa-api --fail-severity warning
postman environment lint postman/environments --fail-severity warning
```

Expected: `0 Errors`, `0 Warnings`.

## 2. Run Targeted Backend Unit & Contract Tests

```powershell
.\backend\.venv\Scripts\pytest.exe backend/tests/core/test_live_api_hardening.py backend/tests/ops/test_uptime_probes.py backend/tests/ops/test_monthly_caps.py backend/tests/answer/test_rag_repair_and_budget.py -q
```

Expected: 100% PASS.

## 3. Live Fault-Injection Verification (Database Offline)

Start `uvicorn src.main:app --host 127.0.0.1 --port 8000` with PostgreSQL/Redis offline and execute Postman collection:
- Verify `/health` completes in `<= 2.5s`.
- Verify zero raw plain-text `500` responses on DB outage (all DB-backed endpoints return structured JSON `503 AUTHORITY_UNAVAILABLE`).
- Verify `100%` of responses carry `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `X-Request-ID`.
- Verify structured PII-free `http_request` log lines appear in server logs.

## 4. Live G1-Seeded Verification (Full 11-Doc Corpus + Real LLM)

Start server seeded with `data/g1/full/Policy_Corpus_G1_Full.csv` + `Critical_Fields_G1_Full.csv` and run:

```powershell
postman collection run postman/collections/ckpa-api -e postman/environments/local-dev.environment.yaml --timeout-request 25000
```

Expected:
- `POST /api/v1/answer` and `POST /api/v1/answer/follow-up` succeed with grounded citations (`answered` / `answered_with_conditions`), zero `OPS_08_TOKEN_BUDGET_EXCEEDED`, and `total_estimated_cost_vnd` visible on `GET /api/v1/audit/cost-meter`.
- Zero `500` errors in server logs.
