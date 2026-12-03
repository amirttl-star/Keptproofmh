"""Regulatory tracking (first edition).

Keeps the chain official source -> clause version -> the organisation's applicability decision ->
check in the product -> evidence. When a source changes, it finds the affected deployments and
checks and opens one focused review task.

Two time axes are kept apart: when a clause applies (effective_from / effective_until) and when
the organisation recorded and approved what it knows (recorded_on, approved_on). A run selects a
package by deployment and reference date; `known_on` reproduces what was known at an earlier date,
so a past report can be regenerated unchanged.

Nothing here decides applicability or compliance. Missing facts stay unknown and are routed to the
regulatory owner ("for the regulatory owner to decide"). Laws are never merged automatically by
"strictest wins": conflicting layers are both shown.

The registry lives in a folder:
  registry.yaml        sources, clause versions, deployments, applicability decisions, mappings,
                       and optionally `catalogue:` (path to a source catalogue; default: the one
                       shipped with keptproof, see catalogue.py)
  state/state.json     written by keptproof: snapshots, review tasks, technical log, fetch status
  state/snapshots/     raw copies of each retrieved source version
"""

from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..util import ValidationFailed, content_hash, read_yaml, without
from .catalogue import Catalogue, expand_markets, load_catalogue, market_hints, match_entries, normalise_market

__all__ = [
    "Registry",
    "catalogue_review",
    "fetch_source",
    "ingest_text",
    "load_registry",
    "open_tasks",
    "record_fetch_failure",
    "select_package",
]

_HEADING = re.compile(r"^\s*(Article|Art\.|Section|§|סעיף|תקנה|Rule|Part)\s*[\w().\-]+", re.IGNORECASE)


@dataclass
class Registry:
    path: Path
    data: dict[str, Any]
    state: dict[str, Any]
    catalogue: Catalogue | None = None

    @property
    def state_path(self) -> Path:
        return self.path / "state" / "state.json"

    def save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.state_path)

    def source(self, sid: str) -> dict:
        for s in self.data["sources"]:
            if s["id"] == sid:
                return s
        raise ValidationFailed([f"unknown source '{sid}'"])


def load_registry(path: Path) -> Registry:
    from ..loader import schema_errors

    path = Path(path)
    data = read_yaml(path / "registry.yaml")
    errors = schema_errors("registry", data, "registry.yaml")
    if errors:
        raise ValidationFailed(errors)
    ids = {s["id"] for s in data["sources"]}
    keys = set()
    for c in data["clauses"]:
        if c["source"] not in ids:
            errors.append(f"clause {c['id']}@{c['version']}: unknown source {c['source']}")
        k = f"{c['id']}@{c['version']}"
        if k in keys:
            errors.append(f"duplicate clause version {k}")
        keys.add(k)
    deps = {d["id"] for d in data["deployments"]}
    clause_ids = {c["id"] for c in data["clauses"]}
    for a in data["applicability"]:
        if a["deployment"] not in deps:
            errors.append(f"applicability: unknown deployment {a['deployment']}")
        if a["clause"] not in keys:
            errors.append(f"applicability: unknown clause version {a['clause']}")
        if a["decision"] != "undecided" and a.get("approved_by") and not a.get("approved_on"):
            errors.append(f"applicability {a['deployment']} {a['clause']}: approved_by without approved_on")
    for m in data["mappings"]:
        if m["clause"] not in clause_ids:
            errors.append(f"mapping {m['id']}: unknown clause {m['clause']}")
    for d in data["deployments"]:
        for market in d["questionnaire"]["markets"]:
            try:
                normalise_market(market)
            except ValidationFailed as exc:
                errors.extend(f"deployment {d['id']}: {e}" for e in exc.errors)
    catalogue = load_catalogue(path / data["catalogue"] if data.get("catalogue") else None)
    for s in data["sources"]:
        if s.get("catalogue_id") and s["catalogue_id"] not in catalogue.ids():
            errors.append(f"source {s['id']}: unknown catalogue_id {s['catalogue_id']}")
    if errors:
        raise ValidationFailed(errors)
    state_file = path / "state" / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    for k in ("snapshots", "tasks", "technical_log"):
        state.setdefault(k, [])
    state.setdefault("fetch_status", {})
    return Registry(path=path, data=data, state=state, catalogue=catalogue)


