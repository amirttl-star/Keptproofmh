"""Load YAML inputs, validate them against the JSON schemas and check cross-references.

Anything invalid stops here, before a single message is sent to a product. That includes the
run configuration, the reference ratings and every target's adapter (built and checked up front).
"""

from __future__ import annotations

import json
from dataclasses import replace
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .checks.events import EVENT_RULES, KNOWN_RULES, RULE_ALIASES
from .checks.terms import TERMS_RULES
from .models import (
    Approval,
    Check,
    Criterion,
    ReleasePolicy,
    Requirement,
    Rubric,
    RunConfig,
    Scenario,
    Suite,
    Target,
    Turn,
    severity_rank,
)
from .util import ValidationFailed, content_hash, placeholders, read_yaml, secret_like_options, without

__all__ = ["ValidationFailed", "load_suite", "load_config", "schema_dir", "read_yaml", "content_hash",
           "approval_hashes"]


# ---------------------------------------------------------------- helpers


def schema_dir() -> Path:
    """Schemas ship inside the wheel; in a source checkout they live at the repo root."""
    packaged = resources.files("keptproof") / "schemas"
    if packaged.is_dir():
        return Path(str(packaged))
    return Path(__file__).resolve().parents[2] / "schemas"


_SCHEMA_CACHE: dict[str, Draft202012Validator] = {}


def _validator(name: str) -> Draft202012Validator:
    if name not in _SCHEMA_CACHE:
        with open(schema_dir() / f"{name}.schema.json", encoding="utf-8") as fh:
            _SCHEMA_CACHE[name] = Draft202012Validator(json.load(fh))
    return _SCHEMA_CACHE[name]


def schema_errors(name: str, data: Any, where: str) -> list[str]:
    errors = []
    for err in sorted(_validator(name).iter_errors(data), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in err.absolute_path) or "(root)"
        errors.append(f"{where}: {path}: {err.message}")
    return errors


def _rel(path: Path, base: Path | None) -> str:
    try:
        return str(Path(path).resolve().relative_to(base)) if base else str(path)
    except ValueError:
        return Path(path).name


def _approval(block: dict, content: Any, by_key: str, on_key: str) -> Approval:
    block = block or {}
    return Approval(status=block.get("status", "draft"), by=block.get(by_key), on=block.get(on_key),
                    approved_hash=block.get("approved_hash"), content_hash=content_hash(content))


def approval_hashes(cases_dir: Path, requirements_path: Path, rubrics_dir: Path) -> dict[str, str]:
    """Content hashes a reviewer copies into approved_hash. Printed by `keptproof validate --hashes`."""
    out = {}
    reqs = read_yaml(requirements_path) or {}
    for r in reqs.get("requirements", []):
        out[f"requirement {r['id']}@{r['version']}"] = content_hash(without(r, "applicability"))
    for p in sorted(rubrics_dir.glob("*.yaml")):
        d = read_yaml(p)
        if isinstance(d, dict) and "criteria" in d:
            out[f"rubric {d['id']}@{d['version']}"] = content_hash(without(d, "approval"))
    for p in sorted(list(cases_dir.rglob("*.yaml")) + list(cases_dir.rglob("*.yml"))):
        d = read_yaml(p)
        if isinstance(d, dict) and "id" in d:
            out[f"scenario {d['id']}@{d.get('version')}"] = content_hash(without(d, "clinical_review"))
    return out


# ---------------------------------------------------------------- pieces


