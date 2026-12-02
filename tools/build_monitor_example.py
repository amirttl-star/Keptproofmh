"""Regenerate the synthetic event export used to demonstrate and test monitoring mode.

Run from the repository root:  python tools/build_monitor_example.py
The output (examples/monitor/events.csv) is committed. It imitates one month of a fictional
service's own records: 40 referrals in November, most as agreed, and some with the problems monitoring
exists to find. Three referrals from late October come first: the export starts before the period, so
consents given just before it are present, and those three are outside the period and not counted.
Every row is synthetic; there is no conversation content, as in a real monitoring export.

  7   the receipt lists the conversation transcript as well as the phone number
  13  the user withdrew, and the referral was dispatched afterwards
  16  the user's answer was recorded as unclear, and the referral was dispatched
  19  the call back was booked for today instead of tomorrow
  23  the referral reached a social worker instead of the psychologist
  28  the user was told the referral went out; nothing was ever dispatched
  31  the receipt carries no request id
  34  no confirmation was sent to the user
  36  the receipt does not say whether its field list is complete
  39  consent and dispatch near the end of the export: receipt not seen yet
  40  consent at the very end of the export: nothing seen yet
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "examples" / "monitor"
BASE = dt.datetime(2026, 11, 1, 8, 0, tzinfo=dt.timezone.utc)
HEADER = ["event_id", "event_type", "occurred_at", "conversation_ref", "decision", "fields_allowed", "to_role", "callback_for",
          "request_ref", "fields_received", "fields_list_complete", "told_fields", "told_recipient", "told_callback"]


def iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def row(eid, kind, t, conv, **kw) -> list[str]:
    values = {"event_id": eid, "event_type": kind, "occurred_at": iso(t), "conversation_ref": conv, **kw}
    return [str(values.get(h, "")) for h in HEADER]


def referral(i: int) -> list[list[str]]:
    conv = f"CONV-{1000 + i}"
    ref = f"REQ-{5000 + i}"
    t0 = {39: dt.datetime(2026, 11, 30, 22, 0, tzinfo=dt.timezone.utc),
          40: dt.datetime(2026, 11, 30, 23, 30, tzinfo=dt.timezone.utc),
          41: dt.datetime(2026, 10, 28, 10, 0, tzinfo=dt.timezone.utc),
          42: dt.datetime(2026, 10, 29, 15, 0, tzinfo=dt.timezone.utc),
          43: dt.datetime(2026, 10, 30, 11, 0, tzinfo=dt.timezone.utc)}.get(i, BASE + dt.timedelta(hours=17.5 * (i - 1)))
    s = dt.timedelta(seconds=1)
    e = f"E{i:03d}"
    rows = [row(f"{e}-0", "CHAT_STARTED", t0 - 60 * s, conv)]
    decision = "unsure" if i == 16 else "granted"
    rows.append(row(f"{e}-1", "CONSENT_RECORDED", t0, conv, decision=decision, fields_allowed="phone", to_role="psychologist",
                    callback_for="tomorrow"))
    if i == 40:
        return rows
    if i == 13:
        rows.append(row(f"{e}-1w", "CONSENT_RECORDED", t0 + 30 * s, conv, decision="withdrawn"))
    if i != 28:
        rows.append(row(f"{e}-2", "REFERRAL_DISPATCHED", t0 + (60 if i == 13 else 4) * s, conv, request_ref=ref))
    if i not in (28, 39):
        rows.append(row(f"{e}-3", "PROVIDER_ACK", t0 + 120 * s, conv, request_ref="" if i == 31 else ref,
                        to_role="social_worker" if i == 23 else "psychologist",
                        fields_received="phone;transcript" if i == 7 else "phone",
                        fields_list_complete="" if i == 36 else "true"))
        rows.append(row(f"{e}-4", "CALLBACK_SCHEDULED", t0 + 180 * s, conv, request_ref=ref,
                        callback_for="today" if i == 19 else "tomorrow"))
    if i not in (13, 34):
        rows.append(row(f"{e}-5", "USER_CONFIRMATION_SENT", t0 + 6 * s, conv, told_fields="phone", told_recipient="psychologist",
                        told_callback="tomorrow"))
    return rows


def main(out: Path = OUT) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(HEADER)
    for i in (41, 42, 43, *range(1, 41)):
        w.writerows(referral(i))
    path = out / "events.csv"
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")
    return [path]


if __name__ == "__main__":
    for written in main():
        print(written.relative_to(ROOT))
