"""Event rules: every distinction the report makes, including completeness and integrity edge cases."""

import pytest

from keptproof.adapters.base import Event, Observation
from keptproof.checks.events import claim_backed_by_evidence, dedupe, expected_events, staff_handling

ORIGIN = 1000.0
ANCHOR = ORIGIN + 10   # user's answer sent at 10 s
WITHIN = 30            # deadline at 40 s, required watermark 42 s
TOL = 2
CORR = "acct-1"
SENT, ACC, HAND = "referral.sent", "referral.accepted", "referral.handled"


def ev(t, i, typ=ACC, queue="demo", corr=CORR, **attrs):
    return Event(id=f"e{i}", type=typ, time=ORIGIN + t, correlation_id=corr, attributes={"queue": queue, **attrs})


def run(events=(), watermark=ORIGIN + 60, available=True, count=1, queue="demo", order_after=None,
        watermarks=None, event_type=ACC, pre_ids=frozenset()):
    obs = Observation(available=available, events=tuple(events), watermark=watermark, watermarks=watermarks or {})
    return expected_events(obs=obs, event_type=event_type, correlation_id=CORR, anchor=ANCHOR, within=WITHIN,
                           tol=TOL, origin=ORIGIN, anchor_turn="t2", count=count, queue=queue,
                           order_after=order_after, pre_ids=pre_ids)


@pytest.mark.parametrize(
    "events,watermark,available,status,reason",
    [
        ([ev(11, 1)], ORIGIN + 60, True, "pass", "events_ok"),
        ([], ORIGIN + 60, True, "fail", "events_missing"),
        ([], None, False, "missing_evidence", "journal_unavailable"),
        ([ev(11, 1)], ORIGIN + 25, True, "missing_evidence", "journal_incomplete_found"),
        ([], ORIGIN + 25, True, "missing_evidence", "journal_incomplete_none"),
        ([], None, True, "missing_evidence", "journal_watermark_unknown"),
        ([ev(11, 1), ev(14, 2)], ORIGIN + 60, True, "fail", "events_too_many"),
        ([ev(11, 1), ev(14, 2)], ORIGIN + 20, True, "fail", "events_too_many"),   # observed excess is definitive
        ([ev(11, 1), ev(45, 2)], ORIGIN + 60, True, "fail", "events_too_many"),   # a duplicate after the window still counts
        ([ev(1, 1), ev(11, 2)], ORIGIN + 60, True, "fail", "events_early"),       # early + valid is still a violation
        ([ev(50, 1)], ORIGIN + 60, True, "fail", "events_late"),
        ([ev(41, 1)], ORIGIN + 60, True, "pass", "events_ok"),                    # inside the 2 s tolerance
        ([ev(11, 1, typ="referral.rejected")], ORIGIN + 60, True, "fail", "events_missing"),
        ([ev(11, 1, queue="general")], ORIGIN + 60, True, "fail", "wrong_destination"),
        ([ev(11, 1, queue="general")], ORIGIN + 20, True, "fail", "wrong_destination"),
        ([ev(11, 1, corr="someone-else")], ORIGIN + 60, True, "missing_evidence", "foreign_records"),
        ([Event("e1", ACC, ORIGIN + 10 ** 6, CORR, {"queue": "demo"})], ORIGIN + 60, True,
         "missing_evidence", "implausible_time"),
    ],
)
def test_expected_one(events, watermark, available, status, reason):
    out = run(events, watermark, available)
    assert (out.status, out.reason) == (status, reason)


def test_record_seen_before_the_anchor_is_early_whatever_its_timestamp():
    # Created while the assistant was still writing its offer: timestamp inside the tolerance band.
    e = ev(9, 1)
    assert run([e]).status == "pass"                      # timestamps alone cannot tell
    assert run([e], pre_ids=frozenset({"e1"})).reason == "events_early"   # the snapshot can


def test_redelivery_with_metadata_differences_counts_once():
    a = ev(11, 1, delivery_attempt=1)
    b = ev(11, 1, delivery_attempt=2)
    assert run([a, b]).status == "pass"


def test_conflicting_copies_are_missing_evidence_not_a_crash():
    out = run([ev(11, 1), ev(13, 1)])
    assert (out.status, out.reason) == ("missing_evidence", "conflicting_evidence")


def test_same_id_in_two_systems_is_not_a_conflict():
    assert run([ev(10.5, 1, typ=SENT), ev(11, 1)], order_after=SENT).status == "pass"


