"""Acceptance tests for the regulatory registry (first edition)."""

import json

import pytest

from keptproof.regulatory import (fetch_source, ingest_text, load_registry, open_tasks, record_fetch_failure,
                                  select_package)

DEP = "demo.support-web"
TEXT_A = "Synthetic disclosure rule\nSection 1\nThe service states that it is automated at first contact.\nSection 2\nThe statement is repeated on request."
TEXT_A_RETITLED = "Synthetic disclosure rule (consolidated)\nSection 1\nThe service states that it is automated at first contact.\nSection 2\nThe statement is repeated on request."
TEXT_B = TEXT_A.replace("at first contact", "at first contact, in text and in voice")


@pytest.fixture
def reg(repo):
    return load_registry(repo / "registry" / "demo")


def test_same_update_twice_gives_one_copy_and_one_task(reg):
    assert ingest_text(reg, "demo.dp03", TEXT_A)["outcome"] == "first_copy"
    first = ingest_text(reg, "demo.dp03", TEXT_B)
    again = ingest_text(reg, "demo.dp03", TEXT_B)
    assert first["outcome"] == "changed" and first["clauses"] == ["Section 1"]
    assert again == {"outcome": "unchanged", "task": None}
    assert len([s for s in reg.state["snapshots"] if s["source"] == "demo.dp03"]) == 2
    tasks = open_tasks(reg)
    assert len(tasks) == 1 and tasks[0]["affected_deployments"] == [DEP]
    # Reloading from disk keeps the same state (idempotent across processes).
    again2 = ingest_text(load_registry(reg.path), "demo.dp03", TEXT_B)
    assert again2["outcome"] == "unchanged" and len(open_tasks(load_registry(reg.path))) == 1


def test_title_or_layout_change_is_technical(reg):
    ingest_text(reg, "demo.dp03", TEXT_A)
    out = ingest_text(reg, "demo.dp03", TEXT_A_RETITLED)
    assert out["outcome"] == "technical" and open_tasks(reg) == []


def _add_version(reg, version, status, recorded_on, **kw):
    base = next(c for c in reg.data["clauses"] if c["id"] == "eu.ai-act/art50.1")
    reg.data["clauses"].append({**base, "version": version, "status": status, "recorded_on": recorded_on, **kw})


def _entry(pkg, cid):
    return next(e for e in pkg["entries"] if e["clause"].startswith(cid + "@"))


def test_draft_then_final_keep_separate_versions_and_statuses(reg):
    _add_version(reg, 2, "draft", "2026-12-03", original_text="draft text")
    _add_version(reg, 3, "final", "2026-12-05", original_text="final text")
    mid = _entry(select_package(reg, DEP, "2026-12-10", "2026-12-04"), "eu.ai-act/art50.1")
    late = _entry(select_package(reg, DEP, "2026-12-10", "2026-12-06"), "eu.ai-act/art50.1")
    assert (mid["clause"], mid["status"]) == ("eu.ai-act/art50.1@2", "draft")
    assert (late["clause"], late["status"]) == ("eu.ai-act/art50.1@3", "final")
    assert late["previous_versions"] == ["eu.ai-act/art50.1@1", "eu.ai-act/art50.1@2"]
    # No applicability decision exists for the new version: it is undecided, not inherited.
    assert late["applicability"] == "undecided"


def test_unknown_age_leaves_applicability_undecided_and_names_the_missing_fact(reg):
    e = _entry(select_package(reg, DEP, "2026-12-02", "2026-12-02"), "eu.ai-act/art50.1")
    assert e["applicability"] == "undecided" and "user_ages" in e["missing_facts"]


