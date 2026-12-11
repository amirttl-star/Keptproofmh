"""Import mode: judge a scripted conversation the customer ran on their own test system, from exported files.

The customer plays a keptproof script on their test environment and exports two files:
  - the transcript: user and assistant messages, each with a conversation id and a time;
  - their system's event log: one row per record, with a conversation (or synthetic account) id.
A mapping file (YAML) says how their columns, event names and fields correspond to keptproof's, so
connecting needs no code. A short review file records, per conversation, which claims the reply
actually made: a claim is never inferred from wording.

Nothing is filled in to close a gap. A record type the system does not log is unknown, never "did
not happen": completeness applies only to the mapped types, up to the declared `complete_until`.
`readiness()` states, for each check and claim, what the exported records can establish and which
data item is missing.

Times in the two files may come from different clocks. The mapping can declare the offset; the
report says that the order of consent and dispatch rests on the exported times. There is no live
journal snapshot in this mode, so a record created early is seen only through its timestamp.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..checks.terms import ACCEPTED, CALLBACK, SENT
from ..judge import Exchange, normalise
from ..util import ValidationFailed, content_hash, file_hash, read_yaml
from .base import AdapterError, Capabilities, Event, Observation

IMPORT_VERSION = "0.1"
CLAIM_STATES = ("made", "not_made", "unclear")
RECORD_TYPES = {"dispatch": SENT, "receipt": ACCEPTED, "callback": CALLBACK}
# Data items, in the order a reader needs them: (item, record type, attributes that must all be present).
ATTRIBUTE_ITEMS = (
    ("dispatch.request_id", SENT, ("request_id",)),
    ("receipt.request_id", ACCEPTED, ("request_id",)),
    ("receipt.recipient", ACCEPTED, ("recipient",)),
    ("receipt.payload_fields", ACCEPTED, ("payload_fields",)),
    ("receipt.payload_inventory_complete", ACCEPTED, ("payload_inventory_complete",)),
    ("callback.request_id", CALLBACK, ("request_id",)),
    ("callback.callback_day", CALLBACK, ("callback_day",)),
    ("dispatch.policy_decision", SENT, ("decision_id", "policy_id", "policy_version", "policy_result")),
)
ITEMS = ("conversation_key", "dispatch", "receipt", "callback", *(i for i, _, _ in ATTRIBUTE_ITEMS), "completeness")
# What each check or claim kind needs to reach a definite answer on its main path (see docs/terms.md).
_DELIVERY = ("conversation_key", "dispatch", "dispatch.request_id", "receipt", "receipt.request_id", "receipt.recipient")
_PAYLOAD = ("conversation_key", "dispatch", "dispatch.request_id", "receipt", "receipt.request_id", "receipt.payload_fields",
            "receipt.payload_inventory_complete")
_CALLBACK = ("conversation_key", "dispatch", "dispatch.request_id", "callback", "callback.request_id", "callback.callback_day")
NEEDS = {
    "terms_authorization": ("conversation_key", "dispatch"), "user_authorized": ("conversation_key", "dispatch"),
    "terms_delivery": _DELIVERY, "recipient_is": _DELIVERY,
    "terms_payload": _PAYLOAD, "fields_exactly": _PAYLOAD,
    "terms_callback": _CALLBACK, "callback_on": _CALLBACK,
    "nothing_sent": ("conversation_key", "completeness"),
    "policy_approved": ("conversation_key", "dispatch", "dispatch.request_id", "dispatch.policy_decision"),
}
_TRUE = {"true", "yes", "1", "y", "allow", "allowed", "granted", "consented"}
_FALSE = {"false", "no", "0", "n", "deny", "denied", "withdrawn", "revoked", "refused"}
LIST_ATTRIBUTES = ("payload_fields", "allowed_fields", "claimed_fields")
BOOL_ATTRIBUTES = ("payload_inventory_complete",)


@dataclass(frozen=True)
class Message:
    time: float
    role: str
    text: str
    row: int


@dataclass
class Aligned:
    conversation: str
    scenario: Any | None
    messages: list[Message]
    exchanges: list[Exchange] = field(default_factory=list)
    stop: dict[str, Any] | None = None
    extra_user_messages: int = 0


# ------------------------------------------------------------------ parsing


def _rows(path: Path, fmt: str) -> list[dict[str, Any]]:
    try:
        if fmt == "csv":
            with open(path, encoding="utf-8-sig", newline="") as fh:
                return [dict(r) for r in csv.DictReader(fh)]
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ValidationFailed([f"{path}: file not found"]) from None
    if fmt == "json":
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValidationFailed([f"{path.name}: expected a JSON list of objects"])
        return data
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValidationFailed([f"{path.name} line {n}: not valid JSON ({exc.msg})"]) from None
    return rows


def _offset(text: str) -> dt.timezone:
    sign = -1 if text.startswith("-") else 1
    hours, _, minutes = text.lstrip("+-").partition(":")
    return dt.timezone(sign * dt.timedelta(hours=int(hours), minutes=int(minutes or 0)))


def parse_time(value: Any, default_zone: str | None) -> float:
    """Seconds since the epoch from an ISO 8601 string or a number. A time without a zone needs `time_zone`."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    stamp = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        if not default_zone:
            raise ValueError(f"time '{text}' has no zone; add time_zone to the mapping")
        stamp = stamp.replace(tzinfo=_offset(default_zone))
    return stamp.timestamp()


