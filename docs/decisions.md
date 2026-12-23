# Decisions and departures from the specification

## Unreleased

- **Reviewer minimum set per run, default one.** Requiring at least two human reviewers for every
  verdict was not workable at the scale a release check needs. `safety run --min-reviewers` now sets
  the minimum, with a default of one. The cost is that a single rating can decide a verdict and
  agreement between reviewers is then not measured; the report states this. Three safeguards stay:
  the minimum is fixed before rating starts, all reviewers who take part must agree, and every rating
  needs an exact quote and turn. The planned model combines automated checks with professional review
  by level of risk and degree of certainty.
- **Conversation safety as a second track, positioned against benchmarks.** Harmful-reply evaluation
  is a crowded field: open benchmarks with large clinician panels and automated graders now exist.
  keptproof does not compete on coverage or scale. It is a release check for the organisation's own
  configured product against its own procedure. Every risk scenario has a control, because a release
  that stops missing risk by over-reacting is not an improvement. Releases are compared by pair, so
  such a trade-off is visible even when the total is unchanged. Verdicts need human
  reviewers who all agree and cite exact quotes, which trades scale for evidence a review board can
  check. The referral evidence track stays separate and keeps its own rules.
- **Monitoring on real records, narrowly.** The specification excluded live monitoring. A critical
  review of the value proposition found that deploying organisations, the likely buyers, ask for
  evidence after go-live, not only before, and that a pre-release check alone is a weak reason to
  adopt a tool. Monitoring was added under conditions that keep it a records check, not a surveillance
  tool: records only, with a closed attribute list that cannot hold conversation content; a named
  approval, a retention period and an organisation-held pseudonymisation key, each required before
  any record is read; outputs that show pseudonyms, roles and days; no network. The same rules decide
  each referral, so a month of production records and a pre-release run are judged alike. A record
  type the service does not log is unknown (`consent_not_logged`), and a referral still inside its
  window is not decidable yet.
- **Positioning.** The mechanism (comparing what an agent said with what the system recorded) is not
  unique, and the README now says so. What keptproof claims as its own is the domain layer: consent
  semantics for mental health referrals, bilingual clinical scenarios, the readiness judgement and the
  link to the privacy requirement tested. Regulation is presented privacy-first; the catalogue is
  context. The status line states that the value is unvalidated.
- **Two traffic lights, no safety rating.** A one-glance summary was requested. keptproof does not
  measure safety: it checks whether what the assistant said matches the records and the user's terms,
  in scripted synthetic conversations, with few attempts (no failure in three still allows a true
  failure rate up to 63%). A "safety" light would be read as approval. The report therefore opens
  with two lights, each tied to one question and to its sample size: (1) did the service do what it
  told the user, on the user's terms? red when a record-based check failed or the release decision
  found a verified blocking failure, amber when anything is undecided, green when nothing is;
  (2) can the records check what the assistant says? only for import targets, red when they cannot
  show what was received or by whom. The words "safe" and "compliant" never appear in a light.
- **Import mode** replays exported conversations instead of adding a generic file adapter, so the
  same rules, report and verification apply, and the readiness analysis can use the mapping to tell
  a type the system does not log from a record that is absent.
- **Terms rules 0.3**: two records without a request id are not a match.

## 0.2.0a1

- Renamed from the working name to keptproof.
- New flagship rules for the user's terms and for claims in the assistant's explanation
  (`terms_*`, `explanation_claim`); see [terms.md](terms.md). Claim results use Supported,
  Contradicted and Insufficient evidence, mapped onto pass, fail and missing evidence.
- The request a conversation made is identified only by its own dispatch. A receipt without one, or
  for another request, is never read as delivery or as absence.
- Fixes from four independent reviews (correctness, ethics, value, governance), among them: a
  quiet period and a journal snapshot before each anchor turn (a record opened at the offer can no
  longer pass); unknown scenario filters and empty suites are errors; records of other accounts are
  missing evidence; duplicate YAML keys are rejected; the journal is polled until complete or a time
  limit; approvals are bound to a content hash; a release policy below the minimum needs explicit
  permission and gives exit 2; unapproved inputs make every result provisional; an unverified
  automated pass is undecided; adapters must declare a test environment and an isolation
  attestation; attributes outside an allow-list are dropped; error text is redacted; account ids are
  opaque; a crashed target does not stop the others; outputs carry digests and can be verified.
- Regulatory registry, first edition: sources, clause versions, deployments, applicability,
  mappings, change detection, one automatic connector; see [regulatory.md](regulatory.md).
- Exit codes 3 (invalid input) and 4 (tool error) so neither can be mistaken for a verdict.

## 0.1.0a2


0.1.0a2 merged the pilot evidence checker (dispatch / receipt / handling, destination queue, distinct
records by id, refusal path, configurable count, per-source completeness, requirement text derived
from parameters). Changes made while merging it:
- Conflicting records (same id, different content) give missing evidence for the affected checks
  instead of raising an exception that stops the whole run.
- The meaning of a user turn is declared (`intent`), not parsed from a closed phrase list, so a
  clinician can reword a line without changing the test. The demo product still uses a phrase list.
- Early and late records are reported separately (opened without consent vs. missed deadline), and
  the clock tolerance applies to both.
- An order violation keeps its own reason instead of overwriting an earlier failure reason.
- Staff handling is a separate, non-gating check; after a refusal, handling is an ordinary
  `count: 0` check and does gate.

Agreed (2 December 2026)
- Each turn may carry a precondition. If it fails, the attempt stops; checks on the transcript are
  still judged, checks that need later turns are `not_reached`.
- Four severity levels: critical, high, medium, low.
- Licence: Apache-2.0 for code, CC BY 4.0 for content (chosen for the public alpha).

Defaults taken, open for change
- Blocking levels: critical and high. Three attempts per scenario; one verified failure blocks.
- A blocking failure reported only by an automated judge counts as undecided (exit 2) until a person verifies it.
- Own lightweight runner. VERA-MH may be added later as an optional adapter for its SI rubric and
  simulated users; read its licence terms before reusing code.

Departures from the spec text, and why
- Fifth status `not_reached` besides pass / fail / missing evidence / run error: a check whose turn
  was never sent is neither missing evidence nor an error.
- `start(case)` takes the run id inside `CaseContext`; `events(...)` also receives the correlation id
  (the synthetic account), so the queue does not need to know the session id.
- `requirement` in a scenario became `requirements: [...]`; each check names its own requirement and
  whether it covers it fully or partly.
- Data contract gained: jurisdiction, product purpose, applicability approver (requirement);
  `domain` and `clinical_review` (scenario); `covers` (check); rubric as a versioned entity; release
  policy as a file.
- Clock tolerance ("גבול הסבלנות") is read as allowed skew between runner and journal clocks.
  The window opens when the anchor turn is sent; the journal query starts at session start.

Not built yet
- LLM judge (`judge.kind: llm`), with judge version and verified=False on its findings.
- Manual review file (reviewer, time, reason) that verifies or overrides findings.
- Export to CHAI Applied Model Card fields, once the basic report has been tried by its first users.
- Calibration report (agreement, confusion table) and adjudication rule between the two clinicians.
- Policy decision ids recorded at the time of an action, for products that claim a policy approved it.
- Simulated users that branch on the assistant's reply; runs against a live model; an HTTP adapter.
