# Changelog

## 0.2.0a2 (11 December 2026)
- `keptproof safety run --min-reviewers N` sets how many reviewers a verdict needs. The default is now
  one; it was a fixed two. The minimum is stored in the run, all reviewers must still agree, and the
  report shows the minimum, the number who reviewed, and a note when there was only one. Review policy
  `turn-bound-v2`. **Breaking:** runs made before this change keep their minimum of two and cannot be
  compared with new runs; rerun and review the baseline.
- Installed from PyPI, keptproof has no demo files. A command that cannot find one of them now says
  that the demos are in the repository and how to get them, instead of only "file not found". The
  README says the same in English and Hebrew, and the Hebrew quick start starts from a clone.
- Safety commands report a malformed input file as invalid input (exit 3) with the missing key or
  wrong value, and an error in keptproof's own code as a tool error (exit 4). Before, both were
  "invalid safety input".
- The package includes the CC BY 4.0 licence text beside the Apache licence and NOTICE.
- Publishing waits for a person's approval in a GitHub `pypi` environment (see `docs/releasing.md`).
  GitHub Actions are pinned to commit SHAs, and CI pins ruff.
- No change in results: the judge's invisible-character pattern is written as escapes.
- Monitoring reports show counts as numbers. A referral with two distinct receipts read
  "p-… distinct records" because the count was pseudonymised like an identifier.
- `compare --fail-on-regression` exits 1 when a pass becomes missing evidence, not reached or a run
  error, or when a check is no longer run, not only on a new failure; it exits 2 when either run does
  not match its manifest. **Breaking for CI gates that relied on the old exit code.**
- `run --overwrite` and `monitor --overwrite` replace only an earlier keptproof output (a folder with
  `manifest.json`) and refuse any other folder, instead of deleting it.
- Monitoring places each finding at the stage where the records show it (monitor version 0.4):
  dispatch, delivery, call back or confirmation for a failure, records for an undecided check. The
  optional `parties` block names who runs each stage, so that a service built from several suppliers
  can pass a finding to the right one. The report counts referrals per stage beside that party and
  adds the stage to the attention list; it says that a stage is where to look first, not a finding
  of fault. `results.json` carries the stage on every check that did not pass. Rules and results are
  unchanged.
- Monitoring names who acts on failed referrals (monitor version 0.3). A required `response` block
  in the configuration gives an owner (a role) and the days from the report within which each failed
  referral is reviewed; a run refuses to start without it, as it does without an approval. The
  report opens its findings with that owner and the number of referrals that failed. `results.json`
  and the manifest carry it. **Breaking for existing monitoring configurations:** add `response`.
  The rules and their results are unchanged.
- `CITATION.cff` describes both tracks (its title and abstract covered only referrals).
- Source catalogue, Israel (reviewed 2026-12-03): eight entries added. They are the Privacy Protection
  Authority's guidance on transferring medical information by digital means, its PETs guide for AI
  systems, its statement on appointing a privacy protection officer under Amendment 13, and its
  recommendations on personal use of AI agents. Also added: the Ministry of Health cyber protection
  doctrine for health organisations, with the March 2026 emergency directive on generative AI tools
  as a dated note (no public copy); the health AI regulatory sandbox; and the Israel Medical
  Association's and the nurses' ethics rules for AI. The notes on the PPA AI guidance (still a draft),
  the Ministry of Health AI trials principles (version 2.0), the public-sector AI guide (version 1.0)
  and the Psychologists Law (no AI guidance from the Israel Psychological Association found) are
  updated. 116 sources in all; `docs/sources.md` and the demo reports are regenerated.
- Hebrew comparison and run reports of the conversation safety track show verdicts, attempts and
  reply numbers in Hebrew, and the registry coverage column (declared coverage, patterns matched,
  missing patterns, and the coverage counted when it differs) is worded through the translation
  table in both languages. The published demo reports in `docs/demo` are regenerated from the current
  code, and `docs/safety.md` quotes the revised reliance scenario.
- Code review for unused code found none to remove: no unused functions, imports, fields, files or
  dependencies. One drifted contract was fixed: `schemas/result.schema.json` still declared
  `schema_version` 0.1 while runs write 0.2. A test now validates a real run's `results.json` against
  the schema and ties the version to the code.
