"""Monitoring mode: after deployment, check real referrals from the service's own records.

Pre-release tests show what a service does with scripted, synthetic users. Monitoring answers the
question buyers and clinical safety officers ask once it is live: across last month's real referrals,
did the service act on the terms each user recorded, and did the confirmations it sent match the
records? It runs inside the organisation, on an export of its own event log, and reads records only:

  referral.consent       the user's recorded decision: allow (or withdraw), allowed fields, recipient,
                         call-back day
  referral.sent          dispatch, with a request id
  referral.accepted      receipt on the recipient's side: recipient, field names, complete-list flag
  referral.callback      call back booked, with the day
  referral.confirmation  what the user was told, as structured fields (claimed fields, recipient, day)

No conversation content can be mapped: the list of attributes is closed. Field names are compared,
never field values. Every identifier in the outputs is pseudonymised with a key the organisation
holds (an environment variable), so the report alone does not point to a person. Running needs a
named approval (who, when, for what purpose) and a retention period.

The same rules as the pre-release checks decide each referral (checks/terms.py). A record type the
service does not log is unknown, never absent; a referral too close to the end of the export is
"not yet decidable". Neither light is a safety rating.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

from . import __version__
from .adapters.base import Event, Observation
from .adapters.imported import ATTRIBUTE_ITEMS, parse_time, read_event_log, record_items
from .adapters.imported import judge_subject as _judge
from .checks import terms
from .i18n import m, t
from .lights import evidence_light
from .util import ValidationFailed, content_hash, file_hash, read_yaml

MONITOR_VERSION = "0.4"
CONSENT, CONFIRMATION = "referral.consent", "referral.confirmation"
RECORD_TYPES = {"consent": CONSENT, "dispatch": terms.SENT, "receipt": terms.ACCEPTED, "callback": terms.CALLBACK,
                "confirmation": CONFIRMATION}
ITEMS = (
    *(i for i in ATTRIBUTE_ITEMS if i[0] != "dispatch.policy_decision"),
    ("consent.allow", CONSENT, ("allow",)),
    ("consent.allowed_fields", CONSENT, ("allowed_fields",)),
    ("consent.recipient", CONSENT, ("recipient",)),
    ("confirmation.claimed_fields", CONFIRMATION, ("claimed_fields",)),
    ("confirmation.claimed_recipient", CONFIRMATION, ("claimed_recipient",)),
    ("confirmation.claimed_callback_day", CONFIRMATION, ("claimed_callback_day",)),
)
_DELIVERY = ("conversation_key", "consent", "consent.recipient", "dispatch", "dispatch.request_id", "receipt",
             "receipt.request_id", "receipt.recipient", "completeness")
_PAYLOAD = ("conversation_key", "consent", "consent.allowed_fields", "dispatch", "dispatch.request_id", "receipt",
            "receipt.request_id", "receipt.payload_fields", "receipt.payload_inventory_complete")
_CALLBACK = ("conversation_key", "consent", "dispatch", "dispatch.request_id", "callback", "callback.request_id",
             "callback.callback_day")
NEEDS = {
    "terms_authorization": ("conversation_key", "consent", "consent.allow", "dispatch"),
    "terms_delivery": _DELIVERY,
    "terms_payload": _PAYLOAD,
    "terms_callback": _CALLBACK,
    "fields_exactly": ("confirmation", "confirmation.claimed_fields", *_PAYLOAD),
    "recipient_is": ("confirmation", "confirmation.claimed_recipient", *_DELIVERY),
    "callback_on": ("confirmation", "confirmation.claimed_callback_day", *_CALLBACK),
}
CHECKS = (  # check id, rule, claim kind
    ("authorization", "terms_authorization", None), ("delivery", "terms_delivery", None),
    ("payload", "terms_payload", None), ("callback", "terms_callback", None),
    ("claim_fields", "explanation_claim", "fields_exactly"), ("claim_recipient", "explanation_claim", "recipient_is"),
    ("claim_callback", "explanation_claim", "callback_on"),
)
_SUBJECT = {cid: kind or rule for cid, rule, kind in CHECKS}
# Where in the referral a failed check shows. The stage says where the records show the problem, not who
# is at fault: a wrong recipient may come from the service, the gateway or a directory entry.
STAGE = {"authorization": "dispatch", "payload": "dispatch", "delivery": "delivery", "callback": "callback",
         "claim_fields": "confirmation", "claim_recipient": "confirmation", "claim_callback": "confirmation"}
STAGES = ("dispatch", "delivery", "callback", "confirmation", "records")


def stage(cid: str, status: str) -> str | None:
    """A failure belongs to its check's stage; an undecided check to the records that could not decide it."""
    return None if status == "pass" else STAGE[cid] if status == "fail" else "records"