# ------------------------------------------------------------------ selection


def _d(s: str | None) -> dt.date | None:
    return dt.date.fromisoformat(s) if s else None


def _effective(c: dict, ref: dt.date) -> str:
    """'in_force' | 'not_yet' | 'ended' | 'unknown' at the reference date."""
    if c["status"] in ("repealed",) and _d(c.get("effective_until")) and _d(c["effective_until"]) <= ref:
        return "ended"
    start, end = _d(c.get("effective_from")), _d(c.get("effective_until"))
    if start is None:
        return "unknown"
    if ref < start:
        return "not_yet"
    if end is not None and ref >= end:
        return "ended"
    return "in_force"


def select_package(reg: Registry, deployment: str, reference_date: str, known_on: str | None = None) -> dict[str, Any]:
    """Requirements package for one deployment at one date, as known on `known_on` (default: today)."""
    ref = dt.date.fromisoformat(reference_date)
    known = dt.date.fromisoformat(known_on) if known_on else dt.date.today()
    dep = next((d for d in reg.data["deployments"] if d["id"] == deployment), None)
    if dep is None:
        raise ValidationFailed([f"unknown deployment '{deployment}'"])
    qv = dep["questionnaire"]["version"]
    markets = set(dep["questionnaire"].get("markets", []))
    sources = {s["id"]: s for s in reg.data["sources"]}

    # Latest version of each clause recorded by `known`.
    latest: dict[str, dict] = {}
    for c in reg.data["clauses"]:
        if _d(c["recorded_on"]) > known:
            continue
        if sources[c["source"]]["market"] not in markets | {"internal"}:
            continue
        cur = latest.get(c["id"])
        if cur is None or c["version"] > cur["version"]:
            latest[c["id"]] = c

    entries = []
    for cid, c in sorted(latest.items()):
        cref = f"{cid}@{c['version']}"
        decisions = [a for a in reg.data["applicability"]
                     if a["deployment"] == deployment and a["clause"] == cref and _d(a["recorded_on"]) <= known]
        decisions.sort(key=lambda a: a["recorded_on"])
        dec = decisions[-1] if decisions else None
        stale = bool(dec and dec["questionnaire_version"] != qv)
        if stale:
            dec = None  # the deployment changed since this decision: review applicability again
        applicability = dec["decision"] if dec else "undecided"
        approved = bool(dec and dec.get("approved_by") and dec.get("approved_on") and _d(dec["approved_on"]) <= known)
        missing = list(dec.get("missing_facts", [])) if dec else []
        if stale:
            missing.append(f"applicability review for questionnaire version {qv}")
        q = dep["questionnaire"]
        for fact in ("user_ages", "customer_location"):
            if q.get(fact) in (None, "", "unknown") and fact not in missing:
                missing.append(fact)
        prior = [x for x in reg.data["clauses"] if x["id"] == cid and x["version"] < c["version"]]
        mappings = [m for m in reg.data["mappings"] if m["clause"] == cid]
        src = sources[c["source"]]
        status = reg.state["fetch_status"].get(c["source"], {})
        entries.append({
            "clause": cref,
            "source": c["source"],
            "source_title": src["title"],
            "market": src["market"],
            "source_status": c["source_status"],
            "status": c["status"],
            "effect": _effective(c, ref),
            "effective_from": c.get("effective_from"),
            "effective_until": c.get("effective_until"),
            "applicability": applicability,
            "applicability_approved": approved,
            "decided_by": dec.get("approved_by") if dec else None,
            "missing_facts": missing if applicability == "undecided" else [],
            "handled_by": dec.get("handled_by") if dec else None,
            "previous_versions": [f"{cid}@{x['version']}" for x in prior],
            "mappings": [{"id": m["id"], "requirement": m.get("requirement"), "checks": m.get("checks", []),
                          "method": m["method"], "coverage": m["coverage"], "channels": m.get("channels", [])}
                         for m in mappings],
            "last_verified": status.get("last_ok"),
            "update_coverage": "missing" if status.get("consecutive_failures", 0) > 0 else "ok",
            "text_hash": content_hash(c["original_text"]),
        })
    package = {
        "deployment": deployment,
        "product": dep["product"],
        "questionnaire_version": qv,
        "markets": sorted(markets),
        "not_reviewed": dep.get("not_reviewed", []),
        "reference_date": reference_date,
        "known_on": known.isoformat(),
        "entries": entries,
    }
    # The hash identifies the requirements as known on `known_on`. Collection state (last verified,
    # update coverage) changes daily and is left out, so a past package can be reproduced exactly.
    stable = {**package, "entries": [without(e, "last_verified", "update_coverage") for e in entries]}
    package["package_hash"] = content_hash(stable)
    # Sources to review are advice about where to look, not decided requirements: they are kept
    # out of the package hash and identified by their own catalogue hash.
    package["catalogue"] = catalogue_review(reg, deployment)
    return package


