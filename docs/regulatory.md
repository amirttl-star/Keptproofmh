# Regulatory registry (first edition)

The registry ties test results to the requirements an organisation decided apply to a deployment.
It records decisions; it does not make them. Clause summaries in the demo registry are working
summaries for testing the software, not legal text and not legal advice.

## What it holds

`registry/<name>/registry.yaml`:

- **sources**: authority, market, official URL, how it is collected (`manual` or `federal_register`),
  owner, review frequency.
- **clauses**: one entry per clause version, with status (`draft`, `final`, `repealed`, ...),
  original text, optional working translation, `effective_from` / `effective_until`, and
  `recorded_on` (when the organisation learned of this version).
- **deployments**: a questionnaire per deployment (markets, user ages, channels, data flows,
  languages, ...), a version number, and what was explicitly not reviewed.
- **applicability**: per deployment and clause version, `applies` / `does_not_apply` / `undecided`,
  with reasoning or missing facts, the questionnaire version it was made against, and who approved it.
- **mappings**: which requirement and checks cover a clause, by what method, and how much (`full`,
  `partial`, `unmapped`).

State that changes as sources are collected (snapshots, tasks, fetch status) lives in
`registry/<name>/state/` and is not edited by hand.

## Two time axes

A package is selected for a deployment, a **reference date** (which clauses are in force) and a
**known-on date** (what the organisation had recorded by then). The same reference and known-on
dates always give the same package and the same `package_hash`, so a past report can be reproduced.

## Rules

- A new clause version has no applicability until someone decides it; it is shown as undecided.
- Unknown user ages or customer location keep a clause undecided and are named as missing facts.
- If a deployment's questionnaire changes (a new market, channel or age group), earlier decisions
  are void and every clause asks for an applicability review against the new version.
- A repealed or postponed clause changes packages for later reference dates only.
- Collecting the same text twice stores one copy and opens no new task. A change in a title or
  layout only is logged as technical. A change in substance opens one review task naming the changed
  clauses, the affected deployments and the checks mapped to them.
- A failed collection never counts as "no change". The report shows update coverage as missing,
  and two failures in a row open an incident task.

## Commands

```bash
keptproof reg --registry registry/demo status --deployment demo.support-web --date 2026-12-02
keptproof reg --registry registry/demo ingest --source demo.dp03 --file new-text.txt
keptproof reg --registry registry/demo fetch --source us.federal-register.health-ai   # needs network
keptproof reg --registry registry/demo tasks
```

A run configuration can name a registry, deployment and dates under `regulatory:`. The report then
lists each clause with its effect at the reference date, applicability, the linked test result,
coverage, when the source was last verified, and the actions still open.
