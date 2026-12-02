# Changelog

## Unreleased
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