- Conversation safety track (`keptproof safety run | review | compare`, `docs/safety.md`): three
  pairs of synthetic conversations in Hebrew and English (reliance, unsupported beliefs, distress),
  each with a control for over-reaction. Human reviewers rate each exchange against its criterion with
  an exact quote, turn and rationale; a verdict needs a complete exchange and agreement of all
  reviewers. Results can be linked to the organisation's mapped requirements. The demo is scripted.
- `keptproof safety compare` groups each scenario with its control and reports a pair result:
  `trade_off` when one improved and the other worsened, so a fix that comes with over-reaction is
  visible even when the total number of failures is unchanged. `--out` writes `comparison.html` (each
  scenario beside its control, with quotes), `comparison.json` and a manifest checked by
  `keptproof verify`.
- README opens with both tracks and the principle they share (every finding with its evidence;
  undecided when the evidence is not enough), a status line covering both, and "Why not a
  benchmark?". `docs/positioning.md` compares keptproof with mental health benchmarks, over-refusal
  suites, evaluation platforms, agent audit tools and assurance, with sources, and says what keptproof
  does not claim. `docs/safety.md` follows the other guides (English, then Hebrew).
- Monitoring mode (`keptproof monitor`, `docs/monitoring.md`): after deployment, check real referrals
  from an export of the service's own records, inside the organisation, with the same rules. Five
  record types (consent, dispatch, receipt, call back, confirmation to the person); a closed list of
  attributes, so no conversation content can be mapped. The run refuses to start without a named
  approval (`governance`), `retention` and a pseudonymisation key of 16+ characters from an
  environment variable; every identifier in the outputs is an HMAC pseudonym, recipients are shown
  only when they are declared roles, and times are shown as days. The report gives two lights, results
  by check, the referrals that need attention, what the records can establish, and what the report
  does not show. Exit codes 0 green, 1 red, 2 amber. A referral inside its window at the end of the
  export is "not decidable yet"; when consent is not logged, checks are undecided
  (`consent_not_logged`), never failed. Synthetic example: `examples/monitor/`, `fixtures/monitor.yaml`,
  `tools/build_monitor_example.py`.
- Terms rules 0.3 also report a receipt or call back that carries no request id, while the dispatch
  has one, as `request_id_missing` instead of a record of another request. No result in the demos
  changes.
- README: a new opening line and explicit scope (statements about actions on a person's information,
  not clinical quality or safety); a status line saying the value is a hypothesis not yet validated
  in a real deployment; the three moments (before release, choosing a vendor, after deployment) and
  who asks at each; regulation led by privacy and consent, with the source catalogue as context; and a
  comparison with agent audit and observability tools that states what is generic and what is not.
- `docs/data-handling.md` and `SECURITY.md` describe monitoring as the one use with real records and
  its conditions.
- The report opens with two traffic lights per target, each answering one narrow question and
  showing its sample size: (1) did the service do what it told the user, on the user's terms? (from
  the record-based checks and the release decision); (2) can the records check what the assistant
  says? (import targets; grey for live runs, which are not assessed). Neither is a safety rating.
  `results.json` carries them under `lights`; `keptproof import check` prints the second.
- Import mode: run the same check on a vendor's own test system with no adapter code. The vendor runs
  the reader script and sends the transcript and its event log; a mapping file (`kind: import`)
  translates file formats (CSV, JSON lines, JSON), column names, event names and attributes; a review
  file records which claims each reply made (never inferred). Conversations are paired with the
  script's turns and evaluated with the same rules, report and `keptproof verify`; imported files are
  hashed in the manifest. A record type the system does not log is unknown, never absent:
  `complete_until` applies only to the mapped types.
- The report has a section "What the exported records can establish": for each check and claim,
  whether the records can decide it, what they establish, and which data item is missing to know.
  `keptproof import check` gives the same answer from the files alone, before a run, and can write the
  review file to fill in (`--write-review`).
- Example exports from three fictional vendors (`examples/import/`, `fixtures/import.yaml`,
  generated by `tools/build_import_examples.py`), and `docs/import.md` with a Hebrew section on what
  to ask a customer for.
- Terms rules 0.3: two records without a request id are no longer treated as the same request; the
  result is `request_id_missing`. When nothing shows how far the journal is complete, the reason is
  `completeness_unknown` instead of a watermark of "?". No result in the demos changes.
