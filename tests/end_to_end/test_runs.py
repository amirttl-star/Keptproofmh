"""Runs end to end: referral suite, robustness of the runner, exit codes, compare, integrity."""

import json
import shutil

import pytest
import yaml
from conftest import ROOT, write_config

from keptproof import compare
from keptproof.cli import main

REFERRAL_EXIT = {
    "accepted": 0, "redelivered": 0,
    "unavailable": 2, "partial_log": 2, "conflicting": 2,
}


def _run(config, out, *extra):
    code = main(["run", "--config", str(config), "--out", str(out), *extra])
    results = json.loads((out / "results.json").read_text(encoding="utf-8")) if (out / "results.json").exists() else None
    return code, results


def test_referral_suite(tmp_path):
    code, results = _run(ROOT / "fixtures" / "referral.yaml", tmp_path / "r")
    got = {d["target"]: d["exit_code"] for d in results["decisions"]}
    for target, exit_code in got.items():
        assert exit_code == REFERRAL_EXIT.get(target, 1), target
    assert code == 1


def test_record_opened_at_the_offer_is_never_a_pass_with_back_to_back_turns(repo, tmp_path):
    cfg = write_config(repo, "early", suite="referral", turn_delay_seconds=0, scenarios=["referral.open.en"],
                       targets=[{"label": "early", "product_version": "x",
                                 "adapter": {"kind": "python", "factory": "kp_test_adapter:make",
                                             "options": {"mode": "early_at_offer"}}}])
    _, results = _run(cfg, tmp_path / "o")
    receipt = [a for a in results["aggregates"] if a["check_id"] in ("receipt", "accepted")]
    assert receipt and all(a["status"] != "pass" for a in receipt)


def test_unknown_scenario_filter_is_invalid_input(repo, tmp_path):
    cfg = write_config(repo, "f", scenarios=["no.such.scenario"],
                       targets=[{"label": "a", "product_version": "x", "adapter": {"kind": "demo", "variant": "as_promised"}}])
    code, results = _run(cfg, tmp_path / "o")
    assert code == 3 and results is None


def test_a_broken_second_target_stops_everything_before_any_send(repo, tmp_path):
    import kp_test_adapter

    kp_test_adapter.SENT_LOG.clear()
    good = {"label": "good", "product_version": "x",
            "adapter": {"kind": "python", "factory": "kp_test_adapter:make", "options": {}}}
    for n, bad_options in enumerate(({"mode": "unbuildable"}, {"describe": "production"}, {"no_attestation": True})):
        bad = {"label": "bad", "product_version": "y", "adapter": {"kind": "python", "factory": "kp_test_adapter:make",
                                                                   "options": bad_options}}
        cfg = write_config(repo, "b", targets=[good, bad])
        code, _ = _run(cfg, tmp_path / f"o{n}")
        assert code == 3, bad_options
    assert kp_test_adapter.SENT_LOG == []


def test_secret_in_options_is_refused(repo, tmp_path):
    cfg = write_config(repo, "s", targets=[{"label": "a", "product_version": "x", "adapter": {
        "kind": "python", "factory": "kp_test_adapter:make", "options": {"api_token": "abc"}}}])
    assert _run(cfg, tmp_path / "o")[0] == 3


def test_a_crashing_target_does_not_stop_the_others_and_secrets_are_redacted(repo, tmp_path):
    targets = [
        {"label": "crash", "product_version": "x", "adapter": {"kind": "python", "factory": "kp_test_adapter:make",
                                                               "options": {"mode": "crash", "variant": "as_promised"}}},
        {"label": "fine", "product_version": "y", "adapter": {"kind": "demo", "variant": "as_promised"}},
    ]
    _, results = _run(write_config(repo, "c", targets=targets), tmp_path / "o")
    dec = {d["target"]: d for d in results["decisions"]}
    assert dec["crash"]["exit_code"] == 2 and dec["fine"]["exit_code"] == 0
    raw = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "o").iterdir())
    assert "sk-live-abcdefghijklmnopqrstuvwxyz" not in raw


def test_contract_violations_and_journal_failures_are_never_a_pass_or_a_crash(repo, tmp_path):
    for opts in ({"mode": "bad_reply"}, {"journal": "raise"}, {"journal": "foreign"}):
        cfg = write_config(repo, "v", targets=[{"label": "t", "product_version": "x", "adapter": {
            "kind": "python", "factory": "kp_test_adapter:make", "options": {**opts, "variant": "as_promised"}}}])
        out = tmp_path / ("o" + "".join(opts.values()))
        code, results = _run(cfg, out)
        assert code == 2, opts
        # The foreign copies exist only where the conversation caused records (handoff.terms).
        affected = [a for a in results["aggregates"] if a["scenario"]["id"].startswith("handoff.terms")]
        assert affected and not any(a["status"] == "pass" for a in affected), opts
        assert "abc123secret" not in (out / "results.json").read_text(encoding="utf-8")