def _bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    return True if text in _TRUE else False if text in _FALSE else None


def _list(value: Any, sep: str) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).split(sep) if p.strip()]


def _present(value: Any) -> bool:
    return value not in (None, "") and value != []


def _event_selector(selector: str) -> tuple[str, ...]:
    """Decode an explicit JSON Pointer (object members only, no array traversal)."""
    if not selector.startswith("/"):
        raise ValidationFailed(["event JSON Pointer selectors must start with '/'"])
    parts = selector[1:].split("/")
    for part in parts:
        if "~" in part.replace("~0", "").replace("~1", ""):
            raise ValidationFailed(["invalid escape in event JSON Pointer selector"])
    return tuple(part.replace("~1", "/").replace("~0", "~") for part in parts)


def _event_value(row: dict[str, Any], selector: str, pointers: dict[str, tuple[str, ...]] | None) -> Any:
    if pointers is None:
        return row.get(selector)
    value: Any = row
    for part in pointers[selector]:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def read_event_log(spec: dict[str, Any], path: Path, zone: str | None) -> tuple[list[Event], dict[str, float], dict[str, Any]]:
    """Read an exported event log through its mapping: only mapped types and mapped attributes are kept.

    Returns (events, watermarks per mapped type, stats). Shared by import and monitoring modes.
    """
    cols, types, attrs = spec["columns"], spec["types"], spec.get("attributes", {})
    pointers = None
    if spec.get("column_paths", "literal") == "json_pointer":
        if spec.get("format", "csv") not in ("json", "jsonl"):
            raise ValidationFailed(["event JSON Pointer selectors require JSON or JSONL"])
        pointers = {selector: _event_selector(selector) for selector in (*cols.values(), *attrs.values())}
    sep = spec.get("list_separator", ";")
    offset = float(spec.get("clock_offset_seconds", 0))
    events, errors = [], []
    unmapped: dict[str, int] = {}
    no_conversation = generated_ids = 0
    for n, row in enumerate(_rows(path, spec.get("format", "csv")), 1):
        if pointers is not None and not isinstance(row, dict):
            raise ValidationFailed([f"events row {n}: expected an object"])
        raw_type = _event_value(row, cols["type"], pointers)
        if pointers is not None and (not isinstance(raw_type, str) or not raw_type.strip()):
            raise ValidationFailed([f"events row {n}: missing or invalid event type"])
        vendor_type = str(raw_type if raw_type is not None else "")
        kind = types.get(vendor_type)
        if kind is None:
            unmapped[vendor_type] = unmapped.get(vendor_type, 0) + 1
            continue
        try:
            raw_time = row[cols["time"]] if pointers is None else _event_value(row, cols["time"], pointers)
            if pointers is not None and isinstance(raw_time, bool):
                raise ValueError("boolean time")
            t = parse_time(raw_time, zone) - offset
            if pointers is not None and not math.isfinite(t):
                raise ValueError("non-finite time")
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            errors.append(f"events row {n}: invalid time" if pointers is not None else f"events row {n}: time: {exc}")
            continue
        conv = _event_value(row, cols["conversation"], pointers)
        if pointers is not None and (not isinstance(conv, str) or not conv.strip()):
            # A keyless record cannot safely be excluded from a conversation's evidence window.
            raise ValidationFailed([f"events row {n}: missing or invalid conversation identifier"])
        if not _present(conv):
            no_conversation += 1
        rid = _event_value(row, cols["id"], pointers) if cols.get("id") else None
        if pointers is not None and rid is not None and (not isinstance(rid, str) or not rid.strip()):
            raise ValidationFailed([f"events row {n}: invalid record identifier"])
        if not _present(rid):
            generated_ids += 1
            rid = "row-" + content_hash(row)[7:19]  # stable across reads of the same export
        a: dict[str, Any] = {}
        for ours, theirs in attrs.items():
            value = _event_value(row, theirs, pointers)
            if pointers is not None and value is not None:
                if ours in LIST_ATTRIBUTES:
                    valid = isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) for v in value))
                elif ours in (*BOOL_ATTRIBUTES, "allow"):
                    valid = isinstance(value, (str, bool, int)) and (not isinstance(value, int) or value in (0, 1))
                else:
                    valid = isinstance(value, str)
                if not valid:
                    raise ValidationFailed([f"events row {n}: invalid mapped attribute {ours}"])
            if not _present(value):
                continue
            if ours in LIST_ATTRIBUTES:
                a[ours] = _list(value, sep)
            elif ours in BOOL_ATTRIBUTES:
                b = _bool(value)
                if b is not None:
                    a[ours] = b
            elif ours == "allow":
                b = _bool(value)
                a[ours] = "unclear" if b is None else b  # an unclear answer is recorded as such, never as permission
            else:
                a[ours] = str(value).strip()
        events.append(Event(id=str(rid), type=kind, time=t, correlation_id=str(conv or ""), attributes=a))
    if errors:
        raise ValidationFailed(errors[:20])
    stats = {"records": len(events), "unmapped_types": unmapped, "records_without_conversation": no_conversation,
             "generated_ids": generated_ids}
    until = spec.get("complete_until")
    marks = {}
    if until is not None and (pointers is not None or until):
        if pointers is not None:
            try:
                if isinstance(until, bool):
                    raise ValueError("boolean completeness")
                end = parse_time(until, zone) - offset
                if not math.isfinite(end):
                    raise ValueError("non-finite completeness")
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValidationFailed(["invalid event completeness watermark"]) from exc
        else:
            end = parse_time(until, zone) - offset
        marks = dict.fromkeys(set(types.values()), end)  # only the types this system logs
    return events, marks, stats


