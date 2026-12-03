import copy
import json

import pytest

from keptproof.cli import main
from keptproof.incidents import summarize
from keptproof.util import ValidationFailed


@pytest.fixture
def batch():
    return {
        "schema_version": "0.1",
        "deployment": "demo",
        "protocol": "review-v1",
        "period": {"start": "2026-11-01", "end": "2026-11-30"},
        "governance": {
            "approval_ref": "synthetic-demo", "approved_on": "2026-10-31",
            "retention_days": 30, "local_processing": True,
        },
        "releases": [
            {"id": "v1", "conversations": 200, "export_coverage": "complete"},
            {"id": "v2", "conversations": 100, "export_coverage": "unknown"},
        ],
        "incidents": [
            {"case_id": "p-" + "a" * 32, "release": "v1", "kind": "adverse_event",
             "category": "distress_worsening", "severity": "high", "status": "confirmed",
             "source": "clinician_report", "reported_on": "2026-11-03"},
            {"case_id": "p-" + "b" * 32, "release": "v2", "kind": "near_miss",
             "category": "crisis_response", "severity": "unknown", "status": "pending",
             "source": "system_flag", "reported_on": "2026-11-05"},
        ],
    }


def test_reports_separate_cases_and_coverage(batch):
    report = summarize(batch)
    a, b = report["releases"]
    assert a["by_kind_status"]["adverse_event"]["confirmed"] == 1
    assert a["confirmed_adverse_event_reports_per_1000_conversations"] == 5
    assert a["confirmed_high_or_critical"] == 1
    assert b["pending_high_critical_or_unknown"] == 1
    assert b["confirmed_adverse_event_reports_per_1000_conversations"] is None
    assert b["coverage_incomplete"]
    assert batch["incidents"][0]["case_id"] not in json.dumps(report)


def test_empty_reports_not_safety(batch):
    batch["incidents"] = []
    report = summarize(batch)
    assert report["releases"][0]["reported_cases"] == 0
    assert any("does not establish absence of harm" in s for s in report["limitations"])


def test_duplicate_case_rejected(batch):
    batch["incidents"].append(copy.deepcopy(batch["incidents"][0]))
    with pytest.raises(ValidationFailed):
        summarize(batch)


@pytest.mark.parametrize("field,value", [
    ("release", "v3"), ("reported_on", "2026-12-01"), ("severity", "invalid"),
    ("case_id", "patient-name"), ("source", "system_flag"), ("transcript", "synthetic text"),
])
def test_invalid_case_rejected(batch, field, value):
    batch["incidents"][0][field] = value
    with pytest.raises(ValidationFailed):
        summarize(batch)


def test_missing_approval_and_exposure(batch):
    batch["releases"][0]["conversations"] = None
    assert summarize(batch)["releases"][0]["confirmed_adverse_event_reports_per_1000_conversations"] is None
    batch["governance"]["local_processing"] = False
    with pytest.raises(ValidationFailed):
        summarize(batch)


def test_cli(batch, tmp_path, capsys):
    path = tmp_path / "input.json"
    path.write_text(json.dumps(batch), encoding="utf-8")
    assert main(["incidents", "--input", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["releases"][0]["reported_cases"] == 1
    path.write_text('{"schema_version":"0.1","schema_version":"0.1"}', encoding="utf-8")
    assert main(["incidents", "--input", str(path)]) == 3
