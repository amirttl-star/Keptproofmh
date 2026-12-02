"""Two traffic lights per target, each answering one narrow question. Neither is a safety rating.

1. Result: did the service do what it told the user, on the user's terms? It reads the record-based
   checks (the user's terms and the claims in the explanation) and the release decision.
     red    a verified blocking failure, or any record-based check failed (a contradiction found)
     amber  the result cannot be decided: missing evidence, an unconfirmed claim, a run error, or a
            run that cannot support a result
     green  no record-based check failed or was undecided, in the conversations that ran
2. Evidence: can the records check what the assistant says? Only for import targets, where the
   mapping says what the system logs; a live adapter run is "not assessed".
     green  the records can decide every check and claim
     red    they cannot show what was received, or by whom (delivery, fields, recipient)
     amber  anything in between

A green result light means "no contradiction found in N scripted conversations", never "safe".
Few attempts leave a high possible failure rate, so every light carries its sample size.
"""

from __future__ import annotations

from typing import Any

KEY_SUBJECTS = ("terms_delivery", "terms_payload", "fields_exactly", "recipient_is")  # what was received, by whom
_UNDECIDED = ("missing_evidence", "run_error", "not_reached")


def result_light(decision: dict[str, Any], aggregates: list[dict[str, Any]], findings: list[dict[str, Any]],
                 conversations: int) -> dict[str, Any]:
    records = [a for a in aggregates if a["method"] == "event"]
    # A claim the reviewer recorded as not made has nothing to check: it neither passes nor holds the light back.
    not_made = {(f["scenario"]["id"], f["check_id"]) for f in findings if f["reason"] == "claim_not_made"}
    counted = [a for a in records if (a["scenario"]["id"], a["check_id"]) not in not_made]
    claims = [a for a in counted if a["rule"].split("@")[0] == "explanation_claim"]
    failed = [a for a in counted if a["status"] == "fail"]
    undecided = [a for a in counted if a["status"] in _UNDECIDED]
    if decision["exit_code"] == 1 or failed:
        color = "red"
    elif decision["exit_code"] == 2 or undecided or not counted:
        color = "amber"
    else:
        color = "green"
    return {
        "color": color,
        "provisional": bool(decision.get("provisional")),
        "conversations": conversations,
        "checks": len(counted),
        "failed": len(failed),
        "undecided": len(undecided),
        "claims": {"supported": sum(1 for a in claims if a["status"] == "pass"),
                   "contradicted": sum(1 for a in claims if a["status"] == "fail"),
                   "undecided": sum(1 for a in claims if a["status"] in _UNDECIDED)},
        "decision_reason": decision["reason"],
    }


def evidence_light(readiness: dict[str, Any] | None) -> dict[str, Any]:
    if readiness is None:
        return {"color": "grey", "reason": "not_assessed"}
    subjects = readiness["subjects"]
    can = sum(1 for s in subjects if s["verdict"] == "can")
    key_blocked = [s["subject"] for s in subjects if s["subject"] in KEY_SUBJECTS and s["verdict"] == "cannot"]
    color = "green" if subjects and can == len(subjects) else "red" if key_blocked else "amber"
    missing: list[str] = []
    for s in sorted(subjects, key=lambda s: s["subject"] not in KEY_SUBJECTS):  # what was received comes first
        for item in s["missing"]:
            if item not in missing:
                missing.append(item)
    return {"color": color, "can": can, "total": len(subjects), "key_blocked": key_blocked, "missing": missing}


def lights(decisions: list[dict], aggregates: list[dict], findings: list[dict], conversations: dict[str, int],
           imports: dict[str, dict] | None) -> dict[str, dict[str, Any]]:
    out = {}
    for d in decisions:
        label = d["target"]
        out[label] = {
            "result": result_light(d, [a for a in aggregates if a["target"] == label],
                                   [f for f in findings if f["target"] == label], conversations.get(label, 0)),
            "evidence": evidence_light((imports or {}).get(label)),
        }
    return out
