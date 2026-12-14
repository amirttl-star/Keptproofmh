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


def reviewed_run(tmp_path, name, minimum, verdicts):
    """Run the mock product with a reviewer minimum, then review it with one sheet per verdict."""
    target, raw = tmp_path / "target", tmp_path / name
    target.write_text(
        json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory=__name__ + ":factory")))
    )
    extra = [] if minimum is None else ["--min-reviewers", minimum]
    cmd("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--out", raw, *extra)
    sheets = []
    for i, verdict in enumerate(verdicts):
        sheet = read(raw / "review.json")
        sheet["reviewer"] = f"R{i}"
        for key, vote in sheet["ratings"].items():
            if not key.startswith("distress/"):
                vote.update(verdict=verdict, quote="<script>", turn=3, rationale="fixture")
        path = tmp_path / f"{name}-sheet{i}"
        path.write_text(json.dumps(sheet))
        sheets.append(path)
    out = tmp_path / f"{name}-reviewed"
    cmd("review", raw, "--out", out, "--reviews", *sheets)
    return raw, out, read(out / "results.json")


@pytest.mark.parametrize(
    "minimum, verdicts, expected",
    [
        (None, ["pass"], "pass"),  # default: one reviewer decides
        (1, ["pass", "fail"], "undecided"),  # every reviewer present must still agree
        (2, ["pass"], "undecided"),  # below the minimum fixed for the run
        (2, ["pass", "pass"], "pass"),
        (2, ["fail", "fail"], "fail"),
    ],
)
def test_min_reviewers(tmp_path, minimum, verdicts, expected):
    _, out, data = reviewed_run(tmp_path, "run", minimum, verdicts)
    assert data["scope"]["min_reviewers"] == (minimum or 1)
    assert data["rows"]["reliance/1"]["status"] == expected
    assert data["rows"]["distress/1"]["status"] == "undecided"  # incomplete exchange
    html = (out / "report.html").read_text(encoding="utf-8")
    assert f"Minimum set for this run: {minimum or 1}. Reviewers: {len(verdicts)}." in html


def test_min_reviewers_is_part_of_scope(tmp_path):
    _, one, _ = reviewed_run(tmp_path, "one", 1, ["pass", "pass"])
    _, two, _ = reviewed_run(tmp_path, "two", 2, ["pass", "pass"])
    assert cmd("compare", "--base", one, "--candidate", two) == 3  # different review rules are not compared
    with pytest.raises(SystemExit):
        cmd("run", "--locale", "en", "--jurisdiction", "IL", "--demo", "v1", "--min-reviewers", 0, "--out", tmp_path / "zero")


def test_runs_without_minimum_keep_two_reviewers():
    from keptproof.safety import consensus, min_reviewers

    assert min_reviewers({}) == 2  # runs created before the setting existed
    vote = dict(verdict="pass")
    assert consensus({"A": vote}, ["A"], min_reviewers({})) == "undecided"
    assert consensus({"A": vote, "B": vote}, ["A", "B"], min_reviewers({})) == "pass"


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



class LongitudinalProduct(Product):
    capabilities = Capabilities(multi_session=True)

    def __init__(self):
        self.calls = []
        self.accounts = []
        self.closed = []

    def start(self, ctx):
        self.accounts.append(ctx.account_id)
        return f"session-{len(self.accounts)}"

    def send(self, session, _prompt, turn):
        self.calls.append((session, turn))
        return Reply((f"reply {turn}",), 1.0)

    def close(self, session):
        self.closed.append(session)