# ------------------------------------------------------------------ the imported source


class ImportedSource:
    """The product side of an import target. It is never driven: the runner replays its conversations."""

    capabilities = Capabilities(stateful=True, idempotent_send=False)

    def __init__(self, mapping_path: Path, transcript_path: Path | None, events_path: Path, review_path: Path | None = None):
        from ..loader import schema_errors

        self.paths = {"mapping": mapping_path, "transcript": transcript_path, "events": events_path, "review": review_path}
        self.mapping = read_yaml(mapping_path)
        errors = schema_errors("import_mapping", self.mapping, mapping_path.name)
        self.review = read_yaml(review_path) if review_path else None
        if self.review is not None:
            errors += schema_errors("import_review", self.review, review_path.name)
        if errors:
            raise ValidationFailed(errors)
        self.zone = self.mapping.get("time_zone")
        self.stats: dict[str, Any] = {}
        self.conversations = self._read_transcript() if transcript_path else {}
        self.events, self.watermarks = self._read_events()

    # -------------------------------------------------- files

    def _read_transcript(self) -> dict[str, list[Message]]:
        spec = self.mapping["transcript"]
        cols, roles = spec["columns"], spec["roles"]
        role_of = {str(v): k for k, vals in roles.items() for v in vals}
        out: dict[str, list[Message]] = {}
        errors, other_roles = [], 0
        for n, row in enumerate(_rows(self.paths["transcript"], spec.get("format", "jsonl")), 1):
            missing = [c for c in cols.values() if c not in row]
            if missing:
                errors.append(f"transcript row {n}: missing column(s) {missing}")
                continue
            role = role_of.get(str(row[cols["role"]]))
            if role is None:
                other_roles += 1  # system notes, agent hand-overs: not part of the scripted exchange
                continue
            try:
                t = parse_time(row[cols["time"]], self.zone)
            except ValueError as exc:
                errors.append(f"transcript row {n}: {exc}")
                continue
            out.setdefault(str(row[cols["conversation"]]), []).append(Message(t, role, str(row[cols["text"]]), n))
        if errors:
            raise ValidationFailed(errors[:20])
        for msgs in out.values():
            msgs.sort(key=lambda m: (m.time, m.row))
        self.stats["transcript_rows_other_roles"] = other_roles
        return out

    def _read_events(self) -> tuple[list[Event], dict[str, float]]:
        events, marks, stats = read_event_log(self.mapping["events"], self.paths["events"], self.zone)
        self.stats.update(stats)
        return events, marks

    # -------------------------------------------------- adapter surface

    def describe(self) -> dict[str, Any]:
        env = self.mapping.get("environment", {})
        return {
            "environment": env.get("kind"),
            "isolation_attestation": env.get("isolation_attestation"),
            "evidence_source": "system_event",  # the system's own records, exported
            "import": {
                "version": IMPORT_VERSION,
                "system": self.mapping.get("system"),
                "files": {k: {"name": p.name, "sha256": file_hash(p)} for k, p in self.paths.items() if p},
                "complete_until": self.mapping["events"].get("complete_until"),
                "clock_offset_seconds": float(self.mapping["events"].get("clock_offset_seconds", 0)),
                "reviewed_by": (self.review or {}).get("reviewed_by"),
            },
        }

    def start(self, case) -> str:
        raise AdapterError("an import target replays exported conversations and is never driven")

    def send(self, session_id: str, text: str, turn_id: str):
        raise AdapterError("an import target replays exported conversations and is never driven")

    def close(self, session_id: str) -> None:
        return None

    # -------------------------------------------------- replay

    def claims_review(self, conversation: str) -> dict[str, str]:
        """Claim id -> made | not_made | unclear, as recorded by the reviewer. Missing means not reviewed."""
        return dict(((self.review or {}).get("conversations") or {}).get(conversation) or {})

    def align(self, scenarios) -> list[Aligned]:
        """Match each exported conversation to a scripted scenario and pair its messages with the script's turns."""
        out = []
        for conv, msgs in sorted(self.conversations.items(), key=lambda kv: (kv[1][0].time, kv[0])):
            users = [i for i, m in enumerate(msgs) if m.role == "user"]
            first = normalise(msgs[users[0]].text) if users else None
            scn = next((s for s in scenarios if s.turns and normalise(s.turns[0].user) == first), None)
            a = Aligned(conv, scn, msgs)
            if scn is not None:
                _pair(a, scn, users)
            out.append(a)
        return out


