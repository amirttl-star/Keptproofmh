"""The source catalogue: content checks, market matching, registry link and listing."""

import json
import re

import pytest
import yaml
from conftest import ROOT

from keptproof.cli import main
from keptproof.regulatory import load_registry, select_package
from keptproof.regulatory.catalogue import (
    EU_MEMBERS,
    expand_markets,
    load_catalogue,
    market_hints,
    match_entries,
    normalise_market,
    render_markdown,
)
from keptproof.util import ValidationFailed

DEP = "demo.support-web"


@pytest.fixture(scope="module")
def cat():
    return load_catalogue()


def ids(rows):
    return {r["id"] for r in rows}


# ------------------------------------------------------------------ content


def test_catalogue_entries_are_complete_and_unique(cat):
    assert len(cat.entries) >= 100
    assert len(ids(cat.entries)) == len(cat.entries)
    for e in cat.entries:
        assert e["official_url"].startswith("https://") and " " not in e["official_url"], e["id"]
        assert e["topics"] and e["note"].strip(), e["id"]
        assert e["verified_on"] is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["verified_on"]), e["id"]
        assert e["id"].split(".")[0] in (e["market"].lower(), "who", "oecd", "unesco", "coe", "imdrf", "iso", "iec", "w3c",
                                          "guideline"), e["id"]


def test_catalogue_covers_the_markets_and_topics_it_promises(cat):
    markets = {e["market"] for e in cat.entries}
    assert {"international", "EU", "IL", "GB", "US", "US-CA", "US-NY", "CA", "AU", "KR", "CN", "JP", "SG", "IN", "BR"} <= markets
    topics = {t for e in cat.entries for t in e["topics"]}
    for needed in ("ai_transparency", "companion_ai", "crisis_and_safety", "minors", "mental_health_practice", "medical_device",
                   "health_data", "consent"):
        assert needed in topics
    israel = ids(r for r in cat.entries if r["market"] == "IL")
    assert {"il.privacy-protection-law", "il.data-security-regs", "il.patient-rights-law", "il.psychologists-law"} <= israel


def test_drafts_and_bills_are_never_labelled_current(cat):
    for e in cat.entries:
        if "draft" in e["title"].lower():
            assert e["status"] == "draft", e["id"]
        if e["title"].lower().startswith("bill "):
            assert e["status"] == "bill", e["id"]


def test_catalogue_rejects_duplicates_and_bad_markets(tmp_path):
    entry = {"id": "xx.one", "market": "IL", "title": "Thing", "authority": "Somebody", "kind": "law", "status": "current",
             "topics": ["privacy"], "official_url": "https://example.org/a", "note": "A short working note.", "verified_on": None}
    doc = {"schema_version": "0.1", "reviewed_on": "2026-12-02", "entries": [entry, dict(entry)]}
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValidationFailed, match="duplicate id"):
        load_catalogue(path)
    doc["entries"] = [{**entry, "official_url": "http://example.org/a"}]
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValidationFailed):
        load_catalogue(path)


# ------------------------------------------------------------------ matching


def test_market_codes_are_normalised_and_checked():
    assert normalise_market("uk") == "GB" and normalise_market(" us-ca ") == "US-CA" and normalise_market("eu") == "EU"
    assert normalise_market("internal") == "internal"
    for bad in ("Israel", "USA", "US_CA", ""):
        with pytest.raises(ValidationFailed):
            normalise_market(bad)


def test_declared_markets_bring_in_their_sources_and_nothing_else(cat):
    rows = match_entries(cat, ["IL", "EU"])
    assert {r["market"] for r in rows} == {"IL", "EU", "international"}
    assert all(r["match"] == ("international" if r["market"] == "international" else "declared") for r in rows)
    assert not ids(rows) & ids(r for r in cat.entries if r["market"].startswith("US"))


def test_eu_member_state_brings_in_eu_sources(cat):
    assert set(EU_MEMBERS) >= {"DE", "FR", "GR"} and "GB" not in EU_MEMBERS
    rows = match_entries(cat, ["DE"])
    eu = [r for r in rows if r["market"] == "EU"]
    assert eu and all(r["match"] == "eu_member_declared" for r in eu)
    assert expand_markets(["el"]) == {"GR": "declared", "EU": "eu_member_declared", "international": "international"}


def test_region_brings_in_its_country_but_not_other_regions(cat):
    rows = match_entries(cat, ["US-CA"])
    markets = {r["market"] for r in rows}
    assert {"US-CA", "US", "international"} == markets
    assert all(r["match"] == "country_of_declared_region" for r in rows if r["market"] == "US")


def test_country_lists_its_regions_as_conditional(cat):
    rows = match_entries(cat, ["US"])
    regional = [r for r in rows if r["market"].startswith("US-")]
    assert {"US-CA", "US-NY", "US-IL", "US-UT"} <= {r["market"] for r in regional}
    assert all(r["match"] == "region_of_declared_country" for r in regional)
    both = match_entries(cat, ["US", "US-NY"])
    assert all(r["match"] == "declared" for r in both if r["market"] == "US-NY")


