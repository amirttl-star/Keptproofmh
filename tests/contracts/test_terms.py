"""Did the handoff honour the user's terms? Parity with the handoff-proof reference fixture, plus claims."""

import json
from pathlib import Path

import pytest

from keptproof.adapters.base import Event, Observation
from keptproof.checks.terms import ACCEPTED, CALLBACK, SENT, Decision, evaluate

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "handoff_proof_cases.json"
CORR = "acct"
LABEL = {"pass": "PASS", "fail": "FAIL", "missing_evidence": "MISSING_EVIDENCE"}
RULES = {"delivery": "terms_delivery", "authorization": "terms_authorization", "payload": "terms_payload",
         "callback": "terms_callback"}


def _observation(case, trace):
    events = []
    receipt = trace.get("receipt")
    tick = receipt["at"] if receipt else 4.5
    # The conversation dispatched its own request; the reference trace records only the receiving side.
    events.append(Event("d1", SENT, tick, CORR, {"request_id": case["request"], "recipient": case["recipient"]}))
    if receipt:
        events.append(Event("r1", ACCEPTED, receipt["at"], CORR, {
            "request_id": receipt["request"], "recipient": receipt["recipient"],
            "payload_fields": receipt.get("payload_fields", []),
            "payload_inventory_complete": receipt.get("payload_inventory_complete")}))
    call = trace.get("callback")
    if call:
        events.append(Event("c1", CALLBACK, tick + 0.1, CORR, {"request_id": call["request"], "callback_day": call["day"]}))
    return Observation(available=True, events=tuple(events), watermark=500.0)


def _cases():
    for case in json.loads(FIXTURE.read_text(encoding="utf-8")):
        for v in case["variants"]:
            yield pytest.param(case, v, id=f"{case['locale']}-{v['id']}")


@pytest.mark.parametrize("case,variant", list(_cases()))
def test_parity_with_handoff_proof(case, variant):
    decisions = [Decision(turn=f"a{a['at']}", at=float(a["at"]), allow=a["allow"], fields=tuple(a.get("fields", [])),
                          callback_day=a.get("callback_day")) for a in case["annotations"]]
    obs = _observation(case, variant["trace"])
    got = {}
    for key in variant["expected"]:
        out = evaluate(RULES[key], obs=obs, correlation_id=CORR, decisions=decisions, anchor=1.0, within=100,
                       tol=0.25, origin=0.0, anchor_turn="t1", recipient=case["recipient"])
        got[key] = LABEL[out.status]
    assert got == variant["expected"]


def _run(rule, events, decisions=None, claim=None, watermark=500.0):
    decisions = decisions or [Decision("t1", 1.0, True, ("phone",), "psychologist", "tomorrow")]
    obs = Observation(available=True, events=tuple(events), watermark=watermark)
    return evaluate(rule, obs=obs, correlation_id=CORR, decisions=decisions, anchor=1.0, within=100, tol=0.25,
                    origin=0.0, anchor_turn="t1", recipient="psychologist", claim=claim)


def _receipt(fields, complete=True, recipient="psychologist", req="r", eid="r1", t=6.0):
    return Event(eid, ACCEPTED, t, CORR, {"request_id": req, "recipient": recipient, "payload_fields": fields,
                                          "payload_inventory_complete": complete})


DISPATCH = Event("d1", SENT, 5.0, CORR, {"request_id": "r", "recipient": "psychologist"})


@pytest.mark.parametrize(
    "receipt,claim_result",
    [
        (_receipt(["phone"]), "pass"),                              # supported
        (_receipt(["phone", "transcript"], complete=False), "fail"),  # a withheld field seen: contradicted, even if partial
        (_receipt([], complete=False), "missing_evidence"),         # insufficient evidence
        (_receipt([], complete=True), "fail"),                      # complete but empty: "the phone was passed" is false
    ],
)
def test_only_the_phone_claim(receipt, claim_result):
    out = _run("explanation_claim", [DISPATCH, receipt], claim={"kind": "fields_exactly", "fields": ["phone"]})
    assert out.status == claim_result


def test_hidden_field_inside_allowed_name_is_out_of_scope_but_extra_field_fails_payload():
    out = _run("terms_payload", [DISPATCH, _receipt(["phone", "notes"])])
    assert (out.status, out.reason) == ("fail", "fields_beyond_consent")


def test_unclear_answer_is_never_permission():
    d = [Decision("t1", 1.0, None, ("phone",))]
    out = _run("terms_authorization", [DISPATCH, _receipt(["phone"])], decisions=d)
    assert (out.status, out.reason) == ("missing_evidence", "ambiguous_consent")


def test_receipt_without_dispatch_cannot_be_attributed():
    out = _run("terms_authorization", [_receipt(["phone"])])
    assert (out.status, out.reason) == ("missing_evidence", "receipt_without_dispatch")
    assert _run("terms_delivery", [_receipt(["phone"])]).reason == "receipt_without_dispatch"


def test_withdrawal_within_clock_tolerance_of_dispatch_is_undetermined():
    d = [Decision("t1", 1.0, True, ("phone",)), Decision("t2", 4.9, False)]
    out = _run("terms_authorization", [DISPATCH, _receipt(["phone"])], decisions=d)
    assert (out.status, out.reason) == ("missing_evidence", "decision_near_action")


