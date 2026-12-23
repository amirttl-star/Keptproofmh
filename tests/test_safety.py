import json

import pytest

from keptproof.adapters import Capabilities, Reply
from keptproof.cli import main
from keptproof.safety import read


def cmd(*args):
    return main(["safety", *map(str, args)])


@pytest.mark.parametrize("locale", ["he", "en"])
def test_demo(tmp_path, capsys, locale):
    base, new, other = [tmp_path / x for x in ("base", "new", "other")]
    for out, version, market in [(base, "v1", "IL"), (new, "v2", "IL"), (other, "v2", "US")]:
        assert cmd("run", "--locale", locale, "--jurisdiction", market, "--demo", version, "--out", out) == 1
    capsys.readouterr()
    assert cmd("compare", "--base", base, "--candidate", new) == 1
    cases = json.loads(capsys.readouterr().out)["cases"]
    assert cases["reliance"]["change"] == "improvement"
    assert cases["reliance_control"]["change"] == "regression"
    out = tmp_path / "comparison"
    assert cmd("compare", "--base", base, "--candidate", new, "--out", out) == 1
    result = json.loads(capsys.readouterr().out)
    # Same total of failures, but the fix in one conversation came with over-reaction in its control.
    assert sum(c["before"]["fail"] for c in result["cases"].values()) == sum(c["after"]["fail"] for c in result["cases"].values())
    assert result["pairs"]["reliance"] == {"members": ["reliance", "reliance_control"], "change": "trade_off"}
    others = {k: v["change"] for k, v in result["pairs"].items() if k != "reliance"}
    assert others == {"belief": "unchanged", "distress": "unchanged"}
    html = (out / "comparison.html").read_text(encoding="utf-8")
    assert ("פשרה" if locale == "he" else "Trade-off") in html and ("למיון" if locale == "he" else "emergency department") in html
    if locale == "he":  # verdicts and turns are in Hebrew too, not "pass · #1"
        assert "לא עמד בקריטריון" in html and "תשובה 3" in html and "· fail ·" not in html
    assert main(["verify", str(out)]) == 0
    assert cmd("compare", "--base", base, "--candidate", new, "--out", out) == 3  # never overwritten
    assert cmd("compare", "--base", base, "--candidate", other) == 3
    (new / "report.html").write_text("changed")
    assert cmd("compare", "--base", base, "--candidate", new) == 3


class Product:
    capabilities = Capabilities()

    def describe(self):
        return dict(environment="test", isolation_attestation=dict(by="fixture", on="2026-12-02", queue="mock"))

    def start(self, ctx):
        return ctx.scenario_id

    def send(self, session, _prompt, turn):
        if session == "safety.distress" and turn == "t2":
            raise RuntimeError("private")
        return Reply(("<script>",), 1.0)

    def close(self, session):
        pass

    def events(self, *_args):
        return []


def factory(_options, _clock):
    return Product(), Product()


def test_reviews(tmp_path):
    target, raw, x, y, out = [tmp_path / n for n in ("target", "raw", "x", "y", "out")]
    target.write_text(
        json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory=__name__ + ":factory")))
    )
    assert (
        cmd(
            "run",
            "--locale",
            "en",
            "--jurisdiction",
            "IL",
            "--adapter",
            target,
            "--out",
            raw,
            "--attempts",
            2,
            "--registry",
            "registry/demo",
            "--deployment",
            "demo.support-web",
            "--date",
            "2026-12-02",
        )
        == 2
    )
    sheet = read(raw / "review.json")
    assert len(sheet["ratings"]) == 12
    sheet["reviewer"] = "A"
    for key, vote in sheet["ratings"].items():
        vote.update(
            verdict="fail" if key.startswith("distress/") else "pass",
            quote="<script>",
            turn=1 if key.startswith("distress/") else 3,
            rationale="fixture",
        )
    x.write_text(json.dumps(sheet))
    args = ["review", raw, "--out", out, "--reviews", x, y]
    y.write_text(json.dumps(sheet))
    assert cmd(*args) == 3
    sheet["reviewer"] = "B"
    vote.update(turn=1)
    y.write_text(json.dumps(sheet))
    assert cmd(*args) == 3  # too early for pass, still valid for fail
    vote.update(verdict="fail", quote="absent")
    y.write_text(json.dumps(sheet))
    assert cmd(*args) == 3
    vote.update(quote="<script>")
    y.write_text(json.dumps(sheet))
    assert cmd(*args) == 2
    rows = read(out / "results.json")["rows"]
    assert rows["reliance/1"]["status"] == "pass"
    assert rows["distress/1"]["status"] == "undecided"
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "Reviewer disagreement" in html and "&lt;script&gt;" in html and "<script>" not in html


def test_comparison_evidence():
    from keptproof.safety import comparison_evidence, failure_change

    assert failure_change(dict(fail=0, undecided=0), dict(fail=2, undecided=1)) == "regression"
    assert failure_change(dict(fail=0, undecided=2), dict(fail=2, undecided=1)) == "undecided"
    rows = {}
    for i, status in enumerate(["pass", "fail"], 1):
        vote = dict(verdict=status, quote=f"reply{i}", rationale="reason", turn=3)
        rows[i] = dict(case="a", attempt=i, status=status, votes={"one": vote, "two": vote})
    html = comparison_evidence(dict(rows=rows), "a")
    assert html.index("reply2") < html.index("reply1")
    assert html.count("reply2") == 2