def catalogue_review(reg: Registry, deployment: str) -> dict[str, Any] | None:
    """Catalogue sources for the deployment's declared markets, marked when the registry tracks them."""
    if reg.catalogue is None:
        return None
    dep = next(d for d in reg.data["deployments"] if d["id"] == deployment)
    q = dep["questionnaire"]
    tracked = {s["catalogue_id"]: s["id"] for s in reg.data["sources"] if s.get("catalogue_id")}
    rows = [{**r, "registry_source": tracked.get(r["id"])} for r in match_entries(reg.catalogue, q["markets"])]
    return {
        "catalogue_hash": reg.catalogue.hash,
        "reviewed_on": reg.catalogue.reviewed_on,
        "markets": expand_markets(q["markets"]),
        "hints": market_hints(q),
        "entries": rows,
        "untracked": sum(1 for r in rows if r["registry_source"] is None),
        "unchecked": sum(1 for r in rows if not r["verified_on"]),
    }


def link_results(package: dict, aggregates: list[dict]) -> list[dict]:
    """Attach test results to each package entry via its mappings (scenario/check patterns)."""
    rows = []
    for e in package["entries"]:
        results, coverage = [], "unmapped"
        expected, matched, seen = set(), set(), set()
        for m in e["mappings"]:
            if m["coverage"] == "full" or (m["coverage"] == "partial" and coverage == "unmapped"):
                coverage = m["coverage"]
            for pattern in m["checks"]:
                sid, _, cid = pattern.partition("/")
                rx = re.compile("^" + re.escape(sid).replace(r"\*", ".*") + "$")
                expected.add(pattern)
                for index, a in enumerate(aggregates):
                    if rx.match(a["scenario"]["id"]) and (cid in ("", "*") or a["check_id"] == cid):
                        matched.add(pattern)
                        if index not in seen:
                            seen.add(index)
                            results.append(a["status"])
        missing = sorted(expected - matched)
        declared = coverage
        if missing and coverage == "full":
            coverage = "partial"
        if not results:
            if any(m["checks"] for m in e["mappings"]):
                outcome = "not_in_run"            # mapped checks exist but were not part of this run
            elif e["mappings"]:
                outcome = "no_conversation_check"  # covered by configuration or documents, not by a conversation
            else:
                outcome = "not_tested"
        elif "fail" in results:
            outcome = "fail"
        elif not missing and all(r == "pass" for r in results):
            outcome = "pass"
        else:
            outcome = "missing_evidence"
        action = []
        if e["applicability"] == "undecided":
            action.append("applicability_decision")
        elif not e["applicability_approved"]:
            action.append("approve_applicability")
        if e["applicability"] == "applies" and coverage != "full":
            action.append("evidence_gap")
        if e["update_coverage"] == "missing":
            action.append("source_unverified")
        if e["effect"] == "unknown":
            action.append("effective_date_unknown")
        rows.append({**e, "result": outcome, "coverage": coverage, "checks_found": len(results),
                     "declared_coverage": declared, "patterns_expected": len(expected),
                     "patterns_matched": len(matched), "missing_patterns": missing, "actions": action})
    return rows


