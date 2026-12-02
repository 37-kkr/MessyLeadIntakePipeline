"""Bulk CSV ingestion with header validation, bounded concurrency, and row-level isolation."""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime, timezone
import io
from typing import Any

import httpx

from ..config import Settings, get_settings
from ..database import SessionLocal
from ..models import BatchJob
from ..schemas import BatchJobOut, BatchRowStatus
from .pipeline import process_single_lead

ALLOWED_CSV_SOURCES = {"email", "form", "dm", "transcript"}


class CSVValidationError(ValueError):
    """Raised when the uploaded CSV fails structural or header validation."""


def parse_csv_rows(content: bytes, max_rows: int) -> list[dict[str, Any]]:
    """Decode CSV bytes, validate required headers, and return indexed row records."""
    if not content:
        raise CSVValidationError("Uploaded CSV file is empty.")

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = content.decode("latin-1")
        except UnicodeDecodeError as exc:
            raise CSVValidationError("Unable to decode CSV file as UTF-8.") from exc

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise CSVValidationError("CSV file is missing a header row.")

    normalized_headers = {h.strip().lower(): h for h in reader.fieldnames if h is not None}
    if "source" not in normalized_headers or "raw_text" not in normalized_headers:
        raise CSVValidationError(
            "CSV must include 'source' and 'raw_text' columns (optional: 'external_id')."
        )

    rows: list[dict[str, Any]] = []
    for idx, raw_row in enumerate(reader, start=1):
        if len(rows) >= max_rows:
            raise CSVValidationError(f"CSV exceeds maximum allowed row limit ({max_rows} rows).")
        # Normalize keys per row
        norm = {(k.strip().lower() if k else ""): (v if v is not None else "") for k, v in raw_row.items()}
        rows.append(
            {
                "row_number": idx,
                "source": norm.get("source", "").strip(),
                "raw_text": norm.get("raw_text", "").strip(),
                "external_id": norm.get("external_id", "").strip() or None,
            }
        )

    if not rows:
        raise CSVValidationError("CSV contains headers but zero data rows.")

    return rows


def batch_to_schema(job: BatchJob) -> BatchJobOut:
    return BatchJobOut(
        batch_id=job.id,
        filename=job.filename,
        total_rows=job.total_rows,
        processed_rows=job.processed_rows,
        succeeded_rows=job.succeeded_rows,
        failed_rows=job.failed_rows,
        duplicate_rows=job.duplicate_rows,
        status=job.status,  # type: ignore[arg-type]
        rows=[BatchRowStatus.model_validate(r) for r in (job.rows_json or [])],
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


def create_batch_job(filename: str, rows: list[dict[str, Any]]) -> BatchJob:
    initial_statuses = [
        BatchRowStatus(
            row_number=r["row_number"],
            source=r["source"] or None,
            external_id=r["external_id"],
            outcome="pending",
        ).model_dump()
        for r in rows
    ]
    with SessionLocal() as db:
        job = BatchJob(
            filename=filename or "upload.csv",
            total_rows=len(rows),
            processed_rows=0,
            succeeded_rows=0,
            failed_rows=0,
            duplicate_rows=0,
            status="PROCESSING",
            rows_json=initial_statuses,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job


async def run_batch_job(
    batch_id: str,
    rows: list[dict[str, Any]],
    *,
    settings: Settings | None = None,
) -> None:
    """Process CSV rows concurrently with bounded semaphore and per-row error isolation."""
    cfg = settings or get_settings()
    semaphore = asyncio.Semaphore(max(1, cfg.batch_max_concurrency))
    db_lock = asyncio.Lock()

    async with httpx.AsyncClient() as shared_client:
        async def _process_one(row_index: int, row: dict[str, Any]) -> None:
            async with semaphore:
                row_num = row["row_number"]
                source = row["source"].lower()
                raw_text = row["raw_text"]
                external_id = row["external_id"]

                result_entry = BatchRowStatus(
                    row_number=row_num,
                    source=source or None,
                    external_id=external_id,
                    outcome="failed",
                )

                try:
                    if not raw_text:
                        raise ValueError("Missing or empty 'raw_text'.")
                    if len(raw_text) > cfg.max_raw_text_chars:
                        raise ValueError(f"'raw_text' exceeds {cfg.max_raw_text_chars} characters.")
                    if not source or source not in ALLOWED_CSV_SOURCES:
                        raise ValueError(
                            f"Invalid 'source' ({source!r}); expected one of {sorted(ALLOWED_CSV_SOURCES)}."
                        )

                    with SessionLocal() as row_db:
                        ingest_res = await process_single_lead(
                            row_db,
                            source=source,
                            raw_text=raw_text,
                            external_id=external_id,
                            settings=cfg,
                            http_client=shared_client,
                        )
                    result_entry.lead_id = ingest_res.lead_id
                    result_entry.lead_status = ingest_res.status
                    result_entry.outcome = "duplicate" if ingest_res.is_duplicate else "created"
                    result_entry.error = None
                except Exception as exc:
                    result_entry.outcome = "failed"
                    result_entry.error = str(exc)

                async with db_lock:
                    with SessionLocal() as job_db:
                        job = job_db.get(BatchJob, batch_id)
                        if job is None:
                            return
                        row_list = list(job.rows_json or [])
                        row_list[row_index] = result_entry.model_dump()
                        job.rows_json = row_list
                        job.processed_rows += 1
                        if result_entry.outcome == "created":
                            job.succeeded_rows += 1
                        elif result_entry.outcome == "duplicate":
                            job.duplicate_rows += 1
                        else:
                            job.failed_rows += 1
                        if job.processed_rows >= job.total_rows:
                            job.status = "COMPLETED"
                            job.completed_at = datetime.now(timezone.utc)
                        job_db.commit()

        await asyncio.gather(*[_process_one(i, r) for i, r in enumerate(rows)])