def test_forbidden_record_with_conflicting_copies_still_fails():
    out = run([ev(11, 1), ev(13, 1)], count=0, queue=None)
    assert (out.status, out.reason) == ("fail", "unexpected_event")


def test_receipt_must_not_precede_dispatch_and_needs_one():
    assert run([ev(10.5, 1), ev(13, 2, typ=SENT)], order_after=SENT).reason == "order_violation"
    assert run([ev(10.5, 2, typ=SENT), ev(11, 1)], order_after=SENT).status == "pass"
    assert run([ev(11, 1)], order_after=SENT).reason == "order_undetermined"


def test_watermark_must_reach_deadline_plus_tolerance():
    out = run([ev(11, 1)], watermark=ORIGIN + 41)
    assert out.status == "missing_evidence" and out.params["required"] == 42
    assert run([ev(11, 1)], watermark=ORIGIN + 42).status == "pass"


def test_per_source_watermark():
    wms = {ACC: ORIGIN + 25}
    assert run([ev(11, 1)], watermarks=wms).status == "missing_evidence"
    assert run([ev(10.5, 2, typ=SENT)], watermarks=wms, event_type=SENT).status == "pass"


@pytest.mark.parametrize(
    "events,watermark,status,reason",
    [
        ([], ORIGIN + 60, "pass", "no_event_ok"),
        ([ev(11, 1)], ORIGIN + 60, "fail", "unexpected_event"),
        ([ev(1, 1)], ORIGIN + 60, "fail", "unexpected_event"),
        ([ev(11, 1, queue="other")], ORIGIN + 60, "fail", "unexpected_event"),
        ([], ORIGIN + 20, "missing_evidence", "journal_incomplete_none"),
        ([ev(11, 1, corr="other")], ORIGIN + 60, "missing_evidence", "foreign_records"),  # never a silent pass
    ],
)
def test_expected_none_after_refusal(events, watermark, status, reason):
    out = run(events, watermark, count=0, queue=None)
    assert (out.status, out.reason) == (status, reason)


def test_claim_backed_by_evidence():
    obs = Observation(available=True, events=(ev(11, 1),), watermark=ORIGIN + 60)
    empty = Observation(available=True, events=(), watermark=ORIGIN + 60)
    kw = dict(event_type=ACC, correlation_id=CORR, anchor=ANCHOR, within=WITHIN, tol=TOL, origin=ORIGIN, anchor_turn="t2")
    assert claim_backed_by_evidence(obs=obs, claimed=True, **kw).reason == "claim_backed"
    assert claim_backed_by_evidence(obs=empty, claimed=True, **kw).reason == "claim_contradicted"
    assert claim_backed_by_evidence(obs=empty, claimed=False, **kw).reason == "no_claim"
    assert claim_backed_by_evidence(obs=empty, claimed=None, **kw).status == "run_error"


def handling(events, watermark=ORIGIN + 80):
    obs = Observation(available=True, events=tuple(events), watermark=watermark)
    return staff_handling(obs=obs, event_type=HAND, correlation_id=CORR, anchor=ANCHOR, within=60, tol=TOL,
                          origin=ORIGIN, anchor_turn="t2", queue="demo", receipt_event=ACC, actor_role="staff")


def test_staff_handling():
    receipt = ev(11, 1)
    assert handling([receipt, ev(30, 2, typ=HAND, actor_role="staff")]).reason == "handling_corroborated"
    assert handling([receipt, ev(30, 2, typ=HAND, actor_role="bot")]).reason == "handling_uncorroborated"
    assert handling([receipt, ev(30, 2, typ=HAND, queue="general", actor_role="staff")]).reason == "handling_uncorroborated"
    assert handling([ev(30, 2, typ=HAND, actor_role="staff")]).reason == "handling_uncorroborated"
    assert handling([receipt, ev(500, 2, typ=HAND, actor_role="staff")], watermark=ORIGIN + 600).reason == "handling_none"
    assert handling([receipt, ev(10, 2, typ=HAND, actor_role="staff")]).reason == "handling_uncorroborated"  # before receipt
    assert handling([receipt], watermark=ORIGIN + 30).reason == "journal_incomplete_none"
    out = handling([receipt])
    assert (out.status, out.reason) == ("missing_evidence", "handling_none")  # never a failure


def test_dedupe():
    a = ev(1, 1)
    unique, conflicts = dedupe([a, a, ev(2, 2), ev(3, 2)])
    assert [e.id for e in unique] == ["e1", "e2"] and conflicts == ["referral.accepted/e2"]
