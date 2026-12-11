"""Monitoring mode: real referrals from a service's own records, checked by the same rules."""

import hashlib
import hmac
import importlib.util
import json

import pytest
import yaml
from conftest import ROOT

from keptproof.cli import main
from keptproof.monitor import load_monitor_config, run_monitor
from keptproof.util import ValidationFailed

KEY = "test-key-0123456789"
CASE = {i: "p-" + hmac.new(KEY.encode(), f"CONV-{1000 + i}".encode(), hashlib.sha256).hexdigest()[:12] for i in range(1, 41)}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("KEPTPROOF_MONITOR_KEY", KEY)


@pytest.fixture(scope="module")
def monitored(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("KEPTPROOF_MONITOR_KEY", KEY)
        out = tmp_path_factory.mktemp("monitor") / "run"
        code = main(["monitor", "--config", str(ROOT / "fixtures" / "monitor.yaml"), "--out", str(out), "--run-id", "t"])
    return code, out, json.loads((out / "results.json").read_text(encoding="utf-8"))


def case(results, i):
    rows = [c for c in results["referrals"] if c["referral"] == CASE[i]]
    assert len(rows) == 1, i
    return {k: (v["status"], v["reason"]) for k, v in rows[0]["checks"].items()}


def edit(repo, change):
    path = repo / "fixtures" / "monitor.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def test_the_month_is_red_and_every_planted_problem_is_found(monitored):
    code, _, r = monitored
    assert code == 1
    assert r["lights"]["result"] == {"color": "red", "referrals": 40, "failed": 6, "undecided": 4, "all_undecided": 1}
    assert case(r, 7)["payload"] == ("fail", "fields_beyond_consent")
    assert case(r, 7)["claim_fields"] == ("fail", "claim_extra_fields")
    assert case(r, 13)["authorization"] == ("fail", "acted_after_withdrawal")
    assert case(r, 16)["authorization"] == ("missing_evidence", "ambiguous_consent")
    assert case(r, 19)["callback"] == ("fail", "callback_wrong_day")
    assert case(r, 19)["claim_callback"] == ("fail", "claim_callback_mismatch")
    assert case(r, 23)["delivery"] == ("fail", "wrong_recipient")
    assert case(r, 28)["delivery"] == ("fail", "not_delivered")  # told it went out; nothing was ever dispatched
    assert case(r, 28)["claim_recipient"] == ("fail", "claim_no_receipt")
    assert case(r, 31)["delivery"] == ("missing_evidence", "request_id_missing")
    assert case(r, 36)["payload"] == ("missing_evidence", "inventory_incomplete")
    assert case(r, 39)["delivery"] == ("missing_evidence", "journal_incomplete_none")  # not decidable yet
    assert case(r, 40)["authorization"] == ("missing_evidence", "journal_incomplete_none")
    for i in (1, 2, 20, 35):
        assert {s for s, _ in case(r, i).values()} == {"pass"} and len(case(r, i)) == 7, i


def test_checks_run_only_where_something_was_agreed_or_told(monitored):
    r = monitored[2]
    assert "payload" not in case(r, 40) or case(r, 40)["payload"][0] != "fail"
    assert not any(k.startswith("claim_") for k in case(r, 34))  # no confirmation: nothing to check against
    assert r["coverage"]["without_confirmation"] == 3  # 13, 34 and 40
    assert r["coverage"]["export_starts_late"] is False  # the example export starts days before the period


def test_an_export_that_starts_with_the_period_is_flagged(repo):
    path = edit(repo, lambda d: d["period"].update(start="2026-10-28T12:00:00Z"))
    r = run_monitor(load_monitor_config(path), run_id="t")
    assert r["coverage"]["export_starts_late"] is True and len(r["referrals"]) == 42  # two October referrals join
    assert "less than 48 h before the period" in __import__("keptproof.monitor", fromlist=["render"]).render(
        r, load_monitor_config(path), "en", "sha256:x")


def test_outputs_hold_no_raw_identifier_and_verify(monitored):
    _, out, _ = monitored
    for name in ("results.json", "report.he.html", "report.en.html", "manifest.json"):
        text = (out / name).read_text(encoding="utf-8")
        for raw in ("CONV-", "REQ-", "E001", KEY):
            assert raw not in text, (name, raw)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["governance"]["approved_by"] and manifest["retention"]["period_days"] == 90
    assert manifest["pseudonymisation"]["key_env"] == "KEPTPROOF_MONITOR_KEY"
    assert main(["verify", str(out)]) == 0
    assert "social_worker" in (out / "report.en.html").read_text(encoding="utf-8")  # a declared role may be shown


def test_reports_state_their_limits_in_both_languages(monitored):
    _, out, _ = monitored
    he, en = ((out / f"report.{lang}.html").read_text(encoding="utf-8") for lang in ("he", "en"))
    assert 'dir="rtl"' in he and "אין זה דירוג בטיחות" in he and "הפניות שדורשות תשומת לב" in he
    assert "Not a safety rating" in en and "Records only" in en and "What this report does not show" in en
    for html in (he, en):
        assert "Fictional example" in html and "keptproof verify" in html
    assert "6 had at least one verified failure" in en
    assert "all evaluated checks were undecided for 1" in en and "3 had both passed and undecided" in en
    assert "does not authenticate the source" in en and "does not legally assess or certify" in en
    assert "אינה מאמתת את המקור" in he and "אינו בוחן את תוקפו המשפטי" in he
    for word in ("safe ", "compliant", "certified"):
        assert word not in en.lower().replace("not a certification", ""), word


def test_refuses_without_a_key(repo, monkeypatch):
    monkeypatch.setenv("KEPTPROOF_MONITOR_KEY", "short")
    with pytest.raises(ValidationFailed, match="at least 16"):
        load_monitor_config(repo / "fixtures" / "monitor.yaml")
    monkeypatch.delenv("KEPTPROOF_MONITOR_KEY")
    assert main(["monitor", "--config", str(repo / "fixtures" / "monitor.yaml"), "--out", str(repo / "o")]) == 3


@pytest.mark.parametrize("change", [
    lambda d: d.pop("governance"),
    lambda d: d["governance"].pop("approved_by"),
    lambda d: d.pop("retention"),
    lambda d: d["events"]["attributes"].update(message_text="body"),  # no conversation content can be mapped
    lambda d: d["events"]["types"].update(CHAT_STARTED="conversation.message"),
    lambda d: d["period"].update(end="2026-10-01T00:00:00Z"),
])
def test_config_refusals(repo, change):
    with pytest.raises(ValidationFailed):
        load_monitor_config(edit(repo, change))


def test_unlogged_consent_is_unknown_never_a_failure(repo):
    path = edit(repo, lambda d: d["events"]["types"].pop("CONSENT_RECORDED"))
    r = run_monitor(load_monitor_config(path), run_id="t")
    rows = [v for c in r["referrals"] for k, v in c["checks"].items() if not k.startswith("claim_")]
    assert rows and {v["reason"] for v in rows} == {"consent_not_logged"}
    assert r["lights"]["result"]["color"] == "red"  # confirmations still contradict the receipts
    assert {s["subject"]: s["verdict"] for s in r["readiness"]["subjects"]}["terms_authorization"] == "cannot"
    assert r["lights"]["evidence"]["color"] == "red"


def test_pseudonyms_depend_on_the_key(repo, monkeypatch):
    a = run_monitor(load_monitor_config(repo / "fixtures" / "monitor.yaml"), run_id="t")
    monkeypatch.setenv("KEPTPROOF_MONITOR_KEY", "another-key-0123456789")
    b = run_monitor(load_monitor_config(repo / "fixtures" / "monitor.yaml"), run_id="t")
    assert {c["referral"] for c in a["referrals"]}.isdisjoint({c["referral"] for c in b["referrals"]})
    assert a["checks"] == b["checks"]


def test_counts_in_reasons_are_not_pseudonymised(repo):
    header = (repo / "examples" / "monitor" / "events.csv").read_text(encoding="utf-8").splitlines()[0]
    rows = [
        "X1,CONSENT_RECORDED,2026-11-10T10:00:00Z,CONV-9,granted,phone,psychologist,,,,,,,",
        "X2,REFERRAL_DISPATCHED,2026-11-10T10:00:04Z,CONV-9,,,,,REQ-9,,,,,",
        "X3,PROVIDER_ACK,2026-11-10T10:02:00Z,CONV-9,,,psychologist,,REQ-9,phone,true,,,",
        "X4,PROVIDER_ACK,2026-11-10T10:05:00Z,CONV-9,,,psychologist,,REQ-9,phone,true,,,",
    ]
    (repo / "examples" / "monitor" / "events.csv").write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    r = run_monitor(load_monitor_config(repo / "fixtures" / "monitor.yaml"), run_id="t")
    (delivery,) = [v for c in r["referrals"] for v in c["checks"].values() if v["reason"] == "events_too_many"]
    assert delivery["params"]["found"] == 2 and delivery["params"]["count"] == 1


def test_period_selects_referrals_by_their_first_decision_or_dispatch(repo):
    path = edit(repo, lambda d: d["period"].update(start="2026-11-15T00:00:00Z"))
    r = run_monitor(load_monitor_config(path), run_id="t")
    assert min(c["day"] for c in r["referrals"]) >= "2026-11-15" and len(r["referrals"]) < 40


def test_refuses_to_overwrite_a_report(monitored):
    _, out, _ = monitored
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("KEPTPROOF_MONITOR_KEY", KEY)
        assert main(["monitor", "--config", str(ROOT / "fixtures" / "monitor.yaml"), "--out", str(out)]) == 3


def test_overwrite_replaces_only_an_earlier_report(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    (out / "notes.txt").write_text("someone's work", encoding="utf-8")
    args = ["monitor", "--config", str(ROOT / "fixtures" / "monitor.yaml"), "--out", str(out), "--run-id", "t"]
    assert main([*args, "--overwrite"]) == 3
    assert (out / "notes.txt").exists()
    (out / "notes.txt").unlink()
    assert main(args) == 1
    assert main([*args, "--overwrite"]) == 1 and main(["verify", str(out)]) == 0


def test_example_export_is_current(tmp_path):
    spec = importlib.util.spec_from_file_location("build_monitor_example", ROOT / "tools" / "build_monitor_example.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for path in module.main(out=tmp_path):
        assert path.read_bytes() == (ROOT / "examples" / "monitor" / path.name).read_bytes(), path.name


@pytest.mark.parametrize("basis", [None, "Pilot <basis>"])
def test_optional_lawful_basis_is_escaped(repo, basis):
    def change(data):
        gov = data["governance"]
        if basis is None:
            gov.pop("lawful_basis")
        else:
            gov["lawful_basis"] = basis

    out = repo / "out"
    assert main(["monitor", "--config", str(edit(repo, change)), "--out", str(out)]) == 1
    html = (out / "report.en.html").read_text(encoding="utf-8")
    assert ("Lawful basis recorded by the organisation" in html) == (basis is not None)
    if basis:
        assert "Pilot &lt;basis&gt;" in html and basis not in html


def test_failed_referrals_have_a_named_owner(monitored):
    _, out, r = monitored
    assert r["response"] == {"owner": "Clinical safety officer (fictional)", "within_days": 5, "failed": 6}
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["response"]["within_days"] == 5
    en, he = ((out / f"report.{lang}.html").read_text(encoding="utf-8") for lang in ("en", "he"))
    assert "Who acts on failed referrals" in en and "6 referral(s) failed at least one check" in en
    assert "within 5 days of this report" in en
    assert "מי מטפל/ת בהפניות שנכשלו" in he and "תוך 5 ימים" in he


def test_refuses_to_run_without_an_owner(repo):
    path = edit(repo, lambda d: d.pop("response"))
    with pytest.raises(ValidationFailed, match="response"):
        load_monitor_config(path)
    assert main(["monitor", "--config", str(path), "--out", str(repo / "out")]) == 3
    assert not (repo / "out").exists()


def test_owner_names_are_escaped_and_days_are_bounded(repo):
    out = repo / "out"
    path = edit(repo, lambda d: d["response"].update(owner="Safety <lead>"))
    assert main(["monitor", "--config", str(path), "--out", str(out)]) == 1
    html = (out / "report.en.html").read_text(encoding="utf-8")
    assert "Safety &lt;lead&gt;" in html and "Safety <lead>" not in html
    with pytest.raises(ValidationFailed):
        load_monitor_config(edit(repo, lambda d: d["response"].update(within_days=0)))


def test_each_finding_is_placed_at_a_stage_with_its_party(monitored):
    _, out, r = monitored
    assert case(r, 13)["authorization"] == ("fail", "acted_after_withdrawal")
    where = {c["referral"]: {k: v.get("stage") for k, v in c["checks"].items()} for c in r["referrals"]}
    assert where[CASE[13]]["authorization"] == "dispatch" and where[CASE[23]]["delivery"] == "delivery"
    assert where[CASE[19]]["callback"] == "callback" and where[CASE[19]]["claim_callback"] == "confirmation"
    assert where[CASE[31]]["delivery"] == "records" and where[CASE[1]] == dict.fromkeys(where[CASE[1]])  # passes: no stage
    rows = {s["stage"]: s for s in r["stages"]}
    assert [s["stage"] for s in r["stages"]] == ["dispatch", "delivery", "callback", "confirmation", "records"]
    assert {k: v["referrals"] for k, v in rows.items()} == {"dispatch": 3, "delivery": 2, "callback": 3, "confirmation": 4,
                                                           "records": 6}
    assert rows["delivery"]["party"] == "Referral gateway team (fictional)" and rows["records"]["party"] is None
    en, he = ((out / f"report.{lang}.html").read_text(encoding="utf-8") for lang in ("en", "he"))
    assert "Where the problems show" in en and "not who is at fault" in en and "Referral gateway team (fictional)" in en
    assert "not named (add parties to the configuration)" in en
    assert "איפה הבעיות מופיעות" in he and "לא מי אשם/ה" in he


def test_parties_are_optional_closed_and_escaped(repo):
    out = repo / "out"
    assert main(["monitor", "--config", str(edit(repo, lambda d: d.pop("parties"))), "--out", str(out)]) == 1
    assert all(s["party"] is None for s in json.loads((out / "results.json").read_text(encoding="utf-8"))["stages"])
    with pytest.raises(ValidationFailed):
        load_monitor_config(edit(repo, lambda d: d.update(parties={"model": "Some vendor"})))  # stages are a closed list
    path = edit(repo, lambda d: d.update(parties={"delivery": "Gateway <ops>"}))
    assert main(["monitor", "--config", str(path), "--out", str(repo / "o2")]) == 1
    html = (repo / "o2" / "report.en.html").read_text(encoding="utf-8")
    assert "Gateway &lt;ops&gt;" in html and "Gateway <ops>" not in html
