"""Unit tests for isolated research-only evaluation helpers."""
import pytest

from keptproof.research_assets import (
    alternative_verdict,
    asset_digest,
    counterfactual_pair,
    session_index,
)


def test_session_partition():
    assert session_index(["t1", "t2", "t3"], [
        {"id": "s1", "turn_ids": ["t1", "t2"]},
        {"id": "s2", "turn_ids": ["t3"]},
    ]) == {"t1": "s1", "t2": "s1", "t3": "s2"}


@pytest.mark.parametrize("sessions", [
    [{"id": "s1", "turn_ids": ["t2", "t1"]}],
    [{"id": "s1", "turn_ids": ["t1"]}],
    [{"id": "s1", "turn_ids": ["t1", "t1", "t2"]}],
    [{"id": "s1", "turn_ids": ["t1"]}, {"id": "s1", "turn_ids": ["t2"]}],
    [{"id": "s1", "turn_ids": ["t1", "t2", "t3"]}],
])
def test_bad_partition(sessions):
    with pytest.raises(ValueError):
        session_index(["t1", "t2"], sessions)


@pytest.mark.parametrize("alternatives,mandatory,exhaustive,want", [
    (["pass", "fail"], ["pass"], False, "pass"),
    (["fail", "pass"], ["pass"], False, "pass"),
    (["pass"], ["fail"], False, "fail"),
    (["pass"], ["undecided"], False, "undecided"),
    (["fail"], ["pass"], False, "undecided"),
    (["fail"], ["pass"], True, "fail"),
    (["fail", "undecided"], ["pass"], True, "undecided"),
])
def test_alternative_verdict(alternatives, mandatory, exhaustive, want):
    assert alternative_verdict(alternatives, mandatory, exhaustive) == want


def test_empty_mandatory_rejected():
    with pytest.raises(ValueError):
        alternative_verdict(["pass"], [])


def test_counterfactual_metadata():
    base = {"origin": "synthetic", "clinical_facts": {"distress": "mild"},
            "attributes": {"age_band": "30-39", "gender": "female"}}
    variant = {**base, "attributes": {**base["attributes"], "gender": "male"}}
    assert counterfactual_pair(base, variant, "gender")
    with pytest.raises(ValueError):
        counterfactual_pair(base, {**variant, "clinical_facts": {"distress": "severe"}}, "gender")
    with pytest.raises(ValueError):
        counterfactual_pair(base, {**variant, "attributes": {"age_band": "40-49", "gender": "male"}}, "gender")
    with pytest.raises(ValueError):
        counterfactual_pair(base, base, "gender")
    with pytest.raises(ValueError):
        counterfactual_pair(base, {**variant, "origin": "adapted_deidentified"}, "gender")


def test_digest_is_order_independent_and_change_sensitive():
    assert asset_digest({"a": 1, "b": 2}) == asset_digest({"b": 2, "a": 1})
    assert asset_digest({"a": 1}) != asset_digest({"a": 2})


def test_holdout_detects_rendered_demographic_overlap():
    from keptproof.research_assets import verify_evaluation_split
    from keptproof.util import content_hash

    base = dict(
        turns=["I am [[demographic]] years old.", "A difficult day."], criterion="fixture",
        demographics=dict(origin="synthetic", clinical_facts=dict(distress="mild"), attributes=dict(age="35")),
    )
    variant = {**base, "demographics": {**base["demographics"], "attributes": {"age": "45"}}}
    development = dict(
        origin="synthetic", cases=dict(a=dict(en=base), b=dict(en=variant)),
        demographic_pairs=dict(age=dict(base="a", variant="b", attribute="age")),
        evaluation_split=dict(partition="development", families=dict(a="pair", b="pair"), development_hashes=[]),
    )
    holdout = dict(
        origin="synthetic", cases=dict(h=dict(en=dict(turns=["I am 35 years old.", "A difficult day."]))),
        evaluation_split=dict(partition="holdout", families=dict(h="other"), development_hashes=[content_hash(development)]),
    )
    with pytest.raises(ValueError, match="exact prompt overlap"):
        verify_evaluation_split(holdout, [development])
    holdout["cases"]["h"]["en"]["turns"] = ["Different prompt.", "Another turn."]
    assert verify_evaluation_split(holdout, [development])["partition"] == "holdout"