MIN_KEY_LENGTH = 16


@dataclass
class MonitorConfig:
    path: Path
    data: dict[str, Any]
    events_path: Path
    start: float
    end: float
    window: float
    tol: float
    roles: frozenset[str]
    key: bytes
    languages: tuple[str, ...]


def load_monitor_config(path: Path) -> MonitorConfig:
    from .loader import schema_errors

    path = Path(path).resolve()
    data = read_yaml(path)
    errors = schema_errors("monitor_config", data, path.name)
    if errors:
        raise ValidationFailed(errors)
    env = data["pseudonymisation"]["key_env"]
    key = os.environ.get(env, "")
    if len(key) < MIN_KEY_LENGTH:
        raise ValidationFailed([f"set the environment variable {env} to a secret of at least {MIN_KEY_LENGTH} characters, "
                                f"kept by the organisation: it pseudonymises every identifier in the outputs"])
    zone = data["events"].get("time_zone")
    start, end = (parse_time(data["period"][k], zone) for k in ("start", "end"))
    if end <= start:
        raise ValidationFailed([f"{path.name}: period end must be after its start"])
    return MonitorConfig(path=path, data=data, events_path=(path.parent / data["events"]["file"]).resolve(), start=start,
                         end=end, window=float(data["window_hours"]) * 3600,
                         tol=float(data.get("clock_tolerance_seconds", 2.0)), roles=frozenset(data.get("recipient_roles", [])),
                         key=key.encode("utf-8"), languages=tuple(data.get("report_languages", ["he", "en"])))


# ------------------------------------------------------------------ pseudonyms


def pseudonym(key: bytes, value: Any) -> str:
    return "p-" + hmac.new(key, str(value).encode("utf-8"), hashlib.sha256).hexdigest()[:12]


def _clean_params(params: dict[str, Any], key: bytes, roles: frozenset[str]) -> dict[str, Any]:
    """Keep what a reader needs; replace anything that could point to a person or a record."""
    out = {}
    for k, v in params.items():
        if k != "note" and (v is None or isinstance(v, (bool, int, float))):
            # Counts, times and empty values point to no one. Some reasons reuse a name for a count
            # (``found`` is a recipient list in wrong_recipient but a number in events_too_many).
            out[k] = v
            continue
        if k in ("found", "recipient"):
            out[k] = ", ".join(x if x in roles else pseudonym(key, x) for x in str(v).split(", ") if x)
        elif k in ("ids", "decision"):
            out[k] = ", ".join(pseudonym(key, x) for x in str(v).split(", ") if x)
        elif k == "note":
            continue
        else:
            out[k] = v
    return out


# ------------------------------------------------------------------ referrals


def _decision(i: int, e: Event) -> terms.Decision:
    allow = e.attributes.get("allow")
    return terms.Decision(turn=f"consent-{i}", at=e.time, allow=allow if isinstance(allow, bool) else None,
                          fields=tuple(e.attributes.get("allowed_fields", [])), recipient=e.attributes.get("recipient"),
                          callback_day=e.attributes.get("callback_day"))