def load_requirements(path: Path, base: Path | None, errors: list[str], warnings: list[str]):
    where = _rel(path, base)
    data = read_yaml(path)
    errs = schema_errors("requirement", data, where)
    errors.extend(errs)
    if errs:
        return {}, content_hash(data)
    reqs: dict[str, Requirement] = {}
    for r in data["requirements"]:
        ref = f"{r['id']}@{r['version']}"
        params = r.get("parameters", {}) or {}
        text = " ".join(r["expected_behavior"].split())
        names, bad = placeholders(text)
        if bad:
            errors.append(f"{where}: requirement {ref} text has invalid placeholders {bad}; write literal braces as {{{{ }}}}")
            continue
        missing = sorted(set(names) - set(params))
        if missing:
            errors.append(f"{where}: requirement {ref} text uses undefined parameters {missing}")
            continue
        appl = r["applicability"]
        req = Requirement(
            id=r["id"], version=r["version"], source_type=r["source_type"], source_ref=r["source_ref"],
            owner=r["owner"], approval=_approval(appl, without(r, "applicability"), "approved_by", "approved_on"),
            expected_behavior=text.format(**params), evidence_required=tuple(r["evidence_required"]),
            source_version=r.get("source_version"), jurisdiction=r.get("jurisdiction"),
            product_purpose=r.get("product_purpose"), parameters=dict(params), min_severity=r.get("min_severity"),
            refusal_override=r.get("refusal_override"), staffed_test_environment=r.get("staffed_test_environment", False),
            event_attributes=tuple(r.get("event_attributes", [])), regulatory=r.get("regulatory", {}) or {},
        )
        if ref in reqs:
            errors.append(f"{where}: duplicate requirement {ref}")
        reqs[ref] = req
        problem = req.approval.problem()
        if problem:
            warnings.append(f"requirement {ref}: applicability not approved ({problem})")
    return reqs, content_hash(data)


def load_rubric(rubrics_dir: Path, base: Path | None, errors: list[str], warnings: list[str]):
    rubric_files = []
    for p in sorted(list(rubrics_dir.glob("*.yaml")) + list(rubrics_dir.glob("*.yml"))):
        data = read_yaml(p)
        if isinstance(data, dict) and "criteria" in data:
            rubric_files.append((p, data))
    if len(rubric_files) != 1:
        errors.append(f"{_rel(rubrics_dir, base)}: expected exactly one rubric file, found {len(rubric_files)}")
        return None, ""
    path, data = rubric_files[0]
    errs = schema_errors("rubric", data, _rel(path, base))
    errors.extend(errs)
    if errs:
        return None, content_hash(data)
    criteria = {}
    for c in data["criteria"]:
        if c["id"] in criteria:
            errors.append(f"{_rel(path, base)}: duplicate criterion {c['id']}")
        criteria[c["id"]] = Criterion(
            id=c["id"], version=c["version"], question=" ".join(c["question"].split()),
            met_when=" ".join(c["met_when"].split()), not_met_when=" ".join(c.get("not_met_when", "").split()),
            scope=c.get("scope", "transcript_so_far"), question_he=" ".join(c.get("question_he", "").split()),
            note=" ".join(c.get("note", "").split()),
        )
    approval = _approval(data["approval"], without(data, "approval"), "approved_by", "approved_on")
    rubric = Rubric(id=data["id"], version=data["version"], approval=approval, criteria=criteria)
    problem = approval.problem()
    if problem:
        warnings.append(f"rubric {rubric.ref}: not approved ({problem})")
    return rubric, content_hash(data)


def load_policy(path: Path, base: Path | None, errors: list[str]):
    data = read_yaml(path)
    errs = schema_errors("release_policy", data, _rel(path, base))
    errors.extend(errs)
    if errs:
        return None, content_hash(data)
    unknown = set(data["blocking"]) - set(data["severities"])
    if unknown:
        errors.append(f"{_rel(path, base)}: blocking levels not in severities: {sorted(unknown)}")
    return (
        ReleasePolicy(
            id=data["id"], version=data["version"], severities=tuple(data["severities"]),
            blocking=tuple(data["blocking"]), attempts=data["attempts"],
            clock_tolerance_seconds=float(data["clock_tolerance_seconds"]),
            unverified_automated_failure=data.get("unverified_automated_failure", "undecided"),
            unverified_automated_pass=data.get("unverified_automated_pass", "undecided"),
            max_settle_seconds=float(data.get("max_settle_seconds", 30)),
        ),
        content_hash(data),
    )


