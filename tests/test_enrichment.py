"""
Tests for app/enrichment.py, covering mock defaults, fail-loud guard on
unimplemented providers (issue #2), and ENRICHMENT_PROVIDER=bazaar_people.
"""
import pytest

import app.enrichment as enrichment_mod
from app.enrichment import enrich_companies


def test_default_provider_is_mock(monkeypatch):
    monkeypatch.delenv("ENRICHMENT_PROVIDER", raising=False)
    result = enrich_companies([{"company_name": "Acme"}])
    assert result[0]["enrichment_source"] == "mock_v1"


def test_mock_fills_expected_default_fields(monkeypatch):
    monkeypatch.delenv("ENRICHMENT_PROVIDER", raising=False)
    result = enrich_companies([{"company_name": "Acme"}])[0]
    assert result["employee_count"] == 50
    assert result["funding_stage"] == "unknown"
    assert result["country"] == "unknown"
    assert result["regulatory_flags"] == []


def test_mock_does_not_override_existing_fields(monkeypatch):
    monkeypatch.delenv("ENRICHMENT_PROVIDER", raising=False)
    result = enrich_companies([{"company_name": "Acme", "employee_count": 900}])[0]
    assert result["employee_count"] == 900


def test_explicit_mock_provider_matches_default(monkeypatch):
    monkeypatch.setenv("ENRICHMENT_PROVIDER", "mock")
    result = enrich_companies([{"company_name": "Acme"}])
    assert result[0]["enrichment_source"] == "mock_v1"


def test_unimplemented_provider_raises_clear_error_not_silent_noop(monkeypatch):
    """Regression test: a misconfigured ENRICHMENT_PROVIDER must fail
    loudly, not silently return unenriched data or empty results that
    could be mistaken for a working real integration."""
    monkeypatch.setenv("ENRICHMENT_PROVIDER", "apollo")
    with pytest.raises(NotImplementedError, match="apollo"):
        enrich_companies([{"company_name": "Acme"}])


def test_bazaar_people_requires_api_key_loudly(monkeypatch):
    monkeypatch.setenv("ENRICHMENT_PROVIDER", "bazaar_people")
    monkeypatch.delenv("BAZAAR_API_KEY", raising=False)
    with pytest.raises(ValueError, match="BAZAAR_API_KEY"):
        enrich_companies([{"company_name": "Resend", "domain": "resend.com"}])


def test_bazaar_people_adapter_maps_verified_decision_maker(monkeypatch):
    monkeypatch.setenv("ENRICHMENT_PROVIDER", "bazaar_people")
    monkeypatch.setenv("BAZAAR_API_KEY", "demo_test_placeholder")

    def fake_post_json(url, payload, headers, timeout=65.0):
        assert url.endswith("/use/bazaar_people_outcome_v1")
        assert payload["input"]["domain"] == "resend.com"
        return 200, {
            "ok": True,
            "outcome": "ok",
            "run_id": "r_test_123",
            "receipt_sig": "sig_abc",
            "paid_micros": 200000,
            "output": {
                "ats_open_roles": 8,
                "verified_decision_maker": {"email": "bu@resend.com", "name": "Bu"},
                "domain_security_witness": {"dmarc_policy": "reject"},
                "buying_triggers": [{"trigger_type": "ats_hiring_velocity_ashby"}],
            },
        }

    monkeypatch.setattr(enrichment_mod, "_post_json", fake_post_json)
    result = enrich_companies([{"company_name": "Resend", "domain": "resend.com"}])
    assert len(result) == 1
    row = result[0]
    assert row["enrichment_source"] == "bazaar_people_v1"
    assert row["decision_maker_email"] == "bu@resend.com"
    assert row["ats_open_roles"] == 8
    assert row["dmarc_policy"] == "reject"
    assert row["bazaar_run_id"] == "r_test_123"
    assert len(row["buying_triggers"]) == 1
