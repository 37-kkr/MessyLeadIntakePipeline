"""Deterministic triage routing logic (never delegated to the LLM)."""

from __future__ import annotations

import re

from ..schemas import EnrichmentResult, ExtractedLead, LeadStatus

SPAM_OR_GIBBERISH_ALPHA_MIN = 3
REPEATED_CHAR_RE = re.compile(r"(.)\1{9,}")
WORD_RE = re.compile(r"[a-zA-Z]{2,}")


def looks_like_gibberish(raw_text: str) -> bool:
    """Detect clearly non-meaningful noise such as keyboard smash or pure symbols."""
    stripped = raw_text.strip()
    if len(stripped) < 6:
        return True
    if REPEATED_CHAR_RE.search(stripped):
        return True
    words = WORD_RE.findall(stripped)
    if len(words) < SPAM_OR_GIBBERISH_ALPHA_MIN:
        return True
    alpha_chars = sum(ch.isalpha() for ch in stripped)
    if alpha_chars / max(len(stripped), 1) < 0.25:
        return True
    return False


def route_lead(
    raw_text: str,
    extracted: ExtractedLead,
    enrichment: EnrichmentResult,
    *,
    extraction_failed: bool = False,
) -> tuple[LeadStatus, str]:
    """Compute deterministic status (AUTO_QUALIFIED | NEEDS_REVIEW | REJECTED) and reason."""
    # 1. Safe fallback when LLM extraction failed -> always human review, never drop/reject blindly.
    if extraction_failed:
        return (
            "NEEDS_REVIEW",
            "Routed to NEEDS_REVIEW: LLM extraction failed or returned invalid JSON; manual verification required.",
        )

    # 2. REJECTED conditions
    if extracted.intent == "SPAM":
        return (
            "REJECTED",
            "Rejected: classified as SPAM with no legitimate B2B intent.",
        )

    if looks_like_gibberish(raw_text):
        return (
            "REJECTED",
            "Rejected: input appears to be gibberish or lacks an actionable business request.",
        )

    if extracted.intent == "UNKNOWN" and extracted.confidence_score < 0.5 and not extracted.email:
        return (
            "REJECTED",
            "Rejected: irrelevant or unactionable message with no contact info and low signal.",
        )

    # 3. NEEDS_REVIEW explicit categories
    review_reasons: list[str] = []

    if extracted.intent == "SUPPORT":
        review_reasons.append("intent is SUPPORT (requires support triage)")
    elif extracted.intent == "UNKNOWN":
        review_reasons.append("intent is UNKNOWN")

    if extracted.confidence_score < 0.75:
        review_reasons.append(f"confidence_score ({extracted.confidence_score:.2f}) < 0.75")

    has_contact_info = bool(extracted.email)
    if not has_contact_info:
        review_reasons.append("missing contact email")

    has_verified_business_email = bool(
        extracted.email and enrichment.domain_valid and not enrichment.is_free_email
    )
    has_verified_website = enrichment.website_live

    if enrichment.is_free_email and not has_verified_website:
        review_reasons.append("free/personal email domain without a verified live company website")
    elif not has_verified_business_email and not has_verified_website:
        review_reasons.append("neither non-free business email DNS/MX nor live company website verified")

    # 4. AUTO_QUALIFIED check
    if (
        extracted.intent in ("SALES", "PARTNERSHIP")
        and extracted.confidence_score >= 0.75
        and has_contact_info
        and (has_verified_business_email or has_verified_website)
    ):
        signals: list[str] = []
        if has_verified_business_email:
            signals.append("valid non-free business email DNS/MX")
        if has_verified_website:
            signals.append(f"live company website (HTTP {enrichment.website_status_code})")
        return (
            "AUTO_QUALIFIED",
            f"Auto-qualified: {extracted.intent} intent (confidence {extracted.confidence_score:.2f}), "
            f"contact present ({extracted.email}), verified via {' and '.join(signals)}.",
        )

    reason_text = "; ".join(review_reasons) if review_reasons else "requires manual review"
    return ("NEEDS_REVIEW", f"Routed to NEEDS_REVIEW: {reason_text}.")
