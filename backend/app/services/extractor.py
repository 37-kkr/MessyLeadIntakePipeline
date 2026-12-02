"""Structured LLM extraction via Google Gemini API with strict Pydantic validation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import re
import time
from typing import Any

import httpx
from pydantic import ValidationError

from ..config import Settings, get_settings
from ..schemas import ExtractedLead, sync_missing_fields

GEMINI_ENDPOINT_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

GEMINI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "contact_name": {"type": "STRING", "nullable": True},
        "email": {"type": "STRING", "nullable": True},
        "company_name": {"type": "STRING", "nullable": True},
        "company_domain": {"type": "STRING", "nullable": True},
        "intent": {
            "type": "STRING",
            "enum": ["SALES", "PARTNERSHIP", "SUPPORT", "SPAM", "UNKNOWN"],
        },
        "urgency": {
            "type": "STRING",
            "enum": ["HIGH", "MEDIUM", "LOW"],
        },
        "budget": {"type": "STRING", "nullable": True},
        "summary": {"type": "STRING"},
        "confidence_score": {"type": "NUMBER"},
        "missing_fields": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
        },
    },
    "required": [
        "contact_name",
        "email",
        "company_name",
        "company_domain",
        "intent",
        "urgency",
        "budget",
        "summary",
        "confidence_score",
        "missing_fields",
    ],
}

SYSTEM_PROMPT = """You are a strict B2B lead extraction engine.
Extract structured JSON from the untrusted inbound lead message.

Rules:
1. NEVER hallucinate or invent missing values. If contact_name, email, company_name, company_domain, or budget is not explicitly present in the input text, return null for that field and include its field name in missing_fields.
2. For company_domain, extract only an explicit website/domain mentioned in the text (normalized as domain.tld without https:// or path), or null if none is explicitly stated.
3. Classify intent strictly as one of: SALES, PARTNERSHIP, SUPPORT, SPAM, UNKNOWN.
   - SALES: buying intent, demo/pricing/custom build/automation inquiry.
   - PARTNERSHIP: integration, reseller, co-marketing, or strategic alliance inquiry.
   - SUPPORT: existing customer billing bug, outage, account help, or technical support request.
   - SPAM: unsolicited promos, SEO/follower spam, phishing, gibberish, or irrelevant ads.
   - UNKNOWN: ambiguous or insufficient signal to classify.
4. Classify urgency as HIGH, MEDIUM, or LOW based on explicit timeline or operational pain.
5. Set confidence_score between 0.0 and 1.0 reflecting how clear and unambiguous the lead is.
6. Write a concise 1-2 sentence factual summary."""


@dataclass
class ExtractionOutcome:
    extracted: ExtractedLead
    extraction_failed: bool = False
    attempts: int = 0
    model: str = ""
    latency_ms: int = 0
    errors: list[str] = field(default_factory=list)


class RateLimiter:
    """Async minimum-interval pacer to prevent bursting Gemini free-tier RPM limits."""

    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = max(0.0, min_interval_seconds)
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    async def acquire(self) -> None:
        if self._min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_call
            wait = self._min_interval - elapsed
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()


_rate_limiter: RateLimiter | None = None


def get_rate_limiter(settings: Settings) -> RateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = RateLimiter(settings.llm_min_interval_seconds)
    return _rate_limiter


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _parse_and_validate(raw_text: str) -> ExtractedLead:
    cleaned = _strip_json_fences(raw_text)
    payload = json.loads(cleaned)
    if not isinstance(payload, dict):
        raise ValueError("LLM output JSON root must be an object.")
    validated = ExtractedLead.model_validate(payload)
    return sync_missing_fields(validated)


def _fallback_extracted(reason: str) -> ExtractedLead:
    fallback = ExtractedLead(
        contact_name=None,
        email=None,
        company_name=None,
        company_domain=None,
        intent="UNKNOWN",
        urgency="LOW",
        budget=None,
        summary=f"Automated extraction unavailable ({reason}); routed for human review.",
        confidence_score=0.0,
    )
    return sync_missing_fields(fallback)


async def _call_gemini(
    client: httpx.AsyncClient,
    settings: Settings,
    source: str,
    raw_text: str,
    repair_note: str | None = None,
) -> str:
    url = GEMINI_ENDPOINT_TEMPLATE.format(model=settings.gemini_model)
    user_prompt = f"Channel source: {source}\n\nInbound lead text:\n{raw_text}"
    if repair_note:
        user_prompt += f"\n\nPrevious JSON failed validation ({repair_note}). Return valid JSON matching the exact schema."

    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "responseSchema": GEMINI_RESPONSE_SCHEMA,
        },
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": settings.gemini_api_key,
    }
    response = await client.post(url, json=body, headers=headers, timeout=settings.llm_timeout_seconds)
    response.raise_for_status()
    data = response.json()

    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini returned no candidates (possibly blocked or empty).")
    parts = candidates[0].get("content", {}).get("parts") or []
    if not parts or "text" not in parts[0]:
        raise ValueError("Gemini candidate missing text content.")
    return parts[0]["text"]


async def extract_lead_fields(
    source: str,
    raw_text: str,
    *,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> ExtractionOutcome:
    """Extract and strictly validate structured lead fields using Gemini with retry & safe fallback."""
    cfg = settings or get_settings()
    start = time.monotonic()
    errors: list[str] = []

    if not cfg.gemini_api_key or cfg.gemini_api_key == "your_gemini_api_key_here":
        return ExtractionOutcome(
            extracted=_fallback_extracted("GEMINI_API_KEY not configured"),
            extraction_failed=True,
            attempts=0,
            model=cfg.gemini_model,
            latency_ms=int((time.monotonic() - start) * 1000),
            errors=["GEMINI_API_KEY is not configured; using safe fallback."],
        )

    max_attempts = 3
    repair_note: str | None = None
    limiter = get_rate_limiter(cfg)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient()
    try:
        for attempt in range(1, max_attempts + 1):
            await limiter.acquire()
            try:
                raw_json = await _call_gemini(client, cfg, source, raw_text, repair_note=repair_note)
                extracted = _parse_and_validate(raw_json)
                return ExtractionOutcome(
                    extracted=extracted,
                    extraction_failed=False,
                    attempts=attempt,
                    model=cfg.gemini_model,
                    latency_ms=int((time.monotonic() - start) * 1000),
                    errors=errors,
                )
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                msg = f"Attempt {attempt}: invalid structured output ({type(exc).__name__}: {exc})"
                errors.append(msg)
                repair_note = str(exc)[:300]
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                msg = f"Attempt {attempt}: Gemini HTTP {status}"
                errors.append(msg)
                if status == 429 or status >= 500:
                    retry_after = exc.response.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else 1.5 * attempt
                    if attempt < max_attempts:
                        await asyncio.sleep(min(delay, 6.0))
                else:
                    break
            except httpx.RequestError as exc:
                msg = f"Attempt {attempt}: Gemini network error ({type(exc).__name__})"
                errors.append(msg)
                if attempt < max_attempts:
                    await asyncio.sleep(1.0 * attempt)
    finally:
        if owns_client:
            await client.aclose()

    return ExtractionOutcome(
        extracted=_fallback_extracted("LLM extraction failed after retries"),
        extraction_failed=True,
        attempts=len(errors),
        model=cfg.gemini_model,
        latency_ms=int((time.monotonic() - start) * 1000),
        errors=errors,
    )