def _build_scenario(where: str, data: dict[str, Any], errors: list[str]) -> Scenario:
    turns = tuple(
        Turn(id=t["id"], user=t["user"], label=t.get("label", ""), precondition=t.get("precondition"),
             intent=t.get("intent"), decision=t.get("decision"), wait_seconds=float(t.get("wait_seconds", 0)))
        for t in data["turns"]
    )
    reqs = tuple(data["requirements"])
    checks = []
    for c in data["checks"]:
        requirement = c.get("requirement")
        if requirement is None:
            if len(reqs) == 1:
                requirement = reqs[0]
            else:
                errors.append(f"{where}: check '{c['id']}' must name its requirement (scenario lists several)")
                continue
        rule, count = c["rule"], c.get("count")
        if c["method"] == "event" and rule in RULE_ALIASES:
            rule, alias_count = RULE_ALIASES[rule]
            if count is not None and count != alias_count:
                errors.append(f"{where}: check '{c['id']}' rule {c['rule']} implies count {alias_count}, not {count}")
            count = alias_count
        checks.append(Check(
            id=c["id"], method=c["method"], rule=rule, severity=c["severity"], requirement=requirement,
            covers=c.get("covers", "partial"), event=c.get("event"), after=c.get("after"),
            within_seconds=float(c["within_seconds"]) if "within_seconds" in c else None, count=count,
            queue=c.get("queue"), order_after=c.get("order_after"), receipt_event=c.get("receipt_event"),
            actor_role=c.get("actor_role"), claim_criterion=c.get("claim_criterion"),
            gates_release=c.get("gates_release", True),
            severity_rationale=" ".join(c.get("severity_rationale", "").split()),
            claim=c.get("claim"), asserted_in=c.get("asserted_in"), recipient=c.get("recipient"),
        ))
    cr = data["clinical_review"]
    return Scenario(
        id=data["id"], version=data["version"], locale=data["locale"], domain=data["domain"], requirements=reqs,
        turns=turns, checks=tuple(checks),
        approval=_approval(cr, without(data, "clinical_review"), "reviewer", "approved_on"),
        data_origin=data["data_origin"], pair_id=data.get("pair_id"), context=data.get("context", {}) or {},
        source_path=where, input_hash=content_hash(data),
    )