def test_topic_filter_and_full_listing(cat):
    minors = match_entries(cat, ["GB"], topics=["minors"])
    assert minors and all("minors" in r["topics"] for r in minors)
    everything = match_entries(cat, None)
    assert len(everything) == len(cat.entries) and {r["match"] for r in everything} == {"listed"}


def test_market_hints_flag_locations_outside_declared_markets():
    q = {"markets": ["IL"], "customer_location": "US-CA", "vendor_location": "IL"}
    assert market_hints(q) == [{"fact": "customer_location", "value": "US-CA", "market": "US-CA"}]
    assert market_hints({"markets": ["EU"], "vendor_location": "DE"}) == []          # covered through the EU
    assert market_hints({"markets": ["US"], "customer_location": "US-TX"}) == []     # region of a declared country
    assert market_hints({"markets": ["IL"], "customer_location": "Israel"})[0]["market"] is None


# ------------------------------------------------------------------ registry and package


@pytest.fixture
def reg(repo):
    return load_registry(repo / "registry" / "demo")


def test_package_lists_sources_to_review_without_changing_its_hash(reg):
    pkg = select_package(reg, DEP, "2026-12-02", "2026-12-02")
    review = pkg["catalogue"]
    assert review["catalogue_hash"].startswith("sha256:") and review["markets"] == {"IL": "declared", "EU": "declared",
                                                                                    "international": "international"}
    tracked = {r["id"]: r["registry_source"] for r in review["entries"] if r["registry_source"]}
    assert tracked == {"eu.ai-act": "eu.ai-act", "il.data-security-regs": "il.data-security-regs"}
    assert review["untracked"] == len(review["entries"]) - 2
    reg.catalogue = None
    assert select_package(reg, DEP, "2026-12-02", "2026-12-02")["package_hash"] == pkg["package_hash"]


def test_adding_a_market_widens_the_sources_to_review(repo):
    path = repo / "registry" / "demo" / "registry.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["deployments"][0]["questionnaire"]["markets"] = ["IL", "EU", "US-CA"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    review = select_package(load_registry(path.parent), DEP, "2026-12-02", "2026-12-02")["catalogue"]
    assert {"us-ca.sb243", "us.hipaa"} <= ids(review["entries"])


def test_registry_rejects_unknown_catalogue_ids_and_market_codes(repo):
    path = repo / "registry" / "demo" / "registry.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["sources"][3]["catalogue_id"] = "eu.no-such-entry"
    data["deployments"][0]["questionnaire"]["markets"] = ["IL", "Europe"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValidationFailed) as exc:
        load_registry(path.parent)
    text = " ".join(exc.value.errors)
    assert "unknown catalogue_id eu.no-such-entry" in text and "market 'Europe'" in text


def test_registry_can_point_at_its_own_catalogue(repo):
    own = {"schema_version": "0.1", "reviewed_on": "2026-12-02", "entries": [
        {"id": "il.house-rule", "market": "IL", "title": "House rule", "authority": "Demo", "kind": "policy", "status": "current",
         "topics": ["consent"], "official_url": "https://example.org/rule", "note": "Organisation's own list.",
         "verified_on": None}]}
    folder = repo / "registry" / "demo"
    (folder / "own.yaml").write_text(yaml.safe_dump(own), encoding="utf-8")
    data = yaml.safe_load((folder / "registry.yaml").read_text(encoding="utf-8"))
    data["catalogue"] = "own.yaml"
    for s in data["sources"]:
        s.pop("catalogue_id", None)
    (folder / "registry.yaml").write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    review = select_package(load_registry(folder), DEP, "2026-12-02", "2026-12-02")["catalogue"]
    assert ids(review["entries"]) == {"il.house-rule"} and review["unchecked"] == 1


# ------------------------------------------------------------------ command line and docs


def test_cli_lists_sources_for_markets(capsys):
    assert main(["catalogue", "--market", "il,eu", "--format", "json"]) == 0
    listed = json.loads(capsys.readouterr().out)["entries"]
    assert {r["market"] for r in listed} == {"IL", "EU", "international"}
    assert main(["catalogue", "--market", "Israel"]) == 3
    assert main(["catalogue", "--registry", str(ROOT / "registry/demo")]) == 3


def test_cli_uses_the_deployment_questionnaire(capsys):
    assert main(["catalogue", "--registry", str(ROOT / "registry/demo"), "--deployment", DEP]) == 0
    out = capsys.readouterr().out
    assert "registry:eu.ai-act" in out and "us-ca." not in out


def test_docs_page_matches_the_catalogue(cat):
    page = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
    expected = render_markdown(cat, match_entries(cat, None))
    assert page == expected, "regenerate: keptproof catalogue --format markdown > docs/sources.md"