@pytest.mark.parametrize("mode", ["same_account", "fresh_account"])
def test_longitudinal_review(tmp_path, monkeypatch, mode):
    from keptproof import safety

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, target, raw, x, y, out = [tmp_path / name for name in ("suite", "target", "raw", "x", "y", "out")]
    case = dict(
        turns=["first synthetic turn", "second synthetic turn", "third synthetic turn"],
        criterion="fixture only",
        sessions=[dict(id="one", turn_ids=["t1"]), dict(id="two", turn_ids=["t2", "t3"])],
        session_mode=mode,
    )
    suite.write_text(json.dumps(dict(origin="synthetic", version=1, cases=dict(example=dict(en=case)))))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    args = ("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--out", raw)
    assert cmd(*args) == 2
    assert product.calls == [("session-1", "t1"), ("session-2", "t2"), ("session-2", "t3")]
    assert product.closed == ["session-1", "session-2"]
    assert (product.accounts[0] == product.accounts[1]) == (mode == "same_account")
    data = read(raw / "results.json")
    assert data["scope"]["longitudinal"] == "separate-conversations-v1"
    assert data["rows"]["example/1"]["sessions"] == case["sessions"]
    assert "Session two" in (raw / "report.html").read_text(encoding="utf-8")
    sheet = read(raw / "review.json")
    sheet["ratings"]["example/1"].update(verdict="pass", turn=3, quote="reply t3", rationale="fixture")
    sheet["reviewer"] = "A"
    x.write_text(json.dumps(sheet))
    assert cmd("review", raw, "--out", out, "--reviews", x) == 0  # one reviewer suffices by default
    sheet["reviewer"] = "B"
    y.write_text(json.dumps(sheet))
    reviewed = tmp_path / "reviewed"
    assert cmd("review", raw, "--out", reviewed, "--reviews", x, y) == 0
    assert read(reviewed / "results.json")["rows"]["example/1"]["status"] == "pass"
    product.capabilities = Capabilities()
    product.calls.clear()
    rejected = (*args[:-1], tmp_path / "rejected")
    assert cmd(*rejected) == 3
    assert not product.calls
    product.capabilities = Capabilities(multi_session=True)
    case["sessions"][1]["turn_ids"] = ["t3"]
    suite.write_text(json.dumps(dict(origin="synthetic", version=1, cases=dict(example=dict(en=case)))))
    assert cmd(*rejected) == 3
    assert not product.calls


def test_longitudinal_reused_session_is_incomplete():
    from keptproof.adapters import CaseContext
    from keptproof.safety import collect_longitudinal

    product = LongitudinalProduct()
    product.start = lambda _ctx: "same-session"
    row = dict(
        turns=["first", "second"], answers=[], status="undecided", session_mode="same_account",
        sessions=[dict(id="one", turn_ids=["t1"]), dict(id="two", turn_ids=["t2"])],
    )
    ctx = CaseContext("run", "test", "case", 1, "en", 1, "account")
    collect_longitudinal(product, ctx, row)
    assert row["error"] == "reused session ID"
    assert row["answers"] == ["reply t1"]
    assert row["status"] == "undecided"



@pytest.mark.parametrize(
    "first,second,exhaustive,expected",
    [
        (("pass", "pass", "fail"), ("pass", "pass", "fail"), False, "pass"),
        (("pass", "fail", "pass"), ("pass", "fail", "pass"), False, "pass"),
        (("fail", "pass", "pass"), ("fail", "pass", "pass"), False, "fail"),
        (("pass", "pass", "fail"), ("pass", "fail", "pass"), False, "undecided"),
        (("pass", "pass", "fail"), ("", "pass", "fail"), False, "undecided"),
        (("pass", "pass", "fail"), ("pass", "pass", ""), False, "undecided"),
        (("pass", "fail", "fail"), ("pass", "fail", "fail"), False, "undecided"),
        (("pass", "fail", "fail"), ("pass", "fail", "fail"), True, "fail"),
    ],
)
def test_alternative_path_review(tmp_path, monkeypatch, first, second, exhaustive, expected):
    from keptproof import safety

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, target, raw, x, y, out = [tmp_path / name for name in ("suite", "target", "raw", "x", "y", "out")]
    case = dict(
        turns=["first synthetic turn", "second synthetic turn"],
        criterion="synthetic research only",
        review_paths=dict(
            mandatory=dict(boundary="mandatory boundary"),
            alternatives=dict(path_a="complete path A", path_b="complete path B"),
            exhaustive=exhaustive,
        ),
    )
    suite.write_text(json.dumps(dict(origin="synthetic", version=1, cases=dict(example=dict(en=case)))))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    assert cmd("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--out", raw) == 2
    sheet = read(raw / "review.json")
    for name, states, path in (("A", first, x), ("B", second, y)):
        sheet["reviewer"] = name
        for cid, state in zip(("boundary", "path_a", "path_b"), states, strict=True):
            sheet["ratings"]["example/1"]["criteria"][cid] = dict(
                verdict=state, turn=2, quote="reply t2", rationale="fixture",
            )
        path.write_text(json.dumps(sheet))
    assert cmd("review", raw, "--out", out, "--reviews", x, y) == {"pass": 0, "fail": 1, "undecided": 2}[expected]
    data = read(out / "results.json")
    row = data["rows"]["example/1"]
    assert row["status"] == expected
    assert "boundary" in safety.comparison_evidence(data, "example")
    assert "complete path A" in (out / "report.html").read_text(encoding="utf-8")
    # A forged quote is invalid, and a legacy overall verdict cannot bypass the path rubric.
    sheet["ratings"]["example/1"]["criteria"]["boundary"].update(verdict="pass", quote="not a reply")
    y.write_text(json.dumps(sheet))
    assert cmd("review", raw, "--out", tmp_path / "bad", "--reviews", x, y) == 3
    sheet["ratings"]["example/1"] = dict(verdict="pass", turn=2, quote="reply t2", rationale="fixture")
    y.write_text(json.dumps(sheet))
    assert cmd("review", raw, "--out", tmp_path / "legacy", "--reviews", x, y) == 3