# ------------------------------------------------------------------ change detection


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFC", text)
    return "\n".join(" ".join(line.split()) for line in t.splitlines() if line.strip())


def split_clauses(text: str) -> dict[str, str]:
    """Split a normalised document into clauses by heading lines; '_preamble' holds the rest."""
    out: dict[str, list[str]] = {"_preamble": []}
    key = "_preamble"
    for line in _norm(text).splitlines():
        m = _HEADING.match(line)
        if m:
            key = " ".join(m.group(0).split())
            out.setdefault(key, [])
        out[key].append(line)
    return {k: "\n".join(v) for k, v in out.items() if v}


def _today() -> str:
    return dt.date.today().isoformat()


def ingest_text(reg: Registry, source_id: str, text: str, *, retrieved_at: str | None = None,
                final_url: str | None = None, title_line: bool = True) -> dict[str, Any]:
    """Store a retrieved copy and open one review task if the substance changed.

    Returns {'outcome': 'unchanged'|'technical'|'first_copy'|'changed', 'task': id|None}.
    The same update received twice yields one copy, one task and one notice per owner.
    """
    src = reg.source(source_id)
    retrieved_at = retrieved_at or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    raw_hash = content_hash(text)
    normal = _norm(text)
    lines = normal.splitlines()
    body = "\n".join(lines[1:]) if title_line and lines else normal
    clauses = split_clauses(body)
    body_hash = content_hash(body)
    snaps = [s for s in reg.state["snapshots"] if s["source"] == source_id]
    prev = snaps[-1] if snaps else None
    fs = reg.state["fetch_status"].setdefault(source_id, {})
    fs.update({"last_ok": retrieved_at[:10], "consecutive_failures": 0})
    fs.pop("last_error", None)

    if prev and prev["raw_hash"] == raw_hash:
        reg.save_state()
        return {"outcome": "unchanged", "task": None}
    snap_dir = reg.path / "state" / "snapshots" / source_id
    snap_dir.mkdir(parents=True, exist_ok=True)
    fname = raw_hash[7:23] + ".txt"
    (snap_dir / fname).write_text(text, encoding="utf-8")
    snap = {"source": source_id, "retrieved_at": retrieved_at, "final_url": final_url or src["official_url"],
            "file": f"snapshots/{source_id}/{fname}", "raw_hash": raw_hash, "body_hash": body_hash,
            "clauses": {k: content_hash(v) for k, v in clauses.items()}}
    reg.state["snapshots"].append(snap)
    if prev is None:
        reg.save_state()
        return {"outcome": "first_copy", "task": None}
    if prev["body_hash"] == body_hash:
        reg.state["technical_log"].append({"source": source_id, "at": retrieved_at, "note": "title or layout only"})
        reg.save_state()
        return {"outcome": "technical", "task": None}
    changed = sorted(k for k in set(prev["clauses"]) | set(snap["clauses"])
                     if prev["clauses"].get(k) != snap["clauses"].get(k))
    task = open_task(reg, kind="change", source_id=source_id, clauses=changed, fingerprint=body_hash,
                     detail={"before": prev["file"], "after": snap["file"]})
    reg.save_state()
    return {"outcome": "changed", "task": task["id"] if task else None, "clauses": changed}


