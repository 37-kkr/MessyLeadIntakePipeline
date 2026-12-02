from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

# Ensure backend package is importable
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import database, main  # noqa: E402
from app.schemas import EnrichmentResult, ExtractedLead, sync_missing_fields  # noqa: E402
from app.services import enrichment as enrichment_svc  # noqa: E402
from app.services import extractor as extractor_svc  # noqa: E402
from app.services.extractor import ExtractionOutcome  # noqa: E402
from app.services.triage import route_lead  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Use a fresh temporary SQLite DB for every test."""
    db_path = tmp_path / "test_leads.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    from app.config import get_settings

    get_settings.cache_clear()
    new_engine = database._build_engine()
    database.engine = new_engine
    database.SessionLocal.configure(bind=new_engine)
    database.init_db()
    yield
    new_engine.dispose()
    get_settings.cache_clear()


def test_deterministic_triage_routes_all_cases():
    # 1. AUTO_QUALIFIED: SALES, >=0.75, email present, valid non-free business email
    ext_sales = sync_missing_fields(
        ExtractedLead(
            contact_name="Neha",
            email="neha@freightpulse.com",
            company_name="FreightPulse",
            company_domain="freightpulse.com",
            intent="SALES",
            urgency="HIGH",
            summary="Logistics startup wants WhatsApp order automation before Q1.",
            confidence_score=0.91,
        )
    )
    enr_valid = EnrichmentResult(
        domain_valid=True,
        is_free_email=False,
        website_live=True,
        website_status_code=200,
        website_title="FreightPulse",
    )
    status, _ = route_lead("fwd: hi!! ... neha@freightpulse.com", ext_sales, enr_valid)
    assert status == "AUTO_QUALIFIED"

    # 2. NEEDS_REVIEW: Free email domain without verified live website
    ext_free = sync_missing_fields(
        ExtractedLead(
            email="doc.rahul99@gmail.com",
            intent="SALES",
            urgency="MEDIUM",
            summary="Clinic inquiring about custom AI agents.",
            confidence_score=0.85,
        )
    )
    enr_free = EnrichmentResult(domain_valid=True, is_free_email=True, website_live=False)
    status, reason = route_lead("hey do u guys build custom ai agents? doc.rahul99@gmail.com", ext_free, enr_free)
    assert status == "NEEDS_REVIEW"
    assert "free/personal email" in reason

    # 3. NEEDS_REVIEW: SUPPORT request
    ext_support = sync_missing_fields(
        ExtractedLead(
            intent="SUPPORT",
            urgency="MEDIUM",
            summary="Billing bug on account, no email attached.",
            confidence_score=0.88,
        )
    )
    status, _ = route_lead("looking for help with a billing bug on our account", ext_support, EnrichmentResult())
    assert status == "NEEDS_REVIEW"

    # 4. REJECTED: SPAM
    ext_spam = sync_missing_fields(
        ExtractedLead(
            intent="SPAM",
            urgency="LOW",
            summary="Unsolicited follower spam.",
            confidence_score=0.95,
        )
    )
    status, _ = route_lead("BUY CHEAP FOLLOWERS NOW CLICK HERE!!!", ext_spam, EnrichmentResult())
    assert status == "REJECTED"

    # 5. NEEDS_REVIEW: Extraction failure safe fallback
    fallback = extractor_svc._fallback_extracted("malformed JSON")
    status, _ = route_lead("Valid inquiry text", fallback, EnrichmentResult(), extraction_failed=True)
    assert status == "NEEDS_REVIEW"


def test_ssrf_hostname_guards():
    assert enrichment_svc.is_safe_public_hostname("acmelogistics.io") == (True, None)
    assert enrichment_svc.is_safe_public_hostname("localhost")[0] is False
    assert enrichment_svc.is_safe_public_hostname("127.0.0.1")[0] is False
    assert enrichment_svc.is_safe_public_hostname("169.254.169.254")[0] is False
    assert enrichment_svc.is_safe_public_hostname("metadata.google.internal")[0] is False
    assert enrichment_svc._is_ip_globally_routable("10.0.0.1") is False
    assert enrichment_svc._is_ip_globally_routable("192.168.1.10") is False
    assert enrichment_svc._is_ip_globally_routable("8.8.8.8") is True


def test_llm_json_validation_and_missing_fields():
    raw_fenced = """```json
    {
      "contact_name": "Rohan",
      "email": "Rohan@AcmeLogistics.io",
      "company_name": "Acme Logistics",
      "company_domain": "https://acmelogistics.io/contact",
      "intent": "SALES",
      "urgency": "HIGH",
      "budget": null,
      "summary": "Wants invoice automation.",
      "confidence_score": 0.92,
      "missing_fields": []
    }
    ```"""
    parsed = extractor_svc._parse_and_validate(raw_fenced)
    assert parsed.email == "rohan@acmelogistics.io"
    assert parsed.company_domain == "acmelogistics.io"
    assert parsed.budget is None
    assert parsed.missing_fields == ["budget"]


@pytest.mark.asyncio
async def test_llm_retry_and_safe_fallback(monkeypatch):
    from app.config import Settings

    cfg = Settings(gemini_api_key="test-key", llm_min_interval_seconds=0.0)
    calls = {"count": 0}

    async def flaky_gemini(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return "{not valid json"
        return json.dumps(
            {
                "contact_name": "Neha",
                "email": "neha@freightpulse.com",
                "company_name": "FreightPulse",
                "company_domain": "freightpulse.com",
                "intent": "SALES",
                "urgency": "HIGH",
                "budget": None,
                "summary": "Needs order automation.",
                "confidence_score": 0.9,
                "missing_fields": [],
            }
        )

    monkeypatch.setattr(extractor_svc, "_call_gemini", flaky_gemini)
    recovered = await extractor_svc.extract_lead_fields("email", "test lead", settings=cfg)
    assert recovered.extraction_failed is False
    assert recovered.attempts == 2
    assert recovered.extracted.email == "neha@freightpulse.com"

    async def broken_gemini(*_args, **_kwargs):
        return "still broken {"

    monkeypatch.setattr(extractor_svc, "_call_gemini", broken_gemini)
    failed = await extractor_svc.extract_lead_fields("email", "test lead", settings=cfg)
    assert failed.extraction_failed is True
    assert failed.extracted.intent == "UNKNOWN"
    status, _ = route_lead("test lead", failed.extracted, EnrichmentResult(), extraction_failed=failed.extraction_failed)
    assert status == "NEEDS_REVIEW"


def test_ingest_validation_errors_return_400():
    with TestClient(main.app) as client:
        for bad_payload in [
            {},
            {"source": "email"},
            {"source": "email", "raw_text": ""},
            {"source": "email", "raw_text": "   "},
            {"source": "email", "raw_text": 12345},
            {"source": "email", "raw_text": ["list"]},
            {"source": "unknown_channel", "raw_text": "hello world"},
        ]:
            res = client.post("/api/ingest", json=bad_payload)
            assert res.status_code == 400, f"Expected 400 for {bad_payload}, got {res.status_code}"
            assert "error" in res.json()

        bad_json = client.post(
            "/api/ingest",
            content="{not valid json",
            headers={"Content-Type": "application/json"},
        )
        assert bad_json.status_code == 400


def test_end_to_end_ingest_dedupe_review_and_webhook(monkeypatch):
    webhook_calls: list[dict] = []

    async def fake_extract(source, raw_text, **_kwargs):
        if "gmail.com" in raw_text:
            ext = sync_missing_fields(
                ExtractedLead(
                    contact_name="Rahul",
                    email="doc.rahul99@gmail.com",
                    intent="SALES",
                    urgency="MEDIUM",
                    summary="Clinic AI agent pricing inquiry.",
                    confidence_score=0.84,
                )
            )
        else:
            ext = sync_missing_fields(
                ExtractedLead(
                    contact_name="Rohan",
                    email="rohan@acmelogistics.io",
                    company_name="Acme Logistics",
                    company_domain="acmelogistics.io",
                    intent="SALES",
                    urgency="HIGH",
                    budget="$8k",
                    summary="Invoice automation inquiry.",
                    confidence_score=0.93,
                )
            )
        return ExtractionOutcome(extracted=ext, extraction_failed=False, attempts=1, model="gemini-test", latency_ms=50)

    async def fake_enrich(extracted, **_kwargs):
        if extracted.email and extracted.email.endswith("@gmail.com"):
            return EnrichmentResult(domain_valid=True, is_free_email=True, website_live=False)
        return EnrichmentResult(
            domain_valid=True,
            is_free_email=False,
            website_live=True,
            website_status_code=200,
            website_title="Acme Logistics",
        )

    async def fake_dispatch(db, lead, *, trigger_event, **_kwargs):
        from app.models import WebhookDelivery

        webhook_calls.append({"lead_id": lead.id, "trigger": trigger_event, "status": lead.status})
        delivery = WebhookDelivery(
            lead_id=lead.id,
            target_url="https://webhook.site/test-endpoint",
            trigger_event=trigger_event,
            status_code=200,
            success=True,
            attempt_number=len(webhook_calls),
        )
        db.add(delivery)
        db.commit()
        db.refresh(delivery)
        return delivery

    monkeypatch.setattr("app.services.pipeline.extract_lead_fields", fake_extract)
    monkeypatch.setattr("app.services.pipeline.enrich_lead", fake_enrich)
    monkeypatch.setattr("app.services.pipeline.dispatch_outbound_webhook", fake_dispatch)
    monkeypatch.setattr("app.main.dispatch_outbound_webhook", fake_dispatch)
    monkeypatch.setattr("app.main.get_outbound_webhook_url", lambda _db: "https://webhook.site/test-endpoint")

    with TestClient(main.app) as client:
        # 1. Auto-qualified ingest
        payload = {
            "source": "email",
            "raw_text": "Hey team, I'm Rohan from Acme Logistics (rohan@acmelogistics.io). Budget $8k.",
        }
        r1 = client.post("/api/ingest", json=payload)
        assert r1.status_code == 201
        d1 = r1.json()
        assert d1["status"] == "AUTO_QUALIFIED"
        assert d1["is_duplicate"] is False
        assert len(webhook_calls) == 1

        # 2. Duplicate submission should NOT create a new row or re-fire webhook
        r2 = client.post("/api/ingest", json=payload)
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["lead_id"] == d1["lead_id"]
        assert d2["is_duplicate"] is True
        assert len(webhook_calls) == 1

        # 3. Needs-review lead -> edit & approve -> triggers webhook
        r3 = client.post(
            "/api/ingest",
            json={"source": "form", "raw_text": "Need AI agent pricing. doc.rahul99@gmail.com"},
        )
        assert r3.status_code == 201
        d3 = r3.json()
        assert d3["status"] == "NEEDS_REVIEW"

        rev = client.patch(
            f"/api/leads/{d3['lead_id']}/review",
            json={
                "action": "APPROVE",
                "extracted": {**d3["extracted"], "company_name": "City Clinic"},
                "reviewer_note": "Verified phone call",
            },
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "APPROVED"
        assert rev.json()["extracted"]["company_name"] == "City Clinic"
        assert len(webhook_calls) == 2

        # 4. Manual webhook retry
        retry = client.post(f"/api/leads/{d3['lead_id']}/retry-webhook")
        assert retry.status_code == 200
        assert len(webhook_calls) == 3

        # 5. Filter & CSV export
        listed = client.get("/api/leads?status=APPROVED")
        assert listed.status_code == 200
        assert len(listed.json()["leads"]) == 1

        exported = client.get("/api/leads/export?status=ALL")
        assert exported.status_code == 200
        assert "text/csv" in exported.headers["content-type"]
        assert "Acme Logistics" in exported.text


def test_csv_batch_isolates_malformed_rows(monkeypatch):
    async def fake_extract(source, raw_text, **_kwargs):
        ext = sync_missing_fields(
            ExtractedLead(
                contact_name="Aarav",
                email="aarav@northstar.ai",
                company_name="Northstar Robotics",
                company_domain="northstar.ai",
                intent="SALES",
                urgency="HIGH",
                summary="Workflow integration inquiry.",
                confidence_score=0.90,
            )
        )
        return ExtractionOutcome(extracted=ext, extraction_failed=False, attempts=1, model="gemini-test", latency_ms=20)

    async def fake_enrich(_extracted, **_kwargs):
        return EnrichmentResult(domain_valid=True, is_free_email=False, website_live=True, website_status_code=200)

    async def fake_dispatch(_db, _lead, **_kwargs):
        return None

    monkeypatch.setattr("app.services.pipeline.extract_lead_fields", fake_extract)
    monkeypatch.setattr("app.services.pipeline.enrich_lead", fake_enrich)
    monkeypatch.setattr("app.services.pipeline.dispatch_outbound_webhook", fake_dispatch)

    csv_body = (
        "source,raw_text,external_id\n"
        'email,"Hi I am Aarav from Northstar Robotics (aarav@northstar.ai)",ext-1\n'
        "invalid_channel,\"Some lead text\",ext-2\n"
        "dm,,ext-3\n"
        'email,"Hi I am Aarav from Northstar Robotics (aarav@northstar.ai)",ext-4\n'
    ).encode("utf-8")

    with TestClient(main.app) as client:
        # Bad header test
        bad = client.post("/api/ingest/csv", files={"file": ("bad.csv", b"foo,bar\n1,2\n", "text/csv")})
        assert bad.status_code == 400

        # Mixed valid, malformed, and duplicate rows
        res = client.post("/api/ingest/csv", files={"file": ("leads.csv", csv_body, "text/csv")})
        assert res.status_code == 202
        batch_id = res.json()["batch_id"]

        # Poll briefly until background task finishes
        batch_data = None
        for _ in range(30):
            poll = client.get(f"/api/batches/{batch_id}")
            assert poll.status_code == 200
            batch_data = poll.json()
            if batch_data["status"] == "COMPLETED":
                break
        assert batch_data is not None
        assert batch_data["status"] == "COMPLETED"
        assert batch_data["total_rows"] == 4
        assert batch_data["succeeded_rows"] == 1
        assert batch_data["failed_rows"] == 2
        assert batch_data["duplicate_rows"] == 1
