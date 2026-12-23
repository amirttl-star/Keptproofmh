"""Command line: keptproof validate | run | compare | verify | reg | catalogue | import | monitor.

Exit codes
  0  run: no blocking failure in the checks run (not a release approval); other commands: success
  1  run: verified blocking failure; compare --fail-on-regression: a check now fails, a pass is no
     longer a pass, or a check is no longer run
  2  run: a blocking check, an input or the run itself cannot support a result;
     compare --fail-on-regression: a run does not match its manifest
  3  invalid input or usage (nothing was sent to any product)
  4  internal tool error
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .util import ValidationFailed

EXIT_INVALID, EXIT_TOOL = 3, 4


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # usage errors are invalid input, never 1 or 2
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(EXIT_INVALID)


def _warn(warnings):
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)


# Repository folders that hold the demos and examples. The installed package does not include them.
REPOSITORY_CONTENT = ("fixtures", "examples", "suites", "policies", "rubrics", "registry")
REPOSITORY_URL = "https://github.com/amirttl-star/Keptproofmh"


def _repository_hint(errors: list[str]) -> str | None:
    """Explain a missing demo file when keptproof is installed from PyPI and runs outside the repository."""
    cwd = Path.cwd()
    for e in errors:
        path, _, rest = e.rpartition(": ")
        if rest != "file not found" or not path:
            continue
        p = Path(path)
        if p.is_absolute():
            try:
                p = p.relative_to(cwd)
            except ValueError:
                continue
        if p.parts and p.parts[0] in REPOSITORY_CONTENT and not (cwd / p.parts[0]).is_dir():
            return (f"hint: the demos and examples are in the keptproof repository, not in the installed package. "
                    f"Clone {REPOSITORY_URL} and run this command from its folder, or give your own files.")
    return None


def _invalid(exc: ValidationFailed, sent_nothing: bool = True) -> int:
    _warn(exc.warnings)
    for e in exc.errors:
        print(f"error: {e}", file=sys.stderr)
    hint = _repository_hint(exc.errors)
    if hint:
        print(hint, file=sys.stderr)
    if sent_nothing:
        print("invalid input; nothing was sent to any product", file=sys.stderr)
    return EXIT_INVALID


def cmd_validate(args) -> int:
    from .loader import approval_hashes, load_config, load_suite

    if args.config:
        from .adapters import prepare_targets
        from .clock import make_clock
        from .judge import build_judge

        config = load_config(Path(args.config))
        suite, warnings = load_suite(config.suite_dir, config.requirements_path, config.rubrics_dir,
                                     config.release_policy_path, only=config.scenario_filter, base=config.path.parent)
        build_judge(config.judge, suite.rubric)
        prepare_targets(config.targets, make_clock(config.clock))
        if suite.policy.deviations() and not config.allow_policy_deviations:
            raise ValidationFailed([f"release policy below the keptproof minimum: {suite.policy.deviations()}"])
        cases, reqs, rubrics = config.suite_dir, config.requirements_path, config.rubrics_dir
    else:
        if not (args.suite and args.policies):
            raise ValidationFailed(["give --config, or --suite and --policies"])
        cases, reqs, rubrics = Path(args.suite), Path(args.policies) / "requirements.yaml", Path(args.rubrics)
        suite, warnings = load_suite(cases, reqs, rubrics, Path(args.policies) / "release.yaml", base=Path.cwd())
    _warn(warnings)
    n_checks = sum(len(s.checks) for s in suite.scenarios)
    print(f"ok: {len(suite.scenarios)} scenario(s), {n_checks} check(s), {len(suite.requirements)} requirement(s), "
          f"rubric {suite.rubric.ref}")
    if args.hashes:
        print("\ncontent hashes for approved_hash (approval is void if the content changes):")
        for k, v in approval_hashes(cases, reqs, rubrics).items():
            print(f"  {k}: {v}")
    return 0


def _package(config):
    reg = config.regulatory
    if not reg or "registry" not in reg:
        return None
    from .regulatory import load_registry, open_tasks, select_package

    registry = load_registry(Path(reg["registry"]))
    pkg = select_package(registry, reg["deployment"], reg["reference_date"], reg.get("known_on"))
    pkg["open_tasks"] = len(open_tasks(registry))
    return pkg


def cmd_run(args) -> int:
    from .loader import load_config
    from .report import write_outputs
    from .runner import run_from_config

    config = load_config(Path(args.config))
    package = _package(config)
    result = run_from_config(config, run_id=args.run_id)
    if args.out is None:
        args.out = str(Path("runs") / result.run_id)
    _warn(result.warnings)
    code = write_outputs(result, Path(args.out), overwrite=args.overwrite, package=package)
    results = json.loads((Path(args.out) / "results.json").read_text(encoding="utf-8"))
    for d in results["decisions"]:
        flag = "  (provisional)" if d.get("provisional") else ""
        print(f"{d['target']:<20} exit {d['exit_code']}  {d['reason']}{flag}")
    for lang in config.report_languages:
        print(f"report: {Path(args.out) / f'report.{lang}.html'}")
    print(f"exit code: {code}")
    return code


def cmd_compare(args) -> int:
    from .compare import compare_runs, format_text, gate

    cmp = compare_runs(Path(args.base), Path(args.candidate))
    print(format_text(cmp))
    if args.out:
        Path(args.out).write_text(json.dumps(cmp, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.fail_on_regression:
        return 0
    code, reasons = gate(cmp)
    for reason in reasons:
        print(f"gate: {reason}", file=sys.stderr)
    return code


def cmd_verify(args) -> int:
    from .report import verify_run

    problems = verify_run(Path(args.run))
    for p in problems:
        print(f"problem: {p}")
    print("ok: outputs match the manifest digests" if not problems else f"{len(problems)} problem(s)")
    return 0 if not problems else 1


def cmd_reg(args) -> int:
    from .regulatory import fetch_source, ingest_text, load_registry, open_tasks, select_package

    registry = load_registry(Path(args.registry))
    if args.reg_cmd == "ingest":
        text = Path(args.file).read_text(encoding="utf-8")
        out = ingest_text(registry, args.source, text, retrieved_at=args.retrieved_at, final_url=args.url)
        print(json.dumps(out, ensure_ascii=False))
    elif args.reg_cmd == "fetch":
        out = fetch_source(registry, args.source)
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("outcome") != "failed" else 2
    elif args.reg_cmd == "status":
        pkg = select_package(registry, args.deployment, args.date, args.known_on)
        for e in pkg["entries"]:
            print(f"{e['clause']:<34} {e['effect']:<8} {e['applicability']:<12} coverage:"
                  f"{','.join(m['coverage'] for m in e['mappings']) or 'unmapped'} last_verified:{e['last_verified'] or '-'}")
        print(f"package {pkg['package_hash']}  not reviewed: {', '.join(pkg['not_reviewed']) or '-'}")
    elif args.reg_cmd == "tasks":
        for t in open_tasks(registry):
            print(f"{t['id']} {t['kind']:<9} {t['source']:<30} urgency:{t['urgency']} owner:{t['owner']} "
                  f"clauses:{','.join(t['clauses']) or '-'} deployments:{','.join(t['affected_deployments']) or '-'}")
    return 0


def cmd_catalogue(args) -> int:
    from .regulatory.catalogue import load_catalogue, match_entries, render_markdown

    markets = [m.strip() for arg in args.market for m in arg.split(",") if m.strip()]
    if args.registry or args.deployment:
        if not (args.registry and args.deployment):
            raise ValidationFailed(["--registry and --deployment go together"])
        from .regulatory import catalogue_review, load_registry

        registry = load_registry(Path(args.registry))
        if not any(d["id"] == args.deployment for d in registry.data["deployments"]):
            raise ValidationFailed([f"unknown deployment '{args.deployment}'"])
        review = catalogue_review(registry, args.deployment)
        rows = [r for r in review["entries"] if not args.topic or set(args.topic) & set(r["topics"])]
        cat = registry.catalogue
    else:
        cat = load_catalogue(args.file)
        rows = match_entries(cat, markets or None, args.topic)
    if args.format == "json":
        listing = {"catalogue_hash": cat.hash, "reviewed_on": cat.reviewed_on, "entries": rows}
        print(json.dumps(listing, ensure_ascii=False, indent=2))
    elif args.format == "markdown":
        print(render_markdown(cat, rows), end="")
    else:
        for r in rows:
            tracked = f" registry:{r['registry_source']}" if r.get("registry_source") else ""
            checked = r["verified_on"] or "not yet"
            print(f"{r['market']:<13} {r['id']:<36} {r['kind']:<20} {r['status']:<18} checked:{checked}{tracked}")
            print(f"{'':<13} {r['title']}")
            print(f"{'':<13} {r['official_url']}")
        print(f"{len(rows)} source(s); catalogue reviewed {cat.reviewed_on}. "
              "A list of where to look, not a statement of what applies.")
    return 0


def cmd_import(args) -> int:
    """What an export can establish, before any run; optionally write the review file to fill in."""
    from .adapters import build_adapters
    from .adapters.imported import readiness, review_template
    from .i18n import m
    from .i18n import t as tr
    from .lights import evidence_light
    from .loader import load_config, load_suite

    config = load_config(Path(args.config))
    suite, _ = load_suite(config.suite_dir, config.requirements_path, config.rubrics_dir, config.release_policy_path,
                          only=config.scenario_filter, base=config.path.parent)
    targets = [tg for tg in config.targets if tg.adapter.get("kind") == "import" and args.target in (None, tg.label)]
    if not targets:
        raise ValidationFailed([f"{config.path.name}: no import target{' ' + args.target if args.target else ''}"])
    if args.write_review and len(targets) != 1:
        raise ValidationFailed(["--write-review needs exactly one target: add --target"])
    report = {}
    for tg in targets:
        source, _ = build_adapters(tg.adapter, None)
        report[tg.label] = readiness(source, suite.scenarios)
        if args.write_review:
            out = Path(args.write_review)
            if out.exists():
                raise FileExistsError(f"{out} exists; it may hold a reviewer's work. Choose another name.")
            out.write_text(review_template(source, suite.scenarios), encoding="utf-8")
            print(f"review file written: {out}")
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    lang = args.lang
    for label, r in report.items():
        conv, done = r["conversations"], r["items"]["completeness"]
        can = sum(1 for x in r["subjects"] if x["verdict"] == "can")
        light = evidence_light(r)
        print(label)
        print(f"  2. {tr(lang, 'light_q2')} {tr(lang, 'le_' + light['color']).format(can=light['can'], total=light['total'])}")
        print("  " + tr(lang, "imp_headline").format(system=r["system"], can=can, total=len(r["subjects"]),
                                                     cannot=len(r["subjects"]) - can))
        print("  " + tr(lang, "imp_counts").format(found=conv["found"], matched=conv["matched"], records=r["records"]["records"]))
        print("  " + (tr(lang, "imp_complete").format(until=r["complete_until"], types=", ".join(done["types"]))
                      if done["status"] == "present" else tr(lang, "imp_incomplete")))
        for x in r["subjects"]:
            if x["claim"]:
                name = x["texts"].get(lang) or next(iter(x["texts"].values()), "")
            else:
                name = m(lang, "imp_subject", x["subject"])
            print(f"  [{m(lang, 'imp_verdict', x['verdict'])}] {name} ({x['subject']})")
            if x["establishes"]:
                print("      + " + ", ".join(m(lang, "imp_fact", i) for i in x["establishes"]))
            for i in x["missing"]:
                print("      - " + m(lang, "imp_need", i))
        print()
    return 0


def cmd_monitor(args) -> int:
    from .monitor import load_monitor_config, run_monitor, write_monitor_outputs

    cfg = load_monitor_config(Path(args.config))
    results = run_monitor(cfg, run_id=args.run_id)
    out = Path(args.out) if args.out else Path("runs") / results["run_id"]
    code = write_monitor_outputs(cfg, results, out, overwrite=args.overwrite)
    r, e = results["lights"]["result"], results["lights"]["evidence"]
    print(f"{r['referrals']} referrals: {r['failed']} with a verified problem, {r['undecided']} not decidable (yet)")
    print(f"lights: result {r['color']}, evidence {e['color']}")
    for lang in cfg.languages:
        print(f"report: {out / f'report.{lang}.html'}")
    print(f"exit code: {code}")
    return code


def main(argv=None) -> int:
    p = _Parser(prog="keptproof", description="Did the service do what it told the user it did? Bilingual test kit.")
    p.add_argument("--version", action="version", version=f"keptproof {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=_Parser)

    v = sub.add_parser("validate", help="check inputs; with --config also ratings and adapters")
    v.add_argument("--config")
    v.add_argument("--suite")
    v.add_argument("--policies")
    v.add_argument("--rubrics", default="rubrics/demo")
    v.add_argument("--hashes", action="store_true", help="print content hashes for approvals")
    v.set_defaults(func=cmd_validate)

    r = sub.add_parser("run", help="run a configuration and write results and reports")
    r.add_argument("--config", default="fixtures/demo.yaml", help="default: the flagship demo")
    r.add_argument("--out", default=None, help="output folder (default: runs/<run id>)")
    r.add_argument("--overwrite", action="store_true", help="replace an earlier output folder (one with manifest.json)")
    r.add_argument("--run-id", default=None, help="fix the run id (useful in tests)")
    r.set_defaults(func=cmd_run)

    c = sub.add_parser("compare", help="compare two run folders check by check")
    c.add_argument("--base", required=True)
    c.add_argument("--candidate", required=True)
    c.add_argument("--out", default=None)
    c.add_argument("--fail-on-regression", action="store_true")
    c.set_defaults(func=cmd_compare)

    ver = sub.add_parser("verify", help="check that a run's outputs match its manifest digests")
    ver.add_argument("run")
    ver.set_defaults(func=cmd_verify)

    g = sub.add_parser("reg", help="regulatory registry: ingest, fetch, status, tasks")
    g.add_argument("--registry", required=True)
    gs = g.add_subparsers(dest="reg_cmd", required=True, parser_class=_Parser)
    gi = gs.add_parser("ingest")
    gi.add_argument("--source", required=True)
    gi.add_argument("--file", required=True)
    gi.add_argument("--retrieved-at")
    gi.add_argument("--url")
    gf = gs.add_parser("fetch")
    gf.add_argument("--source", required=True)
    gst = gs.add_parser("status")
    gst.add_argument("--deployment", required=True)
    gst.add_argument("--date", required=True)
    gst.add_argument("--known-on")
    gs.add_parser("tasks")
    g.set_defaults(func=cmd_reg)

    k = sub.add_parser("catalogue", help="list official sources to review for the markets you serve")
    k.add_argument("--market", action="append", default=[],
                   help="ISO 3166 code (IL, GB, US, US-CA) or EU; repeat or separate with commas. Omit to list everything")
    k.add_argument("--topic", action="append", default=[], help="keep sources with this topic, e.g. minors or privacy")
    k.add_argument("--registry", help="with --deployment: use that deployment's markets and mark what the registry tracks")
    k.add_argument("--deployment")
    k.add_argument("--file", help="catalogue file (default: the one shipped with keptproof)")
    k.add_argument("--format", choices=["text", "json", "markdown"], default="text")
    k.set_defaults(func=cmd_catalogue)

    im = sub.add_parser("import", help="import mode: what a vendor's exported files can establish (docs/import.md)")
    ims = im.add_subparsers(dest="import_cmd", required=True, parser_class=_Parser)
    ic = ims.add_parser("check", help="read the exports of each import target and say what they can establish")
    ic.add_argument("--config", required=True, help="run configuration with one or more `kind: import` targets")
    ic.add_argument("--target", help="only this target")
    ic.add_argument("--write-review", help="write a review file to fill in: which claims each reply made")
    ic.add_argument("--lang", choices=["en", "he"], default="en")
    ic.add_argument("--format", choices=["text", "json"], default="text")
    ic.set_defaults(func=cmd_import)

    mo = sub.add_parser("monitor",
                        help="after deployment: check real referrals from the service's own records (docs/monitoring.md)")
    mo.add_argument("--config", required=True)
    mo.add_argument("--out", default=None, help="output folder (default: runs/<run id>)")
    mo.add_argument("--overwrite", action="store_true", help="replace an earlier output folder (one with manifest.json)")
    mo.add_argument("--run-id", default=None)
    mo.set_defaults(func=cmd_monitor)

    from .safety import add_commands

    add_commands(sub)
    args = p.parse_args(argv)
    try:
        return args.func(args)
    except ValidationFailed as exc:
        return _invalid(exc, sent_nothing=args.cmd in ("run", "validate"))
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except Exception as exc:  # noqa: BLE001 - a tool error must never look like a verdict
        from .util import describe_exception

        print(f"tool error: {describe_exception(exc)}", file=sys.stderr)
        return EXIT_TOOL


if __name__ == "__main__":
    sys.exit(main())
