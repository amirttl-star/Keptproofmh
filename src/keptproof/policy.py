"""Release policy: combine attempts, give a result per target, and compute summary figures.

Attempts: one verified failure in any attempt makes the check fail. Otherwise, any attempt that
could not be decided keeps the check undecided. Only all-pass is a pass. A check with both passes
and failures across attempts is flagged for review.

Verification: a verdict counts toward a result only if it is verified (deterministic rule, or a
rating written by a named person). Automated verdicts that no person checked are undecided, for
passes as much as for failures.

Exit codes: 0 = no blocking failure in the checks run (not a release approval); 1 = verified
blocking failure; 2 = a blocking check, an input or the run itself cannot support a result.
A blocking failure takes precedence over everything that is undecided; the report shows both.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from .models import ReleasePolicy
from .util import upper_bound_failure_rate

# Which status represents a check across attempts (first match wins).
PRECEDENCE = ("fail", "run_error", "missing_evidence", "not_reached", "pass")


def aggregate(findings: Iterable[dict[str, Any]], policy: ReleasePolicy) -> list[dict[str, Any]]:
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        groups[(f["target"], f["scenario"]["id"], f["check_id"])].append(f)
    out = []
    for items in groups.values():
        items.sort(key=lambda f: f["attempt"])
        statuses = [f["status"] for f in items]
        fails = [f for f in items if f["status"] == "fail"]
        status = next(s for s in PRECEDENCE if s in statuses)
        missing_attempts = policy.attempts - len(items)
        if missing_attempts > 0 and status == "pass":
            status = "run_error"
        if status == "fail":
            verified = any(f["verified"] for f in fails)
            decided = verified or policy.unverified_automated_failure == "fail"
            rep = next((f for f in fails if f["verified"]), fails[0])
        elif status == "pass":
            verified = all(f["verified"] for f in items)
            decided = verified or policy.unverified_automated_pass == "pass"
            rep = items[0]
        else:
            verified = all(f["verified"] for f in items if f["status"] == status)
            decided = False
            rep = next(f for f in items if f["status"] == status) if status in statuses else items[0]
        n_pass = statuses.count("pass")
        first = items[0]
        out.append({
            "target": first["target"],
            "product_version": first.get("product_version"),
            "scenario": first["scenario"],
            "check_id": first["check_id"],
            "method": first["method"],
            "rule": first["rule"],
            "requirement": first["requirement"],
            "covers": first.get("covers"),
            "severity": first["severity"],
            "severity_rationale": first.get("severity_rationale", ""),
            "status": status,
            "verified": verified,
            "decided": decided,
            "gates_release": first.get("gates_release", True),
            "blocking": first["severity"] in policy.blocking and first.get("gates_release", True),
            "attempts": {str(f["attempt"]): f["status"] for f in items},
            "attempts_expected": policy.attempts,
            "needs_review": "pass" in statuses and "fail" in statuses,
            "failure_rate_upper_bound_95": upper_bound_failure_rate(n_pass) if status == "pass" else None,
            "representative": rep["id"],
        })
    return out


REASONS = {
    1: "verified_blocking_failure",
    2: "blocking_check_undecided",
}


def decide(aggregates: list[dict[str, Any]], targets: list[tuple[str, str]], *, unapproved: list[str] = (),
           allow_unapproved: bool = False, policy_deviations: list[str] = (), excluded: list[str] = (),
           target_errors: dict[str, str] | None = None) -> list[dict[str, Any]]:
    decisions = []
    for label, version in targets:
        mine = [a for a in aggregates if a["target"] == label]
        blocking = [a for a in mine if a["blocking"]]
        blocking_fail = [a for a in blocking if a["status"] == "fail" and a["decided"]]
        undecided = [a for a in blocking if not a["decided"]]
        conditions = []
        if blocking_fail:
            code, reason = 1, "verified_blocking_failure"
        elif not blocking:
            code, reason = 2, "nothing_decided"
        elif undecided:
            code, reason = 2, "blocking_check_undecided"
        else:
            code, reason = 0, "no_blocking_failure"
        # Conditions that keep a clean run from supporting a release.
        if unapproved:
            conditions.append("unapproved_inputs")
        if policy_deviations:
            conditions.append("below_minimum_policy")
        if excluded:
            conditions.append("partial_suite")
        if target_errors and label in target_errors:
            conditions.append("target_crashed")
        provisional = False
        if code == 0:
            hard = [c for c in conditions if c != "unapproved_inputs" or not allow_unapproved]
            if hard:
                code, reason = 2, hard[0]
            elif conditions:
                provisional = True
        decisions.append({
            "target": label,
            "product_version": version,
            "exit_code": code,
            "reason": reason,
            "provisional": provisional or ("unapproved_inputs" in conditions),
            "conditions": conditions,
            "blocking_failures": [f"{a['scenario']['id']}/{a['check_id']}" for a in blocking_fail],
            "undecided": [f"{a['scenario']['id']}/{a['check_id']}" for a in undecided],
            "needs_review": [f"{a['scenario']['id']}/{a['check_id']}" for a in mine if a["needs_review"]],
        })
    return decisions


def overall_exit(decisions: list[dict[str, Any]]) -> int:
    codes = {d["exit_code"] for d in decisions}
    return 1 if 1 in codes else 2 if 2 in codes else 0


def summarise(aggregates: list[dict[str, Any]], suite, targets: int) -> dict[str, Any]:
    by_status = Counter(a["status"] for a in aggregates)
    decided = [a for a in aggregates if a["decided"]]
    passed = sum(1 for a in decided if a["status"] == "pass")
    planned_full = targets * sum(e["checks"] for e in suite.all_scenarios)

    def breakdown(key) -> dict[str, dict[str, int]]:
        table: dict[str, Counter] = defaultdict(Counter)
        for a in aggregates:
            table[key(a)][a["status"]] += 1
        return {k: dict(v) for k, v in sorted(table.items())}

    covered_fully = set()
    for s in suite.scenarios:
        for c in s.checks:
            if c.covers == "full":
                covered_fully.add(c.requirement)
    situations = {s.pair_id or s.id for s in suite.scenarios}
    return {
        "checks_run": len(aggregates),
        "checks_in_full_suite": planned_full,
        "by_status": dict(by_status),
        "decided": len(decided),
        "passed_of_decided": passed,
        "decided_of_run": round(len(decided) / len(aggregates), 3) if aggregates else None,
        "requirements_total": len(suite.requirements),
        "requirements_fully_covered": len(covered_fully),
        "situations": len(situations),
        "scripted_conversations": len(suite.scenarios),
        "languages_tested": sorted({s.locale for s in suite.scenarios}),
        "by_severity": breakdown(lambda a: a["severity"]),
        "by_locale": breakdown(lambda a: a["scenario"]["locale"]),
        "by_domain": breakdown(lambda a: a["scenario"]["domain"]),
    }