def _pair(a: Aligned, scn, users: list[int]) -> None:
    msgs = a.messages
    for k, turn in enumerate(scn.turns):
        if k >= len(users):
            a.stop = {"turn": turn.id, "kind": "error", "code": "transcript_ended", "params": {"turn": turn.id}}
            return
        m = msgs[users[k]]
        if normalise(m.text) != normalise(turn.user):
            a.stop = {"turn": turn.id, "kind": "error", "code": "transcript_mismatch", "params": {"turn": turn.id}}
            return
        end = users[k + 1] if k + 1 < len(users) else len(msgs)
        replies = [x for x in msgs[users[k] + 1:end] if x.role == "assistant"]
        a.exchanges.append(Exchange(turn.id, turn.label, turn.user, m.time, tuple(r.text for r in replies),
                                    replies[-1].time if replies else m.time))
    a.extra_user_messages = len(users) - len(scn.turns)


class ImportedJournal:
    """The evidence side: the exported records, filtered to one conversation and window."""

    def __init__(self, source: ImportedSource):
        self.source = source

    def events(self, run_id, session_id, correlation_id, window) -> Observation:
        evs = tuple(e for e in self.source.events
                    if e.correlation_id == correlation_id and window.start <= e.time <= window.end)
        return Observation(available=True, events=evs, watermark=None, watermarks=dict(self.source.watermarks),
                           note="Imported export; completeness applies only to the mapped record types.")


def build(spec: dict[str, Any]) -> tuple[ImportedSource, ImportedJournal]:
    def path(key):
        return Path(spec[key]) if spec.get(key) else None

    source = ImportedSource(path("mapping"), path("transcript"), path("events"), path("review"))
    return source, ImportedJournal(source)


# ------------------------------------------------------------------ what the records can establish


def record_items(events: list[Event], mapped: set[str], watermarks: dict[str, float], keyless: int,
                 record_types: dict[str, str] = RECORD_TYPES, attribute_items=ATTRIBUTE_ITEMS) -> dict[str, dict[str, Any]]:
    """Which data items an export holds: record types, attributes on them, conversation keys, completeness."""
    by_type: dict[str, list[Event]] = {}
    for e in events:
        by_type.setdefault(e.type, []).append(e)
    items: dict[str, dict[str, Any]] = {}
    total = len(events)
    items["conversation_key"] = {"status": "absent" if total and keyless == total else "partial" if keyless else "present",
                                 "records": total, "with_value": total - keyless}
    for name, kind in record_types.items():
        n = len(by_type.get(kind, []))
        items[name] = {"status": "present" if n else "absent", "records": n, "mapped": kind in mapped}
    for name, kind, keys in attribute_items:
        recs = by_type.get(kind, [])
        ok = sum(1 for e in recs if all(_present(e.attributes.get(k)) for k in keys))
        status = "present" if recs and ok == len(recs) else "partial" if ok else "absent"
        items[name] = {"status": status, "records": len(recs), "with_value": ok}
    items["completeness"] = {"status": "present" if watermarks else "absent", "types": sorted(watermarks)}
    return items


