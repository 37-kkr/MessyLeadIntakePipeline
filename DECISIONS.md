# Architecture & Engineering Decisions

## 1. System Architecture

The application is structured as a single-service **FastAPI** backend + **React/Vite/Tailwind** SPA backed by **PostgreSQL** in production (`DATABASE_URL`, with SQLite WAL fallback for zero-config local tests). Building the Vite bundle into `frontend/dist` and serving it alongside `/api/*` from FastAPI eliminates cross-origin friction on free-tier hosting while keeping `POST /api/ingest` and the dashboard publicly accessible on one URL.

Every lead flows through an explicit 5-stage pipeline (`backend/app/services/pipeline.py`):
1. **Validation & Deduplication** -> 2. **Gemini Structured Extraction** -> 3. **Live DNS/MX & HTTP Enrichment** -> 4. **Deterministic Triage Routing** -> 5. **Persistence, Audit Trace & Outbound Webhook**.

---

## 2. Core Design Decisions

### Batch CSV Concurrency & Rate Limits
Uploading a 25–50 row CSV can easily trigger Gemini free-tier RPM limits (`429 Too Many Requests`) or saturate DNS/HTTP sockets if all rows run via unbounded `asyncio.gather`.
- **Choice**: `POST /api/ingest/csv` validates headers upfront (`source`, `raw_text`), creates a persisted `BatchJob`, and runs a background task guarded by an `asyncio.Semaphore(3)` plus a shared async monotonic `RateLimiter` (`LLM_MIN_INTERVAL_SECONDS=1.2`). Transient `429`/`5xx` responses trigger bounded exponential backoff honoring `Retry-After`.
- **Partial Failure Isolation**: Each row executes in its own `try/except` block and DB transaction. Empty `raw_text`, unsupported `source`, or oversized payloads mark only that row `failed` with an explicit error reason while valid rows continue and progress updates live via `GET /api/batches/{batch_id}`.

### Deduplication Strategy
Duplicate submissions occur frequently across webhook retries, double-clicks, and overlapping CSV uploads.
- **Choice**: Compute a canonical SHA-256 `content_hash` over `normalized(source) + "::" + whitespace_collapsed_lowercase(raw_text)` (and also check `external_id` when supplied), enforced by a `UNIQUE` constraint on `leads.content_hash`.
- **Behavior**: Duplicate submissions increment `duplicate_count`, append a timestamped event to `trace_json.duplicate_hits`, and return `200 OK` with the existing `lead_id` and `is_duplicate: true`—avoiding duplicate DB rows, wasted LLM calls, and duplicate outbound webhooks. Concurrent batch races hitting `IntegrityError` cleanly roll back and return the winning row.

### LLM Reliability
- **Choice**: Call Gemini `generateContent` with `responseMimeType: "application/json"` and an explicit `responseSchema`, then strictly validate every response with Pydantic (`ExtractedLead`) and `sync_missing_fields` (guaranteeing `null` fields are accurately listed in `missing_fields`).
- **Recovery**: If JSON parsing or Pydantic validation fails, the extractor retries with the validation error message appended as a repair prompt. If `GEMINI_API_KEY` is missing or all retries exhaust (timeout/`429`/`5xx`/malformed output), `extract_lead_fields` returns a safe fallback object (`extraction_failed=True`, `intent="UNKNOWN"`, `confidence_score=0.0`) so the lead is **never dropped** and deterministically routes to `NEEDS_REVIEW`.

### API Security & Input Hardening
- **Secret Isolation**: `GEMINI_API_KEY` lives strictly in backend environment variables (sent via `x-goog-api-key` header, never in URL query strings or frontend bundles).
- **Payload & CSV Hardening**: `POST /api/ingest` parses JSON manually to return `400 Bad Request` (rather than FastAPI's `422`) on missing/empty/non-string `raw_text`, caps text at `15,000` chars, caps CSVs at `2MB` / `200` rows, and neutralizes CSV formula injection (`=`, `+`, `-`, `@` prefixed with `'`) in `/api/leads/export`.
- **SSRF Guard (`backend/app/services/enrichment.py` & `webhook.py`)**: Before any HTTP fetch or webhook `POST`, hostnames are syntax-checked (blocking IP literals, `localhost`, `.local`, `.internal`), DNS A/AAAA answers are verified to be globally routable (blocking loopback, RFC1918 private, link-local `169.254.0.0/16`, and reserved IPs), redirects are manually re-validated (max 3 hops), and HTML reads are capped at `64KB` within a `5s` timeout.

---

## 3. Real Failure Mode Encountered & Fixed

1. **FastAPI `422` vs. Strict `400 Bad Request` Contract**: Using a Pydantic request model on `POST /api/ingest` causes FastAPI to emit `422 Unprocessable Entity` when `raw_text` is missing or non-string (`12345`), violating the required `400 Bad Request` contract. Switching `/api/ingest` to explicit JSON parsing and type validation ensured all invalid payloads consistently return `400` with structured `{"error", "detail"}` JSON (verified in `test_ingest_validation_errors_return_400`).
2. **Free Email Domain Website False Positives**: Without explicit guarding, a lead like `doc.rahul99@gmail.com` could pass website checks if the enricher checked `gmail.com` as the company website. Enrichment explicitly skips HTTP website checks when the inferred domain is a free email provider and `company_domain` is null, keeping such leads accurately in `NEEDS_REVIEW`.

---

## 4. What I Would Harden Next (With 2 Additional Weeks)

1. **Persistent Distributed Queue**: Replace in-process `asyncio.create_task` batch jobs with a durable worker queue (e.g., Redis/ARQ or Postgres-backed `SKIP LOCKED` job table) so in-flight CSV batches survive container restarts on free-tier dynos.
2. **DNS Rebinding TOCTOU Mitigation**: Pin the validated resolved IP at connection time via a custom `httpx` transport/socket hook rather than relying solely on pre-flight DNS checks.
3. **Outbound Webhook Signing & Exponential Retry Worker**: Sign outbound payloads with `HMAC-SHA256` (`X-LeadPulse-Signature`) and schedule automatic background retries with backoff for transient `5xx` webhook failures.
4. **Alembic Migrations & Multi-Provider LLM Fallback**: Add Alembic schema migrations and automatic fallback to Groq/OpenRouter when Gemini returns sustained `429` quota exhaustion.
