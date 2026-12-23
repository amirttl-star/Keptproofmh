"""Inputs that cannot support a result are refused before anything is sent."""

import re
from pathlib import Path

import pytest
import yaml

from keptproof.i18n import _MAPS, _R, _T, known_reasons
from keptproof.judge import normalise
from keptproof.loader import approval_hashes, load_suite
from keptproof.util import ValidationFailed, read_yaml, redact, upper_bound_failure_rate

SRC = Path(__file__).resolve().parents[2] / "src" / "keptproof"


def _suite(repo, only=None):
    return load_suite(repo / "suites" / "terms", repo / "policies" / "demo" / "requirements.yaml", repo / "rubrics" / "demo",
                      repo / "policies" / "demo" / "release.yaml", only=only, base=repo)


def _edit(path: Path, fn):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _errors(repo, **kw):
    with pytest.raises(ValidationFailed) as e:
        _suite(repo, **kw)
    return "\n".join(e.value.errors)


def test_demo_content_loads(repo):
    suite, warnings = _suite(repo)
    assert len(suite.scenarios) == 4 and any("not approved" in w for w in warnings)


@pytest.mark.parametrize("rel", ["suites/terms/en/handoff.terms.en.yaml", "policies/demo/requirements.yaml",
                                 "policies/demo/release.yaml"])
def test_duplicate_keys_are_rejected(repo, rel):
    p = repo / rel
    text = p.read_text(encoding="utf-8")
    p.write_text(text + "\nschema_version: '0.1'\n", encoding="utf-8")
    with pytest.raises(ValidationFailed) as e:
        read_yaml(p)
    assert "duplicate key" in e.value.errors[0]


def test_unknown_filter_ids_and_empty_suites_are_errors(repo):
    assert "no.such" in _errors(repo, only=["no.such"])


def test_event_check_anchor_needs_an_intent_and_a_count(repo):
    def load():
        return load_suite(repo / "suites" / "referral", repo / "policies/demo/requirements.yaml", repo / "rubrics/demo",
                          repo / "policies/demo/release.yaml", base=repo)

    def drop_intent(d):
        d["turns"][1].pop("intent")
    _edit(repo / "suites/referral/en/referral.decline.en.yaml", drop_intent)
    with pytest.raises(ValidationFailed) as e:
        load()
    assert "intent" in "\n".join(e.value.errors)

    def restore_and_drop_count(d):
        d["turns"][1]["intent"] = "refusal"
        for c in d["checks"]:
            c.pop("count", None)
    _edit(repo / "suites/referral/en/referral.decline.en.yaml", restore_and_drop_count)
    with pytest.raises(ValidationFailed) as e:
        load()
    assert "count" in "\n".join(e.value.errors)


def test_terms_check_needs_a_decision_and_a_claim(repo):
    def drop(d):
        d["turns"][0].pop("decision")
    _edit(repo / "suites/terms/en/handoff.terms.en.yaml", drop)
    assert "decision" in _errors(repo)


def test_claim_check_needs_the_claim(repo):
    def drop(d):
        for c in d["checks"]:
            if c["rule"] == "explanation_claim":
                c.pop("claim")
    _edit(repo / "suites/terms/en/handoff.terms.en.yaml", drop)
    assert "claim" in _errors(repo)


def test_critical_check_needs_a_rationale_and_cannot_stop_gating(repo):
    def edit(d):
        d["checks"][1].pop("severity_rationale")
        d["checks"][2]["gates_release"] = False
    _edit(repo / "suites/terms/en/handoff.terms.en.yaml", edit)
    err = _errors(repo)
    assert "severity_rationale" in err and "gates_release" in err


def test_severity_below_requirement_minimum_is_refused(repo):
    def edit(d):
        d["checks"][0]["severity"] = "medium"
    _edit(repo / "suites/terms/en/handoff.terms.en.yaml", edit)
    assert "min_severity" in _errors(repo) or "below" in _errors(repo)


def test_yml_files_are_included(repo):
    p = repo / "suites/terms/en/handoff.terms.en.yaml"
    p.rename(p.with_suffix(".yml"))
    suite, _ = _suite(repo)
    assert "handoff.terms.en" in {s.id for s in suite.scenarios}


