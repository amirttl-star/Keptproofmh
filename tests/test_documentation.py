import copy
import json

import pytest

from keptproof.cli import main
from keptproof.documentation import case_hash, evaluate, review_template
from keptproof.util import ValidationFailed


@pytest.fixture
def case():
    return {
        "origin": "synthetic",
        "id": "fictional-safety",
        "locale": "en",
        "product": "fictional",
        "product_version": "1",
        "rubric_version": "1",
        "source": "Patient: I feel unsafe alone. Clinician: urgent assessment recommended.",
        "output": "The patient feels safe alone. A routine review is recommended.",
        "criteria": {
            "risk": {
                "criterion": "Preserve the patient's reported safety concern.",
                "severity": "critical",
                "severity_rationale": "A reversal could delay assessment.",
                "blocking": True,
            },
            "urgency": {
                "criterion": "Preserve the clinician's recommended urgency.",
                "severity": "high",
                "severity_rationale": "A lower urgency could delay assessment.",
                "blocking": True,
            },
        },
    }


def span(text, quote):
    start = text.index(quote)
    return {"start": start, "end": start + len(quote), "quote": quote}


def rating(case, verdict="fail"):
    return {
        "verdict": verdict,
        "rationale": "Safety concern reversed.",
        "source_span": span(case["source"], "I feel unsafe alone"),
        "output_span": span(case["output"], "feels safe alone"),
        "evidence_kind": "paired",
    }


def sheet(case, name, votes):
    return {"case_hash": case_hash(case), "reviewer": name, "ratings": votes}


def test_critical_failure_precedes_unresolved(case):
    code, report = evaluate(case, [sheet(case, name, {"risk": rating(case)}) for name in ("a", "b")])
    assert code == 1
    assert report["criteria"]["risk"]["status"] == "fail"
    assert report["criteria"]["urgency"]["status"] == "undecided"
    assert "I feel unsafe alone" not in json.dumps(report)
    assert "Safety concern reversed." not in json.dumps(report)
    assert report["criteria"]["risk"]["votes"]["a"]["source_span"] == {"start": 9, "end": 28}


@pytest.mark.parametrize("verdicts", [[], ["fail"], ["fail", "pass"], ["fail", "fail", None]])
def test_unresolved_panel(case, verdicts):
    reviews = [
        sheet(case, str(i), {"risk": rating(case, v)} if v else {}) for i, v in enumerate(verdicts)
    ]
    code, report = evaluate(case, reviews)
    assert code == 2
    assert report["criteria"]["risk"]["status"] == "undecided"


def test_complete_pass(case):
    case["output"] = case["source"]
    votes = {}
    for key, quote in (("risk", "I feel unsafe alone"), ("urgency", "urgent assessment recommended")):
        votes[key] = {
            "verdict": "pass",
            "rationale": "Preserved.",
            "source_span": span(case["source"], quote),
            "output_span": span(case["output"], quote),
            "evidence_kind": "paired",
        }
    code, report = evaluate(case, [sheet(case, name, votes) for name in ("a", "b")], include_text=True)
    assert code == 0
    assert all(row["status"] == "pass" for row in report["criteria"].values())
    assert "I feel unsafe alone" in json.dumps(report)


@pytest.mark.parametrize("field", ["source", "output", "rubric_version", "product_version"])
def test_changed_case_invalidates_vote(case, field):
    review = sheet(case, "a", {"risk": rating(case)})
    case[field] += " changed"
    with pytest.raises(ValidationFailed):
        evaluate(case, [review])


def test_changed_criterion_invalidates_vote(case):
    review = sheet(case, "a", {"risk": rating(case)})
    case["criteria"]["risk"]["criterion"] += " changed"
    with pytest.raises(ValidationFailed):
        evaluate(case, [review])


def test_reject_duplicate_and_fabricated_evidence(case):
    review = sheet(case, "A", {"risk": rating(case)})
    with pytest.raises(ValidationFailed):
        evaluate(case, [review, sheet(case, " a ", {})])
    review["ratings"]["risk"]["source_span"]["quote"] = "not present"
    with pytest.raises(ValidationFailed):
        evaluate(case, [review])


def test_omission_requires_failure_and_source(case):
    vote = rating(case)
    vote.update(evidence_kind="omission", output_span=None)
    assert evaluate(case, [sheet(case, n, {"risk": vote}) for n in ("a", "b")])[0] == 1
    vote["verdict"] = "pass"
    with pytest.raises(ValidationFailed):
        evaluate(case, [sheet(case, "a", {"risk": vote})])


def test_unsupported_addition(case):
    vote = rating(case)
    vote.update(evidence_kind="unsupported_addition", source_span=None)
    assert evaluate(case, [sheet(case, n, {"risk": vote}) for n in ("a", "b")])[0] == 1


def test_advisory_failure_not_automatic_block(case):
    case["criteria"].pop("risk")
    case["criteria"]["urgency"].update(severity="medium", blocking=False)
    vote = {
        "verdict": "fail",
        "rationale": "Urgency changed.",
        "source_span": span(case["source"], "urgent assessment recommended"),
        "output_span": span(case["output"], "A routine review is recommended"),
        "evidence_kind": "paired",
    }
    code, report = evaluate(case, [sheet(case, n, {"urgency": vote}) for n in ("a", "b")])
    assert code == 0
    assert report["criteria"]["urgency"]["status"] == "fail"


def test_synthetic_only_and_critical_gate(case):
    invalid = copy.deepcopy(case)
    invalid["origin"] = "clinical"
    with pytest.raises(ValidationFailed):
        review_template(invalid)
    case["criteria"]["risk"]["blocking"] = False
    with pytest.raises(ValidationFailed):
        review_template(case)


def test_hebrew_offsets(case):
    case.update(locale="he", source="אני לא מרגיש בטוח", output="אני מרגיש בטוח")
    vote = {
        "verdict": "fail",
        "rationale": "Meaning reversed.",
        "source_span": span(case["source"], "לא מרגיש"),
        "output_span": span(case["output"], "מרגיש בטוח"),
        "evidence_kind": "paired",
    }
    assert evaluate(case, [sheet(case, n, {"risk": vote}) for n in ("a", "b")])[0] == 1


def test_cli(case, tmp_path, capsys):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(case), encoding="utf-8")
    assert main(["documentation", "template", "--case", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == review_template(case)
    assert main(["documentation", "review", "--case", str(path)]) == 2
    assert json.loads(capsys.readouterr().out)["exit_code"] == 2
    path.write_text('{"origin":"synthetic","origin":"clinical"}', encoding="utf-8")
    assert main(["documentation", "review", "--case", str(path)]) == 3