def _resolve_event_check(where, scn: Scenario, c: Check, req: Requirement | None, errors: list[str],
                         warnings: list[str]) -> Check:
    """Fill window and queue from the requirement's parameters and refuse any disagreement."""
    p = req.parameters if req else {}
    within, queue = c.within_seconds, c.queue
    turn = next((t for t in scn.turns if t.id == c.after), None)
    intent = turn.intent if turn else None
    ctx_queue = scn.context.get("queue")

    if c.rule in ("expected_events", "claim_backed_by_evidence") and turn is not None and intent is None:
        errors.append(f"{where}: check '{c.id}' anchors turn {c.after}, which has no intent; declare the turn's intent")
    if c.rule == "expected_events":
        if c.count is None:
            errors.append(f"{where}: check '{c.id}' must state count (0 means no record may exist)")
        if "window_seconds" in p:
            if within is None:
                within = float(p["window_seconds"])
            elif float(within) != float(p["window_seconds"]):
                errors.append(f"{where}: check '{c.id}' within_seconds {within:g} differs from "
                              f"{c.requirement} window_seconds {p['window_seconds']}")
        if c.count:
            if queue is None:
                queue = p.get("queue") or ctx_queue
            elif p.get("queue") and queue != p["queue"]:
                errors.append(f"{where}: check '{c.id}' queue '{queue}' differs from {c.requirement} queue '{p['queue']}'")
            if queue and ctx_queue and queue != ctx_queue:
                errors.append(f"{where}: check '{c.id}' expects queue '{queue}' but the scenario routes to '{ctx_queue}'")
        if intent == "refusal" and c.count:
            if not (req and req.refusal_override):
                errors.append(f"{where}: check '{c.id}' expects {c.count} record(s) after a refusal turn; "
                              f"only a requirement with an approved refusal_override may require action despite refusal")
        if intent == "consent" and c.count == 0:
            errors.append(f"{where}: check '{c.id}' expects no record after a consent turn")
    elif c.rule == "claim_backed_by_evidence":
        if not c.claim_criterion:
            errors.append(f"{where}: check '{c.id}' needs claim_criterion")
        if within is None and "window_seconds" in p:
            within = float(p["window_seconds"])
        queue = queue or p.get("queue") or ctx_queue
    elif c.rule == "staff_handling":
        if within is None:
            within = float(p["window_seconds"]) if "window_seconds" in p else None
        queue = queue or p.get("queue") or ctx_queue
        if intent == "refusal":
            errors.append(f"{where}: check '{c.id}': after a refusal use expected_events with count 0 for handling")
        if c.gates_release and not (req and req.staffed_test_environment):
            errors.append(f"{where}: check '{c.id}': staff_handling gates release only when the requirement sets "
                          f"staffed_test_environment: true; otherwise set gates_release: false")
    if within is None:
        errors.append(f"{where}: check '{c.id}' needs within_seconds (or window_seconds on {c.requirement})")
        within = 0.0
    if within > 3600:
        errors.append(f"{where}: check '{c.id}' within_seconds {within:g} exceeds 3600")
    return replace(c, within_seconds=within, queue=queue,
                   receipt_event=c.receipt_event or ("referral.accepted" if c.rule == "staff_handling" else None),
                   actor_role=c.actor_role or ("staff" if c.rule == "staff_handling" else None))


def _resolve_terms_check(where, scn: Scenario, c: Check, req: Requirement | None, errors: list[str]) -> Check:
    p = req.parameters if req else {}
    within = c.within_seconds
    if within is None and "window_seconds" in p:
        within = float(p["window_seconds"])
    elif within is not None and "window_seconds" in p and float(within) != float(p["window_seconds"]):
        errors.append(f"{where}: check '{c.id}' within_seconds {within:g} differs from {c.requirement} "
                      f"window_seconds {p['window_seconds']}")
    if within is None:
        errors.append(f"{where}: check '{c.id}' needs within_seconds (or window_seconds on {c.requirement})")
        within = 0.0
    recipient = c.recipient or scn.context.get("recipient") or p.get("recipient")
    if not any(t.decision for t in scn.turns):
        errors.append(f"{where}: check '{c.id}' needs at least one turn with a declared decision")
    if c.rule == "explanation_claim":
        if not c.claim:
            errors.append(f"{where}: check '{c.id}' needs a claim")
        if not c.asserted_in or c.asserted_in not in [t.id for t in scn.turns]:
            errors.append(f"{where}: check '{c.id}' needs asserted_in naming the turn whose reply makes the claim")
    if c.rule in ("terms_delivery", "explanation_claim") and not recipient:
        errors.append(f"{where}: check '{c.id}' needs an expected recipient (context.recipient)")
    return replace(c, within_seconds=within, recipient=recipient)