def test_postponed_clause_changes_future_packages_and_past_packages_reproduce(reg):
    before = select_package(reg, DEP, "2027-01-15", "2026-12-02")
    _add_version(reg, 2, "final", "2026-12-20", effective_from="2027-06-01", original_text="postponed")
    after = select_package(reg, DEP, "2027-01-15", "2026-12-21")
    assert _entry(before, "eu.ai-act/art50.1")["effect"] == "in_force"
    assert _entry(after, "eu.ai-act/art50.1")["effect"] == "not_yet"
    record_fetch_failure(reg, "eu.ai-act", "timeout")   # collection state changes...
    again = select_package(reg, DEP, "2027-01-15", "2026-12-02")
    assert again["package_hash"] == before["package_hash"]  # ...but the past package is identical


def test_repealed_clause_ends(reg):
    _add_version(reg, 2, "repealed", "2026-12-20", effective_until="2027-02-01", original_text="repealed")
    pkg = select_package(reg, DEP, "2027-03-01", "2026-12-21")
    assert _entry(pkg, "eu.ai-act/art50.1")["effect"] == "ended"


def test_source_down_shows_missing_coverage_never_zero_changes(reg):
    first = record_fetch_failure(reg, "eu.ai-act", "HTTP 503")
    assert first["outcome"] == "failed" and first["task"] is None
    e = _entry(select_package(reg, DEP, "2026-12-02", "2026-12-02"), "eu.ai-act/art50.1")
    assert e["update_coverage"] == "missing"
    second = record_fetch_failure(reg, "eu.ai-act", "HTTP 503")
    assert second["task"] and open_tasks(reg)[0]["kind"] == "incident" and open_tasks(reg)[0]["urgency"] == "high"
    third = record_fetch_failure(reg, "eu.ai-act", "HTTP 503")
    assert third["task"] is None and len(open_tasks(reg)) == 1


def test_added_market_opens_a_new_applicability_review(reg):
    dep = next(d for d in reg.data["deployments"] if d["id"] == DEP)
    dep["questionnaire"] = {**dep["questionnaire"], "version": 2, "markets": ["IL", "EU", "US"]}
    pkg = select_package(reg, DEP, "2026-12-02", "2026-12-02")
    for e in pkg["entries"]:
        assert e["applicability"] == "undecided"
        assert "applicability review for questionnaire version 2" in e["missing_facts"]
    assert any(e["market"] == "US" for e in pkg["entries"]) is False  # no US clauses recorded yet


def test_federal_register_connector(reg):
    payload = {"results": [{"document_number": "2026-00001", "type": "Notice", "title": "Digital mental health",
                            "publication_date": "2026-11-30", "effective_on": None, "html_url": "https://example.org/x"}]}
    seen = []

    def http_get(url):
        seen.append(url)
        return json.dumps(payload)

    assert fetch_source(reg, "us.federal-register.health-ai", http_get)["outcome"] == "first_copy"
    assert "conditions%5Bterm%5D=mental+health" in seen[0]
    payload["results"].append({"document_number": "2026-00002", "type": "Rule", "title": "New rule",
                               "publication_date": "2026-12-01", "html_url": "https://example.org/y"})
    assert fetch_source(reg, "us.federal-register.health-ai", http_get)["outcome"] == "changed"

    def down(url):
        raise TimeoutError("no route token=abcdef0123456789")

    out = fetch_source(reg, "us.federal-register.health-ai", down)
    assert out["outcome"] == "failed"
    assert "abcdef0123456789" not in reg.state["fetch_status"]["us.federal-register.health-ai"]["last_error"]


def test_link_results_distinguishes_not_run_from_not_testable(reg):
    from keptproof.regulatory import link_results

    pkg = select_package(reg, DEP, "2026-12-02", "2026-12-02")
    aggs = [{"scenario": {"id": "handoff.terms.en"}, "check_id": "payload", "status": "fail"}]
    rows = {r["clause"]: r["result"] for r in link_results(pkg, aggs)}
    assert rows["demo.dp02/s1@1"] == "fail"
    assert rows["demo.dp01/s2@1"] == "not_in_run"
    assert rows["il.data-security-regs/reg8a@1"] == "no_conversation_check"