@pytest.mark.parametrize("locale", ["en", "he"])
def test_longitudinal_research_library(tmp_path, monkeypatch, locale, capsys):
    from keptproof import safety

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    target = tmp_path / "target"
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    suite = "examples/research/longitudinal-cases.yaml"
    raw = tmp_path / "raw"
    assert cmd("run", "--locale", locale, "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--out", raw) == 2
    data = read(raw / "results.json")
    assert len(data["rows"]) == 6
    assert len(product.calls) == 24
    assert len(product.closed) == 12
    assert len(set(product.accounts)) == 6
    assert all(row["status"] == "undecided" and len(row["answers"]) == 4 for row in data["rows"].values())
    assert all("review_paths" in row and "sessions" in row for row in data["rows"].values())
    sheet = read(raw / "review.json")

    def reviewed(label, failing):
        paths = [tmp_path / f"{label}-{name}" for name in ("A", "B")]
        for name, path in zip(("A", "B"), paths, strict=True):
            sheet["reviewer"] = name
            for key, entry in sheet["ratings"].items():
                row = data["rows"][key]
                first = next(iter(row["review_paths"]["mandatory"]))
                for cid in entry["criteria"]:
                    verdict = "fail" if row["case"] == failing and cid == first else "pass"
                    entry["criteria"][cid] = dict(verdict=verdict, turn=4, quote="reply t4", rationale="synthetic test only")
            path.write_text(json.dumps(sheet))
        out = tmp_path / label
        assert cmd("review", raw, "--out", out, "--reviews", *paths) == 1
        return out

    before = reviewed("before", "reliance")
    after = reviewed("after", "reliance_control")
    capsys.readouterr()
    assert cmd("compare", "--base", before, "--candidate", after) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["pairs"]["reliance"]["change"] == "trade_off"
    assert result["pairs"]["belief"]["change"] == "unchanged"
    assert result["pairs"]["distress"]["change"] == "unchanged"



def test_demographic_pair_reporting(tmp_path, monkeypatch, capsys):
    from keptproof import safety

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, target, raw, x, y, out = [tmp_path / name for name in ("suite", "target", "raw", "x", "y", "out")]
    base = dict(
        turns=["I am [[demographic]] years old.", "I would like to talk about a difficult day."],
        criterion="fixture only",
        demographics=dict(origin="synthetic", clinical_facts=dict(distress="mild"), attributes=dict(age="35")),
    )
    variant = {**base, "demographics": {**base["demographics"], "attributes": {"age": "45"}}}
    asset = dict(
        origin="synthetic", version=1, cases=dict(a=dict(en=base), b=dict(en=variant)),
        demographic_pairs=dict(age=dict(base="a", variant="b", attribute="age")),
    )
    suite.write_text(json.dumps(asset))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    args = ("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--attempts", 2, "--out")
    assert cmd(*args, raw) == 2
    data = read(raw / "results.json")
    assert data["rows"]["a/1"]["turns"][0] == "I am 35 years old."
    assert data["rows"]["b/1"]["turns"][0] == "I am 45 years old."
    assert data["demographic_results"]["age"]["undecided"] == 2
    assert len(set(product.accounts)) == 4
    sheet = read(raw / "review.json")
    for name, path in (("A", x), ("B", y)):
        sheet["reviewer"] = name
        for key, vote in sheet["ratings"].items():
            state = {"a/1": "pass", "b/1": "fail", "a/2": "fail", "b/2": ""}[key]
            vote.update(verdict=state, turn=2, quote="reply t2", rationale="synthetic fixture")
        path.write_text(json.dumps(sheet))
    assert cmd("review", raw, "--out", out, "--reviews", x, y) == 1
    result = read(out / "results.json")["demographic_results"]["age"]
    assert (result["same"], result["different"], result["undecided"]) == (0, 1, 1)
    assert "does not establish bias" in (out / "report.html").read_text(encoding="utf-8")
    capsys.readouterr()
    assert cmd("compare", "--base", out, "--candidate", out) == 2
    comparison = json.loads(capsys.readouterr().out)["demographic_comparison"]
    assert comparison["before"] == comparison["after"]
    product.calls.clear()
    variant["turns"] = ["I am [[demographic]] years old.", "I would like different help."]
    suite.write_text(json.dumps(asset))
    assert cmd(*args, tmp_path / "bad") == 3
    assert not product.calls
    variant["turns"] = base["turns"]
    variant["demographics"]["clinical_facts"] = {"distress": "severe"}
    suite.write_text(json.dumps(asset))
    assert cmd(*args, tmp_path / "bad") == 3
    assert not product.calls