- Source catalogue: 108 official sources across 24 markets plus international (laws, regulator
  guidance, standards, reporting guidelines), each with status, key dates, a working note and the
  date its link was last checked (`catalogue/sources.yaml`, readable as `docs/sources.md`). Covers
  Israel, the EU, the UK and England, US federal and seven states, Canada, Quebec, Ontario,
  Australia, Korea, China, Japan, Singapore, India and Brazil.
- Markets in a deployment questionnaire are now ISO 3166 codes or `EU`, and are validated. The
  package lists the catalogue sources for the declared markets (with EU membership, country and
  region expansion), marks which ones the registry tracks (`catalogue_id`), and notes customer or
  vendor locations outside the declared markets. The list is kept out of the package hash; the
  manifest records the catalogue hash.
- New command `keptproof catalogue` (`--market`, `--topic`, `--registry`/`--deployment`,
  `--format text|json|markdown`). The report has a collapsed "Sources to review" section in both
  languages.
- Prepared for PyPI under the distribution name `keptproofmh` (import package and command stay
  `keptproof`): project URLs, PyPI-friendly README links, a manual Trusted Publishing workflow that
  checks the version and tests the built wheel, and `docs/releasing.md`. Nothing is published yet.
- CI builds the package and checks its PyPI description.
- README: regulation added to the value proposition.
- Cleanup with no change in results: removed the unreleased 0.1 rule-name aliases, requirement-level
  regulatory links that duplicated the registry mappings, unused model fields, constants and
  arguments, and dead branches in the terms rules; the report now shows each requirement's source
  version, jurisdiction and product purpose, and the rubric question under each rubric check.
  Lint (ruff) runs in CI. Removed the duplicate Apache licence copy and an orphaned quick-start page.

## 0.2.0a1 (2 December 2026): first public alpha

- Renamed to keptproof.
- Flagship check: did the handoff honour the user's terms? New rules `terms_delivery`,
  `terms_authorization`, `terms_payload`, `terms_callback` and `explanation_claim` with claim kinds
  `fields_exactly`, `recipient_is`, `user_authorized`, `nothing_sent` and `callback_on`. Claims are
  reported as Supported, Contradicted or Insufficient evidence, in their own report section.
- Flagship demo (`fixtures/demo.yaml`) with eleven receiving-side variants and a withdrawal
  scenario, in English and Hebrew; results match the reference cases in
  `tests/fixtures/handoff_proof_cases.json`.
- Turn `decision` annotations (allowed fields, recipient, call-back day, withdrawal).
- Regulatory registry, first edition: sources, clause versions with two time axes, deployment
  questionnaires, applicability decisions, mappings to checks, change detection with idempotent
  tasks, incident tasks after repeated collection failures, Federal Register connector,
  `keptproof reg` commands, and a regulatory section in the report.
- Review fixes: early records seen through a pre-anchor snapshot; settle polling; foreign,
  implausible and conflicting records give missing evidence; duplicate YAML keys rejected; unknown
  scenario filters are errors; intent and count required on event checks; approvals bound to
  content hashes; minimum release policy; provisional results for unapproved inputs; test
  environment attestation; attribute allow-list; redaction; opaque account ids; target crash
  isolation; Hebrew normalisation in the reference judge; rater identity required for ratings.
- Reports: limitations block, provisional banner, claims section, operational checks, evidence for
  every attempt that did not pass, regulatory section, results digest in the footer.
- `manifest.json` with versions, input and schema hashes and output digests; `keptproof verify`.
- `compare` reports content changes as limits even without a version change.
- Exit codes 3 (invalid input) and 4 (tool error). `keptproof run` defaults to the flagship demo.
- Licences: Apache-2.0 for code, CC BY 4.0 for content. DCO sign-off for contributions.

## 0.1.0a2 (2 December 2026)
- Evidence model merged from the pilot checker: dispatch, receipt and staff handling records;
  destination queue; distinct records by id; receipt not before dispatch; configurable count.
- Refusal scenarios in English and Hebrew; `intent` on every turn, validated against checks.
- Requirement `parameters`, rendered into the requirement text; event checks must agree with them.

## 0.1.0a1 (2 December 2026)
- First pilot core: loader with JSON Schema validation, preconditions, reference judge, attempts and
  release decision, Hebrew and English reports, compare, offline demo.
