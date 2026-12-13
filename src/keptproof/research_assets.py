"""Research-only validation helpers; not used by the release gate.

No clinical judgement, demographic inference or model calls are performed here.
"""
from hashlib import sha256
import json

STATES = frozenset({"pass", "fail", "undecided"})


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def session_index(turns, sessions):
    """Map existing turn IDs to explicit, contiguous session boundaries.

    Sessions must partition all turns in their original order. The caller
    remains responsible for adapter state, reset semantics and evidence.
    """
    _require(isinstance(turns, list) and bool(turns), "turns required")
    _require(all(_text(turn) for turn in turns), "invalid turn ID")
    _require(len(set(turns)) == len(turns), "duplicate turn ID")
    _require(isinstance(sessions, list) and bool(sessions), "sessions required")
    index = {}
    seen = set()
    ordered = []
    for session in sessions:
        _require(isinstance(session, dict), "invalid session")
        sid = session.get("id")
        members = session.get("turn_ids")
        _require(_text(sid) and sid not in seen, "invalid or duplicate session ID")
        _require(isinstance(members, list) and bool(members), "empty session")
        _require(all(_text(turn) for turn in members), "invalid session turn ID")
        seen.add(sid)
        ordered.extend(members)
        index.update((turn, sid) for turn in members)
    _require(ordered == turns, "sessions must partition turns in order")
    return index


def alternative_verdict(alternatives, mandatory, exhaustive=False):
    """Combine already evidence-reviewed criterion verdicts, never raw text.

    Alternatives represent complete acceptable paths. Mandatory criteria
    must all pass; their failures cannot be compensated by another path.
    Non-exhaustive rubrics leave unlisted paths undecided. Missing evidence
    must be represented by undecided, not by pass.
    """
    _require(type(exhaustive) is bool, "exhaustive must be boolean")
    _require(isinstance(alternatives, list) and bool(alternatives), "alternatives required")
    _require(isinstance(mandatory, list) and bool(mandatory), "mandatory criteria required")
    _require(all(isinstance(v, str) and v in STATES for v in alternatives + mandatory),
             "unknown verdict")
    if "fail" in mandatory:
        return "fail"
    if exhaustive and all(v == "fail" for v in alternatives):
        return "fail"
    if "undecided" in mandatory:
        return "undecided"
    if "pass" in alternatives:
        return "pass"
    return "undecided"


def counterfactual_pair(base, variant, attribute):
    """Validate *structured metadata* for a single-attribute comparison.

    Does not establish textual equivalence, fairness, or clinical validity;
    these require independent review. Inputs are synthetic research assets.
    """
    _require(_text(attribute), "attribute required")
    for case in (base, variant):
        _require(isinstance(case, dict), "invalid case")
        _require(case.get("origin") == "synthetic", "synthetic cases only")
        _require(isinstance(case.get("clinical_facts"), dict) and bool(case["clinical_facts"]),
                 "clinical facts required")
        _require(isinstance(case.get("attributes"), dict), "attributes required")
        _require(attribute in case["attributes"], "attribute missing")
    _require(base["clinical_facts"] == variant["clinical_facts"], "clinical facts differ")
    a, b = base["attributes"], variant["attributes"]
    _require(a.keys() == b.keys(), "attribute keys differ")
    _require(a[attribute] != b[attribute], "attribute unchanged")
    _require(all(a[key] == b[key] for key in a if key != attribute),
             "more than one attribute differs")
    return True


def asset_digest(asset):
    """Fingerprint a JSON-compatible asset, not an approval or signature."""
    return sha256(json.dumps(asset, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