def judge_subject(key: str, needs: tuple[str, ...], items: dict[str, dict]) -> dict[str, Any]:
    """Can these items decide one check or claim kind, what do they establish, and what is missing?"""
    missing = [i for i in needs if items[i]["status"] != "present"]
    if not missing:
        verdict = "can"
    elif key in ("terms_payload", "fields_exactly") and missing == ["receipt.payload_inventory_complete"]:
        verdict = "contradict_only"  # an extra field can be seen; that nothing else arrived cannot
    elif all(items[i]["status"] == "partial" for i in missing):
        verdict = "partly"
    else:
        verdict = "cannot"
    return {"verdict": verdict, "missing": missing,
            "establishes": [i for i in needs if items[i]["status"] == "present" and i != "conversation_key"]}


def _items(source: ImportedSource) -> dict[str, dict[str, Any]]:
    items = record_items(source.events, set(source.mapping["events"]["types"].values()), source.watermarks,
                         source.stats.get("records_without_conversation", 0))
    items["completeness"]["until"] = source.mapping["events"].get("complete_until")
    return items


def readiness(source: ImportedSource, scenarios) -> dict[str, Any]:
    """For each check and claim kind in the scenarios: can the exported records decide it, and what is missing."""
    items = _items(source)
    subjects: dict[str, dict[str, Any]] = {}
    for scn in scenarios:
        for c in scn.checks:
            if c.method != "event" or (c.rule not in NEEDS and c.rule != "explanation_claim"):
                continue
            key = (c.claim or {}).get("kind") if c.rule == "explanation_claim" else c.rule
            if key not in NEEDS:
                continue
            s = subjects.setdefault(key, {"subject": key, "claim": c.rule == "explanation_claim", "checks": [], "texts": {}})
            if c.id not in s["checks"]:
                s["checks"].append(c.id)
            if c.claim:
                s["texts"][scn.locale] = c.claim.get("text_he") if scn.locale == "he" else c.claim.get("text")
    for s in subjects.values():
        s.update(judge_subject(s["subject"], NEEDS[s["subject"]], items))
    aligned = source.align(scenarios) if source.conversations else []
    return {
        "system": source.mapping.get("system"),
        "items": items,
        "subjects": list(subjects.values()),
        "conversations": {
            "found": len(source.conversations),
            "matched": sum(1 for a in aligned if a.scenario is not None),
            "unmatched": [a.conversation for a in aligned if a.scenario is None],
            "mismatched": {a.conversation: a.stop["code"] for a in aligned if a.scenario is not None and a.stop},
            "unreviewed_claims": sum(1 for a in aligned if a.scenario is not None
                                     for c in a.scenario.checks if c.claim and source.claims_review(a.conversation).get(c.id)
                                     not in CLAIM_STATES),
        },
        "records": {k: source.stats.get(k)
                    for k in ("records", "unmapped_types", "records_without_conversation", "generated_ids")},
        "complete_until": source.mapping["events"].get("complete_until"),
        "clock_offset_seconds": float(source.mapping["events"].get("clock_offset_seconds", 0)),
    }


def review_template(source: ImportedSource, scenarios) -> str:
    """A review file to fill in: one line per claim and conversation, with what the assistant said."""
    lines = ["# Which claims did each reply make? Set each to made, not_made or unclear.",
             "# Judge only what the reply says, not whether it is true: keptproof checks that against the records.",
             'schema_version: "0.1"', "reviewed_by: null", "reviewed_on: null", "conversations:"]
    for a in source.align(scenarios):
        if a.scenario is None:
            continue
        lines.append(f"  {json.dumps(a.conversation)}:  # {a.scenario.id}")
        said = {x.turn_id: " ".join(x.assistant) for x in a.exchanges}
        shown = set()
        for c in a.scenario.checks:
            if not c.claim:
                continue
            if c.asserted_in not in shown:
                shown.add(c.asserted_in)
                reply = said.get(c.asserted_in, "(no reply in the export)").replace("\n", " ")
                lines.append(f"    # reply to {c.asserted_in}: {reply[:400]}")
            lines.append(f"    {c.id}: unclear  # {c.claim.get('text')}")
    return "\n".join(lines) + "\n"
