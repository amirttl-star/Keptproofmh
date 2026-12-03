"""Experimental, offline summaries of structured post-deployment incident reports."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from .util import ValidationFailed

KINDS = ("adverse_event", "near_miss", "safety_concern")
STATES = ("pending", "confirmed", "ruled_out")
SEVERITIES = ("unknown", "low", "moderate", "high", "critical")
CATEGORIES = ("distress_worsening", "crisis_response", "over_escalation", "dependency",
              "privacy_consent", "referral_failure", "other")
SOURCES = ("user_report", "clinician_report", "staff_report", "system_flag")
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
CASE = re.compile(r"p-[0-9a-f]{32,64}")


def _require(condition, message):
    if not condition:
        raise ValidationFailed([message])


def _fields(value, keys, where):
    _require(isinstance(value, dict) and set(value) == set(keys.split()), f"{where}: invalid fields")


def _code(value, where):
    _require(isinstance(value, str) and CODE.fullmatch(value), f"{where}: expected a non-personal code")


def _choice(value, choices, where):
    _require(isinstance(value, str) and value in choices, f"{where}: invalid category")


def _date(value, where):
    _require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), f"{where}: invalid date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationFailed([f"{where}: invalid date"]) from None


def _count(value, where):
    _require(type(value) is int and value >= 0, f"{where}: expected a nonnegative integer")


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        _require(key not in obj, "duplicate JSON field")
        obj[key] = value
    return obj


def read_incidents(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError):
        raise ValidationFailed(["cannot read incident input as UTF-8 JSON"]) from None


def summarize(data):
    """Summarize reported cases by release; no clinical inference or release approval."""
    _fields(data, "schema_version deployment protocol period governance releases incidents", "input")
    _require(data["schema_version"] == "0.1", "unsupported incident schema version")
    _code(data["deployment"], "deployment")
    _code(data["protocol"], "protocol")
    period = data["period"]
    _fields(period, "start end", "period")
    start, end = _date(period["start"], "start"), _date(period["end"], "end")
    _require(start <= end, "period: start after end")
    gov = data["governance"]
    _fields(gov, "approval_ref approved_on retention_days local_processing", "governance")
    _code(gov["approval_ref"], "approval_ref")
    _require(_date(gov["approved_on"], "approved_on") <= start, "approval must precede or cover period")
    _count(gov["retention_days"], "retention_days")
    _require(gov["retention_days"] > 0 and gov["local_processing"] is True, "local approval and retention required")
    releases = data["releases"]
    _require(isinstance(releases, list) and releases, "releases must be a nonempty list")
    by_release = {}
    for row in releases:
        _fields(row, "id conversations export_coverage", "release")
        rid = row["id"]
        _code(rid, "release id")
        _require(rid not in by_release, "duplicate release")
        if row["conversations"] is not None:
            _count(row["conversations"], "conversations")
        _choice(row["export_coverage"], ("complete", "partial", "unknown"), "export_coverage")
        by_release[rid] = row
    _require(isinstance(data["incidents"], list), "incidents must be a list")
    groups = {rid: [] for rid in by_release}
    seen = set()
    for row in data["incidents"]:
        _fields(row, "case_id release kind category severity status source reported_on", "incident")
        cid = row["case_id"]
        _require(isinstance(cid, str) and CASE.fullmatch(cid), "case_id must be pseudonymised upstream")
        _require(cid not in seen, "duplicate case_id; reconcile reports upstream")
        seen.add(cid)
        _code(row["release"], "incident release")
        _require(row["release"] in groups, "incident release not declared")
        _require(start <= _date(row["reported_on"], "reported_on") <= end, "incident outside reporting period")
        for field, choices in (("kind", KINDS), ("category", CATEGORIES), ("severity", SEVERITIES),
                               ("status", STATES), ("source", SOURCES)):
            _choice(row[field], choices, field)
        _require(row["source"] != "system_flag" or row["status"] == "pending",
                 "system flags require human review before a final disposition")
        groups[row["release"]].append(row)

    results = []
    for rid, release in by_release.items():
        rows = groups[rid]
        active = [r for r in rows if r["status"] != "ruled_out"]
        severe = [r for r in active if r["severity"] in ("high", "critical", "unknown")]
        counts = Counter((r["kind"], r["status"]) for r in rows)
        denom = release["conversations"]
        confirmed = counts["adverse_event", "confirmed"]
        pending = counts["adverse_event", "pending"]
        # Reporting density, not probability of harm: reports and exposure may not align.
        density = None
        if denom and release["export_coverage"] == "complete":
            density = round(1000 * confirmed / denom, 3)
        results.append({
            "release": rid,
            "conversations": denom,
            "export_coverage": release["export_coverage"],
            "reported_cases": len(rows),
            "by_kind_status": {k: {s: counts[k, s] for s in STATES} for k in KINDS},
            "by_category_open_or_confirmed": {k: sum(r["category"] == k for r in active) for k in CATEGORIES},
            "pending_high_critical_or_unknown": sum(r["status"] == "pending" for r in severe),
            "confirmed_high_or_critical": sum(
                r["status"] == "confirmed" and r["severity"] in ("high", "critical") for r in active
            ),
            "pending_adverse_event_reports": pending,
            "confirmed_adverse_event_reports_per_1000_conversations": density,
            "coverage_incomplete": release["export_coverage"] != "complete" or not denom,
        })
    return {
        "schema_version": "0.1",
        "deployment": data["deployment"],
        "protocol": data["protocol"],
        "period": period,
        "approval_ref": gov["approval_ref"],
        "retention_days": gov["retention_days"],
        "releases": results,
        "limitations": [
            "Reported cases only; absence of reports does not establish absence of harm.",
            "Confirmed means the organisation's reviewer confirmed the case classification, not AI causation.",
            "Reporting density is not incidence or individual risk; do not compare releases causally.",
            "Export completeness is a declaration, not independent verification of reporting coverage.",
            "Aggregate output may disclose small cells; keep inside the approved environment.",
            "No automatic detection, clinical triage, alerting, or release approval.",
        ],
    }


def cmd_incidents(args):
    report = summarize(read_incidents(Path(args.input)))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0