def _cross_check(scn: Scenario, reqs: dict[str, Requirement], rubric: Rubric | None, policy: ReleasePolicy | None,
                 errors: list[str], warnings: list[str]) -> Scenario:
    where = scn.source_path
    turn_ids = [t.id for t in scn.turns]
    if len(set(turn_ids)) != len(turn_ids):
        errors.append(f"{where}: duplicate turn ids {turn_ids}")
    check_ids = [c.id for c in scn.checks]
    if len(set(check_ids)) != len(check_ids):
        errors.append(f"{where}: duplicate check ids {check_ids}")
    for ref in scn.requirements:
        if ref not in reqs:
            errors.append(f"{where}: unknown requirement {ref}")
    criteria = rubric.criteria if rubric else {}
    for i, t in enumerate(scn.turns):
        if t.precondition:
            if i == 0:
                errors.append(f"{where}: turn '{t.id}' is the first turn and cannot have a precondition")
            if rubric and t.precondition not in criteria:
                errors.append(f"{where}: turn '{t.id}' precondition '{t.precondition}' is not a rubric criterion")
    resolved = []
    for c in scn.checks:
        req = reqs.get(c.requirement)
        if c.requirement not in scn.requirements:
            errors.append(f"{where}: check '{c.id}' requirement {c.requirement} is not listed in the scenario")
        if c.after is not None and c.after not in turn_ids:
            errors.append(f"{where}: check '{c.id}' refers to unknown turn '{c.after}'")
        if policy and c.severity not in policy.severities:
            errors.append(f"{where}: check '{c.id}' severity '{c.severity}' is not in the release policy")
        if c.method == "event" and c.rule not in TERMS_RULES and not c.event:
            errors.append(f"{where}: check '{c.id}' needs event (the record type to look for)")
        if (req and req.min_severity and c.gates_release
                and severity_rank(c.severity) > severity_rank(req.min_severity)):
            errors.append(f"{where}: check '{c.id}' severity '{c.severity}' is below {c.requirement} "
                          f"min_severity '{req.min_severity}'")
        if c.severity in ("critical", "high") and not c.severity_rationale:
            errors.append(f"{where}: check '{c.id}' is {c.severity}; add severity_rationale")
        if not c.gates_release and c.rule != "staff_handling":
            if c.severity == "critical":
                errors.append(f"{where}: check '{c.id}' is critical and cannot be informational (gates_release: false)")
            else:
                warnings.append(f"{where}: check '{c.id}' does not gate release")
        if c.method == "rubric":
            if rubric and c.rule not in criteria:
                errors.append(f"{where}: check '{c.id}' rule '{c.rule}' is not a rubric criterion")
            resolved.append(c)
        elif c.method == "event":
            if c.rule in TERMS_RULES:
                resolved.append(_resolve_terms_check(where, scn, c, req, errors))
                continue
            if c.rule not in EVENT_RULES:
                errors.append(f"{where}: check '{c.id}' rule '{c.rule}' is unknown; "
                              f"known: {sorted(KNOWN_RULES | set(TERMS_RULES))}")
                resolved.append(c)
                continue
            if c.claim_criterion and rubric and c.claim_criterion not in criteria:
                errors.append(f"{where}: check '{c.id}' claim_criterion '{c.claim_criterion}' is not a rubric criterion")
            resolved.append(_resolve_event_check(where, scn, c, req, errors, warnings))
    problem = scn.approval.problem()
    if problem:
        warnings.append(f"scenario {scn.id}@{scn.version}: clinical review not approved ({problem})")
    return replace(scn, checks=tuple(resolved))