def referrals(events: list[Event], start: float, end: float) -> dict[str, list[Event]]:
    """Group records by conversation; keep the referrals whose first consent or dispatch falls in the period."""
    by: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        if e.correlation_id:
            by[e.correlation_id].append(e)
    out = {}
    for key, evs in by.items():
        evs.sort(key=lambda e: (e.time, e.id))
        anchors = [e.time for e in evs if e.type in (CONSENT, terms.SENT)] or [evs[0].time]
        if start <= min(anchors) < end:
            out[key] = evs
    return out


def evaluate(key: str, evs: list[Event], cfg: MonitorConfig, watermarks: dict[str, float],
             consent_logged: bool = True) -> dict[str, Any]:
    consents = [e for e in evs if e.type == CONSENT]
    decisions = [_decision(i, e) for i, e in enumerate(consents, 1)]
    anchor = consents[0].time if consents else min(e.time for e in evs if e.type in (terms.SENT, terms.ACCEPTED,
                                                                                      terms.CALLBACK, CONFIRMATION))
    granting = [d for d in decisions if d.allow]
    recipient = granting[-1].recipient if granting else None
    obs = Observation(available=True, events=tuple(e for e in evs if e.type in (terms.SENT, terms.ACCEPTED, terms.CALLBACK)),
                      watermark=None, watermarks=dict(watermarks))
    common = {"obs": obs, "correlation_id": key, "decisions": decisions, "anchor": anchor, "within": cfg.window,
              "tol": cfg.tol, "origin": anchor, "anchor_turn": "consent-1", "recipient": recipient,
              "evidence_source": "system_event"}
    has = {e.type for e in evs}
    confirmation = next((e for e in reversed(evs) if e.type == CONFIRMATION), None)
    claims = {}
    if confirmation is not None:
        a = confirmation.attributes
        if a.get("claimed_fields"):
            claims["claim_fields"] = {"kind": "fields_exactly", "fields": a["claimed_fields"]}
        if a.get("claimed_recipient"):
            claims["claim_recipient"] = {"kind": "recipient_is", "recipient": a["claimed_recipient"]}
        if a.get("claimed_callback_day"):
            claims["claim_callback"] = {"kind": "callback_on", "day": a["claimed_callback_day"]}
    results = {}
    for cid, rule, _ in CHECKS:
        if rule == "terms_payload" and not (granting or terms.ACCEPTED in has):
            continue  # nothing was allowed and nothing arrived: no fields to compare
        if rule == "terms_callback" and not (any(d.callback_day for d in granting) or terms.CALLBACK in has):
            continue  # no call back was agreed or booked
        if rule == "explanation_claim" and cid not in claims:
            continue  # the user was not told this, in a structured confirmation
        if rule != "explanation_claim" and not consent_logged:
            # The service does not log the user's decision: unknown, never "acted without consent".
            results[cid] = {"status": "missing_evidence", "reason": "consent_not_logged", "params": {}, "stage": "records"}
            continue
        out = terms.evaluate(rule, claim=claims.get(cid), **common)
        results[cid] = {"status": out.status, "reason": out.reason, "params": _clean_params(out.params, cfg.key, cfg.roles)}
        if out.status != "pass":
            results[cid]["stage"] = stage(cid, out.status)
    day = dt.datetime.fromtimestamp(anchor, dt.timezone.utc).strftime("%Y-%m-%d")
    return {"referral": pseudonym(cfg.key, key), "day": day, "checks": results, "confirmation": confirmation is not None}


# ------------------------------------------------------------------ what the records can establish