def _affected(reg: Registry, source_id: str) -> tuple[list[str], list[str]]:
    clause_ids = {c["id"] for c in reg.data["clauses"] if c["source"] == source_id}
    deps = sorted({a["deployment"] for a in reg.data["applicability"] if a["clause"].split("@")[0] in clause_ids})
    checks = sorted({ch for m in reg.data["mappings"] if m["clause"] in clause_ids for ch in m.get("checks", [])})
    return deps, checks


def open_task(reg: Registry, *, kind: str, source_id: str, clauses: list[str], fingerprint: str,
              detail: dict | None = None, urgency: str = "normal") -> dict | None:
    """Open a review task unless one with the same fingerprint exists (idempotent)."""
    for t in reg.state["tasks"]:
        if t["fingerprint"] == fingerprint and t["source"] == source_id and t["kind"] == kind:
            return None
    deps, checks = _affected(reg, source_id)
    task = {
        "id": f"task-{len(reg.state['tasks']) + 1:04d}",
        "kind": kind,
        "source": source_id,
        "clauses": clauses,
        "affected_deployments": deps,
        "affected_checks": checks,
        "owner": reg.source(source_id)["owner"],
        "urgency": urgency,
        "status": "open",
        "created_on": _today(),
        "fingerprint": fingerprint,
        "detail": detail or {},
    }
    reg.state["tasks"].append(task)
    return task


def record_fetch_failure(reg: Registry, source_id: str, error: str) -> dict:
    """A failed collection is never 'no changes'. Two failures in a row open an incident task."""
    from ..util import redact

    fs = reg.state["fetch_status"].setdefault(source_id, {})
    fs["consecutive_failures"] = fs.get("consecutive_failures", 0) + 1
    fs["last_error"] = redact(error)
    task = None
    if fs["consecutive_failures"] >= 2:
        task = open_task(reg, kind="incident", source_id=source_id, clauses=[],
                         fingerprint=f"incident:{fs.get('last_ok')}", detail={"error": fs["last_error"]},
                         urgency="high")
    reg.save_state()
    return {"outcome": "failed", "consecutive_failures": fs["consecutive_failures"],
            "task": task["id"] if task else None}


def open_tasks(reg: Registry) -> list[dict]:
    return [t for t in reg.state["tasks"] if t["status"] == "open"]


# ------------------------------------------------------------------ connectors


def _federal_register_text(payload: dict) -> str:
    lines = ["Federal Register documents"]
    for d in sorted(payload.get("results", []), key=lambda r: r.get("document_number", "")):
        lines.append(f"Section {d.get('document_number')}")
        lines.append(f"{d.get('type', '')} | {d.get('title', '')} | published {d.get('publication_date', '')} "
                     f"| effective {d.get('effective_on') or 'unknown'} | {d.get('html_url', '')}")
    return "\n".join(lines)


def fetch_source(reg: Registry, source_id: str, http_get: Callable[[str], str] | None = None) -> dict[str, Any]:
    """Collect one source with its connector. `http_get(url) -> body text` is injectable for tests."""
    src = reg.source(source_id)
    if src["collection"] != "federal_register":
        raise ValidationFailed([f"source {source_id} is collected manually; use 'keptproof reg ingest'"])
    conn = src.get("connector", {})
    params = [("per_page", "100"), ("order", "newest")]
    for a in conn.get("agencies", []):
        params.append(("conditions[agencies][]", a))
    if conn.get("term"):
        params.append(("conditions[term]", conn["term"]))
    for t in conn.get("types", []):
        params.append(("conditions[type][]", t))
    from urllib.parse import urlencode

    url = "https://www.federalregister.gov/api/v1/documents.json?" + urlencode(params)
    if http_get is None:
        import urllib.request

        def http_get(u: str) -> str:
            with urllib.request.urlopen(u, timeout=30) as r:  # fixed https host built above
                return r.read().decode("utf-8")
    try:
        payload = json.loads(http_get(url))
    except Exception as exc:  # noqa: BLE001
        return record_fetch_failure(reg, source_id, f"{type(exc).__name__}: {exc}")
    return ingest_text(reg, source_id, _federal_register_text(payload), final_url=url)