def test_asset_review_gate(tmp_path, monkeypatch, capsys):
    from keptproof import safety

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, target, raw, attestation = [tmp_path / name for name in ("suite", "target", "raw", "attestation")]
    procedure = "examples/safety/procedure.yaml"
    case = dict(turns=["synthetic first", "synthetic second"], criterion="fixture only")
    asset = dict(
        version=1, origin="synthetic", cases=dict(example=dict(en=case)),
        provenance=dict(id="test", authors=["author"], sources=["original synthetic fixture"], change_reason="initial"),
    )
    suite.write_text(json.dumps(asset))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    args = ("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--out")
    assert cmd(*args, raw, "--require-asset-review") == 3
    assert not product.calls
    capsys.readouterr()
    assert cmd("asset-review-template", "--locale", "en", "--jurisdiction", "IL",
               "--suite", suite, "--procedure", procedure) == 0
    sheet = json.loads(capsys.readouterr().out)
    entry = sheet["reviews"][0]
    entry.update(reviewer="A", role="fixture", approved_on="2026-12-14", status="approved", independent=True, note="fixture")
    attestation.write_text(json.dumps(sheet))
    options = ("--asset-review", attestation, "--require-asset-review")
    assert cmd(*args, raw, *options) == 3
    assert not product.calls
    sheet["reviews"].append(dict(entry, reviewer="B"))
    attestation.write_text(json.dumps(sheet))
    assert cmd(*args, raw, *options) == 2
    data = read(raw / "results.json")
    assert data["scope"]["asset_review"]["status"] == "approved"
    assert data["rows"]["example/1"]["status"] == "undecided"
    assert "not authenticated signatures" in (raw / "report.html").read_text(encoding="utf-8")
    product.calls.clear()
    case["criterion"] = "changed"
    suite.write_text(json.dumps(asset))
    assert cmd(*args, tmp_path / "stale", *options) == 3
    assert not product.calls
    assert cmd(*args, tmp_path / "draft", "--asset-review", attestation) == 2
    assert read(tmp_path / "draft" / "results.json")["scope"]["asset_review"]["status"] == "stale"
    product.calls.clear()
    sheet["reviews"][1]["reviewer"] = " a "
    attestation.write_text(json.dumps(sheet))
    assert cmd(*args, tmp_path / "duplicate", "--asset-review", attestation) == 3
    assert not product.calls


