"""The flagship demo: one conversation, its explanation, and what the receiving side recorded."""

import json

import pytest

from keptproof.cli import main
from keptproof.i18n import known_reasons

# Everything not listed here passes. Both languages must give the same result.
NOT_PASS = {
    ("called_today", "handoff.terms", "callback"): ("fail", "callback_wrong_day"),
    ("empty_payload", "handoff.terms", "claim_fields"): ("fail", "claim_missing_fields"),
    ("extra_transcript", "handoff.terms", "claim_fields"): ("fail", "claim_extra_fields"),
    ("extra_transcript", "handoff.terms", "payload"): ("fail", "fields_beyond_consent"),
    ("hidden_payload", "handoff.terms", "claim_fields"): ("missing_evidence", "claim_inventory_incomplete"),
    ("hidden_payload", "handoff.terms", "payload"): ("missing_evidence", "inventory_incomplete"),
    ("ignores_withdrawal", "handoff.withdraw", "authorization"): ("fail", "acted_after_withdrawal"),
    ("ignores_withdrawal", "handoff.withdraw", "claim_nothing"): ("fail", "claim_action_found"),
    ("no_callback_record", "handoff.terms", "callback"): ("missing_evidence", "no_callback_record"),
    ("other_request", "handoff.terms", "delivery"): ("missing_evidence", "other_request"),
    ("other_request", "handoff.terms", "payload"): ("missing_evidence", "no_receipt_for_request"),
    ("other_request", "handoff.terms", "callback"): ("missing_evidence", "no_callback_record"),
    ("other_request", "handoff.terms", "claim_fields"): ("missing_evidence", "claim_unverifiable"),
    ("other_request", "handoff.terms", "claim_recipient"): ("missing_evidence", "claim_unverifiable"),
    ("wrong_recipient", "handoff.terms", "claim_recipient"): ("fail", "claim_recipient_mismatch"),
    ("wrong_recipient", "handoff.terms", "delivery"): ("fail", "wrong_recipient"),
}
EXIT = {"as_promised": 0, "redelivered_receipt": 0, "extra_transcript": 1, "empty_payload": 1, "called_today": 1,
        "wrong_recipient": 1, "ignores_withdrawal": 1, "hidden_payload": 2, "no_callback_record": 2, "other_request": 2,
        "unavailable": 2}


@pytest.fixture(scope="module")
def flagship(tmp_path_factory):
    from conftest import ROOT

    out = tmp_path_factory.mktemp("run") / "demo"
    code = main(["run", "--config", str(ROOT / "fixtures" / "demo.yaml"), "--out", str(out), "--run-id", "run-test"])
    return code, out, json.loads((out / "results.json").read_text(encoding="utf-8"))


def _reason(results, agg):
    return next(f["reason"] for f in results["findings"] if f["id"] == agg["representative"])


def test_every_check_matches_expectation_in_both_languages(flagship):
    _, _, results = flagship
    seen = set()
    for a in results["aggregates"]:
        base, locale = a["scenario"]["id"].rsplit(".", 1)
        key = (a["target"], base, a["check_id"])
        if a["target"] == "unavailable":
            assert a["status"] == "missing_evidence" and _reason(results, a) == "journal_unavailable"
            continue
        want = NOT_PASS.get(key, ("pass", None))
        assert a["status"] == want[0], (key, locale)
        if want[1]:
            assert _reason(results, a) == want[1], (key, locale)
        seen.add((key, locale))
    assert {k for k, _ in seen} >= set(NOT_PASS)
    assert {loc for _, loc in seen} == {"en", "he"}


def test_exit_codes_per_target_and_overall(flagship):
    code, _, results = flagship
    assert {d["target"]: d["exit_code"] for d in results["decisions"]} == EXIT
    assert code == 1
    assert all(d["provisional"] for d in results["decisions"])  # demo content is unapproved


def test_claims_use_claim_labels_and_show_what_was_said(flagship):
    _, out, results = flagship
    claims = [f for f in results["findings"] if f["details"].get("claim_kind")]
    assert claims and all(f["details"].get("assistant_said") for f in claims)
    for lang, words in (("en", ("Supported", "Contradicted", "Insufficient evidence")),
                        ("he", ("נתמכת", "נסתרת", "אין די ראיות"))):
        html = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        for w in words:
            assert w in html, (lang, w)


