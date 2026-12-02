"""FastAPI application entrypoint, REST endpoints, CSV export, and SPA static serving."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import csv
from datetime import datetime, timezone
import io
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from .config import get_settings
from .database import get_db, init_db
from .models import BatchJob, Lead
from .schemas import (
    BatchJobOut,
    EnrichmentResult,
    ExtractedLead,
    IngestResponse,
    LeadListResponse,
    LeadOut,
    LeadReviewUpdate,
    WebhookDeliveryOut,
    WebhookSettingPayload,
    sync_missing_fields,
)
from .services.batch import CSVValidationError, batch_to_schema, create_batch_job, parse_csv_rows, run_batch_job
from .services.pipeline import process_single_lead
from .services.webhook import (
    dispatch_outbound_webhook,
    get_outbound_webhook_url,
    set_outbound_webhook_url,
    validate_webhook_url,
)

ALLOWED_SOURCES = {"email", "form", "dm", "transcript"}
VALID_FILTER_STATUSES = {"ALL", "AUTO_QUALIFIED", "NEEDS_REVIEW", "APPROVED", "REJECTED"}

# Track background batch tasks so references are not garbage-collected prematurely.
_active_batch_tasks: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Messy Lead Intake & Triage Pipeline",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _lead_to_out(lead: Lead) -> LeadOut:
    deliveries = [
        WebhookDeliveryOut(
            id=d.id,
            lead_id=d.lead_id,
            target_url=d.target_url,
            trigger_event=d.trigger_event,
            status_code=d.status_code,
            success=d.success,
            response_body=d.response_body,
            error_message=d.error_message,
            attempt_number=d.attempt_number,
            created_at=d.created_at,
        )
        for d in (lead.webhook_deliveries or [])
    ]
    return LeadOut(
        lead_id=lead.id,
        source=lead.source,
        raw_text=lead.raw_text,
        external_id=lead.external_id,
        duplicate_count=lead.duplicate_count,
        status=lead.status,  # type: ignore[arg-type]
        extracted=ExtractedLead.model_validate(lead.extracted_json),
        enrichment=EnrichmentResult.model_validate(lead.enrichment_json),
        routing_reason=lead.routing_reason,
        trace=lead.trace_json or {},
        webhook_deliveries=deliveries,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula injection in exported CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _filter_leads(db: Session, status_filter: str, query: str) -> list[Lead]:
    stmt = select(Lead).options(selectinload(Lead.webhook_deliveries)).order_by(desc(Lead.created_at))
    normalized_status = status_filter.upper().strip()
    if normalized_status and normalized_status != "ALL":
        stmt = stmt.where(Lead.status == normalized_status)

    leads = list(db.scalars(stmt).all())
    q_clean = query.strip().lower()
    if q_clean:
        filtered: list[Lead] = []
        for lead in leads:
            ext = lead.extracted_json or {}
            haystack = " ".join(
                str(part or "")
                for part in (
                    lead.id,
                    lead.source,
                    lead.raw_text,
                    lead.external_id,
                    ext.get("contact_name"),
                    ext.get("email"),
                    ext.get("company_name"),
                    ext.get("company_domain"),
                    ext.get("summary"),
                )
            ).lower()
            if q_clean in haystack:
                filtered.append(lead)
        return filtered
    return leads


@app.get("/api/health")
def health_check():
    settings = get_settings()
    key_ok = bool(settings.gemini_api_key and settings.gemini_api_key != "your_gemini_api_key_here")
    return {
        "status": "ok",
        "gemini_configured": key_ok,
        "gemini_model": settings.gemini_model,
        "database_backend": "postgresql" if "postgres" in settings.resolved_database_url else "sqlite",
    }


@app.post("/api/ingest", response_model=IngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_lead(request: Request, db: Session = Depends(get_db)):
    """Public open webhook endpoint to ingest, extract, enrich, and triage a single lead."""
    settings = get_settings()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "Invalid JSON body.", "detail": "Request body must be valid JSON."},
        )

    if not isinstance(body, dict):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "Invalid payload.", "detail": "JSON body must be an object."},
        )

    raw_text = body.get("raw_text")
    if raw_text is None or not isinstance(raw_text, str) or not raw_text.strip():
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "error": "Invalid raw_text.",
                "detail": "'raw_text' is required and must be a non-empty string.",
            },
        )

    if len(raw_text) > settings.max_raw_text_chars:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "error": "raw_text too large.",
                "detail": f"'raw_text' exceeds maximum length of {settings.max_raw_text_chars} characters.",
            },
        )

    raw_source = body.get("source", "form")
    if not isinstance(raw_source, str) or not raw_source.strip():
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "Invalid source.", "detail": "'source' must be a non-empty string."},
        )
    source = raw_source.strip().lower()
    if source not in ALLOWED_SOURCES:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "error": "Unsupported source.",
                "detail": f"'source' must be one of {sorted(ALLOWED_SOURCES)}.",
            },
        )

    external_id = body.get("external_id")
    if external_id is not None and not isinstance(external_id, str):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "Invalid external_id.", "detail": "'external_id' must be a string if provided."},
        )

    result = await process_single_lead(
        db,
        source=source,
        raw_text=raw_text.strip(),
        external_id=external_id,
        settings=settings,
    )
    code = status.HTTP_200_OK if result.is_duplicate else status.HTTP_201_CREATED
    return JSONResponse(status_code=code, content=result.model_dump())


@app.post("/api/ingest/csv", response_model=BatchJobOut, status_code=status.HTTP_202_ACCEPTED)
async def ingest_csv(file: UploadFile = File(...)):
    """Upload a CSV file (source, raw_text, optional external_id) for bounded-concurrency batch processing."""
    settings = get_settings()
    content = await file.read()
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV file exceeds 2MB limit.")

    try:
        rows = parse_csv_rows(content, max_rows=settings.max_csv_rows)
    except CSVValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    job = create_batch_job(file.filename or "upload.csv", rows)
    task = asyncio.create_task(run_batch_job(job.id, rows, settings=settings))
    _active_batch_tasks.add(task)
    task.add_done_callback(_active_batch_tasks.discard)
    return batch_to_schema(job)


@app.get("/api/batches/{batch_id}", response_model=BatchJobOut)
def get_batch_status(batch_id: str, db: Session = Depends(get_db)):
    job = db.get(BatchJob, batch_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch job not found.")
    return batch_to_schema(job)


@app.get("/api/leads", response_model=LeadListResponse)
def list_leads(
    status_filter: str = Query("ALL", alias="status"),
    q: str = Query(""),
    db: Session = Depends(get_db),
):
    normalized = status_filter.upper().strip()
    if normalized not in VALID_FILTER_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status filter.")

    all_leads = list(db.scalars(select(Lead)).all())
    counts = {
        "ALL": len(all_leads),
        "AUTO_QUALIFIED": sum(1 for item in all_leads if item.status == "AUTO_QUALIFIED"),
        "NEEDS_REVIEW": sum(1 for item in all_leads if item.status == "NEEDS_REVIEW"),
        "APPROVED": sum(1 for item in all_leads if item.status == "APPROVED"),
        "REJECTED": sum(1 for item in all_leads if item.status == "REJECTED"),
    }
    filtered = _filter_leads(db, normalized, q)
    return LeadListResponse(leads=[_lead_to_out(lead) for lead in filtered], counts=counts)


@app.get("/api/leads/export")
def export_leads_csv(
    status_filter: str = Query("ALL", alias="status"),
    q: str = Query(""),
    db: Session = Depends(get_db),
):
    normalized = status_filter.upper().strip()
    if normalized not in VALID_FILTER_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status filter.")

    leads = _filter_leads(db, normalized, q)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "lead_id",
            "status",
            "source",
            "external_id",
            "contact_name",
            "email",
            "company_name",
            "company_domain",
            "intent",
            "urgency",
            "budget",
            "confidence_score",
            "domain_valid",
            "is_free_email",
            "website_live",
            "website_status_code",
            "routing_reason",
            "summary",
            "raw_text",
            "created_at",
        ]
    )
    for lead in leads:
        ext = lead.extracted_json or {}
        enr = lead.enrichment_json or {}
        writer.writerow(
            [
                _csv_safe(lead.id),
                _csv_safe(lead.status),
                _csv_safe(lead.source),
                _csv_safe(lead.external_id),
                _csv_safe(ext.get("contact_name")),
                _csv_safe(ext.get("email")),
                _csv_safe(ext.get("company_name")),
                _csv_safe(ext.get("company_domain")),
                _csv_safe(ext.get("intent")),
                _csv_safe(ext.get("urgency")),
                _csv_safe(ext.get("budget")),
                _csv_safe(ext.get("confidence_score")),
                _csv_safe(enr.get("domain_valid")),
                _csv_safe(enr.get("is_free_email")),
                _csv_safe(enr.get("website_live")),
                _csv_safe(enr.get("website_status_code")),
                _csv_safe(lead.routing_reason),
                _csv_safe(ext.get("summary")),
                _csv_safe(lead.raw_text),
                _csv_safe(lead.created_at.isoformat()),
            ]
        )

    buf.seek(0)
    filename = f"leads-{normalized.lower()}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/leads/{lead_id}", response_model=LeadOut)
def get_lead(lead_id: str, db: Session = Depends(get_db)):
    lead = db.scalar(
        select(Lead).options(selectinload(Lead.webhook_deliveries)).where(Lead.id == lead_id)
    )
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found.")
    return _lead_to_out(lead)


@app.patch("/api/leads/{lead_id}/review", response_model=LeadOut)
async def review_lead(lead_id: str, payload: LeadReviewUpdate, db: Session = Depends(get_db)):
    lead = db.scalar(
        select(Lead).options(selectinload(Lead.webhook_deliveries)).where(Lead.id == lead_id)
    )
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found.")

    if payload.extracted is not None:
        updated_extracted = sync_missing_fields(payload.extracted)
        lead.extracted_json = updated_extracted.model_dump()

    previous_status = lead.status
    new_status = "APPROVED" if payload.action == "APPROVE" else "REJECTED"
    lead.status = new_status

    note_suffix = f" Note: {payload.reviewer_note.strip()}" if payload.reviewer_note and payload.reviewer_note.strip() else ""
    lead.routing_reason = f"Manually {new_status.lower()} by reviewer (was {previous_status}).{note_suffix}"

    trace = dict(lead.trace_json or {})
    history = list(trace.get("review_history") or [])
    history.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": payload.action,
            "previous_status": previous_status,
            "new_status": new_status,
            "edited_fields": payload.extracted is not None,
            "note": payload.reviewer_note,
        }
    )
    trace["review_history"] = history
    timestamps = dict(trace.get("timestamps") or {})
    timestamps["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    trace["timestamps"] = timestamps
    lead.trace_json = trace

    db.commit()
    db.refresh(lead)

    if new_status == "APPROVED":
        await dispatch_outbound_webhook(db, lead, trigger_event="MANUAL_APPROVE")
        db.refresh(lead)

    return _lead_to_out(lead)


@app.post("/api/leads/{lead_id}/retry-webhook", response_model=LeadOut)
async def retry_lead_webhook(lead_id: str, db: Session = Depends(get_db)):
    lead = db.scalar(
        select(Lead).options(selectinload(Lead.webhook_deliveries)).where(Lead.id == lead_id)
    )
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found.")

    target = get_outbound_webhook_url(db)
    if not target:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No outbound webhook URL is configured. Set one in Webhook Settings first.",
        )

    await dispatch_outbound_webhook(db, lead, trigger_event="MANUAL_RETRY")
    db.refresh(lead)
    return _lead_to_out(lead)


@app.get("/api/settings/webhook")
def read_webhook_setting(db: Session = Depends(get_db)):
    return {"webhook_url": get_outbound_webhook_url(db)}


@app.put("/api/settings/webhook")
async def update_webhook_setting(payload: WebhookSettingPayload, db: Session = Depends(get_db)):
    cleaned = payload.webhook_url.strip()
    if cleaned:
        valid, err = await validate_webhook_url(cleaned)
        if not valid:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err or "Invalid webhook URL.")
    saved = set_outbound_webhook_url(db, cleaned)
    return {"webhook_url": saved}


# Serve built React frontend in production if present
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API route not found.")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
