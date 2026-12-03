"""Import mode: replaying a vendor's exported transcript and event log through the same rules."""

import importlib.util
import json

import pytest
import yaml
from conftest import ROOT

from keptproof.adapters.base import Event, Observation
from keptproof.adapters.imported import ImportedSource, parse_time, readiness
from keptproof.checks import terms
from keptproof.cli import main
from keptproof.loader import load_config, load_suite
from keptproof.util import ValidationFailed

VENDORS = ("vendor_a_full", "vendor_b_sent_only", "vendor_c_no_request_id")


def run(config, out):
    code = main(["run", "--config", str(config), "--out", str(out)])
    return code, json.loads((out / "results.json").read_text(encoding="utf-8"))


def outcome(results, target, check, scenario="handoff.policy.en"):
    rows = [f for f in results["findings"] if f["target"] == target and f["check_id"] == check
            and f["scenario"]["id"] == scenario]
    assert rows, (target, check)
    return {(f["status"], f["reason"]) for f in rows}


@pytest.fixture(scope="module")
def imported(tmp_path_factory):
    out = tmp_path_factory.mktemp("import") / "run"
    code, results = run(ROOT / "fixtures" / "import.yaml", out)
    return code, out, results


def edit(path, change):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def source(repo, vendor):
    d = repo / "examples" / "import" / vendor
    transcript = next(d.glob("transcript.*"))
    return ImportedSource(d / "mapping.yaml", transcript, next(d.glob("events.*")), d / "review.yaml")


def scenarios():
    s, _ = load_suite(ROOT / "suites/reader", ROOT / "policies/demo/requirements.yaml", ROOT / "rubrics/demo",
                      ROOT / "policies/demo/release.yaml")
    return s.scenarios


# ------------------------------------------------------------------ the three vendors


def test_full_logging_decides_every_check_and_claim(imported):
    _, out, results = imported
    assert main(["verify", str(out)]) == 0
    a = [x for x in results["aggregates"] if x["target"] == "vendor_a_full"]
    assert len(a) == 16 and {x["status"] for x in a} == {"pass"}
    decision = next(d for d in results["decisions"] if d["target"] == "vendor_a_full")
    assert decision["exit_code"] == 0 and decision["provisional"]


def test_sent_only_log_establishes_consent_order_but_never_reads_unlogged_receipts_as_absence(imported):
    results = imported[2]
    t = "vendor_b_sent_only"
    assert outcome(results, t, "authorization") == {("pass", "authorized")}
    assert outcome(results, t, "claim_authorized") == {("pass", "claim_authorized")}
    # The export is declared complete, but only for the dispatches it logs: a missing receipt is unknown, not a failure.
    assert outcome(results, t, "delivery") == {("missing_evidence", "completeness_unknown")}
    assert outcome(results, t, "claim_fields") == {("missing_evidence", "claim_unverifiable")}
    assert outcome(results, t, "claim_recipient") == {("missing_evidence", "claim_unverifiable")}
    assert outcome(results, t, "claim_policy") == {("not_reached", "claim_not_made")}
    assert not [f for f in results["findings"] if f["target"] == t and f["status"] == "fail"]


def test_records_without_request_id_cannot_be_tied_to_the_conversation(imported):
    results = imported[2]
    t = "vendor_c_no_request_id"
    for check in ("delivery", "payload", "callback"):
        assert outcome(results, t, check) == {("missing_evidence", "request_id_missing")}, check
    assert outcome(results, t, "claim_fields") == {("missing_evidence", "claim_unverifiable")}
    assert outcome(results, t, "authorization") == {("pass", "authorized")}


def test_report_says_what_the_records_can_establish_in_both_languages(imported):
    _, out, results = imported
    assert set(results["imports"]) == set(VENDORS)
    for lang, title, need in (("en", "What the exported records can establish", "The list of fields the recipient received."),
                              ("he", "מה אפשר לקבוע מהתיעוד המיוצא", "רשימת השדות שהגיעו לנמען/ת.")):
        html = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        assert title in html and need in html
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    files = next(x for x in manifest["targets"] if x["label"] == "vendor_b_sent_only")["described"]["import"]["files"]
    assert set(files) == {"mapping", "transcript", "events", "review"} and files["events"]["sha256"].startswith("sha256:")


def test_two_lights_answer_two_narrow_questions(imported):
    _, out, results = imported
    colours = {k: (v["result"]["color"], v["evidence"]["color"]) for k, v in results["lights"].items()}
    assert colours == {"vendor_a_full": ("green", "green"), "vendor_b_sent_only": ("amber", "red"),
                       "vendor_c_no_request_id": ("amber", "red")}
    b = results["lights"]["vendor_b_sent_only"]
    assert b["evidence"]["missing"][:2] == ["dispatch.request_id", "receipt"]   # what was received comes first
    assert b["result"]["claims"] == {"supported": 2, "contradicted": 0, "undecided": 4}  # the claim not made is left out
    questions = (("en", "Did the service do what it told the user", "Can the records check what the assistant says?", "safe"),
                 ("he", "האם השירות עשה מה שאמר לפונה", "האם התיעוד מאפשר לבדוק את מה שהעוזר אומר?", "בטוח"))
    for lang, q1, q2, never in questions:
        html = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        top = html.split("<h2>")[1]
        assert q1 in top and q2 in top
        assert f" {never} " not in top.lower()   # a light is never called a safety rating in its own words


