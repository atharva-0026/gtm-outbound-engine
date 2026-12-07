"""
Enrichment layer.

This defaults to a mock implementation so the pipeline runs end-to-end
with zero API keys. Set ENRICHMENT_PROVIDER=bazaar_people (with
BAZAAR_API_KEY from https://bazaar.fastmesh.dev/wallet) to run verified-only
decision-maker enrichment, live buying triggers (Ashby/Greenhouse/Lever/HN),
and DMARC witnesses via Causal Bazaar ($0 billed on bounce).

Provider status as of 2026-12:
- Clay (clay.com) — orchestration tool layering multiple data providers.
- Clearbit — sunset as a standalone public API after HubSpot acquisition.
- Apollo.io — paid tier required for API access; unimplemented here until configured.
- bazaar_people — live verified-only enrichment (`bazaar_people_outcome_v1`,
  pure stdlib HTTP client, $0.20 fresh / $0.02 repeat ArchiveCache / $0 on fail).

Keep the function signature the same so main.py never has to change.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


DEFAULT_BAZAAR_STORE_URL = "https://bazaar.fastmesh.dev"
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def enrich_companies(companies: list[dict]) -> list[dict]:
    provider = os.environ.get("ENRICHMENT_PROVIDER", "mock").strip().lower() or "mock"
    if provider == "mock":
        return _enrich_mock(companies)
    return _enrich_live(companies, provider)


def _enrich_mock(companies: list[dict]) -> list[dict]:
    enriched = []
    for c in companies:
        c = dict(c)
        c.setdefault("employee_count", 50)
        c.setdefault("funding_stage", "unknown")
        c.setdefault("country", "unknown")
        c.setdefault("regulatory_flags", [])
        c["enrichment_source"] = "mock_v1"
        enriched.append(c)
    return enriched


def _infer_domain(company: dict[str, Any]) -> str:
    raw = str(company.get("domain") or company.get("website") or "").strip().lower()
    if raw:
        host = urllib.parse.urlsplit(raw if "://" in raw else f"https://{raw}").hostname or ""
        if _DOMAIN_RE.match(host):
            return host
    name = re.sub(r"[^a-z0-9]+", "", str(company.get("company_name") or "").lower())
    return f"{name}.com" if name else ""


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float = 65.0) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read(16_384).decode("utf-8", errors="replace") if exc.fp else "{}"
        try:
            return int(exc.code), json.loads(body)
        except Exception:
            return int(exc.code), {"error": body}


def _enrich_bazaar_people(companies: list[dict]) -> list[dict]:
    api_key = os.environ.get("BAZAAR_API_KEY", "").strip()
    if not api_key:
        raise ValueError(
            "ENRICHMENT_PROVIDER='bazaar_people' requires BAZAAR_API_KEY "
            "(create a key at https://bazaar.fastmesh.dev/wallet). "
            "Refusing to fall back silently to mock data."
        )
    store_url = os.environ.get("BAZAAR_STORE_URL", DEFAULT_BAZAAR_STORE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(store_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Invalid BAZAAR_STORE_URL {store_url!r}: expected https:// URL.")

    enriched: list[dict] = []
    for raw_company in companies:
        c = dict(raw_company)
        domain = _infer_domain(c)
        if not domain:
            raise ValueError(f"Cannot infer valid domain from company record: {raw_company!r}")

        status, resp = _post_json(
            f"{store_url}/use/bazaar_people_outcome_v1",
            {
                "input": {"domain": domain, "outreach_mode": "preview_only"},
                "max_cost_micros": 250_000,
                "timeout_sec": 60.0,
            },
            headers={"Authorization": f"Bearer {api_key}"},
        )
        if status != 200 or resp.get("outcome") not in ("ok", "fail"):
            raise RuntimeError(f"bazaar_people request failed for {domain!r} (HTTP {status}): {resp}")

        out = resp.get("output") if isinstance(resp.get("output"), dict) else {}
        dm = out.get("verified_decision_maker") if isinstance(out.get("verified_decision_maker"), dict) else {}
        sec = out.get("domain_security_witness") if isinstance(out.get("domain_security_witness"), dict) else {}
        triggers = out.get("buying_triggers") if isinstance(out.get("buying_triggers"), list) else []

        c.setdefault("employee_count", 50)
        c.setdefault("funding_stage", "unknown")
        c.setdefault("country", "unknown")
        c.setdefault("regulatory_flags", [])
        c["domain"] = domain
        c["decision_maker_email"] = dm.get("email", "")
        c["decision_maker_name"] = dm.get("name", "")
        c["buying_triggers"] = triggers
        c["ats_open_roles"] = int(out.get("ats_open_roles") or 0)
        c["dmarc_policy"] = sec.get("dmarc_policy", "")
        c["bazaar_run_id"] = resp.get("run_id", "")
        c["bazaar_receipt_sig"] = resp.get("receipt_sig", "")
        c["paid_micros"] = int(resp.get("paid_micros") or 0)
        c["enrichment_source"] = "bazaar_people_v1"
        enriched.append(c)
    return enriched


def _enrich_live(companies: list[dict], provider: str) -> list[dict]:
    if provider in ("bazaar_people", "bazaar-people"):
        return _enrich_bazaar_people(companies)
    raise NotImplementedError(
        f"ENRICHMENT_PROVIDER={provider!r} is not implemented. "
        "Supported providers: 'mock' (default) or 'bazaar_people' (with BAZAAR_API_KEY). "
        "Unset ENRICHMENT_PROVIDER (or set it to 'mock') to use mock data."
    )
