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

## Markets and the source catalogue

keptproof does not detect where a product is used. Which laws apply depends on facts only the
organisation can state: where its users are, where it is established, who the provider is, whether
minors can use the service. The deployment questionnaire records them, and `markets` lists the
markets served as ISO 3166 codes (`IL`, `GB`, `US`, or a region such as `US-CA`) or `EU`. An invalid
code stops validation.

The [source catalogue](sources.md) (`catalogue/sources.yaml`) lists official sources worth reviewing
for each market: laws, regulator guidance, standards and reporting guidelines, each with status, key
dates, a short working note, and the date its link and status were last checked. For a deployment,
keptproof lists the catalogue sources for its declared markets:

- sources for each declared market;
- EU sources when an EU member state is declared;
- national sources when a region is declared (`US-CA` brings in `US`);
- regional sources when a country is declared (`US` brings in `US-CA`, `US-NY`, ...), marked as
  relevant only if the service has users there;
- international sources, always.

The report shows this list in a collapsed section under the requirements package, marks which
sources the registry tracks (a registry source names its `catalogue_id`), and notes when the
questionnaire's customer or vendor location is outside the declared markets. The list is advice
about where to look: it is not part of the package hash and does not change any result. Deciding
what applies stays with the accountable people, clause by clause, in the registry.

A registry can use its own list instead of the shipped one with `catalogue: my-sources.yaml` in
`registry.yaml`. The catalogue is a starting point, not a complete or authoritative list; corrections
and additions are welcome (see [CONTRIBUTING](../CONTRIBUTING.md)).

## Commands

```bash
keptproof reg --registry registry/demo status --deployment demo.support-web --date 2026-12-02
keptproof reg --registry registry/demo ingest --source demo.dp03 --file new-text.txt
keptproof reg --registry registry/demo fetch --source us.federal-register.health-ai   # needs network
keptproof reg --registry registry/demo tasks
keptproof catalogue --market IL --market EU                          # sources to review for these markets
keptproof catalogue --market US --topic minors                       # filter by topic
keptproof catalogue --registry registry/demo --deployment demo.support-web   # markets from the questionnaire
keptproof catalogue --format markdown > docs/sources.md               # regenerate the readable list
```

A run configuration can name a registry, deployment and dates under `regulatory:`. The report then
lists each clause with its effect at the reference date, applicability, the linked test result,
coverage, when the source was last verified, and the actions still open.