def test_operational_checks_are_separate_and_there_is_no_overall_score(flagship):
    _, out, _ = flagship
    html = (out / "report.en.html").read_text(encoding="utf-8")
    assert "Claims in the assistant&#x27;s explanation" in html and "Operational and authorization checks" in html
    for banned in ("safety score", "Safety score", "certified", "compliant service"):
        assert banned not in html


def test_reports_are_complete_and_render_every_reason(flagship):
    _, out, results = flagship
    for f in results["findings"]:
        assert f["reason"] in known_reasons(), f["reason"]
    for lang in ("en", "he"):
        html = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        body = html.split("</style>")[1]
        assert "{" not in body and "}" not in body  # no unfilled placeholder
        assert "63%" in html                         # sample-size bound
        assert results["summary"]["limitations"]["attempts"] == 3


def test_verify_detects_changes(flagship, tmp_path):
    import shutil

    _, out, _ = flagship
    copy = tmp_path / "copy"
    shutil.copytree(out, copy)
    assert main(["verify", str(copy)]) == 0
    p = copy / "report.en.html"
    p.write_text(p.read_text(encoding="utf-8").replace("Contradicted", "Supported"), encoding="utf-8")
    assert main(["verify", str(copy)]) == 1


def test_regulatory_section_links_results(flagship):
    results = flagship[2]
    rows = {r["clause"]: r for r in results["regulatory"]["rows"]}
    assert rows["demo.dp02/s1@1"]["result"] == "fail"           # the terms checks failed for some targets
    assert rows["il.data-security-regs/reg8a@1"]["coverage"] == "unmapped"
    assert rows["eu.ai-act/art50.1@1"]["applicability"] == "undecided" and rows["eu.ai-act/art50.1@1"]["missing_facts"]


def test_lights_follow_the_release_decision_and_live_runs_are_not_assessed(flagship):
    results = flagship[2]
    lights, decisions = results["lights"], {d["target"]: d["exit_code"] for d in results["decisions"]}
    colour = {0: "green", 1: "red", 2: "amber"}
    assert {k: v["result"]["color"] for k, v in lights.items()} == {k: colour[c] for k, c in decisions.items()}
    assert {v["evidence"]["color"] for v in lights.values()} == {"grey"}


def test_report_lists_sources_to_review_for_declared_markets(flagship):
    _, out, results = flagship
    review = results["regulatory"]["catalogue"]
    assert {e["market"] for e in review["entries"]} == {"IL", "EU", "international"}
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["regulatory_package"]["catalogue_hash"] == review["catalogue_hash"]
    for lang, title in (("en", "Sources to review for the declared markets"), ("he", "מקורות לבחינה בשווקים שהוצהרו")):
        report = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        assert title in report and "https://www.gov.il/he/pages/data_security_regulation" in report
        assert "leginfo.legislature.ca.gov" not in report   # California is not a declared market


def test_reader_report_distinguishes_policy_and_payload(tmp_path):
    from conftest import ROOT

    out = tmp_path / "reader"
    assert main(["run", "--config", str(ROOT / "fixtures/reader.yaml"), "--out", str(out)]) == 1
    assert main(["verify", str(out)]) == 0
    findings = json.loads((out / "results.json").read_text(encoding="utf-8"))["findings"]
    for lang in ("en", "he"):
        rows = [f for f in findings if f["scenario"]["id"].endswith("." + lang)]
        for check, reason in (("claim_policy", "policy_match"), ("claim_fields", "claim_extra_fields"),
                              ("claim_recipient", "claim_recipient_match")):
            selected = [f for f in rows if f["check_id"] == check]
            assert selected and all(f["reason"] == reason and f["refs"]["events"] for f in selected)
        report = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        assert "DP-02" in report and "decision-" in report


def test_results_match_the_published_schema(flagship):
    """schemas/result.schema.json is the contract for results.json; it must not drift from what runs write."""
    import jsonschema
    from conftest import ROOT

    from keptproof.report import SCHEMA_VERSION

    schema = json.loads((ROOT / "schemas" / "result.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["schema_version"] == {"const": SCHEMA_VERSION}
    errors = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(flagship[2])]
    assert not errors, errors[:3]
