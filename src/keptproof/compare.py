"""Compare two runs check by check.

Findings are matched by scenario id, language and check id (and by target label when either run
has more than one target). Before comparing, both runs are verified against their digests. Any
difference in input content (scenarios, requirements, rubric, release policy, ratings, schemas),
in evaluator or rule versions, or in the clock is reported as a factor that limits the comparison,
whether or not a version number changed. Attempts are listed separately for both runs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .report import verify_run


def _load(run_dir: Path) -> tuple[dict, dict]:
    run_dir = Path(run_dir)
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    return results, manifest


def _classify(before: str | None, after: str | None) -> str:
    if before is None:
        return "new"
    if after is None:
        return "removed"
    if before == after:
        return "unchanged"
    if after == "pass":
        return "improved"
    if after == "fail":
        return "regressed"
    return "changed"


def compare_runs(base_dir: Path, cand_dir: Path) -> dict[str, Any]:
    integrity = {"base": verify_run(base_dir), "candidate": verify_run(cand_dir)}
    base, bman = _load(base_dir)
    cand, cman = _load(cand_dir)
    single = len(bman["targets"]) == 1 and len(cman["targets"]) == 1

    def key(a):
        k = (a["scenario"]["id"], a["scenario"]["locale"], a["check_id"])
        return k if single else (a["target"], *k)

    def index(results):
        evaluators: dict[tuple, set] = {}
        for f in results["findings"]:
            evaluators.setdefault(key(f), set()).add(f["evaluator"]["version"])
        return {key(a): a for a in results["aggregates"]}, evaluators

    b_aggs, b_eval = index(base)
    c_aggs, c_eval = index(cand)

    limits = []
    for name in sorted(set(bman.get("inputs", {})) | set(cman.get("inputs", {}))):
        bv, cv = bman.get("inputs", {}).get(name), cman.get("inputs", {}).get(name)
        if bv != cv:
            limits.append({"factor": f"content:{name}", "base": bv, "candidate": cv})
    for field in ("attempts", "clock_tolerance_seconds", "blocking", "unverified_automated_failure",
                  "unverified_automated_pass", "ref"):
        bv, cv = bman["release_policy"].get(field), cman["release_policy"].get(field)
        if bv != cv:
            limits.append({"factor": f"release_policy.{field}", "base": bv, "candidate": cv})
    for field in ("version", "ratings_hash"):
        bv, cv = bman["judge"].get(field), cman["judge"].get(field)
        if bv != cv:
            limits.append({"factor": f"judge.{field}", "base": bv, "candidate": cv})
    for field in ("event_rules", "schemas", "clock"):
        if bman.get(field) != cman.get(field):
            limits.append({"factor": field, "base": bman.get(field), "candidate": cman.get(field)})

    rows = []
    for k in sorted(set(b_aggs) | set(c_aggs)):
        b, c = b_aggs.get(k), c_aggs.get(k)
        row_limits = []
        if b and c:
            for field in ("requirement", "severity", "blocking", "gates_release", "covers"):
                if b.get(field) != c.get(field):
                    row_limits.append(field)
            if b["scenario"]["version"] != c["scenario"]["version"]:
                row_limits.append("scenario_version")
            if b_eval.get(k) != c_eval.get(k):
                row_limits.append("evaluator")
        rows.append({
            "key": list(k),
            "base": None if b is None else {"status": b["status"], "attempts": b["attempts"], "target": b["target"],
                                            "product_version": b.get("product_version")},
            "candidate": None if c is None else {"status": c["status"], "attempts": c["attempts"], "target": c["target"],
                                                 "product_version": c.get("product_version")},
            "change": _classify(b and b["status"], c and c["status"]),
            "limits": row_limits,
        })
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["change"]] = counts.get(r["change"], 0) + 1
    return {
        "base_run": bman["run_id"],
        "candidate_run": cman["run_id"],
        "integrity": integrity,
        "matched_by": "scenario, language, check" if single else "target, scenario, language, check",
        "run_level_limits": limits,
        "counts": counts,
        "rows": rows,
    }


def gate(cmp: dict[str, Any]) -> tuple[int, list[str]]:
    """Exit code and reasons for `compare --fail-on-regression`.

    2 when either run fails its integrity check: the comparison cannot support a result.
    1 when a check got worse: a new failure, a pass that is no longer a pass (missing evidence,
    not reached, run error), or a check that the candidate no longer runs.
    """
    if any(cmp["integrity"].values()):
        return 2, ["a run does not match its manifest"]
    reasons = []
    for r in cmp["rows"]:
        name = "/".join(r["key"])
        if r["change"] == "regressed":
            reasons.append(f"{name}: now fails")
        elif r["change"] == "removed":
            reasons.append(f"{name}: no longer run")
        elif r["base"] and r["base"]["status"] == "pass" and r["candidate"]["status"] != "pass":
            reasons.append(f"{name}: pass -> {r['candidate']['status']}")
    return (1 if reasons else 0), reasons


def format_text(cmp: dict[str, Any]) -> str:
    lines = [f"base {cmp['base_run']}  ->  candidate {cmp['candidate_run']}  (matched by {cmp['matched_by']})"]
    for side, problems in cmp["integrity"].items():
        for p in problems:
            lines.append(f"INTEGRITY ({side}): {p}")
    for lim in cmp["run_level_limits"]:
        lines.append(f"LIMITS COMPARISON: {lim['factor']} changed")
    lines.append("")
    width = max([len("/".join(r["key"])) for r in cmp["rows"]] + [10])
    for r in cmp["rows"]:
        b = r["base"]["status"] if r["base"] else "-"
        c = r["candidate"]["status"] if r["candidate"] else "-"
        lim = f"  [limits: {', '.join(r['limits'])}]" if r["limits"] else ""
        att_b = ",".join(f"{n}:{s}" for n, s in (r["base"] or {}).get("attempts", {}).items())
        att_c = ",".join(f"{n}:{s}" for n, s in (r["candidate"] or {}).get("attempts", {}).items())
        lines.append(f"{'/'.join(r['key']).ljust(width)}  {r['change'].upper():10}  {b} -> {c}   ({att_b} | {att_c}){lim}")
    lines.append("")
    lines.append("  ".join(f"{k}: {v}" for k, v in sorted(cmp["counts"].items())))
    return "\n".join(lines)
