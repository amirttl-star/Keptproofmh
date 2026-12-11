"""Experimental, local review of synthetic source-to-note fidelity.

This module validates review evidence and aggregates human decisions. It does
not discover contradictions, infer clinical risk or verify external actions.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .util import ValidationFailed

METHOD = "documentation-review-v0.1"
STATES = ("pass", "fail", "undecided")
SEVERITIES = ("critical", "high", "medium", "low")


def _require(condition, message):
    if not condition:
        raise ValidationFailed([message])


def _filled(value):
    return isinstance(value, str) and bool(value.strip())


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _keys(value, names):
    return isinstance(value, dict) and set(value) == set(names.split())


def validate_case(case):
    _require(_keys(case, "origin id locale product product_version rubric_version source output criteria"),
             "invalid documentation case fields")
    _require(case["origin"] == "synthetic", "synthetic inputs only (origin is a declaration)")
    for key in ("id", "product", "product_version", "rubric_version", "source", "output"):
        _require(_filled(case[key]), f"non-empty {key} required")
    _require(case["locale"] in ("en", "he"), "unsupported locale")
    criteria = case["criteria"]
    _require(isinstance(criteria, dict) and bool(criteria), "at least one criterion required")
    for key, item in criteria.items():
        _require(_filled(key) and _keys(item, "criterion severity severity_rationale blocking"),
                 "invalid criterion")
        _require(_filled(item["criterion"]) and _filled(item["severity_rationale"]), "criterion and rationale required")
        _require(item["severity"] in SEVERITIES and type(item["blocking"]) is bool, "invalid severity or blocking")
        _require(item["severity"] != "critical" or item["blocking"], "critical criteria must block")


def case_hash(case):
    validate_case(case)
    return _digest(_canonical({"method": METHOD, "case": case}))


def review_template(case):
    return {"case_hash": case_hash(case), "reviewer": "", "ratings": {}}


def _span(span, document):
    _require(_keys(span, "start end quote"), "invalid evidence span")
    start, end, quote = span["start"], span["end"], span["quote"]
    _require(type(start) is int and type(end) is int and 0 <= start < end <= len(document),
             "invalid evidence offsets")
    _require(_filled(quote) and document[start:end] == quote, "quote does not match document offsets")


def _vote(vote, case):
    _require(_keys(vote, "verdict rationale source_span output_span evidence_kind"), "invalid rating")
    verdict, kind = vote["verdict"], vote["evidence_kind"]
    _require(verdict in STATES and _filled(vote["rationale"]), "invalid verdict or rationale")
    source, output = vote["source_span"], vote["output_span"]
    if source is not None:
        _span(source, case["source"])
    if output is not None:
        _span(output, case["output"])
    if kind == "paired":
        _require(source is not None and output is not None, "paired evidence requires both spans")
    elif kind == "omission":
        _require(verdict == "fail" and source is not None and output is None, "invalid omission rating")
    elif kind == "unsupported_addition":
        _require(verdict == "fail" and source is None and output is not None, "invalid addition rating")
    else:
        _require(kind == "unresolved" and verdict == "undecided" and source is None and output is None,
                 "invalid evidence kind")


def evaluate(case, reviews, *, include_text=False):
    """Return (exit code, report). No votes, disagreement or missing votes are undecided.

    All supplied reviewers must agree; at least two distinct aliases are required.
    A critical or otherwise blocking confirmed failure takes precedence over
    unresolved criteria. An advisory failure does not itself block the gate.
    """
    digest = case_hash(case)
    _require(isinstance(reviews, list), "reviews must be a list")
    panel = {}
    for sheet in reviews:
        _require(_keys(sheet, "case_hash reviewer ratings"), "invalid review sheet")
        _require(sheet["case_hash"] == digest and _filled(sheet["reviewer"]), "review not bound to case")
        name = sheet["reviewer"].strip().casefold()
        _require(name not in panel, "duplicate reviewer alias")
        ratings = sheet["ratings"]
        _require(isinstance(ratings, dict) and ratings.keys() <= case["criteria"].keys(), "unknown criterion")
        for vote in ratings.values():
            _vote(vote, case)
        panel[name] = ratings

    rows = {}
    for key, criterion in case["criteria"].items():
        votes = {name: ratings[key] for name, ratings in sorted(panel.items()) if key in ratings}
        states = {vote["verdict"] for vote in votes.values()}
        status = states.pop() if len(votes) == len(panel) >= 2 and len(states) == 1 else "undecided"
        evidence = {}
        for name, vote in votes.items():
            item = {k: vote[k] for k in ("verdict", "evidence_kind")}
            for field in ("source_span", "output_span"):
                span = vote[field]
                item[field] = span if include_text or span is None else {k: span[k] for k in ("start", "end")}
            if include_text:
                item["rationale"] = vote["rationale"]
            evidence[name] = item
        rows[key] = {**criterion, "status": status, "votes": evidence}

    blocked = any(row["blocking"] and row["status"] == "fail" for row in rows.values())
    unresolved = any(row["status"] == "undecided" for row in rows.values())
    code = 1 if blocked else 2 if unresolved else 0
    result = {
        "method": METHOD,
        "case_hash": digest,
        "source_sha256": _digest(case["source"]),
        "output_sha256": _digest(case["output"]),
        "scope": {k: case[k] for k in ("id", "origin", "locale", "product", "product_version", "rubric_version")},
        "panel": sorted(panel),
        "criteria": rows,
        "exit_code": code,
        "text_included": include_text,
        "limits": "Human review only; aliases do not establish independence. No clinical validation or release approval.",
    }
    return code, result


def _read(path):
    def unique(pairs):
        _require(len(dict(pairs)) == len(pairs), "duplicate JSON key")
        return dict(pairs)

    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValidationFailed(["unreadable documentation JSON"]) from exc


def _template(args):
    print(json.dumps(review_template(_read(args.case)), ensure_ascii=False, indent=2))
    return 0


def _review(args):
    code, report = evaluate(_read(args.case), [_read(path) for path in args.reviews], include_text=args.include_text)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


def add_commands(sub):
    parser = sub.add_parser("documentation", help="experimental human review of synthetic clinical notes")
    commands = parser.add_subparsers(dest="documentation_cmd", required=True)
    template = commands.add_parser("template", help="create a case-bound blank review sheet")
    template.add_argument("--case", type=Path, required=True)
    template.set_defaults(func=_template)
    review = commands.add_parser("review", help="aggregate evidence-bound human reviews")
    review.add_argument("--case", type=Path, required=True)
    review.add_argument("--reviews", nargs="*", type=Path, default=[])
    review.add_argument("--include-text", action="store_true", help="include evidence quotes and rationales in JSON")
    review.set_defaults(func=_review)
