# Messy Lead Intake & Triage Pipeline (LeadPulse)

Standalone B2B lead intake, structured LLM extraction, live DNS/MX & website verification, deterministic triage routing, human review queue, and outbound webhook pipeline built with **FastAPI**, **React + Tailwind**, **PostgreSQL / SQLite**, and **Google Gemini (free tier)**.

## Live Deployment

- **Live App URL**: `https://leadpulse-triage-pipeline-hkyv.onrender.com/` *(deploy directly via `render.yaml` or `Dockerfile` on Render / Railway)*
- **Open Access**: No login or signup screen. Opening the root URL loads the intake & triage dashboard directly, and `POST /api/ingest` accepts unauthenticated requests.

## Quick Webhook Test (`curl`)

```bash
curl -X POST "https://https://leadpulse-triage-pipeline-hkyv.onrender.com//api/ingest" \
  -H "Content-Type: application/json" \
  -d '{
    "source": "email",
    "raw_text": "Hey team, I'\''m Rohan from Acme Logistics (rohan@acmelogistics.io). Looking to automate our invoice processing ASAP. Budget around $8k, need something live next month."
  }'
```

For local testing against `http://127.0.0.1:8000`:

```bash
curl -X POST "http://127.0.0.1:8000/api/ingest" \
  -H "Content-Type: application/json" \
  -d '{
    "source": "email",
    "raw_text": "Hey team, I'\''m Rohan from Acme Logistics (rohan@acmelogistics.io). Looking to automate our invoice processing ASAP. Budget around $8k, need something live next month."
  }'
```

## Architecture Overview

1. **Multi-Channel Ingestion**:
   - **Single-Lead Form**: UI with channel selector (`email`, `form`, `dm`, `transcript`) and 3 one-click sample presets.
   - **Bulk CSV Upload (`POST /api/ingest/csv`)**: Validates `source` and `raw_text` headers (plus optional `external_id`), schedules a background `BatchJob`, processes rows with bounded concurrency (`BATCH_MAX_CONCURRENCY=3`) and rate pacing, and isolates malformed rows without aborting valid rows.
   - **Public Webhook (`POST /api/ingest`)**: Validates payload strictly and returns `400 Bad Request` if `raw_text` is missing, empty, or not a string.
2. **Structured LLM Extraction (`backend/app/services/extractor.py`)**:
   - Calls Google Gemini `generateContent` with `responseMimeType: "application/json"` and `responseSchema`.
   - Validates output via Pydantic (`ExtractedLead`), prevents hallucinated fields (`sync_missing_fields`), retries malformed JSON/429s, and falls back to `NEEDS_REVIEW` on total failure.
3. **Live External Enrichment (`backend/app/services/enrichment.py`)**:
   - Real DNS/MX and A/AAAA lookups via `dnspython`.
   - Flags personal/free email providers (`gmail.com`, `yahoo.com`, `outlook.com`, etc.).
   - Live SSRF-safe HTTP check (5s timeout, 64KB cap, manual redirect validation) capturing HTTP status code and HTML `<title>`.
4. **Deterministic Triage & Human Review (`backend/app/services/triage.py`)**:
   - Pure Python routing (`REJECTED`, `AUTO_QUALIFIED`, `NEEDS_REVIEW`).
   - Filterable dashboard (`All`, `Auto-Qualified`, `Needs Review`, `Approved`, `Rejected`), inline field editing + Approve/Reject, execution trace drawer, and CSV export (`GET /api/leads/export`).
5. **Outbound Webhook (`backend/app/services/webhook.py`)**:
   - Configurable destination URL (`webhook.site`, Slack, Discord) persisted in DB.
   - Automatically dispatches on `AUTO_QUALIFIED` and manual `APPROVE`, logs delivery responses, and supports manual `Retry Webhook`.

## Local Setup

### Backend

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r backend/requirements.txt
cp .env.example .env
# Set GEMINI_API_KEY in .env (and optionally DATABASE_URL for PostgreSQL)
uvicorn app.main:app --app-dir backend --reload --port 8000
```

### Frontend (Development)

```bash
cd frontend
npm install
npm run dev
```

### Production Single-Service Build (Docker / Render)

The repository includes a multi-stage `Dockerfile` and `render.yaml` that build `frontend/dist` and serve both the React SPA and FastAPI `/api/*` endpoints from one service:

```bash
docker build -t leadpulse .
docker run -p 8000:8000 --env-file .env leadpulse
```

## Running Tests

```bash
.venv/Scripts/python.exe -m pytest backend/tests -v
```