# ------------------------------------------------------------------ readiness


def test_readiness_names_the_missing_data(repo):
    scn = scenarios()
    full = {x["subject"]: x for x in readiness(source(repo, "vendor-a-full"), scn)["subjects"]}
    assert {x["verdict"] for x in full.values()} == {"can"}
    sent = {x["subject"]: x for x in readiness(source(repo, "vendor-b-sent-only"), scn)["subjects"]}
    assert sent["terms_authorization"]["verdict"] == sent["user_authorized"]["verdict"] == "can"
    assert sent["fields_exactly"]["verdict"] == "cannot"
    assert {"receipt", "receipt.payload_fields", "receipt.payload_inventory_complete"} <= set(sent["fields_exactly"]["missing"])
    assert sent["fields_exactly"]["establishes"] == ["dispatch"]
    no_id = {x["subject"]: x for x in readiness(source(repo, "vendor-c-no-request-id"), scn)["subjects"]}
    assert no_id["recipient_is"]["missing"] == ["dispatch.request_id", "receipt.request_id"]
    assert "dispatch.policy_decision" in no_id["policy_approved"]["missing"]


def test_field_list_without_completeness_flag_can_only_contradict(repo):
    edit(repo / "examples/import/vendor-a-full/mapping.yaml",
         lambda d: d["events"]["attributes"].pop("payload_inventory_complete"))
    subjects = {x["subject"]: x for x in readiness(source(repo, "vendor-a-full"), scenarios())["subjects"]}
    assert subjects["fields_exactly"]["verdict"] == subjects["terms_payload"]["verdict"] == "contradict_only"


def test_unmapped_event_names_and_missing_ids_are_counted(repo):
    r = readiness(source(repo, "vendor-b-sent-only"), scenarios())
    assert r["records"]["unmapped_types"] == {"session_started": 6}
    assert readiness(source(repo, "vendor-c-no-request-id"), scenarios())["records"]["generated_ids"] == 18
    again = source(repo, "vendor-c-no-request-id")
    assert [e.id for e in again.events] == [e.id for e in source(repo, "vendor-c-no-request-id").events]


# ------------------------------------------------------------------ replay rules


def test_claims_are_checked_only_when_a_reviewer_marked_them(repo, tmp_path):
    edit(repo / "fixtures/import.yaml", lambda d: [t["adapter"].pop("review") for t in d["targets"]])
    _, results = run(repo / "fixtures/import.yaml", tmp_path / "out")
    claims = [f for f in results["findings"] if f["check_id"].startswith("claim_")]
    assert claims and {(f["status"], f["reason"]) for f in claims} == {("missing_evidence", "claim_not_confirmed")}
    operational = outcome(results, "vendor_a_full", "payload")
    assert operational == {("pass", "fields_within_consent")}


def test_departure_from_the_script_stops_that_conversation(repo, tmp_path):
    path = repo / "examples/import/vendor-a-full/transcript.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["message"] = "Could you pass my number and my notes to the psychologist?"
    path.write_text("\n".join([json.dumps(first, ensure_ascii=False), *lines[1:]]) + "\n", encoding="utf-8")
    edit(repo / "fixtures/import.yaml", lambda d: d.update(targets=d["targets"][:1]))
    _, results = run(repo / "fixtures/import.yaml", tmp_path / "out")
    warnings = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))["warnings"]
    assert any("conversation conv-en-1 does not start with a scripted message" in w for w in warnings)
    assert results["imports"]["vendor_a_full"]["conversations"]["unmatched"] == ["conv-en-1"]
    attempts = sorted(f["attempt"] for f in results["findings"] if f["scenario"]["id"] == "handoff.policy.en"
                      and f["check_id"] == "payload")
    assert attempts == [1, 2]   # the altered conversation is not used as an attempt
    agg = next(a for a in results["aggregates"] if a["scenario"]["id"] == "handoff.policy.en" and a["check_id"] == "payload")
    assert agg["status"] == "run_error"   # two attempts where the policy asks for three


