"""Outbound webhook dispatcher with SSRF checks and delivery audit logging."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import AppSetting, Lead, WebhookDelivery
from .enrichment import _resolve_and_verify_public_ips, is_safe_public_hostname

WEBHOOK_SETTING_KEY = "outbound_webhook_url"


def get_outbound_webhook_url(db: Session, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    row = db.get(AppSetting, WEBHOOK_SETTING_KEY)
    if row is not None:
        return row.value.strip()
    return (cfg.default_webhook_url or "").strip()


def set_outbound_webhook_url(db: Session, url: str) -> str:
    cleaned = url.strip()
    row = db.get(AppSetting, WEBHOOK_SETTING_KEY)
    if row is None:
        row = AppSetting(key=WEBHOOK_SETTING_KEY, value=cleaned)
        db.add(row)
    else:
        row.value = cleaned
    db.commit()
    return cleaned


async def validate_webhook_url(url: str, timeout: float = 5.0) -> tuple[bool, str | None]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Webhook URL must start with http:// or https:// and include a valid host."
    host_ok, host_err = is_safe_public_hostname(parsed.hostname)
    if not host_ok:
        return False, host_err or f"Unsafe webhook host: {parsed.hostname}"
    routable, _, ip_err = await _resolve_and_verify_public_ips(parsed.hostname, timeout)
    if not routable:
        return False, ip_err or f"Webhook host {parsed.hostname} did not resolve to a public IP."
    return True, None


def build_webhook_payload(lead: Lead, trigger_event: str) -> dict:
    extracted = lead.extracted_json or {}
    enrichment = lead.enrichment_json or {}
    payload: dict = {
        "event": "lead.qualified",
        "trigger": trigger_event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "lead_id": lead.id,
        "source": lead.source,
        "external_id": lead.external_id,
        "status": lead.status,
        "extracted": extracted,
        "enrichment": enrichment,
        "routing_reason": lead.routing_reason,
    }
    return payload


def _adapt_payload_for_chat_webhooks(target_url: str, payload: dict) -> dict:
    """Add Slack/Discord summary text fields only when targeting Slack or Discord webhook endpoints."""
    host = (urlparse(target_url).hostname or "").lower()
    extracted = payload.get("extracted") or {}
    summary_line = (
        f"[{payload['status']}] {extracted.get('contact_name') or 'Unknown'} "
        f"({extracted.get('email') or 'no email'}) — {extracted.get('company_name') or 'Unknown Co'} | "
        f"Intent: {extracted.get('intent')} | Urgency: {extracted.get('urgency')} | "
        f"{extracted.get('summary', '')}"
    )
    if "hooks.slack.com" in host:
        return {**payload, "text": summary_line}
    if "discord.com" in host or "discordapp.com" in host:
        return {**payload, "content": summary_line[:1900]}
    return payload


async def dispatch_outbound_webhook(
    db: Session,
    lead: Lead,
    *,
    trigger_event: str,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> WebhookDelivery | None:
    """POST structured lead JSON to the configured webhook URL and log delivery status."""
    cfg = settings or get_settings()
    target_url = get_outbound_webhook_url(db, cfg)
    if not target_url:
        return None

    existing_attempts = db.scalar(
        select(func.count(WebhookDelivery.id)).where(WebhookDelivery.lead_id == lead.id)
    ) or 0
    attempt_number = int(existing_attempts) + 1

    valid, err = await validate_webhook_url(target_url, timeout=cfg.enrichment_timeout_seconds)
    if not valid:
        delivery = WebhookDelivery(
            lead_id=lead.id,
            target_url=target_url,
            trigger_event=trigger_event,
            status_code=None,
            success=False,
            error_message=err,
            attempt_number=attempt_number,
        )
        db.add(delivery)
        db.commit()
        db.refresh(delivery)
        return delivery

    payload = _adapt_payload_for_chat_webhooks(target_url, build_webhook_payload(lead, trigger_event))
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient()

    status_code: int | None = None
    response_body: str | None = None
    error_message: str | None = None
    success = False

    try:
        resp = await client.post(
            target_url,
            json=payload,
            timeout=cfg.webhook_timeout_seconds,
            headers={"Content-Type": "application/json", "User-Agent": "LeadTriageWebhook/1.0"},
        )
        status_code = resp.status_code
        response_body = resp.text[:1000] if resp.text else None
        success = 200 <= resp.status_code < 300
        if not success:
            error_message = f"Destination returned HTTP {resp.status_code}."
    except httpx.TimeoutException:
        error_message = f"Webhook POST timed out after {cfg.webhook_timeout_seconds:.1f}s."
    except httpx.RequestError as exc:
        error_message = f"Webhook request failed: {type(exc).__name__}."
    finally:
        if owns_client:
            await client.aclose()

    delivery = WebhookDelivery(
        lead_id=lead.id,
        target_url=target_url,
        trigger_event=trigger_event,
        status_code=status_code,
        success=success,
        response_body=response_body,
        error_message=error_message,
        attempt_number=attempt_number,
    )
    db.add(delivery)
    db.commit()
    db.refresh(delivery)
    return delivery