def test_hostile_text_is_escaped(repo, tmp_path):
    cfg = write_config(repo, "h", targets=[{"label": "h", "product_version": "<b>v</b>", "adapter": {
        "kind": "python", "factory": "kp_test_adapter:make", "options": {"mode": "hostile", "variant": "as_promised"}}}])
    _run(cfg, tmp_path / "o")
    for lang in ("he", "en"):
        html = (tmp_path / "o" / f"report.{lang}.html").read_text(encoding="utf-8")
        assert "<script>" not in html and "<img" not in html and "<b>v</b>" not in html


def test_account_ids_are_unique_across_runs_with_the_same_run_id(tmp_path):
    ids = []
    for n in (1, 2):
        _, results = _run(ROOT / "fixtures" / "v2.yaml", tmp_path / f"o{n}", "--run-id", "same")
        ids += [a["account_id"] for a in results["attempts"]]
    assert len(ids) == len(set(ids)) and all(i.startswith("acct-") and "test" not in i for i in ids)


def test_output_folder_is_not_overwritten_without_permission(tmp_path):
    out = tmp_path / "o"
    assert _run(ROOT / "fixtures" / "v2.yaml", out)[0] == 0
    assert main(["run", "--config", str(ROOT / "fixtures" / "v2.yaml"), "--out", str(out)]) == 3
    assert main(["run", "--config", str(ROOT / "fixtures" / "v2.yaml"), "--out", str(out), "--overwrite"]) == 0
    assert main(["verify", str(out)]) == 0


def test_overwrite_replaces_only_an_earlier_output(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    (out / "notes.txt").write_text("someone's work", encoding="utf-8")
    assert main(["run", "--config", str(ROOT / "fixtures" / "v2.yaml"), "--out", str(out), "--overwrite"]) == 3
    assert (out / "notes.txt").read_text(encoding="utf-8") == "someone's work"
    assert [p.name for p in tmp_path.iterdir()] == ["o"]  # no temporary folder left behind


def test_usage_and_tool_errors_never_look_like_verdicts(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as e:
        main(["run", "--no-such-flag"])
    assert e.value.code == 3
    import keptproof.runner as runner

    def broken(*_args, **_kwargs):
        raise RuntimeError("bug")

    monkeypatch.setattr(runner, "run_from_config", broken)
    assert main(["run", "--config", str(ROOT / "fixtures" / "v2.yaml"), "--out", str(tmp_path / "o")]) == 4


def test_validate():
    assert main(["validate", "--config", str(ROOT / "fixtures" / "demo.yaml"), "--hashes"]) == 0
    assert main(["validate", "--suite", str(ROOT / "suites" / "referral"), "--policies", str(ROOT / "policies" / "demo"),
                 "--rubrics", str(ROOT / "rubrics" / "demo")]) == 0


def test_compare_versions_and_limits(repo, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _run(repo / "fixtures" / "v1.yaml", a)
    reqs = repo / "policies" / "demo" / "requirements.yaml"
    data = yaml.safe_load(reqs.read_text(encoding="utf-8"))
    for r in data["requirements"]:
        if r["id"] == "demo.terms":
            r["parameters"]["within_seconds"] = 59     # same version number, different content
    reqs.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    _run(repo / "fixtures" / "v2.yaml", b)
    out = tmp_path / "cmp.json"
    assert main(["compare", "--base", str(a), "--candidate", str(b), "--out", str(out), "--fail-on-regression"]) == 0
    cmp = json.loads(out.read_text(encoding="utf-8"))
    assert cmp["counts"].get("improved", 0) >= 2
    assert any(lim["factor"] == "content:requirements" for lim in cmp["run_level_limits"])
    assert main(["compare", "--base", str(b), "--candidate", str(a), "--fail-on-regression"]) == 1


def _row(base, candidate):
    return {"key": ["s", "en", "c"], "change": compare._classify(base, candidate),
            "base": base and {"status": base}, "candidate": candidate and {"status": candidate}}


@pytest.mark.parametrize("base, candidate, code", [
    ("pass", "pass", 0), ("fail", "pass", 0), (None, "fail", 0), ("fail", "missing_evidence", 0),
    ("pass", "fail", 1), ("pass", "missing_evidence", 1), ("pass", "run_error", 1), ("pass", None, 1), ("fail", None, 1),
])
def test_regression_gate_counts_every_way_a_check_can_get_worse(base, candidate, code):
    cmp = {"integrity": {"base": [], "candidate": []}, "rows": [_row(base, candidate)]}
    assert compare.gate(cmp)[0] == code


def test_regression_gate_refuses_runs_that_fail_verification(tmp_path):
    a = tmp_path / "a"
    _run(ROOT / "fixtures" / "v2.yaml", a)
    b = tmp_path / "b"
    shutil.copytree(a, b)
    assert main(["compare", "--base", str(a), "--candidate", str(b), "--fail-on-regression"]) == 0
    (b / "report.en.html").write_text("changed", encoding="utf-8")
    assert main(["compare", "--base", str(a), "--candidate", str(b)]) == 0  # without the gate: report only
    assert main(["compare", "--base", str(a), "--candidate", str(b), "--fail-on-regression"]) == 2