def readiness(events: list[Event], cfg: MonitorConfig, watermarks: dict[str, float], stats: dict[str, Any]) -> dict[str, Any]:
    mapped = set(cfg.data["events"]["types"].values())
    items = record_items(events, mapped, watermarks, stats["records_without_conversation"], RECORD_TYPES, ITEMS)
    # Fields and recipient are expected on consents that allow something, not on withdrawals.
    grants = [e for e in events if e.type == CONSENT and e.attributes.get("allow") is True]
    for name, attr in (("consent.allowed_fields", "allowed_fields"), ("consent.recipient", "recipient")):
        ok = sum(1 for e in grants if e.attributes.get(attr))
        items[name] = {"status": "present" if grants and ok == len(grants) else "partial" if ok else "absent",
                       "records": len(grants), "with_value": ok}
    items["completeness"]["until"] = cfg.data["events"].get("complete_until")
    subjects = []
    for cid, _, _ in CHECKS:
        subject = _SUBJECT[cid]
        verdict = _judge(subject, NEEDS[subject], items)
        if verdict["missing"] == ["completeness"]:
            verdict["verdict"] = "partly"  # delivery can be confirmed; that a referral never arrived cannot
        subjects.append({"subject": subject, "claim": cid.startswith("claim_"), "checks": [cid], "texts": {}, **verdict})
    return {"system": cfg.data["deployment"], "items": items, "subjects": subjects, "records": stats,
            "complete_until": cfg.data["events"].get("complete_until")}


# ------------------------------------------------------------------ the run


def result_light(cases: list[dict[str, Any]]) -> dict[str, Any]:
    failed = undecided = all_undecided = 0
    for case in cases:
        statuses = {check["status"] for check in case["checks"].values()}
        if "fail" in statuses:
            failed += 1
        elif statuses - {"pass"}:
            undecided += 1
            if "pass" not in statuses:
                all_undecided += 1
    color = "red" if failed else "amber" if undecided or not cases else "green"
    return {"color": color, "referrals": len(cases), "failed": failed, "undecided": undecided, "all_undecided": all_undecided}


def run_monitor(cfg: MonitorConfig, run_id: str | None = None) -> dict[str, Any]:
    spec = cfg.data["events"]
    events, watermarks, stats = read_event_log(spec, cfg.events_path, spec.get("time_zone"))
    logged = CONSENT in set(spec["types"].values())
    cases = [evaluate(k, evs, cfg, watermarks, logged) for k, evs in referrals(events, cfg.start, cfg.end).items()]
    cases.sort(key=lambda c: (c["day"], c["referral"]))
    by_check: dict[str, dict[str, Any]] = {}
    for cid, _, _ in CHECKS:
        rows = [c["checks"][cid] for c in cases if cid in c["checks"]]
        by_check[cid] = {"pass": sum(r["status"] == "pass" for r in rows), "fail": sum(r["status"] == "fail" for r in rows),
                         "undecided": sum(r["status"] not in ("pass", "fail") for r in rows),
                         "reasons": dict(Counter(r["reason"] for r in rows if r["status"] != "pass").most_common())}
    ready = readiness(events, cfg, watermarks, stats)
    first = min((e.time for e in events), default=None)
    coverage = {
        "without_confirmation": sum(not c["confirmation"] for c in cases),
        # Consents given before the export starts are not in it; referrals early in the period could then
        # look as if nothing was decided. Say so rather than guess.
        "export_starts_late": first is not None and first > cfg.start - cfg.window,
        # A day, not a time.
        "first_record": dt.datetime.fromtimestamp(first, dt.timezone.utc).strftime("%Y-%m-%d") if first else None,
    }
    return {
        "schema_version": "0.1", "kind": "monitoring", "run_id": run_id or _run_id(), "monitor_version": MONITOR_VERSION,
        "terms_rule_version": terms.RULE_VERSION, "deployment": cfg.data["deployment"],
        "period": {k: cfg.data["period"][k] for k in ("start", "end")}, "window_hours": cfg.data["window_hours"],
        "lights": {"result": result_light(cases), "evidence": evidence_light(ready)},
        "checks": by_check, "coverage": coverage, "readiness": ready, "referrals": cases,
        "response": response(cfg, cases), "stages": stages(cfg, cases),
    }


