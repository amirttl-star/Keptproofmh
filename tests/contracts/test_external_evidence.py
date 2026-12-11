"""Explicit nested event mapping through the shared import and monitoring reader."""

import json

import pytest

from keptproof.adapters.imported import read_event_log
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
