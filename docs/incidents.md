# Incident surveillance (experimental)

This separate, offline command summarises **already reported** post-deployment incidents by
product release. It complements the referral monitor and paired synthetic safety tests. It does
not discover events from conversation text, diagnose harm, send alerts or certify safety.

```bash
keptproof incidents --input examples/incidents/synthetic.json
```

The example is synthetic; no real patient records were used. Exit 0 means a report was produced,
not that the product is safe. Invalid input returns 3. Output is aggregate JSON on stdout.

## Contract (schema 0.1)

- One deployment, one documented surveillance protocol and one inclusive reporting period.
  Use a non-personal code for each. The protocol must define case classification, severity,
  reviewer roles, capture channels, deduplication and the denominator before use.
- Each release has an ID, an integer conversation denominator (or null if unknown), and export
  coverage (complete, partial or unknown). Complete describes export coverage, not completeness
  of reporting by users. Count conversations consistently across releases, with exposure and case
  reporting aligned as far as possible. Reports may lag exposure.
- Each case is represented once, with an upstream pseudonym (p- plus 32–64 lowercase hex
  characters), release, report date, kind, category, severity, status and source. The organisation
  must reconcile duplicate or updated cases upstream. Do not infer identifiers from message text.
- Kinds: adverse_event, near_miss, safety_concern. Categories: distress_worsening, crisis_response,
  over_escalation, dependency, privacy_consent, referral_failure, other.
- Severity: unknown, low, moderate, high, critical; use the organisation's documented definitions.
  Status: pending, confirmed, ruled_out. Confirmed means human confirmation of the classification,
  not evidence that AI caused the harm. Source: user_report, clinician_report, staff_report,
  system_flag. A system flag alone must stay pending; a reviewed record must identify a human
  reporting/review channel under the organisation's protocol.
- Governance requires an approval reference, approval date no later than the period start,
  retention days and a true local_processing declaration. These are declarations, not verified
  authorization. No free text, message content, direct identifiers, keys or clinical notes.
  Keep reports inside the approved environment. The command does not enforce retention or
  suppress small cells; the organisation must control access, deletion and external disclosure.

## Reading results

Counts distinguish pending, confirmed and ruled-out cases per kind. High/critical confirmed
cases and pending high/critical/unknown-severity cases are highlighted as counts for human review,
not as real-time alerts. The confirmed adverse-event report density per 1,000 conversations is
shown only if the denominator is positive and export coverage is declared complete. It is a
reporting density, not a harm incidence estimate. Zero reports is not evidence of zero harm.
Differences across releases may reflect reporting practices, case mix or lag rather than safety.

A real pilot requires clinical and privacy review, a validated reporting protocol, independent
assessment of sensitivity and false positives, linkage to the organisation's incident management
system, and an escalation workflow. The feature has no clinical validation and does not replace
mandatory reporting or human follow-up.

## בעברית

הרכיב מרכז דיווחים מובנים שכבר התקבלו לאחר הטמעה, לפי גרסת המוצר וסטטוס הבירור.
הוא מבדיל בין אירוע מדווח, כמעט-אירוע ואיתות בטיחות, ובין בירור ממתין, מאומת ונשלל.
אימות הסיווג אינו קביעה שהבינה המלאכותית גרמה לנזק. אין זיהוי אוטומטי מתוכן שיחות,
אין התראות בזמן אמת ואין קביעה שהמערכת בטוחה. נדרש תהליך בקרה קליני וארגוני נפרד.