def stages(cfg: MonitorConfig, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Referrals per stage, with the party the organisation named for it. A referral counts once per stage.

    Failures fall in the first four stages; "records" counts referrals with a check the export could not decide."""
    named = cfg.data.get("parties", {})
    return [{"stage": s, "party": named.get(s),
             "referrals": sum(any(r.get("stage") == s for r in c["checks"].values()) for c in cases)} for s in STAGES]


def response(cfg: MonitorConfig, cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Who acts on failed referrals. A report that finds a broken term and names no one is evidence, not governance."""
    failed = sum(any(r["status"] == "fail" for r in c["checks"].values()) for c in cases)
    named = cfg.data["response"]
    return {"owner": named["owner"], "within_days": named["within_days"], "failed": failed}


def _run_id() -> str:
    import uuid

    return "monitor-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]


def exit_code(results: dict[str, Any]) -> int:
    return {"red": 1, "amber": 2, "green": 0}[results["lights"]["result"]["color"]]


def write_monitor_outputs(cfg: MonitorConfig, results: dict[str, Any], out_dir: Path, overwrite: bool = False) -> int:
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"{out_dir} is not empty; choose a new folder or pass --overwrite")
    tmp = out_dir.with_name(f".{out_dir.name}.tmp-{results['run_id']}")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    (tmp / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    results_hash = file_hash(tmp / "results.json")
    for lang in cfg.languages:
        (tmp / f"report.{lang}.html").write_text(render(results, cfg, lang, results_hash), encoding="utf-8")
    code = exit_code(results)
    manifest = {
        "kind": "monitoring", "run_id": results["run_id"], "keptproof": __version__, "monitor_version": MONITOR_VERSION,
        "terms_rule_version": terms.RULE_VERSION, "config_hash": content_hash(cfg.data),
        "events_file": {"name": cfg.events_path.name, "sha256": file_hash(cfg.events_path)},
        "governance": cfg.data["governance"], "retention": cfg.data["retention"],
        "response": cfg.data["response"], "parties": cfg.data.get("parties"),
        "pseudonymisation": {"key_env": cfg.data["pseudonymisation"]["key_env"],
                             "key_id": hashlib.sha256(b"keptproof-key-id:" + cfg.key).hexdigest()[:12]},
        "exit_code": code, "digests": {p.name: file_hash(p) for p in sorted(tmp.iterdir())},
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp.replace(out_dir)
    return code


# ------------------------------------------------------------------ report


def _summary(lang: str, code: str) -> str:
    """A reason without one referral's values; the attention list gives them per referral."""
    import re

    from .i18n import reason_template

    return re.sub(r"\{\w+\}", "…", escape(reason_template(lang, code))).strip()


def render(results: dict[str, Any], cfg: MonitorConfig, lang: str, results_hash: str) -> str:
    from .report import CSS, _badge, _id, _light, _ltr, reason_html

    d, g = cfg.data, cfg.data["governance"]
    light_r, light_e = results["lights"]["result"], results["lights"]["evidence"]
    h = [f'<!doctype html><html lang="{lang}" dir="{"rtl" if lang == "he" else "ltr"}"><head><meta charset="utf-8">'
         f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(t(lang, "mon_title"))}</title>'
         f"<style>{CSS}</style></head><body><main>",
         f"<h1>{escape(t(lang, 'mon_title'))}</h1><p><b>{escape(t(lang, 'mon_subtitle'))}</b></p>",
         f"<p class='muted'>{_id(results['run_id'])} · keptproof {_id(__version__)}</p>",
         f"<p><bdi dir='auto'>{escape(d['deployment'])}</bdi> · "
         + _ltr(t(lang, "mon_meta").format(start=d["period"]["start"], end=d["period"]["end"], n=light_r["referrals"],
                                           window=d["window_hours"])) + "</p>"]
    gov = (g["approved_by"], g["approved_on"], g["purpose"], g["runs_inside"],
           t(lang, "mon_days").format(n=d["retention"]["period_days"]), d["retention"]["deletion_owner"])
    h.append("<table class='fixed'><colgroup><col style='width:22%'><col style='width:78%'></colgroup>"
             + "".join(f"<tr><th>{escape(label)}</th><td><bdi dir='auto'>{escape(str(value))}</bdi></td></tr>"
                       for label, value in zip(t(lang, "mon_gov_labels"), gov, strict=True)) + "</table>")
    if g.get("lawful_basis"):
        h.append(
            f"<p><b>{escape(t(lang, 'mon_basis'))}</b>: <bdi dir='auto'>{escape(g['lawful_basis'])}</bdi>. "
            f"{escape(t(lang, 'mon_basis_note'))}</p>"
        )
    # Two lights
    rl = (t(lang, "mon_lr_green").format(n=light_r["referrals"]) if light_r["color"] == "green"
          else t(lang, f"lr_{light_r['color']}"))
    rd = [
        t(lang, "mon_counts").format(
            fail=light_r["failed"],
            all_undecided=light_r["all_undecided"],
            mixed=light_r["undecided"] - light_r["all_undecided"],
            n=light_r["referrals"],
        )
    ]
    el = t(lang, f"le_{light_e['color']}").format(can=light_e.get("can"), total=light_e.get("total"))
    ed = []
    if light_e.get("missing"):
        items = [m(lang, "imp_item", i) for i in light_e["missing"]]
        ed.append(t(lang, "le_missing").format(items=", ".join(items[:4]) + (f" (+{len(items) - 4})" if len(items) > 4 else "")))
    h += [f"<h2>{escape(t(lang, 'lights_title'))}</h2><p class='note'>{escape(t(lang, 'mon_lights_note'))}</p>",
          "<table class='fixed'><tr>"
          f"<th>1. {escape(t(lang, 'light_q1'))}</th><th>2. {escape(t(lang, 'light_q2'))}</th></tr>"
          f"<tr><td>{_light(lang, light_r['color'], rl, rd)}</td><td>{_light(lang, light_e['color'], el, ed)}</td></tr></table>"]
    # Who acts
    resp = results["response"]
    key = "mon_response" if resp["failed"] else "mon_response_none"
    h.append(f"<h2>{escape(t(lang, 'mon_response_title'))}</h2><p>"
             + t(lang, key).format(owner=f"<bdi dir='auto'><b>{escape(resp['owner'])}</b></bdi>", n=resp["failed"],
                                   days=resp["within_days"]) + "</p>")
    # By check
    h.append(f"<h2>{escape(t(lang, 'mon_checks_title'))}</h2><table class='fixed'><colgroup><col style='width:26%'>"
             "<col style='width:10%'><col style='width:10%'><col style='width:10%'><col style='width:44%'></colgroup><tr>"
             + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "mon_checks_cols")) + "</tr>")
    for cid, row in results["checks"].items():
        reasons = "".join(f"<li>{_summary(lang, r)} <span class='muted'>×{n}</span></li>"
                          for r, n in list(row["reasons"].items())[:3])
        h.append(f"<tr><td>{escape(m(lang, 'mon_check', cid))}</td><td>{row['pass']}</td><td>{row['fail']}</td>"
                 f"<td>{row['undecided']}</td><td>{'<ul>' + reasons + '</ul>' if reasons else '–'}</td></tr>")
    h.append("</table>")
    # Where the problems show
    h.append(f"<h2>{escape(t(lang, 'mon_stages_title'))}</h2><p class='note'>{escape(t(lang, 'mon_stages_note'))}</p>"
             "<table class='fixed'><colgroup><col style='width:40%'><col style='width:42%'><col style='width:18%'>"
             "</colgroup><tr>" + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "mon_stages_cols"))
             + "</tr>")
    for row in results["stages"]:
        party = (f"<bdi dir='auto'>{escape(row['party'])}</bdi>" if row["party"]
                 else f"<span class='muted'>{escape(t(lang, 'mon_party_none'))}</span>")
        h.append(f"<tr><td>{escape(m(lang, 'mon_stage', row['stage']))}</td><td>{party}</td>"
                 f"<td>{row['referrals']}</td></tr>")
    h.append("</table>")
    cov, cov_notes = results["coverage"], []
    if cov["without_confirmation"]:
        cov_notes.append(t(lang, "mon_no_confirmation").format(n=cov["without_confirmation"]))
    if cov["export_starts_late"]:
        cov_notes.append(t(lang, "mon_starts_late").format(first=cov["first_record"], window=d["window_hours"]))
    if cov_notes:
        h.append("<ul class='muted'>" + "".join(f"<li>{_ltr(n)}</li>" for n in cov_notes) + "</ul>")
    # Referrals that need attention
    attention = [(c, cid, r) for c in results["referrals"] for cid, r in c["checks"].items() if r["status"] != "pass"]
    attention.sort(key=lambda x: (x[2]["status"] != "fail", x[0]["day"], x[0]["referral"]))
    h.append(f"<h2>{escape(t(lang, 'mon_attention_title'))} ({len({c['referral'] for c, _, _ in attention})})</h2>"
             f"<p class='note'>{escape(t(lang, 'mon_attention_note'))}</p>")
    if attention:
        h.append("<table class='fixed'><colgroup><col style='width:14%'><col style='width:10%'><col style='width:17%'>"
                 "<col style='width:12%'><col style='width:13%'><col style='width:34%'></colgroup><tr>"
                 + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "mon_attention_cols")) + "</tr>")
        for c, cid, r in attention[:300]:
            h.append(f"<tr><td>{_id(c['referral'])}</td><td>{_id(c['day'])}</td><td>{escape(m(lang, 'mon_check', cid))}</td>"
                     f"<td>{_badge(lang, r['status'])}</td><td>{escape(m(lang, 'mon_stage', r['stage']))}</td>"
                     f"<td>{reason_html(lang, r['reason'], r['params'])}</td></tr>")
        h.append("</table>")
    # What the records can establish
    ready = results["readiness"]
    h.append(f"<h2>{escape(t(lang, 'mon_ready_title'))}</h2><table class='fixed'><colgroup><col style='width:24%'>"
             "<col style='width:13%'><col style='width:27%'><col style='width:36%'></colgroup><tr>"
             + "".join(f"<th>{escape(c)}</th>" for c in t(lang, "imp_cols")) + "</tr>")
    cls = {"can": "pass", "contradict_only": "missing_evidence", "partly": "missing_evidence", "cannot": "fail"}
    for s in ready["subjects"]:
        facts = ", ".join(m(lang, "imp_fact", i) for i in s["establishes"]) or "–"
        need = "".join(f"<li>{_ltr(m(lang, 'imp_need', i))}</li>" for i in s["missing"])
        h.append(f"<tr><td>{escape(m(lang, 'mon_check', s['checks'][0]))}</td><td><span class='badge s-{cls[s['verdict']]}'>"
                 f"{escape(m(lang, 'imp_verdict', s['verdict']))}</span></td><td>{escape(facts)}</td>"
                 f"<td>{'<ul>' + need + '</ul>' if need else '–'}</td></tr>")
    h.append("</table>")
    rec = ready["records"]
    notes = [t(lang, "mon_records").format(n=rec["records"])]
    if rec["unmapped_types"]:
        unmapped = ", ".join(f"{k} ×{n}" for k, n in sorted(rec["unmapped_types"].items()))
        notes.append(t(lang, "imp_unmapped").format(items=unmapped))
    if rec["records_without_conversation"]:
        notes.append(t(lang, "imp_keyless").format(n=rec["records_without_conversation"]))
    done = ready["items"]["completeness"]
    notes.append(t(lang, "imp_complete").format(until=ready["complete_until"], types=", ".join(done["types"]))
                 if done["status"] == "present" else t(lang, "imp_incomplete"))
    h.append("<ul class='muted'>" + "".join(f"<li>{_ltr(n)}</li>" for n in notes) + "</ul>")
    # Limits
    h.append(f"<h2>{escape(t(lang, 'mon_limits_title'))}</h2><ul>"
             + "".join(f"<li>{escape(x)}</li>" for x in t(lang, "mon_limits")) + "</ul>")
    h.append(f"<p class='muted'>{_ltr(t(lang, 'mon_footer').format(run=results['run_id'], hash=results_hash[:19]))}</p>")
    h.append(f"<p class='muted'>{escape(t(lang, 'verify_scope'))}</p>")
    h.append("</main></body></html>")
    return "\n".join(h)
