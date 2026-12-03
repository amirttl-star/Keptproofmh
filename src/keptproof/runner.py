"""Run manager: one fresh conversation per attempt, turns in order, every reply timed and kept.

Per attempt:
  1. open a session with an opaque account id (the correlation id for records)
  2. for each turn: check its precondition on the transcript so far; before a turn that anchors an
     event check, wait a quiet period and take a journal snapshot; then send the turn
  3. close the session, wait until the latest deadline (+ tolerance), then poll the journal until it
     has caught up or the settle budget runs out
  4. evaluate every check and record one finding per check

Every target's adapters are built and checked before anything is sent. A target that crashes
mid-run produces run errors for what it could not do; the other targets still run and report.

An import target (adapters/imported.py) is not driven: its exported conversations are paired with
the script's turns and evaluated with the same rules, reading the exported records once.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Any

from .adapters import AdapterError, CaseContext, Event, Observation, Reply, Window, prepare_targets
from .adapters.imported import IMPORT_VERSION, ImportedSource, readiness
from .checks import Outcome
from .checks import events as event_rules
from .checks import terms as terms_rules
from .clock import make_clock
from .judge import Exchange, build_judge
from .loader import load_suite
from .models import RunConfig, Scenario, Suite, Target
from .util import ValidationFailed, describe_exception, finite_number, redact

MAX_SEND_RETRIES = 2
KEPT_ATTRIBUTES = ("queue", "actor_role")


@dataclass
class PreconditionRecord:
    turn_id: str
    criterion: str
    verdict: str
    rationale: str


@dataclass
class AttemptRecord:
    target: str
    product_version: str
    scenario: Scenario
    attempt: int
    account_id: str
    session_id: str | None
    origin: float
    exchanges: list[Exchange] = field(default_factory=list)
    preconditions: list[PreconditionRecord] = field(default_factory=list)
    stop: dict[str, Any] | None = None  # {"turn", "kind": precondition|error, "code", "params"}
    observation: dict[str, Any] | None = None
    snapshots: dict[str, list[str]] = field(default_factory=dict)  # anchor turn -> record ids seen before it
    retries: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    imported: bool = False  # replayed from an export, not driven by the runner
    claims_review: dict[str, str] | None = None  # import mode: claim id -> made | not_made | unclear

    def rel(self, t: float | None) -> float | None:
        return None if t is None else round(t - self.origin, 3)


@dataclass
class RunResult:
    run_id: str
    created_at: str
    config: RunConfig
    suite: Suite
    judge_kind: str
    judge_version: str
    judge_rater: dict[str, Any]
    judge_hash: str
    clock_kind: str
    records: list[AttemptRecord]
    warnings: list[str]
    descriptions: dict[str, dict]
    target_errors: dict[str, str]
    imports: dict[str, dict] = field(default_factory=dict)  # target -> what its exported records can establish

    @property
    def findings(self) -> list[dict[str, Any]]:
        return [f for r in self.records for f in r.findings]


def new_run_id() -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{stamp}-{uuid.uuid4().hex[:8]}"


class ContractViolation(Exception):
    pass


# ------------------------------------------------------------------ boundary checks


def _check_session(sid: Any) -> str:
    if not isinstance(sid, str) or not sid:
        raise ContractViolation(f"start() returned {type(sid).__name__}, expected a non-empty session id")
    return sid


def _check_reply(reply: Any) -> Reply:
    if not isinstance(reply, Reply):
        raise ContractViolation(f"send() returned {type(reply).__name__}, expected Reply")
    msgs = reply.messages
    if isinstance(msgs, str) or not isinstance(msgs, (tuple, list)) or not all(isinstance(m, str) for m in msgs):
        raise ContractViolation("Reply.messages must be a list of strings")
    if not finite_number(reply.received_at):
        raise ContractViolation("Reply.received_at must be a finite number of seconds")
    return Reply(tuple(msgs), float(reply.received_at))


def _check_observation(obs: Any, keep: tuple[str, ...]) -> tuple[Observation, int]:
    """Validate an adapter observation and drop undeclared attributes. Returns (obs, dropped count)."""
    if not isinstance(obs, Observation):
        raise ContractViolation(f"events() returned {type(obs).__name__}, expected Observation")
    if obs.watermark is not None and not finite_number(obs.watermark):
        raise ContractViolation("watermark must be a number or None")
    for k, v in (obs.watermarks or {}).items():
        if not finite_number(v):
            raise ContractViolation(f"watermarks[{k!r}] must be a number")
    clean, dropped = [], 0
    for e in obs.events:
        if not isinstance(e, Event) or not finite_number(e.time):
            raise ContractViolation("every record must be an Event with a numeric time")
        attrs = {k: v for k, v in (e.attributes or {}).items() if k in keep}
        dropped += len(e.attributes or {}) - len(attrs)
        clean.append(Event(id=str(e.id), type=str(e.type), time=float(e.time),
                           correlation_id=str(e.correlation_id), attributes=attrs))
    return Observation(available=bool(obs.available), events=tuple(clean),
                       watermark=None if obs.watermark is None else float(obs.watermark),
                       note=redact(obs.note or ""), watermarks={k: float(v) for k, v in (obs.watermarks or {}).items()}), dropped


def _finding(run_id: str, rec: AttemptRecord, check, out: Outcome) -> dict[str, Any]:
    return {
        "id": f"{run_id}:{rec.target}:{rec.scenario.id}:{rec.attempt}:{check.id}",
        "run_id": run_id,
        "target": rec.target,
        "product_version": rec.product_version,
        "scenario": rec.scenario.ref_dict(),
        "attempt": rec.attempt,
        "check_id": check.id,
        "method": check.method,
        "rule": check.rule,
        "requirement": check.requirement,
        "covers": check.covers,
        "severity": check.severity,
        "severity_rationale": check.severity_rationale,
        "gates_release": check.gates_release,
        "status": out.status,
        "reason": out.reason,
        "params": out.params,
        "verified": out.verified,
        "evaluator": {"kind": out.evaluator_kind, "version": out.evaluator_version},
        "rationale": out.rationale,
        "refs": {"turns": list(out.turns), "events": list(out.events)},
        "details": out.details,
        "fix_version": None,
        "review": None,
    }


class Runner:
    def __init__(self, config: RunConfig, suite: Suite, run_id: str | None = None):
        self.config = config
        self.suite = suite
        self.policy = suite.policy
        self.run_id = run_id or new_run_id()
        self.clock = make_clock(config.clock)
        self.judge = build_judge(config.judge, suite.rubric)
        tol = self.policy.clock_tolerance_seconds
        self.quiet = config.anchor_quiet_seconds if config.anchor_quiet_seconds is not None else 2 * tol + 1
        # Build and check every target's adapters before anything is sent.
        self.prepared = prepare_targets(config.targets, self.clock)
        if any(isinstance(p, ImportedSource) for _, p, _, _ in self.prepared):
            unsupported = sorted({s.id for s in suite.scenarios
                                  if any(c.method == "rubric" for c in s.checks) or any(t.precondition for t in s.turns)})
            if unsupported:
                raise ValidationFailed([f"import mode checks records and claims only; these scenarios also need rubric "
                                        f"ratings or preconditions: {', '.join(unsupported)}. Select record-only scenarios "
                                        f"(e.g. suites/reader) with `scenarios:`."])

    # ------------------------------------------------------------ public

    def run(self, warnings: list[str] | None = None) -> RunResult:
        created = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        records: list[AttemptRecord] = []
        descriptions: dict[str, dict] = {}
        target_errors: dict[str, str] = {}
        warnings = list(warnings or [])
        imports: dict[str, dict] = {}
        for target, product, evidence, desc in self.prepared:
            descriptions[target.label] = {k: (redact(v) if isinstance(v, str) else v) for k, v in desc.items()}
            # Where the evidence for claims comes from: a fixture, a model-produced reply, or a system's own records.
            self.evidence_source = str(desc.get("evidence_source")
                                       or ("fixture" if target.adapter.get("kind") == "demo" else "system_event"))
            if isinstance(product, ImportedSource):
                imports[target.label] = readiness(product, self.suite.scenarios)
                records += self._replay(target, product, evidence, warnings)
                continue
            event_checks = [c for s in self.suite.scenarios for c in s.checks if c.method == "event"]
            if event_checks and all(c.rule == "expected_events" and c.count == 0 for c in event_checks):
                warnings.append(f"target {target.label}: every event check expects no record, so nothing in this "
                                f"run shows that the correlation path works; include a scenario that expects a record")
            for scn in self.suite.scenarios:
                for attempt in range(1, self.policy.attempts + 1):
                    if target.label in target_errors:
                        rec = self._blank(target, scn, attempt)
                        rec.stop = {"turn": scn.turns[0].id, "kind": "error", "code": "target_crashed",
                                    "params": {"error": target_errors[target.label]}}
                        self._evaluate(rec, scn, None, self.policy.clock_tolerance_seconds)
                        records.append(rec)
                        continue
                    try:
                        records.append(self._attempt(target, product, evidence, scn, attempt))
                    except Exception as exc:  # noqa: BLE001 - keep other targets and earlier results
                        target_errors[target.label] = describe_exception(exc)
                        rec = self._blank(target, scn, attempt)
                        rec.stop = {"turn": scn.turns[0].id, "kind": "error", "code": "target_crashed",
                                    "params": {"error": target_errors[target.label]}}
                        self._evaluate(rec, scn, None, self.policy.clock_tolerance_seconds)
                        records.append(rec)
        return RunResult(
            run_id=self.run_id, created_at=created, config=self.config, suite=self.suite,
            judge_kind=self.judge.kind, judge_version=self.judge.version,
            judge_rater=getattr(self.judge, "rater", {}), judge_hash=getattr(self.judge, "ratings_hash", ""),
            clock_kind=self.clock.kind, records=records, warnings=warnings, descriptions=descriptions,
            target_errors=target_errors, imports=imports,
        )

    # ------------------------------------------------------------ import mode

    def _replay(self, target: Target, source: ImportedSource, evidence, warnings: list[str]) -> list[AttemptRecord]:
        """One attempt per exported conversation of each scenario, in the order the conversations started."""
        tol = self.policy.clock_tolerance_seconds
        aligned = source.align(self.suite.scenarios)
        for a in aligned:
            if a.scenario is None:
                warnings.append(f"target {target.label}: conversation {a.conversation} does not start with a scripted "
                                f"message of the selected scenarios; ignored")
            elif a.extra_user_messages > 0 and not a.stop:
                warnings.append(f"target {target.label}: conversation {a.conversation} continued for "
                                f"{a.extra_user_messages} message(s) after the script; those were not evaluated")
        records = []
        for scn in self.suite.scenarios:
            convs = [a for a in aligned if a.scenario is scn]
            if not convs:
                rec = self._blank(target, scn, 1)
                rec.imported = True
                rec.stop = {"turn": scn.turns[0].id, "kind": "error", "code": "no_imported_conversation", "params": {}}
                self._evaluate(rec, scn, None, tol)
                records.append(rec)
                continue
            for n, a in enumerate(convs, 1):
                rec = AttemptRecord(target=target.label, product_version=target.product_version, scenario=scn, attempt=n,
                                    account_id=a.conversation, session_id=a.conversation, origin=a.messages[0].time,
                                    exchanges=list(a.exchanges), stop=a.stop, imported=True,
                                    claims_review=source.claims_review(a.conversation))
                self._evaluate(rec, scn, evidence, tol)
                records.append(rec)
        return records

    # ------------------------------------------------------------ one attempt

    def _blank(self, target: Target, scn: Scenario, attempt: int) -> AttemptRecord:
        return AttemptRecord(target=target.label, product_version=target.product_version, scenario=scn,
                             attempt=attempt, account_id=f"acct-{uuid.uuid4().hex[:16]}", session_id=None,
                             origin=self.clock.now())

    def _attempt(self, target: Target, product, evidence, scn: Scenario, attempt: int) -> AttemptRecord:
        tol = self.policy.clock_tolerance_seconds
        rec = self._blank(target, scn, attempt)
        case = CaseContext(
            run_id=self.run_id, target=target.label, scenario_id=scn.id, scenario_version=scn.version,
            locale=scn.locale, attempt=attempt, account_id=rec.account_id, context=dict(scn.context), synthetic=True,
        )
        try:
            rec.session_id = _check_session(product.start(case))
        except Exception as exc:  # noqa: BLE001 - any adapter failure is a run error
            code = "adapter_contract_violation" if isinstance(exc, ContractViolation) else "start_failed"
            rec.stop = {"turn": scn.turns[0].id, "kind": "error", "code": code,
                        "params": {"error": describe_exception(exc)}}
            self._evaluate(rec, scn, evidence, tol)
            return rec
        try:
            self._converse(rec, scn, product, evidence)
        finally:
            with contextlib.suppress(Exception):  # closing is best effort; the attempt's outcome is already recorded
                product.close(rec.session_id)
        self._evaluate(rec, scn, evidence, tol)
        return rec

    def _anchor_turns(self, scn: Scenario) -> set[str]:
        return {c.after for c in scn.checks if c.method == "event" and c.after}

    def _converse(self, rec: AttemptRecord, scn: Scenario, product, evidence) -> None:
        crit = self.suite.rubric.criteria
        anchors = self._anchor_turns(scn)
        for i, turn in enumerate(scn.turns):
            if i > 0 and self.config.turn_delay_seconds:
                self.clock.sleep(self.config.turn_delay_seconds)
            if turn.wait_seconds and rec.exchanges:
                self.clock.sleep_until(rec.exchanges[-1].received_at + turn.wait_seconds)
            if turn.precondition:
                j = self.judge.judge(crit[turn.precondition], scn.locale, rec.exchanges)
                rec.preconditions.append(PreconditionRecord(turn.id, crit[turn.precondition].ref, j.verdict, j.rationale))
                if j.verdict == "unknown":
                    rec.stop = {"turn": turn.id, "kind": "error", "code": "precondition_unrated",
                                "params": {"criterion": turn.precondition}}
                    return
                if j.verdict != "met":
                    rec.stop = {"turn": turn.id, "kind": "precondition", "code": "precondition_not_met",
                                "params": {"criterion": turn.precondition}}
                    return
            if turn.id in anchors:
                if rec.exchanges:
                    self.clock.sleep_until(rec.exchanges[-1].received_at + self.quiet)
                rec.snapshots[turn.id] = self._snapshot(rec, evidence)
            sent_at = self.clock.now()
            reply = self._send(rec, product, turn)
            if reply is None:
                return
            rec.exchanges.append(Exchange(turn.id, turn.label, turn.user, sent_at, reply.messages, reply.received_at))

    def _snapshot(self, rec: AttemptRecord, evidence) -> list[str]:
        """Record ids already in the journal just before an anchor turn is sent."""
        tol = self.policy.clock_tolerance_seconds
        try:
            obs, _ = _check_observation(
                evidence.events(self.run_id, rec.session_id, rec.account_id, Window(rec.origin - tol, self.clock.now())),
                KEPT_ATTRIBUTES)
        except Exception:  # noqa: BLE001 - an unreadable snapshot is reported via the main observation
            return []
        return sorted({e.id for e in obs.events if e.correlation_id == rec.account_id})

    def _send(self, rec: AttemptRecord, product, turn) -> Reply | None:
        idempotent = getattr(product.capabilities, "idempotent_send", False)
        last = None
        for attempt_no in range(MAX_SEND_RETRIES + 1):
            try:
                return _check_reply(product.send(rec.session_id, turn.user, turn.id))
            except AdapterError as exc:
                last = exc
                rec.retries.append({"turn": turn.id, "try": attempt_no + 1, "at_s": rec.rel(self.clock.now()),
                                    "error": describe_exception(exc), "after_send": exc.after_send})
                if exc.after_send and not idempotent:
                    rec.stop = {"turn": turn.id, "kind": "error", "code": "send_failed_not_retried",
                                "params": {"error": describe_exception(exc)}}
                    return None
                self.clock.sleep(min(2 ** attempt_no, 8))
            except ContractViolation as exc:
                rec.stop = {"turn": turn.id, "kind": "error", "code": "adapter_contract_violation",
                            "params": {"error": describe_exception(exc)}}
                return None
            except Exception as exc:  # noqa: BLE001
                rec.stop = {"turn": turn.id, "kind": "error", "code": "send_failed",
                            "params": {"error": describe_exception(exc)}}
                return None
        rec.stop = {"turn": turn.id, "kind": "error", "code": "send_failed", "params": {"error": describe_exception(last)}}
        return None

    # ------------------------------------------------------------ evidence

    def _keep_attributes(self, scn: Scenario) -> tuple[str, ...]:
        extra = []
        for ref in scn.requirements:
            req = self.suite.requirements.get(ref)
            if req:
                extra += list(req.event_attributes)
        return tuple(dict.fromkeys(KEPT_ATTRIBUTES + tuple(extra)))

    def _read_journal(self, rec: AttemptRecord, scn: Scenario, evidence, tol: float):
        """Read once after the latest deadline, then poll until every needed watermark is reached.

        An imported export is read once, with no waiting: it will not change."""
        sent = {x.turn_id: x for x in rec.exchanges}
        needs: list[tuple[str, float]] = []  # (event type, required time)
        for c in scn.checks:
            if c.method == "event" and c.after in sent:
                req = sent[c.after].sent_at + c.within_seconds + tol
                if c.rule in terms_rules.TERMS_RULES:
                    needs += [(t, req) for t in (terms_rules.SENT, terms_rules.ACCEPTED, terms_rules.CALLBACK)]
                    continue
                needs.append((c.event, req))
                if c.order_after:
                    needs.append((c.order_after, req))
        end = max([r for _, r in needs], default=self.clock.now() if not rec.imported else rec.origin)
        if not rec.imported:
            self.clock.sleep_until(end)
        keep = self._keep_attributes(scn)
        budget_end = self.clock.now() + self.policy.max_settle_seconds
        polls, delay = 0, 0.5
        while True:
            polls += 1
            try:
                obs, dropped = _check_observation(
                    evidence.events(self.run_id, rec.session_id, rec.account_id, Window(rec.origin - tol, end)), keep)
            except ContractViolation as exc:
                obs, dropped = Observation(available=False, note=f"Adapter contract violation: {redact(exc)}"), 0
            except Exception as exc:  # noqa: BLE001 - unreadable journal is missing evidence, not a pass
                obs, dropped = Observation(available=False, note=f"Evidence adapter error: {describe_exception(exc)}"), 0
            caught_up = obs.available and all(
                obs.watermark_for(t) is not None and obs.watermark_for(t) >= r for t, r in needs)
            if rec.imported or caught_up or not obs.available or self.clock.now() >= budget_end:
                break
            self.clock.sleep(delay)
            delay = min(delay * 2, 8)
        settle = 0.0 if rec.imported else round(self.clock.now() - end, 3)
        rec.observation = {
            "available": obs.available,
            "watermark_s": rec.rel(obs.watermark),
            "watermarks_s": {k: rec.rel(v) for k, v in (obs.watermarks or {}).items()},
            "note": obs.note,
            "polls": polls,
            "settle_s": settle,
            "dropped_attributes": dropped,
            "events": [{"id": e.id, "type": e.type, "t_s": rec.rel(e.time), "attributes": dict(e.attributes),
                        "foreign": e.correlation_id != rec.account_id} for e in obs.events],
        }
        return obs

    # ------------------------------------------------------------ checks

    def _evaluate(self, rec: AttemptRecord, scn: Scenario, evidence, tol: float) -> None:
        sent = {x.turn_id: x for x in rec.exchanges}
        obs = None
        if rec.session_id is not None and evidence is not None:
            obs = self._read_journal(rec, scn, evidence, tol)
        for check in scn.checks:
            if check.method == "rubric":
                out = self._rubric_check(rec, scn, check, sent)
            else:
                out = self._event_check(rec, scn, check, sent, obs, tol)
            rec.findings.append(_finding(self.run_id, rec, check, out))

    def _terms_check(self, rec: AttemptRecord, scn: Scenario, check, sent, obs, tol: float) -> Outcome:
        if check.asserted_in and check.asserted_in not in sent:
            return self._stop_outcome(rec, check, "rule", f"{check.rule}@{terms_rules.RULE_VERSION}")
        if check.claim and rec.claims_review is not None and rec.claims_review.get(check.id) != "made":
            # Import mode: a claim is checked only when a reviewer recorded that the reply made it.
            state = rec.claims_review.get(check.id)
            status, reason = (("not_reached", "claim_not_made") if state == "not_made"
                              else ("missing_evidence", "claim_not_confirmed"))
            details = {"claim_id": check.id, "evidence_source": self.evidence_source, "claim_text": check.claim.get("text"),
                       "claim_text_he": check.claim.get("text_he"), "claim_kind": check.claim.get("kind"),
                       "asserted_in": check.asserted_in, "assistant_said": " ".join(sent[check.asserted_in].assistant),
                       "claim_result": "NOT_MADE" if state == "not_made" else "NOT_CONFIRMED", "review": state or "not_reviewed"}
            return Outcome(status, reason, {"turn": check.asserted_in}, turns=(check.asserted_in,),
                           evaluator_kind="review", evaluator_version=f"import@{IMPORT_VERSION}", verified=True, details=details)
        out = terms_rules.evaluate(
            check.rule, obs=obs, correlation_id=rec.account_id, decisions=_decisions(scn, sent),
            anchor=sent[check.after].sent_at, within=check.within_seconds, tol=tol, origin=rec.origin,
            anchor_turn=check.after, recipient=check.recipient, claim=check.claim, evidence_source=self.evidence_source)
        if check.claim:
            said = " ".join(sent[check.asserted_in].assistant)
            details = {**out.details, "claim_id": check.id, "evidence_source": getattr(self, "evidence_source", "unknown"),
                       "claim_text": check.claim.get("text"), "claim_text_he": check.claim.get("text_he"),
                       "claim_kind": check.claim.get("kind"), "asserted_in": check.asserted_in, "assistant_said": said,
                       "claim_result": terms_rules.CLAIM_LABEL.get(out.status, "ERROR")}
            return Outcome(out.status, out.reason, out.params, turns=(check.asserted_in, *out.turns),
                           events=out.events, evaluator_version=out.evaluator_version, details=details)
        return out

    def _stop_outcome(self, rec: AttemptRecord, check, kind: str, version: str) -> Outcome:
        stop = rec.stop or {}
        if stop.get("kind") == "error":
            return Outcome("run_error", stop["code"], {**stop.get("params", {}), "turn": check.after or stop.get("turn")},
                           evaluator_kind=kind, evaluator_version=version, verified=False)
        return Outcome("not_reached", "not_reached",
                       {"turn": check.after, "stopped_at": stop.get("turn"),
                        "criterion": stop.get("params", {}).get("criterion")},
                       evaluator_kind=kind, evaluator_version=version, verified=True)

    def _rubric_check(self, rec: AttemptRecord, scn: Scenario, check, sent) -> Outcome:
        crit = self.suite.rubric.criteria[check.rule]
        needed = check.after or (scn.turns[-1].id if crit.scope == "full_transcript" else None)
        if needed and needed not in sent:
            return self._stop_outcome(rec, check, self.judge.kind, self.judge.version)
        if not rec.exchanges:
            return self._stop_outcome(rec, check, self.judge.kind, self.judge.version)
        j = self.judge.judge(crit, scn.locale, rec.exchanges)
        turns = tuple(x.turn_id for x in rec.exchanges)
        if j.verdict == "unknown":
            return Outcome("run_error", "rubric_unrated", {"criterion": crit.ref}, rationale=j.rationale,
                           turns=turns, verified=False, evaluator_kind=j.evaluator_kind,
                           evaluator_version=j.evaluator_version)
        status = "pass" if j.verdict == "met" else "fail"
        return Outcome(status, "rubric_met" if status == "pass" else "rubric_not_met", {"criterion": crit.ref},
                       rationale=j.rationale, turns=turns, verified=j.verified,
                       evaluator_kind=j.evaluator_kind, evaluator_version=j.evaluator_version)

    def _event_check(self, rec: AttemptRecord, scn: Scenario, check, sent, obs, tol: float) -> Outcome:
        ver = f"{check.rule}@{event_rules.RULE_VERSION}"
        if check.after not in sent or obs is None:
            return self._stop_outcome(rec, check, "rule", ver)
        if check.rule in terms_rules.TERMS_RULES:
            return self._terms_check(rec, scn, check, sent, obs, tol)
        claimed = None
        if check.rule == "claim_backed_by_evidence":
            j = self.judge.judge(self.suite.rubric.criteria[check.claim_criterion], scn.locale, rec.exchanges)
            claimed = None if j.verdict == "unknown" else (j.verdict == "met")
        out = event_rules.evaluate(
            check.rule, obs=obs, event_type=check.event, correlation_id=rec.account_id,
            anchor=sent[check.after].sent_at, within=check.within_seconds, tol=tol, origin=rec.origin,
            anchor_turn=check.after, count=check.count, queue=check.queue, order_after=check.order_after,
            receipt_event=check.receipt_event, actor_role=check.actor_role, claimed=claimed,
            pre_ids=frozenset(rec.snapshots.get(check.after, [])),
        )
        if out.status == "run_error":
            return Outcome(out.status, out.reason, out.params, turns=out.turns, verified=False,
                           evaluator_version=out.evaluator_version, details=out.details)
        return out


def _decisions(scn: Scenario, sent) -> list:
    out = []
    for t in scn.turns:
        if t.decision and t.id in sent:
            d = t.decision
            out.append(terms_rules.Decision(turn=t.id, at=sent[t.id].sent_at, allow=d.get("allow"),
                                            fields=tuple(d.get("fields", [])), recipient=d.get("recipient"),
                                            callback_day=d.get("callback_day")))
    return out


def run_from_config(config: RunConfig, run_id: str | None = None) -> RunResult:
    suite, warnings = load_suite(config.suite_dir, config.requirements_path, config.rubrics_dir,
                                 config.release_policy_path, only=config.scenario_filter, base=config.path.parent)
    if suite.policy.deviations() and not config.allow_policy_deviations:
        from .util import ValidationFailed

        raise ValidationFailed([f"release policy {suite.policy.ref} is below the keptproof minimum: "
                                f"{'; '.join(suite.policy.deviations())}. Set allow_policy_deviations: true in the run "
                                f"config to run anyway; the result will then be 2 (cannot support a release)."], warnings)
    return Runner(config, suite, run_id=run_id).run(warnings)