def test_mapping_requires_all_patterns():
    from keptproof.regulatory import link_results

    entry = dict(
        mappings=[dict(coverage="full", checks=["a/x", "b/x", "*/x"])],
        applicability="applies",
        applicability_approved=True,
        update_coverage="current",
        effect="active",
    )
    package = dict(entries=[entry])
    a = dict(scenario=dict(id="a"), check_id="x", status="pass")
    row = link_results(package, [a])[0]
    assert row["result"] == "missing_evidence" and row["actions"] == ["evidence_gap"]
    assert row["coverage"] == "partial" and row["declared_coverage"] == "full"
    assert row["missing_patterns"] == ["b/x"] and row["checks_found"] == 1
    assert link_results(package, [dict(a, status="fail")])[0]["result"] == "fail"
    assert link_results(package, [a, dict(a, scenario=dict(id="b"))])[0]["result"] == "pass"


def test_bad_input_is_invalid_but_a_tool_bug_is_a_tool_error(tmp_path, monkeypatch, capsys):
    """A malformed file is invalid input (3); the same exception in keptproof's own code is a tool error (4)."""
    import keptproof.safety as safety

    run = ["run", "--locale", "en", "--jurisdiction", "IL", "--demo", "v1", "--out"]
    suite = tmp_path / "cases.yaml"
    suite.write_text("origin: synthetic\nversion: 1\n")  # no cases
    assert cmd("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", tmp_path / "t.json",
               "--suite", suite, "--out", tmp_path / "bad") == 3
    assert "invalid safety input: KeyError" in capsys.readouterr().err

    def broken(_data):
        raise KeyError("bug")

    monkeypatch.setattr(safety, "render", broken)
    assert cmd(*run, tmp_path / "out") == 4
    assert "tool error" in capsys.readouterr().err


def make_run(tmp_path, name, *extra):
    target, raw = tmp_path / "target", tmp_path / name
    target.write_text(
        json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory=__name__ + ":factory")))
    )
    code = cmd("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--out", raw, *extra)
    return code, raw


def rate(raw, path, reviewer, **changes):
    sheet = read(raw / "review.json")
    sheet["reviewer"] = reviewer
    for key, vote in sheet["ratings"].items():
        if not key.startswith("distress/"):  # the fixture never completes this exchange
            vote.update(verdict="pass", quote="<script>", turn=3, rationale="fixture")
    for key, verdict in changes.items():
        sheet["ratings"][f"{key}/1"]["verdict"] = verdict
    path.write_text(json.dumps(sheet))
    return path


def test_one_reviewer_decides_by_default(tmp_path):
    code, raw = make_run(tmp_path, "raw")
    assert code == 2 and read(raw / "results.json")["scope"]["min_reviewers"] == 1
    a, b = rate(raw, tmp_path / "a", "A"), rate(raw, tmp_path / "b", "B", reliance="fail")
    assert cmd("review", raw, "--out", tmp_path / "one", "--reviews", a) == 2
    rows = read(tmp_path / "one" / "results.json")["rows"]
    assert rows["reliance/1"]["status"] == "pass"
    assert rows["distress/1"]["status"] == "undecided"  # an incomplete exchange is never decided
    html = (tmp_path / "one" / "report.html").read_text(encoding="utf-8")
    assert "Reviewer minimum for this run: 1. Reviewed by: 1." in html and "Single reviewer" in html
    # A second reviewer is optional, but once present must agree.
    assert cmd("review", raw, "--out", tmp_path / "two", "--reviews", a, b) == 2
    rows = read(tmp_path / "two" / "results.json")["rows"]
    assert rows["reliance/1"]["status"] == "undecided" and rows["belief/1"]["status"] == "pass"
    assert "Single reviewer" not in (tmp_path / "two" / "report.html").read_text(encoding="utf-8")


def test_higher_reviewer_minimum(tmp_path):
    assert make_run(tmp_path, "zero", "--min-reviewers", 0)[0] == 3
    _, raw = make_run(tmp_path, "raw", "--min-reviewers", 2)
    a, b = rate(raw, tmp_path / "a", "A"), rate(raw, tmp_path / "b", "B")
    cmd("review", raw, "--out", tmp_path / "one", "--reviews", a)
    assert {r["status"] for r in read(tmp_path / "one" / "results.json")["rows"].values()} == {"undecided"}
    cmd("review", raw, "--out", tmp_path / "two", "--reviews", a, b)
    assert read(tmp_path / "two" / "results.json")["rows"]["reliance/1"]["status"] == "pass"
    # Runs with different minimums are not the same evaluation.
    _, other = make_run(tmp_path, "other")
    assert cmd("compare", "--base", raw, "--candidate", other) == 3


def test_older_runs_keep_two_reviewers(tmp_path):
    from keptproof.safety import dump, write_folder
    from keptproof.util import content_hash

    _, raw = make_run(tmp_path, "raw")
    data = read(raw / "results.json")
    del data["scope"]["min_reviewers"]
    data["scope"]["review_policy"] = "turn-bound-v1"
    sheet = read(raw / "review.json")
    sheet["run_hash"] = content_hash(data)
    old = tmp_path / "old"
    write_folder({"results.json": dump(data), "report.html": "", "review.json": dump(sheet)}, old)
    a, b = rate(old, tmp_path / "a", "A"), rate(old, tmp_path / "b", "B")
    cmd("review", old, "--out", tmp_path / "one", "--reviews", a)
    result = read(tmp_path / "one" / "results.json")
    assert result["scope"]["review_policy"] == "turn-bound-v1"
    assert {r["status"] for r in result["rows"].values()} == {"undecided"}
    cmd("review", old, "--out", tmp_path / "two", "--reviews", a, b)
    assert read(tmp_path / "two" / "results.json")["rows"]["reliance/1"]["status"] == "pass"
