"""End-to-end lead ingestion, deduplication, enrichment, routing, and persistence pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import time
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import Lead
from ..schemas import EnrichmentResult, ExtractedLead, IngestResponse
from .enrichment import enrich_lead
from .extractor import extract_lead_fields
from .triage import route_lead
from .webhook import dispatch_outbound_webhook


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_content_hash(source: str, raw_text: str) -> str:
    """Compute a canonical SHA-256 fingerprint for deduplication across UI, CSV, and webhook."""
    normalized_source = source.strip().lower()
    normalized_text = " ".join(raw_text.split()).lower()
    canonical = f"{normalized_source}::{normalized_text}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _find_existing_lead(db: Session, content_hash: str, external_id: str | None) -> Lead | None:
    existing = db.scalar(select(Lead).where(Lead.content_hash == content_hash))
    if existing is not None:
        return existing
    if external_id:
        return db.scalar(select(Lead).where(Lead.external_id == external_id))
    return None


def _record_duplicate_hit(db: Session, existing: Lead, source: str, external_id: str | None) -> IngestResponse:
    existing.duplicate_count = (existing.duplicate_count or 0) + 1
    trace = dict(existing.trace_json or {})
    hits = list(trace.get("duplicate_hits") or [])
    hits.append(
        {
            "timestamp": _now_iso(),
            "source": source,
            "external_id": external_id,
        }
    )
    trace["duplicate_hits"] = hits[-25:]
    existing.trace_json = trace
    db.commit()
    db.refresh(existing)

    return IngestResponse(
        lead_id=existing.id,
        status=existing.status,  # type: ignore[arg-type]
        extracted=ExtractedLead.model_validate(existing.extracted_json),
        enrichment=EnrichmentResult.model_validate(existing.enrichment_json),
        routing_reason=existing.routing_reason,
        is_duplicate=True,
    )


async def process_single_lead(
    db: Session,
    *,
    source: str,
    raw_text: str,
    external_id: str | None = None,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> IngestResponse:
    """Run deduplication, LLM extraction, live enrichment, deterministic triage, and webhook dispatch."""
    cfg = settings or get_settings()
    clean_source = source.strip().lower()
    clean_external_id = external_id.strip() if external_id and external_id.strip() else None
    content_hash = compute_content_hash(clean_source, raw_text)

    existing = _find_existing_lead(db, content_hash, clean_external_id)
    if existing is not None:
        return _record_duplicate_hit(db, existing, clean_source, clean_external_id)

    ingested_at = _now_iso()
    pipeline_start = time.monotonic()

    # Step 1: Structured LLM extraction with strict Pydantic validation & fallback
    extraction_outcome = await extract_lead_fields(
        clean_source,
        raw_text,
        settings=cfg,
        http_client=http_client,
    )
    extracted_at = _now_iso()

    # Step 2: Live DNS/MX + HTTP enrichment with SSRF guard & graceful degradation
    enrich_start = time.monotonic()
    enrichment = await enrich_lead(
        extraction_outcome.extracted,
        settings=cfg,
        http_client=http_client,
    )
    enrich_ms = int((time.monotonic() - enrich_start) * 1000)
    enriched_at = _now_iso()

    # Step 3: Deterministic triage routing
    status, routing_reason = route_lead(
        raw_text,
        extraction_outcome.extracted,
        enrichment,
        extraction_failed=extraction_outcome.extraction_failed,
    )
    routed_at = _now_iso()

    trace: dict[str, Any] = {
        "content_hash": content_hash,
        "timestamps": {
            "ingested_at": ingested_at,
            "extracted_at": extracted_at,
            "enriched_at": enriched_at,
            "routed_at": routed_at,
        },
        "extraction": {
            "model": extraction_outcome.model,
            "attempts": extraction_outcome.attempts,
            "latency_ms": extraction_outcome.latency_ms,
            "extraction_failed": extraction_outcome.extraction_failed,
            "errors": extraction_outcome.errors,
        },
        "enrichment": {
            "latency_ms": enrich_ms,
            "errors": enrichment.enrichment_errors,
        },
        "total_latency_ms": int((time.monotonic() - pipeline_start) * 1000),
        "duplicate_hits": [],
        "review_history": [],
    }

    lead = Lead(
        source=clean_source,
        raw_text=raw_text,
        external_id=clean_external_id,
        content_hash=content_hash,
        duplicate_count=0,
        status=status,
        extracted_json=extraction_outcome.extracted.model_dump(),
        enrichment_json=enrichment.model_dump(),
        routing_reason=routing_reason,
        trace_json=trace,
    )

    try:
        db.add(lead)
        db.commit()
        db.refresh(lead)
    except IntegrityError:
        db.rollback()
        winner = _find_existing_lead(db, content_hash, clean_external_id)
        if winner is not None:
            return _record_duplicate_hit(db, winner, clean_source, clean_external_id)
        raise

    if lead.status == "AUTO_QUALIFIED":
        await dispatch_outbound_webhook(
            db,
            lead,
            trigger_event="AUTO_QUALIFIED",
            settings=cfg,
            http_client=http_client,
        )

    return IngestResponse(
        lead_id=lead.id,
        status=lead.status,  # type: ignore[arg-type]
        extracted=extraction_outcome.extracted,
        enrichment=enrichment,
        routing_reason=lead.routing_reason,
        is_duplicate=False,
    )