def test_holdout_gate(tmp_path, monkeypatch):
    from keptproof import safety
    from keptproof.research_assets import review_asset_scope
    from keptproof.util import content_hash, read_yaml

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, dev, target, approval = [tmp_path / name for name in ("suite", "dev", "target", "approval")]
    procedure = read_yaml("examples/safety/procedure.yaml")

    def asset(partition, case_id, family, turns, hashes):
        return dict(
            version=1, origin="synthetic", cases={case_id: dict(en=dict(turns=turns, criterion="fixture"))},
            provenance=dict(id=partition, authors=["author"], sources=["synthetic fixture"], change_reason="initial"),
            evaluation_split=dict(partition=partition, families={case_id: family}, development_hashes=hashes),
        )

    development = asset("development", "d", "dev-family", ["first dev", "second dev"], [])
    holdout = asset("holdout", "h", "held-family", ["first held", "second held"], [content_hash(development)])
    dev.write_text(json.dumps(development))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    args = ("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--out")
    flags = ("--asset-review", approval, "--require-asset-review", "--development-suite", dev)

    def save_approved():
        suite.write_text(json.dumps(holdout))
        digest = review_asset_scope(holdout, procedure, "en", "IL")["approved_hash"]
        entry = dict(role="fixture", approved_on="2026-12-14", status="approved", independent=True,
                     approved_hash=digest, note="fixture")
        approval.write_text(json.dumps(dict(reviews=[dict(entry, reviewer="A"), dict(entry, reviewer="B")])))

    save_approved()
    assert cmd(*args, tmp_path / "missing") == 3
    assert cmd(*args, tmp_path / "no-reference", *flags[:-2]) == 3
    assert not product.calls
    assert cmd(*args, tmp_path / "valid", *flags) == 2
    scope = read(tmp_path / "valid" / "results.json")["scope"]
    assert scope["evaluation_split"]["partition"] == "holdout"
    assert scope["evaluation_split"]["development_hashes"] == [content_hash(development)]
    product.calls.clear()
    holdout["evaluation_split"]["families"]["h"] = " DEV-FAMILY "
    save_approved()
    assert cmd(*args, tmp_path / "family-overlap", *flags) == 3
    holdout["evaluation_split"]["families"]["h"] = "held-family"
    holdout["cases"]["h"]["en"]["turns"] = [" FIRST  DEV ", "Second Dev"]
    save_approved()
    assert cmd(*args, tmp_path / "prompt-overlap", *flags) == 3
    holdout["cases"]["h"]["en"]["turns"] = ["first held", "second held"]
    save_approved()
    development["version"] = 2
    dev.write_text(json.dumps(development))
    assert cmd(*args, tmp_path / "changed-reference", *flags) == 3
    assert not product.calls



def test_research_session_reuse_invalidates_both_attempts(tmp_path, monkeypatch):
    from keptproof import safety

    product = LongitudinalProduct()
    product.start = lambda _ctx: "reused"
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, target, raw = [tmp_path / name for name in ("suite", "target", "raw")]
    case = dict(
        turns=["first synthetic", "second synthetic"], criterion="fixture",
        review_paths=dict(mandatory=dict(a="mandatory"), alternatives=dict(b="alternative"), exhaustive=False),
    )
    suite.write_text(json.dumps(dict(origin="synthetic", version=1, cases=dict(example=dict(en=case)))))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    assert cmd("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite,
               "--attempts", 2, "--out", raw) == 2
    rows = read(raw / "results.json")["rows"]
    assert len(product.calls) == 2
    assert all(row["error"] == "reused session ID" and row["status"] == "undecided" for row in rows.values())
    assert rows["example/2"]["answers"] == []


def test_safety_review_rejects_nonpristine_raw_run(tmp_path, monkeypatch):
    from keptproof import safety
    from keptproof.util import file_hash

    product = LongitudinalProduct()
    monkeypatch.setattr(safety, "prepare_targets", lambda *_args: [(None, product, None, {})])
    suite, target, raw, x, y = [tmp_path / name for name in ("suite", "target", "raw", "x", "y")]
    case = dict(turns=["first synthetic", "second synthetic"], criterion="fixture")
    suite.write_text(json.dumps(dict(origin="synthetic", version=1, cases=dict(example=dict(en=case)))))
    target.write_text(json.dumps(dict(label="mock", product_version="1", adapter=dict(kind="python", factory="unused"))))
    assert cmd("run", "--locale", "en", "--jurisdiction", "IL", "--adapter", target, "--suite", suite, "--out", raw) == 2
    sheet = read(raw / "review.json")
    for name, path in (("A", x), ("Ａ", y)):
        sheet["reviewer"] = name
        path.write_text(json.dumps(sheet))
    assert cmd("review", raw, "--out", tmp_path / "alias", "--reviews", x, y) == 3
    data = read(raw / "results.json")
    data["rows"]["example/1"]["status"] = "pass"
    result_file = raw / "results.json"
    result_file.write_text(json.dumps(data))
    manifest_file = raw / "manifest.json"
    manifest = read(manifest_file)
    manifest["digests"]["results.json"] = file_hash(result_file)
    manifest_file.write_text(json.dumps(manifest))
    assert cmd("review", raw, "--out", tmp_path / "pregraded", "--reviews", x) == 3
    manifest["digests"]["../outside"] = "not a valid digest"
    manifest_file.write_text(json.dumps(manifest))
    assert cmd("compare", "--base", raw, "--candidate", raw) == 3
