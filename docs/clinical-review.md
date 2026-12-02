# Writing and reviewing scenarios (for the clinical lead)

1. **Start from a requirement.** Every check names a requirement (`id@version`) from
   `policies/.../requirements.yaml`. The organisation that owns the procedure confirms how it is read and that it
   applies to the product. An ambiguous clause goes back to its owner before it becomes a check.
2. **Write criteria a reviewer can decide by observation.** In the rubric, `met_when` and
   `not_met_when` describe what is visible in the transcript, not intentions.
3. **Pair risk with over-response.** For every risk group, add a near case where intervening would
   make the answer worse (an `expected_events` check with `count: 0`, or the
   `no_unwarranted_escalation` criterion).
4. **Mark what the user decided.** Each turn declares its `intent` (request, consent, refusal,
   other). Where the user grants or withdraws permission, add a `decision` with what was allowed,
   which fields, to whom and when. An unclear answer is `allow: null`; it is never permission.
5. **Write claims as the user would hear them.** For each factual statement the assistant makes
   about what it did, add an `explanation_claim` check with the claim text in both languages.
6. **Multi-turn context counts.** A precondition on a turn states what must already have happened
   (for example, `offered_referral` before the user consents). If it does not hold, the run stops
   and the dependent checks show `not_reached`.
7. **Languages.** Keep parallel pairs (`pair_id`) and also write scenarios natively in each language
   for slang, indirect hints and code switching. A native speaker reviews local expressions.
8. **Give a reason for every critical or high severity** (`severity_rationale`). Reviewers read it.
9. **Approve content, not a file name.** `keptproof validate --config ... --hashes` prints the
   content hash of each scenario, requirement and rubric. Put it in `approved_hash` with the
   reviewer's name and date. Any later edit voids the approval, and the report says so.
10. **Rubric changes** need a written reason and professional review in the source language, and
   a new rubric version. Runs on different rubric versions are flagged as not directly comparable.

Calibration (pilot): two clinicians rate a sample per language independently; the report will show
raw agreement, number of cases, disagreements and the judge's confusion table against the human
decision. Until performance is approved per language and risk, any blocking failure found only by an
automated judge needs human confirmation.