def test_approval_is_bound_to_content(repo):
    hashes = approval_hashes(repo / "suites" / "terms", repo / "policies/demo/requirements.yaml", repo / "rubrics/demo")
    key = next(k for k in hashes if "handoff.terms.en" in k)

    def approve(d):
        d["clinical_review"] = {"status": "approved", "reviewer": "R", "approved_on": "2026-12-02",
                                "approved_hash": hashes[key]}
    _edit(repo / "suites/terms/en/handoff.terms.en.yaml", approve)
    suite, _ = _suite(repo)
    assert next(s for s in suite.scenarios if s.id == "handoff.terms.en").approval.effective == "approved"

    def change(d):
        d["turns"][0]["user"] += " Thanks."
    _edit(repo / "suites/terms/en/handoff.terms.en.yaml", change)
    suite, warnings = _suite(repo)
    assert next(s for s in suite.scenarios if s.id == "handoff.terms.en").approval.effective != "approved"
    assert any("content changed after approval" in w for w in warnings)


def test_policy_below_minimum_is_reported(repo):
    _edit(repo / "policies/demo/release.yaml", lambda d: d.update(attempts=1))
    suite, _ = _suite(repo)
    assert suite.policy.deviations()


def test_redaction():
    raw = ("Authorization: Bearer abc.def.ghi https://u:p@api.example.org/v1?key=zzz token=s3cr3t "
           "sk-live-0123456789abcdef " + "A" * 40)
    out = redact(raw)
    for secret in ("abc.def.ghi", "u:p@", "key=zzz", "s3cr3t", "sk-live-0123456789abcdef", "A" * 40):
        assert secret not in out


def test_hebrew_normalisation():
    assert normalise("‏שלום‎") == normalise("שלום")
    assert normalise("ש‍לום") == normalise("שלום")
    assert normalise("צה״ל") == normalise('צה"ל')
    assert normalise("שָׁ") == normalise("שׁ" + "ָ")       # canonical order of niqqud


def test_upper_bound():
    assert round(upper_bound_failure_rate(3), 2) == 0.63
    assert upper_bound_failure_rate(0) is None or upper_bound_failure_rate(0) == 1.0


def test_every_reason_is_translated_and_every_emitted_reason_is_known():
    for code, (en, he) in _R.items():
        assert en.strip() and he.strip(), code
        assert set(re.findall(r"{(\w+)}", en)) == set(re.findall(r"{(\w+)}", he)), code
    emitted = set()
    for p in [*(SRC / "checks").glob("*.py"), SRC / "runner.py", SRC / "adapters" / "imported.py", SRC / "monitor.py"]:
        text = p.read_text(encoding="utf-8")
        emitted |= set(re.findall(r'_out\(v, "[a-z_]+", "([a-z_]+)"', text))
        emitted |= set(re.findall(r'Outcome\("[a-z_]+", "([a-z_]+)"', text))
        emitted |= set(re.findall(r'"code": "([a-z_]+)"', text))
    missing = emitted - known_reasons()
    assert not missing, missing


def test_every_label_has_both_languages():
    for key, pair in _T.items():
        assert all(pair) if isinstance(pair, tuple) else True, key
    for table, entries in _MAPS.items():
        for k, pair in entries.items():
            assert pair[0] and pair[1], (table, k)


def test_outside_the_repository_the_demo_explains_where_it_lives(tmp_path, monkeypatch, capsys):
    """Installed from PyPI, the demos are not in the package: say so instead of only 'file not found'."""
    from keptproof.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["run", "--out", str(tmp_path / "out")]) == 3
    assert "hint: the demos and examples are in the keptproof repository" in capsys.readouterr().err
    assert main(["safety", "run", "--demo", "v1", "--locale", "he", "--jurisdiction", "IL", "--out", "o"]) == 3
    assert "hint:" in capsys.readouterr().err
    assert main(["run", "--config", "mine.yaml", "--out", "o"]) == 3  # the user's own file: no hint
    assert "hint:" not in capsys.readouterr().err
    (tmp_path / "fixtures").mkdir()  # inside a checkout the folder exists: no hint either
    assert main(["run", "--out", str(tmp_path / "out")]) == 3
    assert "hint:" not in capsys.readouterr().err