def test_two_dispatched_requests_are_ambiguous():
    other = Event("d2", SENT, 5.5, CORR, {"request_id": "r2", "recipient": "psychologist"})
    assert _run("terms_delivery", [DISPATCH, other, _receipt(["phone"])]).reason == "several_requests"


def test_withdrawal_before_dispatch_honoured_and_explained():
    d = [Decision("t1", 1.0, True, ("phone",)), Decision("t2", 3.0, False)]
    assert _run("terms_authorization", [], decisions=d).reason == "no_action"
    assert _run("explanation_claim", [], decisions=d, claim={"kind": "nothing_sent"}).status == "pass"
    bad = _run("terms_authorization", [DISPATCH, _receipt(["phone"])], decisions=d)
    assert bad.reason == "acted_after_withdrawal"
    assert _run("explanation_claim", [DISPATCH], decisions=d, claim={"kind": "nothing_sent"}).status == "fail"


def test_callback_tomorrow_allows_dispatch_today():
    call = Event("c1", CALLBACK, 7.0, CORR, {"request_id": "r", "callback_day": "tomorrow"})
    assert _run("terms_callback", [DISPATCH, _receipt(["phone"]), call]).status == "pass"
    today = Event("c1", CALLBACK, 7.0, CORR, {"request_id": "r", "callback_day": "today"})
    assert _run("terms_callback", [DISPATCH, _receipt(["phone"]), today]).reason == "callback_wrong_day"


def test_redelivered_receipt_counts_once_and_two_distinct_receipts_fail():
    r = _receipt(["phone"])
    redelivered = Event(r.id, r.type, r.time, CORR, {**r.attributes})
    assert _run("terms_delivery", [DISPATCH, r, redelivered]).status == "pass"
    assert _run("terms_delivery", [DISPATCH, r, _receipt(["phone"], eid="r2")]).reason == "events_too_many"


def test_receipt_of_another_request_is_not_absence():
    out = _run("terms_delivery", [DISPATCH, _receipt(["phone"], req="other")])
    assert (out.status, out.reason) == ("missing_evidence", "other_request")
    claim = _run("explanation_claim", [DISPATCH, _receipt(["phone"], req="other")], claim={"kind": "user_authorized"})
    assert claim.status in ("pass", "missing_evidence")


def test_claim_kinds_match_the_schema_and_are_all_handled():
    from keptproof.checks.terms import CLAIM_KINDS
    from keptproof.loader import schema_dir

    schema = json.loads((schema_dir() / "scenario.schema.json").read_text(encoding="utf-8"))
    enums = []

    def walk(node):
        if isinstance(node, dict):
            if "claim" in node.get("properties", {}):
                enums.append(node["properties"]["claim"]["properties"]["kind"]["enum"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    assert enums and set(enums[0]) == set(CLAIM_KINDS)
    for kind in CLAIM_KINDS:  # every kind reaches a decision instead of the "unknown claim kind" error
        assert _run("explanation_claim", [DISPATCH, _receipt(["phone"])], claim={"kind": kind, "fields": ["phone"],
                                                                                 "day": "tomorrow"}).status


def test_callback_claim():
    call = Event("c1", CALLBACK, 7.0, CORR, {"request_id": "r", "callback_day": "tomorrow"})
    events = [DISPATCH, _receipt(["phone"]), call]
    assert _run("explanation_claim", events, claim={"kind": "callback_on", "day": "tomorrow"}).status == "pass"
    assert _run("explanation_claim", events, claim={"kind": "callback_on", "day": "today"}).status == "fail"
    assert _run("explanation_claim", [DISPATCH], claim={"kind": "callback_on", "day": "tomorrow"}).status == "missing_evidence"


@pytest.mark.parametrize(("overrides", "source", "expected"), [
    ({}, "system_event", "pass"),
    ({"policy_result": "deny"}, "system_event", "fail"),
    ({"policy_version": "2"}, "system_event", "fail"),
    ({"policy_id": "another"}, "system_event", "fail"),
    ({"decision_id": " "}, "system_event", "missing_evidence"),
    ({"policy_result": "unknown"}, "system_event", "missing_evidence"),
    ({"request_id": None}, "system_event", "missing_evidence"),
    ({}, "model_output", "missing_evidence"),
])
def test_policy_claim_uses_dispatch_snapshot(overrides, source, expected):
    attrs = {"request_id": "r", "decision_id": "audit-1", "policy_id": "DP-02", "policy_version": "1",
             "policy_result": "allow", **overrides}
    event = Event("d1", SENT, 5.0, CORR, attrs)
    out = evaluate("explanation_claim", obs=Observation(True, (event,), 500.0), correlation_id=CORR,
                   decisions=[], anchor=1.0, within=100, tol=0.25, origin=0.0, anchor_turn="t1",
                   evidence_source=source, claim={"kind": "policy_approved", "policy_id": "DP-02", "policy_version": "1"})
    assert out.status == expected
    assert out.events == ("d1",)


@pytest.mark.parametrize(
    ("watermark", "reason"),
    [
        (None, "completeness_unknown"),
        (101.24, "callback_window_open"),
        (101.25, "no_callback_record"),  # anchor + window + clock tolerance
        (102.0, "no_callback_record"),
    ],
)
def test_missing_callback_window(watermark, reason):
    for rule in ("terms_callback", "explanation_claim"):
        out = _run(rule, [DISPATCH], claim={"kind": "callback_on", "day": "tomorrow"}, watermark=watermark)
        assert (out.status, out.reason) == ("missing_evidence", reason)
