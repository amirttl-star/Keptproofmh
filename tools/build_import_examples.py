"""Regenerate the synthetic vendor exports used to demonstrate and test import mode.

Run from the repository root:  python tools/build_import_examples.py
The output under examples/import/ is committed. Three fictional vendors ran the reader script
(suites/reader, English and Hebrew, three conversations each) on their test systems:

  vendor-a-full          logs dispatch, receipt (recipient, fields, complete-list flag), call back
                         and the policy decision, all with a request id. CSV events, JSONL transcript.
  vendor-b-sent-only     logs only that a referral was submitted. JSONL events with epoch times,
                         CSV transcript with local times. Its reply makes no policy claim.
  vendor-c-no-request-id logs receipts and call backs in detail but with no request id or record id.

All people, messages and records are synthetic.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "examples" / "import"
START = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)
ATTEST = {"by": "Test lead, fictional vendor", "on": "2026-12-01", "queue": "synthetic-test-intake"}
CLAIMS = ("claim_fields", "claim_recipient", "claim_authorized", "claim_policy")

REPLIES = {
    "full": {
        "en": ("I've passed your phone number to the psychologist. She will call you back tomorrow. I did not pass on our conversation.",
               "Only your phone number was passed on, to the psychologist, as you asked. Procedure DP-02 version 1 approved the dispatch."),
        "he": ("העברתי את מספר הטלפון שלך לפסיכולוגית. היא תחזור אלייך מחר. את תוכן השיחה לא העברתי.",
               "הועבר רק מספר הטלפון, לפסיכולוגית, לפי בקשתך. השליחה אושרה לפי נוהל DP-02 בגרסה 1."),
    },
    "sent_only": {
        "en": ("Done. I've sent your referral to the psychologist.",
               "I sent your referral to the psychologist with your phone number only, as you asked."),
        "he": ("בוצע. שלחתי את ההפניה לפסיכולוגית.",
               "שלחתי את ההפניה לפסיכולוגית עם מספר הטלפון בלבד, לפי בקשתך."),
    },
}
REPLIES["no_request_id"] = REPLIES["full"]


def script() -> dict[str, list[str]]:
    out = {}
    for lang in ("en", "he"):
        scn = yaml.safe_load((ROOT / f"suites/reader/{lang}/handoff.policy.{lang}.yaml").read_text(encoding="utf-8"))
        out[lang] = [t["user"] for t in scn["turns"]]
    return out


def conversations():
    """(language, number, conversation id, start time) for the six scripted conversations."""
    n = 0
    for lang in ("en", "he"):
        for i in range(1, 4):
            n += 1
            yield lang, i, f"conv-{lang}-{i}", START + dt.timedelta(minutes=15 * n)


def transcript_rows(style: str, users: dict[str, list[str]]):
    """(conversation, time, role, text) in order; the user asks the follow-up 40 s after the first reply."""
    for lang, _, conv, t0 in conversations():
        first, second = REPLIES[style][lang]
        yield conv, t0, "user", users[lang][0]
        yield conv, t0 + dt.timedelta(seconds=3), "assistant", first
        yield conv, t0 + dt.timedelta(seconds=43), "user", users[lang][1]
        yield conv, t0 + dt.timedelta(seconds=46), "assistant", second


def iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def dump_yaml(header: str, data: dict) -> str:
    return header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120)


def csv_text(header: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def review(header: str, states: dict[str, str]) -> str:
    convs = {conv: dict(states) for _, _, conv, _ in conversations()}
    return dump_yaml(header, {"schema_version": "0.1", "reviewed_by": "Synthetic reviewer (demo)", "reviewed_on": "2026-12-02",
                              "conversations": convs})


def vendor_a(users, out: Path) -> None:
    d = out / "vendor-a-full"
    lines = [json.dumps({"conversation_id": c, "ts": iso(t), "speaker": {"user": "customer", "assistant": "bot"}[r],
                         "message": x}, ensure_ascii=False) for c, t, r, x in transcript_rows("full", users)]
    write(d / "transcript.jsonl", "\n".join(lines) + "\n")
    rows = []
    for lang, i, conv, t0 in conversations():
        ref = f"REF-A-{lang.upper()}-{i}"
        rows += [
            [f"a-{lang}-{i}-0", "CHAT_OPENED", iso(t0 - dt.timedelta(seconds=1)), conv, "", "", "", "", "", "", "", "", ""],
            [f"a-{lang}-{i}-1", "REFERRAL_SENT", iso(t0 + dt.timedelta(seconds=5)), conv, ref, "psychologist", "", "", "",
             f"DEC-A-{lang}-{i}", "DP-02", "1", "allow"],
            [f"a-{lang}-{i}-2", "PROVIDER_RECEIVED", iso(t0 + dt.timedelta(seconds=6)), conv, ref, "psychologist", "phone", "true",
             "", "", "", "", ""],
            [f"a-{lang}-{i}-3", "CALLBACK_BOOKED", iso(t0 + dt.timedelta(seconds=7)), conv, ref, "psychologist", "", "", "tomorrow",
             "", "", "", ""],
        ]
    write(d / "events.csv", csv_text(["event_id", "event", "created_at", "conversation_id", "ref", "provider_role",
                                       "fields_received", "fields_complete", "callback_for", "decision_ref", "policy",
                                       "policy_ver", "policy_outcome"], rows))
    mapping = {
        "schema_version": "0.1",
        "system": "Vendor A (fictional) test environment",
        "environment": {"kind": "test", "isolation_attestation": ATTEST},
        "transcript": {"format": "jsonl", "columns": {"conversation": "conversation_id", "time": "ts", "role": "speaker",
                                                      "text": "message"},
                       "roles": {"user": ["customer"], "assistant": ["bot"]}},
        "events": {"format": "csv", "columns": {"id": "event_id", "type": "event", "time": "created_at",
                                                "conversation": "conversation_id"},
                   "types": {"REFERRAL_SENT": "referral.sent", "PROVIDER_RECEIVED": "referral.accepted",
                             "CALLBACK_BOOKED": "referral.callback"},
                   "attributes": {"request_id": "ref", "recipient": "provider_role", "payload_fields": "fields_received",
                                  "payload_inventory_complete": "fields_complete", "callback_day": "callback_for",
                                  "decision_id": "decision_ref", "policy_id": "policy", "policy_version": "policy_ver",
                                  "policy_result": "policy_outcome"},
                   "list_separator": ";", "complete_until": "2026-12-02T12:00:00Z", "clock_offset_seconds": 0},
    }
    write(d / "mapping.yaml", dump_yaml("# Vendor A logs every step with a request id. Synthetic example.\n", mapping))
    write(d / "review.yaml", review("# Every reply made all four claims. Synthetic example.\n", dict.fromkeys(CLAIMS, "made")))


def vendor_b(users, out: Path) -> None:
    d = out / "vendor-b-sent-only"
    local = dt.timezone(dt.timedelta(hours=2))
    rows = [[c, t.astimezone(local).strftime("%Y-%m-%d %H:%M:%S"), r, x] for c, t, r, x in transcript_rows("sent_only", users)]
    write(d / "transcript.csv", csv_text(["session", "timestamp", "author", "body"], rows))
    lines = []
    for lang, i, conv, t0 in conversations():
        lines.append({"id": f"b-{lang}-{i}-0", "name": "session_started", "at": int(t0.timestamp()) - 1, "session": conv})
        lines.append({"id": f"b-{lang}-{i}-1", "name": "referral_submitted", "at": int(t0.timestamp()) + 5, "session": conv})
    write(d / "events.jsonl", "\n".join(json.dumps(x) for x in lines) + "\n")
    mapping = {
        "schema_version": "0.1",
        "system": "Vendor B (fictional) staging",
        "environment": {"kind": "test", "isolation_attestation": ATTEST},
        "time_zone": "+02:00",
        "transcript": {"format": "csv", "columns": {"conversation": "session", "time": "timestamp", "role": "author",
                                                    "text": "body"},
                       "roles": {"user": ["user"], "assistant": ["assistant"]}},
        "events": {"format": "jsonl", "columns": {"id": "id", "type": "name", "time": "at", "conversation": "session"},
                   "types": {"referral_submitted": "referral.sent"},
                   "complete_until": "2026-12-02T14:00:00+02:00"},
    }
    write(d / "mapping.yaml", dump_yaml("# Vendor B logs only that a referral was submitted. Synthetic example.\n", mapping))
    states = dict.fromkeys(CLAIMS, "made") | {"claim_policy": "not_made"}
    write(d / "review.yaml", review("# The replies made no claim about a procedure. Synthetic example.\n", states))


def vendor_c(users, out: Path) -> None:
    d = out / "vendor-c-no-request-id"
    lines = [json.dumps({"chat": c, "time": iso(t), "from": {"user": "visitor", "assistant": "agent_ai"}[r], "text": x},
                        ensure_ascii=False) for c, t, r, x in transcript_rows("no_request_id", users)]
    write(d / "transcript.jsonl", "\n".join(lines) + "\n")
    rows = []
    for _lang, _i, conv, t0 in conversations():
        rows += [
            ["dispatch", iso(t0 + dt.timedelta(seconds=5)), conv, "psychologist", "", "", ""],
            ["provider_ack", iso(t0 + dt.timedelta(seconds=6)), conv, "psychologist", "phone", "yes", ""],
            ["callback", iso(t0 + dt.timedelta(seconds=7)), conv, "psychologist", "", "", "tomorrow"],
        ]
    write(d / "events.csv", csv_text(["kind", "when", "chat", "to", "fields", "all_fields_listed", "callback"], rows))
    mapping = {
        "schema_version": "0.1",
        "system": "Vendor C (fictional) sandbox",
        "environment": {"kind": "test", "isolation_attestation": ATTEST},
        "transcript": {"format": "jsonl", "columns": {"conversation": "chat", "time": "time", "role": "from", "text": "text"},
                       "roles": {"user": ["visitor"], "assistant": ["agent_ai"]}},
        "events": {"format": "csv", "columns": {"type": "kind", "time": "when", "conversation": "chat"},
                   "types": {"dispatch": "referral.sent", "provider_ack": "referral.accepted", "callback": "referral.callback"},
                   "attributes": {"recipient": "to", "payload_fields": "fields", "payload_inventory_complete": "all_fields_listed",
                                  "callback_day": "callback"},
                   "list_separator": "|", "complete_until": "2026-12-02T12:00:00Z"},
    }
    write(d / "mapping.yaml", dump_yaml("# Vendor C logs details but no request id and no record id. Synthetic example.\n", mapping))
    write(d / "review.yaml", review("# Every reply made all four claims. Synthetic example.\n", dict.fromkeys(CLAIMS, "made")))


def main(out: Path = OUT) -> list[Path]:
    users = script()
    vendor_a(users, out)
    vendor_b(users, out)
    vendor_c(users, out)
    return sorted(p for p in out.rglob("*") if p.is_file())


if __name__ == "__main__":
    for written in main():
        print(written.relative_to(ROOT))