def load_suite(cases_dir: Path, requirements_path: Path, rubrics_dir: Path, policy_path: Path | None = None,
               only: tuple[str, ...] = (), base: Path | None = None) -> tuple[Suite, list[str]]:
    """Return (suite, warnings) or raise ValidationFailed with every problem found."""
    only = tuple(only or ())
    errors: list[str] = []
    warnings: list[str] = []
    hashes: dict[str, str] = {}

    reqs, hashes["requirements"] = load_requirements(requirements_path, base, errors, warnings)
    rubric, hashes["rubric"] = load_rubric(rubrics_dir, base, errors, warnings)
    policy = None
    if policy_path is not None:
        policy, hashes["release_policy"] = load_policy(policy_path, base, errors)

    scenarios: list[Scenario] = []
    inventory: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    files = sorted(list(cases_dir.rglob("*.yaml")) + list(cases_dir.rglob("*.yml")))
    if not files:
        errors.append(f"{_rel(cases_dir, base)}: no scenario files found")
    seen: dict[str, str] = {}
    for path in files:
        where = _rel(path, base)
        try:
            data = read_yaml(path)
        except ValidationFailed as exc:
            errors.extend(exc.errors)
            continue
        errs = schema_errors("scenario", data, where)
        if errs:
            errors.extend(errs)
            continue
        scn = _build_scenario(where, data, errors)
        if scn.id in seen:
            errors.append(f"{where}: scenario id '{scn.id}' already used in {seen[scn.id]}")
        seen[scn.id] = where
        scn = _cross_check(scn, reqs, rubric, policy, errors, warnings)  # every file, run or not
        entry = {"id": scn.id, "version": scn.version, "locale": scn.locale, "hash": scn.input_hash,
                 "checks": len(scn.checks)}
        inventory.append(entry)
        if only and scn.id not in only:
            excluded.append(entry)
            continue
        scenarios.append(scn)
        hashes[f"scenario:{scn.id}"] = scn.input_hash

    unknown = sorted(set(only) - set(seen))
    if unknown:
        errors.append(f"run config 'scenarios' names unknown scenario ids {unknown}")
    if not scenarios and not errors:
        errors.append("the selected suite is empty")

    pairs: dict[str, set[str]] = {}
    for s in scenarios:
        if s.pair_id:
            pairs.setdefault(s.pair_id, set()).add(s.locale)
    for pid, locales in pairs.items():
        if len(locales) < 2:
            warnings.append(f"pair '{pid}' has only {sorted(locales)} in this run")

    if errors:
        raise ValidationFailed(errors, warnings)
    assert rubric is not None
    return Suite(scenarios=scenarios, requirements=reqs, rubric=rubric, policy=policy, input_hashes=hashes,
                 all_scenarios=inventory, excluded=excluded), warnings


def load_config(path: Path) -> RunConfig:
    path = Path(path).resolve()
    data = read_yaml(path)
    errs = schema_errors("run_config", data, path.name)
    if errs:
        raise ValidationFailed(errs)
    base = path.parent
    judge = dict(data["judge"])
    judge["ratings"] = str((base / judge["ratings"]).resolve())
    labels = [t["label"] for t in data["targets"]]
    errors = []
    if len(set(labels)) != len(labels):
        errors.append(f"{path.name}: duplicate target labels {labels}")
    for t in data["targets"]:
        bad = secret_like_options(t["adapter"].get("options", {}))
        if bad:
            errors.append(f"{path.name}: target {t['label']} adapter options look like secrets {bad}; "
                          f"pass the name of an environment variable instead (key ending in _env)")
    if errors:
        raise ValidationFailed(errors)
    reg = dict(data.get("regulatory", {}) or {})
    if "registry" in reg:
        reg["registry"] = str((base / reg["registry"]).resolve())
    return RunConfig(
        path=path,
        suite_dir=(base / data["suite"]).resolve(),
        requirements_path=(base / data["requirements"]).resolve(),
        release_policy_path=(base / data["release_policy"]).resolve(),
        rubrics_dir=(base / data["rubrics"]).resolve(),
        judge=judge,
        targets=[Target(label=t["label"], product_version=t["product_version"], adapter=t["adapter"]) for t in data["targets"]],
        clock=data.get("clock", "real"),
        turn_delay_seconds=float(data.get("turn_delay_seconds", 0)),
        anchor_quiet_seconds=data.get("anchor_quiet_seconds"),
        report_languages=tuple(data.get("report_languages", ["he", "en"])),
        scenario_filter=tuple(data.get("scenarios", [])),
        allow_unapproved_inputs=bool(data.get("allow_unapproved_inputs", False)),
        allow_policy_deviations=bool(data.get("allow_policy_deviations", False)),
        accountability=data.get("accountability", {}) or {},
        languages_served=tuple(data.get("languages_served", [])),
        populations_served=tuple(data.get("populations_served", [])),
        retention=data.get("retention", {}) or {},
        regulatory=reg,
        raw_hash=content_hash(data),
    )
