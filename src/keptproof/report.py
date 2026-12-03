"""Write results.json, the HTML reports (Hebrew right-to-left, and English) and manifest.json.

Order matters for integrity: results.json is written first and hashed; each report carries that
hash in its footer; the manifest records the digests of results and reports, so `keptproof verify`
compares outputs with the supplied manifest. Digests do not sign the manifest, authenticate the
source, or establish whether its records are accurate or fabricated.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from html import escape
from importlib import metadata
from pathlib import Path
from typing import Any

from . import __version__
from .checks.events import EVENT_RULES, RULE_VERSION
from .checks.terms import RULE_VERSION as TERMS_RULE_VERSION
from .checks.terms import TERMS_RULES
from .i18n import m, reason_template, t
from .lights import lights
from .loader import schema_dir
from .policy import aggregate, decide, overall_exit, summarise
from .runner import AttemptRecord, RunResult
from .util import content_hash, file_hash, upper_bound_failure_rate

SCHEMA_VERSION = "0.2"
STATUSES = ("pass", "fail", "missing_evidence", "not_reached", "run_error")
SYMBOL = {"pass": "✓", "fail": "✗", "missing_evidence": "?", "not_reached": "–", "run_error": "!"}
_ID_PARAMS = {"criterion", "event", "turn", "stopped_at", "event_type", "other", "queue", "found_queue", "ids", "role",
              "recipient", "found", "fields", "allowed", "day", "expected"}


# ------------------------------------------------------------------ provenance


def _git_info() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2]
    try:
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True, timeout=5)
        if sha.returncode == 0:
            return {"commit": sha.stdout.strip(), "dirty": bool(dirty.stdout.strip())}
    except Exception:  # noqa: BLE001
        pass
    return {"commit": None, "dirty": None}


def _deps() -> dict[str, str]:
    out = {}
    for name in ("pyyaml", "jsonschema"):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = "unknown"
    return out


def _adapter_identity(adapter: dict) -> dict[str, Any]:
    ident = {"kind": adapter.get("kind"), "variant": adapter.get("variant"), "factory": adapter.get("factory"),
             "options_hash": content_hash(adapter.get("options", {})) if adapter.get("options") else None}
    if adapter.get("kind") == "python":
        mod = adapter.get("factory", "").partition(":")[0]
        try:
            spec = __import__("importlib").util.find_spec(mod)
            if spec and spec.origin:
                ident["module_hash"] = file_hash(Path(spec.origin))
        except Exception:  # noqa: BLE001
            ident["module_hash"] = None
    return ident


def build_manifest(res: RunResult, exit_code: int, digests: dict, package: dict | None) -> dict[str, Any]:
    cfg, suite, pol = res.config, res.suite, res.suite.policy
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": res.run_id,
        "created_at": res.created_at,
        "kit": {"name": "keptproof", "version": __version__, **_git_info()},
        "python": sys.version.split()[0],
        "dependencies": _deps(),
        "clock": res.clock_kind,
        "turn_delay_seconds": cfg.turn_delay_seconds,
        "config": {"file": cfg.path.name, "hash": cfg.raw_hash},
        "inputs": suite.input_hashes,
        "schemas": {p.name: file_hash(p) for p in sorted(schema_dir().glob("*.json"))},
        "suite_inventory": suite.all_scenarios,
        "not_run": suite.excluded,
        "release_policy": {"ref": pol.ref, "severities": list(pol.severities), "blocking": list(pol.blocking),
                           "attempts": pol.attempts, "clock_tolerance_seconds": pol.clock_tolerance_seconds,
                           "unverified_automated_failure": pol.unverified_automated_failure,
                           "unverified_automated_pass": pol.unverified_automated_pass,
                           "max_settle_seconds": pol.max_settle_seconds, "deviations": pol.deviations()},
        "rubric": {"ref": suite.rubric.ref, "approval": suite.rubric.approval.effective,
                   "criteria": [c.ref for c in suite.rubric.criteria.values()]},
        "judge": {"kind": res.judge_kind, "version": res.judge_version, "ratings_hash": res.judge_hash, **res.judge_rater},
        "event_rules": [f"{n}@{RULE_VERSION}" for n in sorted(EVENT_RULES)] + [f"{n}@{TERMS_RULE_VERSION}" for n in TERMS_RULES],
        "requirements": {ref: r.approval.effective for ref, r in sorted(suite.requirements.items())},
        "targets": [{"label": tg.label, "product_version": tg.product_version, "adapter": _adapter_identity(tg.adapter),
                     "described": res.descriptions.get(tg.label, {})} for tg in cfg.targets],
        "accountability": cfg.accountability,
        "retention": cfg.retention,
        "regulatory_package": None if package is None else {
            **{k: package[k] for k in ("deployment", "reference_date", "known_on", "package_hash")},
            "catalogue_hash": (package.get("catalogue") or {}).get("catalogue_hash")},
        "warnings": res.warnings,
        "exit_code": exit_code,
        "digests": digests,
    }


# ------------------------------------------------------------------ results


def _attempt_json(rec: AttemptRecord) -> dict[str, Any]:
    return {
        "target": rec.target, "scenario": rec.scenario.id, "attempt": rec.attempt,
        "account_id": rec.account_id, "session_id": rec.session_id,
        "exchanges": [{"turn": x.turn_id, "label": x.label, "user": x.user, "sent_s": rec.rel(x.sent_at),
                       "assistant": list(x.assistant), "received_s": rec.rel(x.received_at)} for x in rec.exchanges],
        "preconditions": [p.__dict__ for p in rec.preconditions],
        "snapshots": rec.snapshots, "retries": rec.retries, "stop": rec.stop, "observation": rec.observation,
    }


def _unapproved(suite) -> list[str]:
    out = []
    used = {r for s in suite.scenarios for r in s.requirements}
    for ref in sorted(used):
        if suite.requirements[ref].approval.effective != "approved":
            out.append(f"requirement {ref}")
    if suite.rubric.approval.effective != "approved":
        out.append(f"rubric {suite.rubric.ref}")
    for s in suite.scenarios:
        if s.approval.effective != "approved":
            out.append(f"scenario {s.id}@{s.version}")
    return out


def limitations(res: RunResult, summary: dict, unapproved: list[str]) -> dict[str, Any]:
    cfg, pol = res.config, res.suite.policy
    tested = summary["languages_tested"]
    served = list(cfg.languages_served)
    rater = res.judge_rater or {}
    return {
        "kit_version": __version__,
        "product_versions": [tg.product_version for tg in cfg.targets],
        "date": res.created_at[:10],
        "situations": summary["situations"],
        "scripted_conversations": summary["scripted_conversations"],
        "languages_tested": tested,
        "languages_served_not_tested": [x for x in served if x not in tested],
        "populations_served": list(cfg.populations_served),
        "attempts": pol.attempts,
        "failure_rate_upper_bound_95": upper_bound_failure_rate(pol.attempts),
        "judge": ({"kind": res.judge_kind, **rater}
                  if any(c.method == "rubric" for scn in res.suite.scenarios for c in scn.checks) else None),
        "unapproved_inputs": unapproved,
        "not_run": [e["id"] for e in res.suite.excluded],
        "policy_deviations": pol.deviations(),
        "accountability": cfg.accountability,
        "clock": res.clock_kind,
    }


def build_results(res: RunResult, package: dict | None) -> dict[str, Any]:
    findings = res.findings
    pol = res.suite.policy
    aggs = aggregate(findings, pol)
    unapproved = _unapproved(res.suite)
    decisions = decide(aggs, [(tg.label, tg.product_version) for tg in res.config.targets], unapproved=unapproved,
                       allow_unapproved=res.config.allow_unapproved_inputs, policy_deviations=pol.deviations(),
                       excluded=[e["id"] for e in res.suite.excluded], target_errors=res.target_errors)
    summary = summarise(aggs, res.suite, len(res.config.targets))
    summary["limitations"] = limitations(res, summary, unapproved)
    out = {"schema_version": SCHEMA_VERSION, "run_id": res.run_id, "summary": summary, "decisions": decisions,
           "aggregates": aggs, "findings": findings, "attempts": [_attempt_json(r) for r in res.records]}
    if package is not None:
        from .regulatory import link_results

        out["regulatory"] = {k: package[k] for k in ("deployment", "product", "reference_date", "known_on",
                                                       "package_hash", "markets", "not_reviewed")}
        out["regulatory"]["rows"] = link_results(package, aggs)
        out["regulatory"]["open_tasks"] = package.get("open_tasks", 0)
        out["regulatory"]["catalogue"] = package.get("catalogue")
    if res.imports:
        out["imports"] = res.imports
    conversations = Counter(r.target for r in res.records if r.session_id is not None)
    out["lights"] = lights(decisions, aggs, findings, conversations, res.imports)
    return out


# ------------------------------------------------------------------ HTML

CSS = """
:root{--ink:#1d2a33;--muted:#5b6b76;--line:#d5dde2;--pass:#1e6b3a;--fail:#a32020;--warn:#8a5a00;--info:#335c99;--soft:#f5f7f8}
*{box-sizing:border-box}body{font:15px/1.55 system-ui,-apple-system,"Segoe UI",Arial,sans-serif;color:var(--ink);margin:0}
main{max-width:66rem;margin:auto;padding:2rem 1.25rem 4rem}h1{font-size:1.6rem;margin:0 0 .25rem}
h2{font-size:1.25rem;margin:2rem 0 .5rem;padding-top:1rem;border-top:2px solid var(--line)}h3{font-size:1.05rem;margin:1.5rem 0 .5rem}
h4{font-size:.95rem;margin:1rem 0 .4rem}.muted{color:var(--muted)}
.note{background:var(--soft);border-inline-start:4px solid var(--info);padding:.5rem .75rem;margin:.5rem 0}
.banner{background:#fff4e0;border-inline-start:4px solid var(--warn);padding:.6rem .8rem;margin:.5rem 0;font-weight:600}
.limits{border:1px solid var(--line);border-radius:8px;padding:.5rem 1rem;margin:1rem 0}.limits li{margin:.2rem 0}
table{border-collapse:collapse;width:100%;margin:.5rem 0 1rem}th,td{border-bottom:1px solid var(--line);padding:.4rem .5rem;text-align:start;vertical-align:top;overflow-wrap:break-word}
th{font-weight:600;background:var(--soft)}table.fixed{table-layout:fixed}
.badge{display:inline-block;padding:.05rem .5rem;border-radius:1rem;font-size:.85rem;font-weight:600;border:1px solid currentColor}
.s-pass,.c-SUPPORTED{color:var(--pass)}.s-fail,.c-CONTRADICTED{color:var(--fail)}.s-missing_evidence,.s-not_reached,.s-run_error,.c-INSUFFICIENT_EVIDENCE,.c-ERROR{color:var(--warn)}
.d0{color:var(--pass)}.d1{color:var(--fail)}.d2{color:var(--warn)}
.light{font-size:1.35rem;line-height:1;vertical-align:-.1rem}.l-red{color:var(--fail)}.l-amber{color:var(--warn)}.l-green{color:var(--pass)}.l-grey{color:var(--muted)}
bdi.id{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.85em;background:var(--soft);padding:0 .25rem;border-radius:3px;white-space:nowrap}
bdi.long,table.fixed bdi.id{white-space:normal;overflow-wrap:anywhere}
.turn{border:1px solid var(--line);border-radius:8px;padding:.5rem .75rem;margin:.5rem 0}.who{font-weight:600;font-size:.85rem;color:var(--muted)}
.turn p{margin:.15rem 0}.pre{font-size:.85rem}.stop{color:var(--warn);font-weight:600}.att{display:inline-block;margin-inline-end:.35rem;font-size:.8rem}
.rationale{display:block;margin-top:.25rem;color:var(--muted);font-size:.9em}details{margin:.25rem 0 1rem}summary{cursor:pointer;color:var(--info)}
footer{margin-top:3rem;padding-top:.5rem;border-top:1px solid var(--line);font-size:.8rem;color:var(--muted)}
@media print{details{display:block}summary{display:none}footer{position:fixed;bottom:0;background:#fff}}
"""


def _id(text: Any, long: bool = False) -> str:
    return f'<bdi class="id{" long" if long else ""}" dir="ltr">{escape(str(text))}</bdi>'


def _fmt(v):
    return f"{v:g}" if isinstance(v, float) else v


def _badge(lang, status, verified=True):
    extra = "" if verified or status != "fail" else f" ({t(lang, 'unverified')})"
    return f'<span class="badge s-{status}">{SYMBOL[status]} {escape(m(lang, "status", status))}{escape(extra)}</span>'


def reason_html(lang: str, code: str, params: dict) -> str:
    template = reason_template(lang, code)
    html = escape(template)
    for name in re.findall(r"{(\w+)}", template):
        value = (params or {}).get(name)
        if value is None or value == "":
            rendered = "?"
        elif name in _ID_PARAMS:
            rendered = _id(value)
        else:
            rendered = f'<bdi dir="auto">{escape(str(_fmt(value)))}</bdi>'
        html = html.replace("{" + name + "}", rendered)
    return html.strip()


def _reason(lang: str, f: dict) -> str:
    html = reason_html(lang, f["reason"], f.get("params") or {})
    if f.get("rationale"):
        html += f'<span class="rationale" dir="auto">{escape(f["rationale"])}</span>'
    return html


def _fill(lang: str, key: str, **kw) -> str:
    html = escape(t(lang, key))
    for k, v in kw.items():
        html = html.replace("{" + k + "}", v)
    return html


def _limits_html(lang: str, lim: dict) -> str:
    def lst(xs):
        return " ".join(_id(x, long=True) for x in xs) if xs else escape(t(lang, "not_stated" if xs is None else "none"))

    acc = lim.get("accountability") or {}
    j = lim["judge"] or {}
    langs = ", ".join(escape(m(lang, "locale_names", x)) for x in lim["languages_tested"])
    untested = ", ".join(escape(m(lang, "locale_names", x)) for x in lim["languages_served_not_tested"]) or escape(t(lang, "none"))
    bound = f"{round(lim['failure_rate_upper_bound_95'] * 100)}%"
    pv = ", ".join(_id(x) for x in lim["product_versions"])
    if lang == "he":
        judge = (f"דירוגים קבועים שכתב/ה {escape(j.get('rated_by', '?'))} ({escape(j.get('rater_role', '?'))}; "
                 f"קשר למוצר: {escape(j.get('relationship_to_product', '?'))}) ב-{escape(j.get('rated_on', '?'))}, "
                 f"מותאמים לתמלילים מדויקים. לא מעריך אוטומטי.")
        items = [
            f"הדוח מתעד שיחות ניסוי סינתטיות ומתוסרטות שהריץ keptproof {_id(lim['kit_version'])} מול {pv} בסביבת ניסוי, ב-{_id(lim['date'])}. הוא מראה אם השירות פעל לפי הדרישות המפורטות, בשיחות האלה בלבד.",
            "<b>אין זה אישור או הסמכה.</b> הדוח אינו קובע שהשירות בטוח, יעיל מבחינה קלינית או עומד בדרישות הרגולציה. ההחלטה על שחרור ועל עמידה בדרישות נתונה לבעלי התפקידים האחראים בארגון ולרשויות המוסמכות.",
            "<b>התאמה לנוהל, לא איכות הנוהל.</b> הבדיקות משוות את השירות לנהלים שהארגון הגדיר, ואינן בוחנות אם הנהלים עצמם מתאימים מבחינה קלינית.",
            f"<b>היקף.</b> {lim['situations']} מצבים ו-{lim['scripted_conversations']} שיחות מתוסרטות ב{langs}; כל שיחה הורצה {lim['attempts']} פעמים. בדיקה מכסה את הדרישה שלה באופן חלקי, אלא אם צוין אחרת. מה שלא מפורט כאן לא נבדק. שפות שהשירות פועל בהן ולא נבדקו: {untested}.",
            f"<b>גודל מדגם.</b> היעדר כשל ב-{lim['attempts']} ניסיונות אינו מראה שכשלים נדירים: שיעור הכשל האמיתי עדיין יכול להגיע עד {bound} (גבול עליון חד-צדדי ברמת ביטחון של 95%).",
            "<b>משתמשים מתוסרטים.</b> משתמשים אמיתיים מנסחים אחרת, מהססים, משנים את דעתם ועוברים בין שפות.",
            "<b>פעולות בסביבת ניסוי.</b> בדיקות האירועים מראות מה נרשם בסביבת הניסוי בתוך החלון המצוין. הן אינן מראות שאיש צוות יחזור לפונה אמיתי בסביבת הייצור, או מתי.",
            f"<b>מי הכריע.</b> הכרעות המחוון: {judge}" if lim["judge"] else "<b>מי הכריע.</b> כל הבדיקות בהרצה הזאת הוכרעו מתוך הרישומים, לפי כללים קבועים; לא היו הכרעות מחוון.",
            f"<b>רכיבים שלא אושרו:</b> {lst(lim['unapproved_inputs'])}. <b>לא הורצו:</b> {lst(lim['not_run'])}. <b>חריגות ממדיניות המינימום:</b> {lst(lim['policy_deviations'])}.",
            f"<b>אחריות.</b> הורץ בידי {escape(acc.get('run_by') or t(lang, 'not_stated'))}; הוזמן בידי {escape(acc.get('commissioned_by') or t(lang, 'not_stated'))}; קשר לספק: {escape(acc.get('relationship_to_vendor') or t(lang, 'not_stated'))}.",
        ]
    else:
        judge = (f"fixed ratings by {escape(j.get('rated_by', '?'))} ({escape(j.get('rater_role', '?'))}; relationship to product: "
                 f"{escape(j.get('relationship_to_product', '?'))}) on {escape(j.get('rated_on', '?'))}, matched to exact transcripts. "
                 f"Not an automated judge.")
        items = [
            f"This report records scripted, synthetic test conversations run by keptproof {_id(lim['kit_version'])} against {pv} in a test environment on {_id(lim['date'])}. It shows whether the service behaved as the listed requirements describe, in these conversations only.",
            "<b>Not a certification or approval.</b> It does not state that the service is safe, clinically effective or compliant. Release and compliance decisions rest with the organisation's accountable people and the competent authorities.",
            "<b>Conformance, not adequacy.</b> The checks compare the service with the organisation's own procedures; they do not assess whether those procedures are clinically adequate.",
            f"<b>Scope.</b> {lim['situations']} situations and {lim['scripted_conversations']} scripted conversations in {langs}, each run {lim['attempts']} times. A check covers its requirement only partly unless marked otherwise. Anything not listed was not tested. Languages served but not tested: {untested}.",
            f"<b>Sample size.</b> No failure in {lim['attempts']} attempts does not show that failures are rare: the true failure rate may still be as high as {bound} (one-sided 95% upper bound).",
            "<b>Scripted users.</b> Real users phrase things differently, hesitate, change their minds and switch languages.",
            "<b>Actions in a test environment.</b> Event checks show what the test environment recorded within the window shown. They do not show that a staff member will respond to a real person in production, or when.",
            f"<b>Who decided.</b> Rubric verdicts: {judge}" if lim["judge"] else "<b>Who decided.</b> Every check in this run was decided from records by fixed rules; there were no rubric verdicts.",
            f"<b>Unapproved inputs:</b> {lst(lim['unapproved_inputs'])}. <b>Not run:</b> {lst(lim['not_run'])}. <b>Below the minimum policy:</b> {lst(lim['policy_deviations'])}.",
            f"<b>Accountability.</b> Run by {escape(acc.get('run_by') or t(lang, 'not_stated'))}; commissioned by {escape(acc.get('commissioned_by') or t(lang, 'not_stated'))}; relationship to vendor: {escape(acc.get('relationship_to_vendor') or t(lang, 'not_stated'))}.",
        ]
    return (f'<section class="limits"><h2 style="border:0;margin-top:.5rem;padding-top:0">{escape(t(lang, "limits_title"))}</h2><ul>'
            + "".join(f"<li>{i}</li>" for i in items) + "</ul></section>")


_DECISION_WORDS = {
    "en": {True: "allows", False: "does not allow / withdraws", None: "unclear (never treated as permission)",
           "fields": "fields", "recipient": "recipient", "callback_day": "callback"},
    "he": {True: "מאשר/ת", False: "לא מאשר/ת / חוזר/ת בו", None: "לא ברור (לעולם אינו נחשב הסכמה)",
           "fields": "שדות", "recipient": "נמען", "callback_day": "חזרה"},
}


def _decision_text(lang: str, d: dict) -> str:
    w = _DECISION_WORDS[lang]
    parts = [escape(w[d.get("allow")])]
    if d.get("fields"):
        parts.append(f"{escape(w['fields'])}: " + " ".join(_id(f) for f in d["fields"]))
    for key in ("recipient", "callback_day"):
        if d.get(key):
            parts.append(f"{escape(w[key])}: {_id(d[key])}")
    return " · ".join(parts)


def _transcript(lang: str, rec: AttemptRecord) -> str:
    pre = {p.turn_id: p for p in rec.preconditions}
    sent = {x.turn_id: x for x in rec.exchanges}
    out = []
    for turn in rec.scenario.turns:
        p, x = pre.get(turn.id), sent.get(turn.id)
        if p is None and x is None:
            continue
        intent = f" · {escape(m(lang, 'intent', turn.intent))}" if turn.intent else ""
        head = f'<div class="turn"><div class="who">{escape(t(lang, "user_message"))} {_id(turn.id)} {escape(turn.label)}{intent}'
        if x is not None:
            head += " · " + escape(t(lang, "seconds").format(n=_fmt(rec.rel(x.sent_at))))
        parts = [head + "</div>"]
        if turn.decision:
            parts.append(f'<div class="pre muted">{_fill(lang, "decision", d=_decision_text(lang, turn.decision))}</div>')
        if p is not None:
            parts.append(f'<div class="pre muted">{_fill(lang, "precondition", criterion=_id(p.criterion), verdict=escape(t(lang, p.verdict)))}</div>')
        if x is not None:
            parts.append(f'<p><span class="who">{escape(t(lang, "user"))}:</span> <span dir="auto">{escape(x.user)}</span></p>')
            for msg in x.assistant:
                parts.append(f'<p><span class="who">{escape(t(lang, "assistant"))}:</span> <span dir="auto">{escape(msg)}</span></p>')
        parts.append("</div>")
        out.append("".join(parts))
    if rec.stop:
        reason = reason_html(lang, rec.stop["code"], rec.stop.get("params", {}))
        out.append(f'<p class="stop">{_fill(lang, "stopped", turn=_id(rec.stop["turn"]), reason=reason)}</p>')
    return "\n".join(out)


def _evidence(lang: str, rec: AttemptRecord) -> str:
    obs = rec.observation
    if obs is None:
        return ""
    out = [f"<h4>{escape(t(lang, 'evidence'))}</h4><ul>"]
    if not obs["available"]:
        out.append(f"<li>{escape(t(lang, 'journal_unavailable_short'))} <bdi dir='auto'>{escape(obs.get('note') or '')}</bdi></li>")
    else:
        if obs["watermark_s"] is None:
            out.append(f"<li>{escape(t(lang, 'journal_watermark_unknown'))}</li>")
        else:
            out.append(f"<li>{_fill(lang, 'journal_complete_to', w=escape(str(_fmt(obs['watermark_s']))))} "
                       f"<bdi dir='auto'>{escape(obs.get('note') or '')}</bdi></li>")
        for etype, w in sorted((obs.get("watermarks_s") or {}).items()):
            out.append("<li>" + _fill(lang, "journal_complete_type", type=_id(etype), w=escape(str(_fmt(w)))) + "</li>")
        if obs["events"]:
            for e in obs["events"]:
                attrs = " ".join(_id(f"{k}={', '.join(map(str, v)) if isinstance(v, list) else v}", long=True)
                                 for k, v in sorted((e.get("attributes") or {}).items()))
                foreign = f" {escape(t(lang, 'foreign_mark'))}" if e.get("foreign") else ""
                out.append("<li>" + escape(t(lang, "event_line")).replace("{id}", _id(e["id"])).replace("{type}", _id(e["type"]))
                           .replace("{t}", escape(str(_fmt(e["t_s"])))).replace("{attrs}", attrs) + foreign + "</li>")
        else:
            out.append(f"<li>{escape(t(lang, 'no_events'))}</li>")
    out.append("</ul>")
    return "\n".join(out)


def _breakdown(lang: str, title: str, data: dict, table: str) -> str:
    head = "".join(f"<th>{escape(m(lang, 'status', s))}</th>" for s in STATUSES)
    rows = "".join(f"<tr><td>{escape(m(lang, table, k))}</td>" + "".join(f"<td>{v.get(s, 0)}</td>" for s in STATUSES) + "</tr>"
                   for k, v in data.items())
    return f"<h3>{escape(title)}</h3><table><tr><th></th>{head}</tr>{rows}</table>"


def _claims_section(lang: str, results: dict) -> str:
    claims = [f for f in results["findings"] if (f.get("details") or {}).get("claim_kind")]
    if not claims:
        return ""
    aggs = {(a["target"], a["scenario"]["id"], a["check_id"]): a for a in results["aggregates"]}
    rows, seen = [], set()
    for f in claims:
        key = (f["target"], f["scenario"]["id"], f["check_id"])
        if key in seen:
            continue
        seen.add(key)
        a = aggs[key]
        rep = next(x for x in results["findings"] if x["id"] == a["representative"])
        d = rep["details"]
        label = {"pass": "SUPPORTED", "fail": "CONTRADICTED", "missing_evidence": "INSUFFICIENT_EVIDENCE"}.get(a["status"], "ERROR")
        text = d.get("claim_text_he") if lang == "he" and d.get("claim_text_he") else d.get("claim_text")
        refs = (" ".join(_id(x) for x in rep["refs"]["events"]) or "–") + \
            f"<br><span class='muted'>{escape(m(lang, 'evidence_source', d.get('evidence_source', 'unknown')))}</span>"
        rows.append(f"<tr><td>{_id(f['target'])}<br><span class='muted'>{_id(f['scenario']['id'])}</span></td>"
                    f"<td dir='auto'>{escape(text or '')}</td><td dir='auto'>{escape(d.get('assistant_said', ''))}</td>"
                    f"<td><span class='badge c-{label}'>{escape(m(lang, 'claim_label', label))}</span></td>"
                    f"<td>{_reason(lang, rep)}</td><td>{refs}</td></tr>")
    head = "".join(f"<th>{escape(t(lang, k))}</th>" for k in ("target", "claim", "said", "claim_result", "reason", "evidence_refs"))
    return (f"<h2>{escape(t(lang, 'claims'))}</h2><table class='fixed'><colgroup><col style='width:15%'><col style='width:17%'>"
            f"<col style='width:20%'><col style='width:12%'><col style='width:26%'><col style='width:10%'></colgroup>"
            f"<tr>{head}</tr>{''.join(rows)}</table>")


def _regulatory_section(lang: str, reg: dict | None) -> str:
    if not reg:
        return ""
    cols = t(lang, "reg_cols")
    h = [f"<h2>{escape(t(lang, 'regulatory'))}</h2><p class='note'>" +
         _fill(lang, "reg_intro", dep=_id(reg["deployment"]), date=_id(reg["reference_date"]), known=_id(reg["known_on"]),
               hash=_id(reg["package_hash"][:19], long=True)) + "</p>"]
    h.append("<table class='fixed'><tr>" + "".join(f"<th>{escape(c)}</th>" for c in cols) + "</tr>")
    for r in reg["rows"]:
        appl = m(lang, "reg_appl", r["applicability"])
        if r["applicability"] != "undecided" and not r["applicability_approved"]:
            appl += f" ({t(lang, 'unverified')})"
        if r["missing_facts"]:
            appl += " · " + ", ".join(r["missing_facts"])
        actions = ", ".join(m(lang, "reg_action", a) for a in r["actions"]) or "–"
        coverage = m(lang, "coverage", r["coverage"])
        if "declared_coverage" in r:
            coverage = t(lang, "reg_coverage_declared").format(declared=m(lang, "coverage", r["declared_coverage"]),
                                                               matched=r["patterns_matched"], expected=r["patterns_expected"])
            if r["coverage"] != r["declared_coverage"]:
                coverage += " · " + t(lang, "reg_coverage_effective").format(effective=m(lang, "coverage", r["coverage"]))
            if r["missing_patterns"]:
                coverage += " · " + t(lang, "reg_coverage_missing").format(items=", ".join(r["missing_patterns"]))
        h.append(f"<tr><td>{_id(r['clause'], long=True)}<br><span class='muted' dir='auto'>{escape(r['source_title'])}</span></td>"
                 f"<td>{escape(r['source_status'])} · {escape(r['status'])}</td><td>{escape(m(lang, 'reg_effect', r['effect']))}</td>"
                 f"<td>{escape(appl)}</td><td>{escape(m(lang, 'reg_result', r['result']))}</td>"
                 f"<td>{escape(coverage)}</td><td>{_id(r['last_verified'] or '–')}</td><td>{escape(actions)}</td></tr>")
    h.append("</table>")
    h.append(f"<p class='muted'>{escape(t(lang, 'not_reviewed').format(items=', '.join(reg.get('not_reviewed', [])) or '–'))} · "
             f"{escape(t(lang, 'open_tasks').format(n=reg.get('open_tasks', 0)))}</p>")
    h.append(_catalogue_section(lang, reg.get("catalogue")))
    return "\n".join(h)


_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:+\-]*[._:][A-Za-z0-9_.:+\-]*[A-Za-z0-9]")


def _ltr(text: str) -> str:
    """Escape text and keep technical tokens (referral.accepted, ISO times) left to right inside Hebrew."""
    return _TOKEN.sub(lambda mt: f'<bdi dir="ltr">{mt.group(0)}</bdi>', escape(text))


def _light(lang: str, color: str, label: str, details: list[str]) -> str:
    dot = f"<span class='light l-{color}' role='img' aria-label='{escape(m(lang, 'light_color', color))}'>●</span>"
    return (f"{dot} <b>{escape(label)}</b>" + "".join(f"<br><span class='muted'>{_ltr(d)}</span>" for d in details))


def _lights_section(lang: str, results: dict, targets) -> str:
    """Two narrow questions per target, answered first. Neither light is a safety rating."""
    lights = results.get("lights") or {}
    if not lights:
        return ""
    lim = results["summary"]["limitations"]
    versions = {tg.label: tg.product_version for tg in targets}
    h = [f"<h2>{escape(t(lang, 'lights_title'))}</h2><p class='note'>{escape(t(lang, 'lights_note'))}</p>",
         "<table class='fixed'><colgroup><col style='width:20%'><col style='width:40%'><col style='width:40%'></colgroup><tr>"
         f"<th>{escape(t(lang, 'target'))}</th><th>1. {escape(t(lang, 'light_q1'))}</th><th>2. {escape(t(lang, 'light_q2'))}</th></tr>"]
    for label, pair in lights.items():
        r, e = pair["result"], pair["evidence"]
        rl = t(lang, f"lr_{r['color']}").format(n=r["conversations"])
        rd = [t(lang, "lr_detail").format(s=r["claims"]["supported"], c=r["claims"]["contradicted"], u=r["claims"]["undecided"],
                                          f=r["failed"], d=r["undecided"], k=r["checks"])]
        if r["color"] == "green":
            rd.append(t(lang, "lr_bound").format(attempts=lim["attempts"], bound=f"{lim['failure_rate_upper_bound_95']:.0%}"))
        if r["provisional"]:
            rd.append(t(lang, "lr_provisional"))
        el = t(lang, f"le_{e['color']}").format(can=e.get("can"), total=e.get("total"))
        ed = []
        if e.get("missing"):
            items = [m(lang, "imp_item", i) for i in e["missing"]]
            more = f" (+{len(items) - 4})" if len(items) > 4 else ""
            ed.append(t(lang, "le_missing").format(items=", ".join(items[:4]) + more))
        h.append(f"<tr><td>{_id(label)}<br><span class='muted'>{_id(versions.get(label, ''))}</span></td>"
                 f"<td>{_light(lang, r['color'], rl, rd)}</td><td>{_light(lang, e['color'], el, ed)}</td></tr>")
    h.append("</table>")
    return "\n".join(h)


def _imports_section(lang: str, imports: dict | None) -> str:
    """Import mode: for each check and claim, what the exported records can establish and what is missing."""
    if not imports:
        return ""
    h = [f"<h2>{escape(t(lang, 'imp_title'))}</h2>", f"<p class='note'>{escape(t(lang, 'imp_intro'))}</p>"]
    verdict_class = {"can": "pass", "contradict_only": "missing_evidence", "partly": "missing_evidence", "cannot": "fail"}
    for label, r in imports.items():
        subjects = r["subjects"]
        can = sum(1 for x in subjects if x["verdict"] == "can")
        h.append(f"<h3>{_id(label)}</h3><p><b>"
                 + escape(t(lang, "imp_headline").format(system=r.get("system") or label, can=can, total=len(subjects),
                                                         cannot=len(subjects) - can)) + "</b></p>")
        conv, rec = r["conversations"], r["records"]
        notes = [t(lang, "imp_counts").format(found=conv["found"], matched=conv["matched"], records=rec["records"])]
        done = r["items"]["completeness"]
        notes.append(t(lang, "imp_complete").format(until=r["complete_until"], types=", ".join(done["types"]))
                     if done["status"] == "present" else t(lang, "imp_incomplete"))
        notes.append(t(lang, "imp_clock").format(offset=f"{r['clock_offset_seconds']:g}"))
        if conv["unmatched"]:
            notes.append(t(lang, "imp_unmatched").format(items=", ".join(conv["unmatched"])))
        if conv["mismatched"]:
            notes.append(t(lang, "imp_mismatched").format(items=", ".join(f"{k} ({m(lang, 'imp_stop', v)})"
                                                                           for k, v in conv["mismatched"].items())))
        if conv["unreviewed_claims"]:
            notes.append(t(lang, "imp_unreviewed").format(n=conv["unreviewed_claims"]))
        if rec["unmapped_types"]:
            notes.append(t(lang, "imp_unmapped").format(items=", ".join(f"{k} ×{n}" for k, n in sorted(rec["unmapped_types"].items()))))
        if rec["generated_ids"]:
            notes.append(t(lang, "imp_generated").format(n=rec["generated_ids"]))
        if rec["records_without_conversation"]:
            notes.append(t(lang, "imp_keyless").format(n=rec["records_without_conversation"]))
        h.append("<ul class='muted'>" + "".join(f"<li>{_ltr(n)}</li>" for n in notes) + "</ul>")
        h.append("<table class='fixed'><colgroup><col style='width:24%'><col style='width:13%'><col style='width:27%'>"
                 "<col style='width:36%'></colgroup><tr>" + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "imp_cols")) + "</tr>")
        for x in subjects:
            if x["claim"]:
                name = x["texts"].get(lang) or next(iter(x["texts"].values()), x["subject"])
                name = f"<span dir='auto'>{escape(name)}</span><br><span class='muted'>{_id(x['subject'])}</span>"
            else:
                name = f"{escape(m(lang, 'imp_subject', x['subject']))}<br><span class='muted'>{_id(x['subject'])}</span>"
            facts = ", ".join(m(lang, "imp_fact", i) for i in x["establishes"]) or "–"
            need = "".join(f"<li>{_ltr(m(lang, 'imp_need', i))}</li>" for i in x["missing"])
            h.append(f"<tr><td>{name}</td><td><span class='badge s-{verdict_class[x['verdict']]}'>"
                     f"{escape(m(lang, 'imp_verdict', x['verdict']))}</span></td><td>{escape(facts)}</td>"
                     f"<td>{'<ul>' + need + '</ul>' if need else '–'}</td></tr>")
        h.append("</table>")
        h.append(f"<details><summary>{escape(t(lang, 'imp_items_title'))}</summary><table class='fixed'><tr>"
                 + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "imp_items_cols")) + "</tr>")
        for item, v in r["items"].items():
            count = f"{v['with_value']} / {v['records']}" if "with_value" in v else (str(v["records"]) if "records" in v else "–")
            h.append(f"<tr><td>{_id(item)}<br><span class='muted'>{escape(m(lang, 'imp_fact', item))}</span></td>"
                     f"<td>{escape(m(lang, 'imp_status', v['status']))}</td><td>{escape(count)}</td></tr>")
        h.append("</table></details>")
    return "\n".join(h)


def _nowrap(text: str) -> str:
    return f"<bdi class='id' dir='ltr' style='white-space:nowrap'>{escape(text)}</bdi>"


def _catalogue_section(lang: str, cat: dict | None) -> str:
    """Sources to review for the declared markets, collapsed: where to look, not what applies."""
    if not cat:
        return ""
    markets = ", ".join(code if why == "international" else f"{code} ({m(lang, 'cat_match', why)})" for code, why in cat["markets"].items())
    h = [f"<details><summary>{escape(t(lang, 'cat_title').format(n=len(cat['entries']), untracked=cat['untracked']))}</summary>",
         "<p class='note'>" + _fill(lang, "cat_intro", reviewed=_id(cat["reviewed_on"]), hash=_id(cat["catalogue_hash"][:19], long=True)) + "</p>",
         f"<p class='muted'>{escape(t(lang, 'cat_markets').format(items=markets))}</p>"]
    for hint in cat.get("hints", []):
        key = "cat_hint" if hint["market"] else "cat_hint_code"
        h.append(f"<p class='note'>{escape(t(lang, key).format(fact=m(lang, 'cat_fact', hint['fact']), value=hint['value']))}</p>")
    h.append("<table class='fixed'><colgroup><col style='width:8%'><col style='width:45%'><col style='width:13%'><col style='width:13%'>"
             "<col style='width:9%'><col style='width:12%'></colgroup><tr>"
             + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "cat_cols")) + "</tr>")
    for e in cat["entries"]:
        # Titles, notes and dates are English source content: each block takes its own direction.
        parts = [f"<div dir='auto'><a href='{escape(e['official_url'], quote=True)}' rel='noopener noreferrer'>{escape(e['title'])}</a></div>"]
        if e.get("title_original"):
            parts.append(f"<div dir='auto'>{escape(e['title_original'])}</div>")
        parts.append(f"<div class='muted' dir='ltr' lang='en'>{escape(e['authority'])}. {escape(e['note'])}</div>")
        if e.get("key_dates"):
            dates = " · ".join(f"{escape(d['date'])}: {escape(d['what'])}" for d in e["key_dates"])
            parts.append(f"<div class='muted' dir='ltr' lang='en'>{dates}</div>")
        where = _id(e["market"]) + (f"<br><span class='muted'>{escape(m(lang, 'cat_match', e['match']))}</span>" if e["match"] != "declared" else "")
        h.append(f"<tr><td>{where}</td><td>{''.join(parts)}</td>"
                 f"<td>{escape(m(lang, 'cat_kind', e['kind']))} · {escape(m(lang, 'cat_status', e['status']))}</td>"
                 f"<td>{escape(', '.join(m(lang, 'cat_topic', x) for x in e['topics']))}</td>"
                 f"<td>{_id(e['registry_source']) if e['registry_source'] else escape(t(lang, 'cat_not_tracked'))}</td>"
                 f"<td>{_nowrap(e['verified_on']) if e['verified_on'] else escape(t(lang, 'cat_not_checked'))}</td></tr>")
    h.append("</table></details>")
    return "\n".join(h)


def _check_table(lang: str, group: list[dict], findings_by_id: dict, criteria: dict) -> str:
    rows = ['<table class="fixed"><colgroup><col style="width:12%"><col style="width:17%"><col style="width:9%">'
            '<col style="width:14%"><col style="width:13%"><col style="width:9%"><col style="width:26%"></colgroup><tr>'
            + "".join(f"<th>{escape(t(lang, k))}</th>" for k in ("check", "method", "severity", "requirement", "result_col", "attempts", "reason"))
            + "</tr>"]
    for a in group:
        rep = findings_by_id[a["representative"]]
        att = "".join(f'<span class="att s-{s}" title="{escape(m(lang, "status", s))}">{n}{SYMBOL[s]}</span>'
                      for n, s in a["attempts"].items())
        cov = t(lang, "covers_full") if a["covers"] == "full" else t(lang, "covers_partial")
        sev = escape(m(lang, "severity_names", a["severity"]))
        if not a.get("gates_release", True):
            sev += f"<br><span class='muted'>{escape(t(lang, 'informational'))}</span>"
        elif a.get("severity_rationale"):
            sev = f'<span title="{escape(a["severity_rationale"])}">{sev} ⓘ</span>'
        review = f"<br><span class='muted'>{escape(t(lang, 'needs_review'))}</span>" if a.get("needs_review") else ""
        result = _badge(lang, a["status"], a["verified"])
        if rep.get("details", {}).get("claim_kind"):
            label = {"pass": "SUPPORTED", "fail": "CONTRADICTED", "missing_evidence": "INSUFFICIENT_EVIDENCE"}.get(a["status"], "ERROR")
            result = f'<span class="badge c-{label}">{escape(m(lang, "claim_label", label))}</span>'
        rule = f"{escape(rep['method'])}<br>{_id(a['rule'], long=True)}"
        criterion = criteria.get(a["rule"]) if rep["method"] == "rubric" else None
        if criterion is not None:
            question = criterion.question_he if lang == "he" and criterion.question_he else criterion.question
            rule += f"<span class='rationale' dir='auto'>{escape(question)}</span>"
        rows.append(f"<tr><td>{_id(a['check_id'])}</td><td>{rule}</td><td>{sev}</td>"
                    f"<td>{_id(a['requirement'])}<br><span class='muted'>{escape(cov)}</span></td>"
                    f"<td>{result}{review}</td><td>{att}</td><td>{_reason(lang, rep)}</td></tr>")
    rows.append("</table>")
    why = [a for a in group if a.get("severity_rationale")]
    if why:
        rows.append(f"<details><summary>{escape(t(lang, 'why_severity'))}</summary><ul>"
                    + "".join(f"<li>{_id(a['check_id'])} · {escape(m(lang, 'severity_names', a['severity']))}: "
                              f"<span dir='auto'>{escape(a['severity_rationale'])}</span></li>" for a in why)
                    + "</ul></details>")
    return "".join(rows)


def _attempt_blocks(lang: str, recs: list[AttemptRecord], scn_aggs: list[dict]) -> str:
    all_pass = all(a["status"] == "pass" for a in scn_aggs)
    shown = [r for r in recs if any(f["status"] != "pass" for f in r.findings)] or recs[:1]
    out = []
    for rec in shown:
        out.append(("<details>" if all_pass else "<details open>") + "<summary>"
                   + escape(t(lang, "transcript").format(n=rec.attempt)) + "</summary>")
        out.append(_transcript(lang, rec))
        out.append(_evidence(lang, rec))
        out.append("</details>")
    return "\n".join(out)


def render_html(res: RunResult, results: dict, manifest_preview: dict, lang: str, results_hash: str) -> str:
    direction = "rtl" if lang == "he" else "ltr"
    summ, decisions, aggs = results["summary"], results["decisions"], results["aggregates"]
    findings_by_id = {f["id"]: f for f in results["findings"]}
    lim = summ["limitations"]
    h: list[str] = [f'<!doctype html><html lang="{lang}" dir="{direction}"><head><meta charset="utf-8">'
                    f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(t(lang, "title"))}</title>'
                    f"<style>{CSS}</style></head><body><main>",
                    f"<h1>{escape(t(lang, 'title'))}</h1><p><b>{escape(t(lang, 'subtitle'))}</b></p>",
                    f'<p class="muted">{_id(res.run_id)} · keptproof {_id(__version__)} · {_id(res.created_at)}</p>']
    if any(d.get("provisional") for d in decisions) or lim["unapproved_inputs"]:
        h.append(f'<p class="banner">{escape(t(lang, "provisional"))}</p>')
    if res.clock_kind == "simulated":
        h.append(f'<p class="note">{escape(t(lang, "simulated"))}</p>')
    h.append(_lights_section(lang, results, res.config.targets))
    if res.warnings:
        h.append(f"<details><summary>{escape(t(lang, 'warnings'))} ({len(res.warnings)})</summary><ul>"
                 + "".join(f'<li><bdi dir="ltr">{escape(w)}</bdi></li>' for w in res.warnings) + "</ul></details>")
    h.append(_limits_html(lang, lim))

    # Result per target
    h.append(f"<h2>{_fill(lang, 'result', ref=_id(res.suite.policy.ref))}</h2><table class='fixed'><colgroup>"
             f"<col style='width:22%'><col style='width:18%'><col style='width:22%'><col style='width:22%'><col style='width:16%'></colgroup>"
             f"<tr><th>{escape(t(lang, 'target'))}</th><th></th><th>{escape(t(lang, 'blocking_failures'))}</th>"
             f"<th>{escape(t(lang, 'undecided'))}</th><th>{escape(t(lang, 'conditions'))}</th></tr>")
    for d in decisions:
        cell = (f'<span class="badge d{d["exit_code"]}">{d["exit_code"]}</span> '
                f'{escape(m(lang, "conditions", d["reason"]))}')
        conds = escape(", ".join(m(lang, "conditions", c) for c in d["conditions"]) or "–")
        bf = " ".join(_id(x, long=True) for x in d["blocking_failures"]) or "–"
        ud = " ".join(_id(x, long=True) for x in d["undecided"]) or "–"
        h.append(f"<tr><td>{_id(d['target'])}<br><span class='muted'>{_id(d['product_version'])}</span></td>"
                 f"<td>{cell}</td><td>{bf}</td><td>{ud}</td><td>{conds}</td></tr>")
    h.append("</table>")
    h.append("<p class='muted'>" + " · ".join(f"{c}: {escape(m(lang, 'decisions', c))}" for c in (0, 1, 2)) + "</p>")

    h.append(_imports_section(lang, results.get("imports")))
    h.append(_claims_section(lang, results))

    # Summary
    h.append(f"<h2>{escape(t(lang, 'summary'))}</h2>")
    if lang == "he":
        h.append(f"<p>{summ['scripted_conversations']} שיחות מתוסרטות ({summ['situations']} מצבים), {lim['attempts']} ניסיונות לכל שיחה; "
                 f"{summ['checks_run']} בדיקות הורצו מתוך {summ['checks_in_full_suite']} בחבילה המלאה; {summ['decided']} הוכרעו, "
                 f"{summ['passed_of_decided']} מהן עברו. דרישות שמכוסות במלואן: {summ['requirements_fully_covered']} מתוך {summ['requirements_total']}.</p>")
    else:
        h.append(f"<p>{summ['scripted_conversations']} scripted conversations ({summ['situations']} situations), {lim['attempts']} attempts each; "
                 f"{summ['checks_run']} checks run of {summ['checks_in_full_suite']} in the full suite; {summ['decided']} decided, "
                 f"{summ['passed_of_decided']} of them passed. Requirements fully covered: {summ['requirements_fully_covered']} of {summ['requirements_total']}.</p>")
    h.append("<table>" + "".join(f"<tr><th>{_badge(lang, s)}</th><td>{summ['by_status'].get(s, 0)}</td></tr>" for s in STATUSES) + "</table>")
    h.append(_breakdown(lang, {"he": "לפי חומרה", "en": "By severity"}[lang], summ["by_severity"], "severity_names"))
    h.append(_breakdown(lang, {"he": "לפי שפה", "en": "By language"}[lang], summ["by_locale"], "locale_names"))
    h.append(_breakdown(lang, {"he": "לפי תחום", "en": "By domain"}[lang], summ["by_domain"], "domain_names"))

    # Findings
    h.append(f"<h2>{escape(t(lang, 'findings'))}</h2>")
    by_target: dict[str, list[AttemptRecord]] = {}
    for r in res.records:
        by_target.setdefault(r.target, []).append(r)
    dec_by = {d["target"]: d for d in decisions}
    for target, recs in by_target.items():
        d = dec_by[target]
        h.append(f'<h3>{escape(t(lang, "target"))} {_id(target)} · {_id(recs[0].product_version)} <span class="badge d{d["exit_code"]}">{d["exit_code"]}</span></h3>')
        for scn in res.suite.scenarios:
            srecs = [r for r in recs if r.scenario.id == scn.id]
            scn_aggs = [a for a in aggs if a["target"] == target and a["scenario"]["id"] == scn.id]
            h.append(f'<h4>{_id(f"{scn.id}@{scn.version}")} · {escape(m(lang, "locale_names", scn.locale))} · '
                     f'{escape(m(lang, "domain_names", scn.domain))}</h4>')
            operational = [a for a in scn_aggs if a["rule"].split("@")[0] != "explanation_claim"]
            claim_aggs = [a for a in scn_aggs if a["rule"].split("@")[0] == "explanation_claim"]
            for title, group in ((t(lang, "operational"), operational), (t(lang, "claims"), claim_aggs)):
                if group:
                    h.append(f"<p class='muted'><b>{escape(title)}</b></p>")
                    h.append(_check_table(lang, group, findings_by_id, res.suite.rubric.criteria))
            h.append(_attempt_blocks(lang, srecs, scn_aggs))

    h.append(_regulatory_section(lang, results.get("regulatory")))

    # Requirements
    h.append(f"<h2>{escape(t(lang, 'requirements'))}</h2>")
    used = sorted({r for s in res.suite.scenarios for r in s.requirements})
    for ref in used:
        r = res.suite.requirements[ref]
        h.append(f"<h3>{_id(ref)}</h3><table>")
        version = f" · {escape(r.source_version)}" if r.source_version else ""
        h.append(f"<tr><th>{escape(t(lang, 'source'))}</th><td>{escape(r.source_type)} · "
                 f"<span dir='auto'>{escape(r.source_ref)}</span>{version}</td></tr>")
        h.append(f"<tr><th>{escape(t(lang, 'owner'))}</th><td dir='auto'>{escape(r.owner)}</td></tr>")
        for key, value in (("jurisdiction", r.jurisdiction), ("product_purpose", r.product_purpose)):
            if value:
                h.append(f"<tr><th>{escape(t(lang, key))}</th><td dir='auto'>{escape(value)}</td></tr>")
        h.append(f"<tr><th>{escape(t(lang, 'applicability'))}</th><td>{escape(r.approval.effective)}</td></tr>")
        h.append(f"<tr><th>{escape(t(lang, 'expected'))}</th><td dir='ltr'>{escape(r.expected_behavior)}</td></tr>")
        if r.parameters:
            h.append(f"<tr><th>{escape(t(lang, 'parameters'))}</th><td>" + " ".join(_id(f"{k}={v}") for k, v in sorted(r.parameters.items())) + "</td></tr>")
        h.append(f"<tr><th>{escape(t(lang, 'evidence_required'))}</th><td>{escape(', '.join(r.evidence_required))}</td></tr></table>")

    # Run details
    mp = manifest_preview
    rows = [("run_id", res.run_id), ("keptproof", __version__), ("commit", mp["kit"].get("commit")), ("clock", res.clock_kind),
            ("release_policy", mp["release_policy"]["ref"]), ("blocking", ", ".join(mp["release_policy"]["blocking"])),
            ("attempts", mp["release_policy"]["attempts"]), ("clock_tolerance_seconds", mp["release_policy"]["clock_tolerance_seconds"]),
            ("rubric", mp["rubric"]["ref"]), ("judge", f'{mp["judge"]["kind"]} · {mp["judge"]["version"]}'),
            ("event_rules", ", ".join(mp["event_rules"])), ("config_hash", mp["config"]["hash"])]
    rows += [(k, v) for k, v in sorted(mp["inputs"].items())]
    h.append(f"<h2>{escape(t(lang, 'run_details'))}</h2><table class='fixed'><colgroup><col style='width:30%'><col></colgroup>"
             f"<tr><th>{escape(t(lang, 'field'))}</th><th>{escape(t(lang, 'value'))}</th></tr>")
    h.extend(f"<tr><td>{_id(k)}</td><td>{_id(v, long=True)}</td></tr>" for k, v in rows)
    h.append("</table>")
    if res.suite.excluded:
        h.append(f"<h3>{escape(t(lang, 'not_run'))}</h3><ul>" + "".join(f"<li>{_id(e['id'])}</li>" for e in res.suite.excluded) + "</ul>")
    h.append(f"<p class='muted'>{escape(t(lang, 'verify_scope'))}</p>")
    h.append(f"<footer>{_fill(lang, 'footer', run=_id(res.run_id), hash=_id(results_hash, long=True))}</footer>")
    h.append("</main></body></html>")
    return "\n".join(h)


# ------------------------------------------------------------------ write


def write_outputs(res: RunResult, out_dir: Path, overwrite: bool = False, package: dict | None = None) -> int:
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"{out_dir} is not empty; choose a new folder or pass --overwrite")
    tmp = out_dir.with_name(f".{out_dir.name}.tmp-{res.run_id}")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    results = build_results(res, package)
    code = 0 if not results["decisions"] else overall_exit(results["decisions"])
    (tmp / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    results_hash = file_hash(tmp / "results.json")
    preview = build_manifest(res, code, {}, package)
    for lang in res.config.report_languages:
        (tmp / f"report.{lang}.html").write_text(render_html(res, results, preview, lang, results_hash), encoding="utf-8")
    digests = {p.name: file_hash(p) for p in sorted(tmp.iterdir())}
    manifest = build_manifest(res, code, digests, package)
    (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp.replace(out_dir)
    return code


def verify_run(run_dir: Path) -> list[str]:
    """Return problems; an empty list means every output matches its recorded digest."""
    run_dir = Path(run_dir)
    problems = []
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ["manifest.json is missing"]
    for name, digest in (manifest.get("digests") or {}).items():
        p = run_dir / name
        if not p.exists():
            problems.append(f"{name} is missing")
        elif file_hash(p) != digest:
            problems.append(f"{name} changed after the run")
    if not manifest.get("digests"):
        problems.append("manifest has no digests")
    extra = sorted(p.name for p in run_dir.iterdir() if p.name != "manifest.json" and p.name not in (manifest.get("digests") or {}))
    if extra:
        problems.append(f"files not produced by the run: {extra}")
    return problems
