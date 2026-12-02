from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator

LeadSource = Literal["email", "form", "dm", "transcript"]
LeadIntent = Literal["SALES", "PARTNERSHIP", "SUPPORT", "SPAM", "UNKNOWN"]
LeadUrgency = Literal["HIGH", "MEDIUM", "LOW"]
LeadStatus = Literal["AUTO_QUALIFIED", "NEEDS_REVIEW", "APPROVED", "REJECTED"]

NULLABLE_EXTRACTED_FIELDS = (
    "contact_name",
    "email",
    "company_name",
    "company_domain",
    "budget",
)


class ExtractedLead(BaseModel):
    contact_name: str | None = None
    email: str | None = None
    company_name: str | None = None
    company_domain: str | None = None
    intent: LeadIntent = "UNKNOWN"
    urgency: LeadUrgency = "LOW"
    budget: str | None = None
    summary: str = Field(default="No summary extracted.", min_length=1)
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    missing_fields: list[str] = Field(default_factory=list)

    @field_validator("contact_name", "email", "company_name", "company_domain", "budget", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped or stripped.lower() in {"null", "none", "n/a", "unknown"}:
                return None
            return stripped
        return str(value).strip() or None

    @field_validator("email", mode="after")
    @classmethod
    def _normalize_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.lower()

    @field_validator("company_domain", mode="after")
    @classmethod
    def _normalize_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.lower().strip()
        for prefix in ("https://", "http://"):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix) :]
        cleaned = cleaned.split("/")[0].split("?")[0].strip(".")
        return cleaned or None


def sync_missing_fields(extracted: ExtractedLead) -> ExtractedLead:
    """Ensure missing_fields accurately reflects all null nullable fields without duplicates."""
    actual_missing = [
        field for field in NULLABLE_EXTRACTED_FIELDS if getattr(extracted, field) is None
    ]
    extracted.missing_fields = actual_missing
    return extracted


class EnrichmentResult(BaseModel):
    domain_valid: bool = False
    is_free_email: bool = False
    website_live: bool = False
    website_status_code: int | None = None
    website_title: str | None = None
    enrichment_errors: list[str] = Field(default_factory=list)


class IngestResponse(BaseModel):
    lead_id: str
    status: LeadStatus
    extracted: ExtractedLead
    enrichment: EnrichmentResult
    routing_reason: str
    is_duplicate: bool = False


class WebhookDeliveryOut(BaseModel):
    id: str
    lead_id: str
    target_url: str
    trigger_event: str
    status_code: int | None = None
    success: bool
    response_body: str | None = None
    error_message: str | None = None
    attempt_number: int
    created_at: datetime


class LeadOut(BaseModel):
    lead_id: str
    source: str
    raw_text: str
    external_id: str | None = None
    duplicate_count: int = 0
    status: LeadStatus
    extracted: ExtractedLead
    enrichment: EnrichmentResult
    routing_reason: str
    trace: dict[str, Any] = Field(default_factory=dict)
    webhook_deliveries: list[WebhookDeliveryOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class LeadListResponse(BaseModel):
    leads: list[LeadOut]
    counts: dict[str, int]


class LeadReviewUpdate(BaseModel):
    action: Literal["APPROVE", "REJECT"]
    extracted: ExtractedLead | None = None
    reviewer_note: str | None = None


class WebhookSettingPayload(BaseModel):
    webhook_url: str = ""


class BatchRowStatus(BaseModel):
    row_number: int
    source: str | None = None
    external_id: str | None = None
    lead_id: str | None = None
    lead_status: str | None = None
    outcome: Literal["pending", "created", "duplicate", "failed"] = "pending"
    error: str | None = None


class BatchJobOut(BaseModel):
    batch_id: str
    filename: str
    total_rows: int
    processed_rows: int
    succeeded_rows: int
    failed_rows: int
    duplicate_rows: int
    status: Literal["PROCESSING", "COMPLETED", "FAILED"]
    rows: list[BatchRowStatus] = Field(default_factory=list)
    created_at: datetime
    completed_at: datetime | None = None