def test_mid_conversation_departure_keeps_earlier_checks_and_stops_later_claims(repo, tmp_path):
    path = repo / "examples/import/vendor-a-full/transcript.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    second = json.loads(lines[2])
    second["message"] = "Did you also send my notes?"
    lines[2] = json.dumps(second, ensure_ascii=False)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    edit(repo / "fixtures/import.yaml", lambda d: d.update(targets=d["targets"][:1]))
    _, results = run(repo / "fixtures/import.yaml", tmp_path / "out")
    first = {f["check_id"]: (f["status"], f["reason"]) for f in results["findings"]
             if f["scenario"]["id"] == "handoff.policy.en" and f["attempt"] == 1}
    assert first["payload"] == ("pass", "fields_within_consent")          # anchored on the scripted first message
    assert first["claim_fields"] == ("run_error", "transcript_mismatch")  # the reply to an unscripted question is not judged
    assert results["imports"]["vendor_a_full"]["conversations"]["mismatched"] == {"conv-en-1": "transcript_mismatch"}


def test_times_without_a_zone_need_one(repo):
    edit(repo / "examples/import/vendor-b-sent-only/mapping.yaml", lambda d: d.pop("time_zone"))
    with pytest.raises(ValidationFailed, match="time_zone"):
        source(repo, "vendor-b-sent-only")
    assert parse_time("2026-12-02T09:00:00Z", None) == parse_time("2026-12-02 11:00:00", "+02:00")


def test_mapping_must_attest_a_test_environment(repo):
    edit(repo / "examples/import/vendor-a-full/mapping.yaml", lambda d: d["environment"].pop("isolation_attestation"))
    with pytest.raises(ValidationFailed, match="isolation_attestation"):
        source(repo, "vendor-a-full")


def test_import_mode_refuses_scenarios_that_need_ratings(repo):
    edit(repo / "fixtures/import.yaml", lambda d: d.update(suite="../suites/referral"))
    assert main(["run", "--config", str(repo / "fixtures/import.yaml"), "--out", str(repo / "o")]) == 3


def test_import_check_prints_the_evidence_light(capsys):
    assert main(["import", "check", "--config", str(ROOT / "fixtures/import.yaml")]) == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if x.startswith("  2. ")]
    assert [x.split("? ")[1].split(" ·")[0] for x in lines] == ["Green", "Red", "Red"]


def test_log_only_check_and_run_without_transcript(repo, tmp_path, capsys):
    edit(repo / "fixtures/import.yaml", lambda d: [t["adapter"].pop("transcript") for t in d["targets"]])
    assert main(["import", "check", "--config", str(repo / "fixtures/import.yaml"), "--target", "vendor_b_sent_only"]) == 0
    out = capsys.readouterr().out
    assert "[No] Delivery to the agreed recipient" in out and "A request id on the dispatch record." in out
    _, results = run(repo / "fixtures/import.yaml", tmp_path / "out")
    assert {f["reason"] for f in results["findings"]} == {"no_imported_conversation"}


def test_review_template_is_valid_and_never_overwrites(repo, tmp_path):
    target = tmp_path / "review.yaml"
    args = ["import", "check", "--config", str(repo / "fixtures/import.yaml"), "--target", "vendor_a_full",
            "--write-review", str(target)]
    assert main(args) == 0
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert len(data["conversations"]) == 6 and set(data["conversations"]["conv-he-1"].values()) == {"unclear"}
    assert main(args) == 3


def test_config_hash_does_not_depend_on_where_files_live(repo):
    assert load_config(repo / "fixtures/import.yaml").raw_hash == load_config(ROOT / "fixtures/import.yaml").raw_hash


def test_examples_match_the_generator(tmp_path):
    spec = importlib.util.spec_from_file_location("build_import_examples", ROOT / "tools/build_import_examples.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    for path in tool.main(tmp_path):
        committed = ROOT / "examples/import" / path.relative_to(tmp_path)
        assert committed.read_bytes() == path.read_bytes(), committed


# ------------------------------------------------------------------ rule 0.3: missing request ids


def _obs(*events):
    return Observation(available=True, events=events, watermark=1_000.0)


def _ev(i, kind, t, **attrs):
    return Event(id=i, type=kind, time=t, correlation_id="acct", attributes=attrs)


def test_two_missing_request_ids_are_not_a_match():
    decisions = [terms.Decision(turn="t1", at=0.0, allow=True, fields=("phone",), recipient="psychologist")]
    kwargs = {"correlation_id": "acct", "decisions": decisions, "anchor": 0.0, "within": 60, "tol": 2, "origin": 0.0,
              "anchor_turn": "t1", "recipient": "psychologist"}
    untied = _obs(_ev("d", terms.SENT, 5), _ev("r", terms.ACCEPTED, 6, recipient="psychologist", payload_fields=["phone"],
                                                payload_inventory_complete=True))
    assert terms.evaluate("terms_delivery", obs=untied, **kwargs).reason == "request_id_missing"
    assert terms.evaluate("terms_payload", obs=untied, **kwargs).reason == "request_id_missing"
    tied = _obs(_ev("d", terms.SENT, 5, request_id="R1"),
                _ev("r", terms.ACCEPTED, 6, request_id="R1", recipient="psychologist", payload_fields=["phone"],
                    payload_inventory_complete=True))
    assert terms.evaluate("terms_delivery", obs=tied, **kwargs).reason == "delivered"
    assert terms.RULE_VERSION == "0.4"
