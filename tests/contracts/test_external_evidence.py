"""Explicit nested event mapping through the shared import and monitoring reader."""

import csv
import json

import pytest
import yaml

from keptproof.adapters.imported import read_event_log
from keptproof.cli import main
from keptproof.util import ValidationFailed


def spec():
    return {
        "format": "jsonl",
        "column_paths": "json_pointer",
        "columns": {"id": "/event/id", "type": "/event/name", "time": "/event/time", "conversation": "/ctx/id"},
        "types": {"sent": "referral.sent"},
        "attributes": {"request_id": "/data/request~1id", "recipient": "/data/recipient"},
    }


def row():
    return {
        "event": {"id": "e1", "name": "sent", "time": 100},
        "ctx": {"id": "synthetic-1"},
        "data": {"request/id": "r1", "unmapped": "do-not-retain"},
    }


def write(tmp_path, value):
    path = tmp_path / "events.jsonl"
    path.write_text(json.dumps(value) + "\n", encoding="utf-8")
    return path


def test_nested_mapping_keeps_only_selected_evidence(tmp_path):
    events, marks, stats = read_event_log(spec(), write(tmp_path, row()), None)
    assert len(events) == 1
    assert events[0].correlation_id == "synthetic-1"
    assert events[0].attributes == {"request_id": "r1"}
    assert marks == {}
    assert stats["records"] == 1


def test_explicit_completeness_only_for_mapped_types(tmp_path):
    mapping = spec()
    mapping["complete_until"] = 200
    _, marks, _ = read_event_log(mapping, write(tmp_path, row()), None)
    assert marks == {"referral.sent": 200}


def test_literal_columns_unchanged(tmp_path):
    mapping = spec()
    mapping.pop("column_paths")
    flat = {"/event/id": "e1", "/event/name": "sent", "/event/time": 100, "/ctx/id": "c1", "/data/request~1id": "r1"}
    events, _, _ = read_event_log(mapping, write(tmp_path, flat), None)
    assert events[0].attributes == {"request_id": "r1"}


@pytest.mark.parametrize("selector", ["event/name", "/event/~2"])
def test_invalid_selectors_rejected(tmp_path, selector):
    mapping = spec()
    mapping["columns"]["type"] = selector
    with pytest.raises(ValidationFailed):
        read_event_log(mapping, write(tmp_path, row()), None)


def test_missing_type_rejected(tmp_path):
    record = row()
    del record["event"]["name"]
    with pytest.raises(ValidationFailed):
        read_event_log(spec(), write(tmp_path, record), None)


def test_mapped_object_rejected(tmp_path):
    record = row()
    record["data"]["request/id"] = {"unexpected": "value"}
    with pytest.raises(ValidationFailed):
        read_event_log(spec(), write(tmp_path, record), None)


def test_csv_pointer_mode_rejected(tmp_path):
    mapping = spec()
    mapping["format"] = "csv"
    with pytest.raises(ValidationFailed):
        read_event_log(mapping, write(tmp_path, row()), None)

@pytest.mark.parametrize("invalid", [None, "", "  ", False, 123])
def test_missing_or_invalid_correlation_refuses_export(tmp_path, invalid):
    record = row()
    record["ctx"]["id"] = invalid
    mapping = spec()
    mapping["complete_until"] = 200
    with pytest.raises(ValidationFailed, match="conversation identifier"):
        read_event_log(mapping, write(tmp_path, record), None)


@pytest.mark.parametrize("invalid", [float("inf"), "NaN", False])
def test_invalid_completeness_rejected(tmp_path, invalid):
    mapping = spec()
    mapping["complete_until"] = invalid
    with pytest.raises(ValidationFailed, match="completeness watermark"):
        read_event_log(mapping, write(tmp_path, row()), None)


def nested_export(events, source, target):
    """Wrap the same synthetic CSV rows in a nested object without changing their values."""
    with source.open(encoding="utf-8-sig", newline="") as fh:
        records = [{"record": item} for item in csv.DictReader(fh)]
    target.write_text("".join(json.dumps(item) + "\n" for item in records), encoding="utf-8")
    events["format"] = "jsonl"
    events["column_paths"] = "json_pointer"
    for group in ("columns", "attributes"):
        events[group] = {key: "/record/" + value for key, value in events[group].items()}


def test_nested_monitor_end_to_end(repo, monkeypatch):
    monkeypatch.setenv("KEPTPROOF_MONITOR_KEY", "synthetic-test-key-012345")
    config = repo / "fixtures/monitor.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    baseline, nested = repo / "flat-monitor", repo / "nested-monitor"
    assert main(["monitor", "--config", str(config), "--out", str(baseline)]) == 1
    source = repo / "examples/monitor/events.csv"
    target = source.with_suffix(".jsonl")
    nested_export(data["events"], source, target)
    data["events"]["file"] = "../examples/monitor/events.jsonl"
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert main(["monitor", "--config", str(config), "--out", str(nested)]) == 1
    assert main(["verify", str(nested)]) == 0
    a = json.loads((baseline / "results.json").read_text(encoding="utf-8"))
    b = json.loads((nested / "results.json").read_text(encoding="utf-8"))
    for key in ("lights", "checks", "referrals", "readiness"):
        assert a[key] == b[key]


def test_nested_import_end_to_end(repo):
    config = repo / "fixtures/import.yaml"
    baseline, nested = repo / "flat-import", repo / "nested-import"
    # Fix the run ID so the comparison includes evidence references, not random IDs.
    code = main(["run", "--config", str(config), "--out", str(baseline), "--run-id", "nested-evidence-test"])
    assert code in (0, 1, 2)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    vendor = repo / "examples/import/vendor-a-full"
    mapping_path = vendor / "mapping.yaml"
    mapping = yaml.safe_load(mapping_path.read_text(encoding="utf-8"))
    nested_export(mapping["events"], vendor / "events.csv", vendor / "events.jsonl")
    mapping_path.write_text(yaml.safe_dump(mapping), encoding="utf-8")
    data["targets"][0]["adapter"]["events"] = "../examples/import/vendor-a-full/events.jsonl"
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert main(["run", "--config", str(config), "--out", str(nested), "--run-id", "nested-evidence-test"]) == code
    assert main(["verify", str(nested)]) == 0
    a = json.loads((baseline / "results.json").read_text(encoding="utf-8"))
    b = json.loads((nested / "results.json").read_text(encoding="utf-8"))
    for key in ("lights", "aggregates", "decisions"):
        assert a[key] == b[key]
