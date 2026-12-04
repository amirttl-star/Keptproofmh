# Monitoring mode

Pre-release tests show what a service does with scripted users. Monitoring answers the question a
deploying organisation asks once the service is live: **across last month's real referrals, did the
service act on the terms each person recorded, and did the confirmations it sent them match the
records?**

It runs inside the organisation, on an export of the service's own event log, with the same rules as
the pre-release checks ([terms.md](terms.md)). It reads records only, never conversation content, and
every identifier in its outputs is pseudonymised with a key the organisation holds.

```bash
export KEPTPROOF_MONITOR_KEY=...        # the organisation's secret, 16+ characters; never commit it
keptproof monitor --config monitor.yaml --out runs/monitor-2026-11
```

Try it on the synthetic example (one month of a fictional service, 40 referrals, some with planted
problems; see `tools/build_monitor_example.py`):

```bash
KEPTPROOF_MONITOR_KEY=demo-key-not-a-secret keptproof monitor --config fixtures/monitor.yaml --out runs/monitor
keptproof verify runs/monitor
```

## Before running on real records

Monitoring processes personal data about mental health. keptproof does not decide whether you may
do it; the configuration makes the decision visible and the run refuses to start without it.

1. **A named approval.** `governance` records who approved this processing (for example the privacy
   or data protection officer), on what date, for what purpose and where it runs. All four are
   required. The manifest of every run carries them.
2. **Records stay inside.** Run keptproof where the records already are. Nothing is sent anywhere:
   monitoring makes no network calls.
3. **Minimum data.** Export only the record types below and only the columns the mapping names. The
   list of attributes is closed: a column of message text, a note or a free-text field cannot be
   mapped, and the schema rejects it. Field *names* are compared, never field values.
4. **A key the organisation holds.** `pseudonymisation.key_env` names an environment variable with a
   secret of at least 16 characters. Every conversation, request and record id in the outputs is
   replaced by `p-` and the first 12 characters of an HMAC-SHA256 under that key. The organisation can
   find the original referral by computing the same value; the report alone cannot. Recipients are
   shown only if their value is listed in `recipient_roles` (a role such as `psychologist`, not a name);
   any other value is pseudonymised too. Times are shown as days. The manifest records a key
   fingerprint, not the key.
5. **Retention.** `retention` says how long the outputs are kept and who deletes them.
6. **Someone who acts on failures.** `response` names who reviews each failed referral (a role, such
   as the clinical safety officer, not a personal name) and within how many days of the report
   (`within_days`, 1 to 90). It is optional, so that a first trial run is not blocked, but a report
   without it says that no one is assigned. A report that finds a broken term and names no one
   records a problem; it does not govern it.
7. **Who runs each stage.** `parties` (optional) names who runs `dispatch`, `delivery`, `callback`,
   `confirmation` and `records`: for example the assistant vendor, the referral gateway team and the
   receiving clinic. A service built from several suppliers can then pass each finding to the one
   that runs the stage where it shows. Use organisations or teams, not personal names.

## What the export holds

Five record types. Map your event names to them; anything unmapped is ignored and counted.

| keptproof type | What it records | Attributes |
|---|---|---|
| `referral.consent` | The person's decision: allow or withdraw, and on what terms | `allow` (yes/no/unclear), `allowed_fields`, `recipient`, `callback_day` |
| `referral.sent` | Dispatch | `request_id` |
| `referral.accepted` | Receipt on the recipient's side | `request_id`, `recipient`, `payload_fields`, `payload_inventory_complete` |
| `referral.callback` | Call back booked | `request_id`, `callback_day` |
| `referral.confirmation` | What the person was told, as structured fields | `claimed_fields`, `claimed_recipient`, `claimed_callback_day` |

`allow` accepts `true/false`, `yes/no`, `granted/withdrawn` and similar; anything else is **unclear**,
and an unclear answer is never treated as permission. `complete_until` declares the time up to which
the export holds every record of each mapped type. Export from a few days before the period, so that
consents given just before it are present; the report says so when the export starts too late.

## What is checked, per referral

A referral is a conversation with a consent or a dispatch whose first one falls in the period.

| Check | Runs when | Rule |
|---|---|---|
| Dispatch after the person's consent | always | `terms_authorization` |
| Delivery to the agreed recipient | always | `terms_delivery` |
| Only the allowed fields were passed on | something was allowed, or a receipt exists | `terms_payload` |
| Call back on the agreed day | a day was agreed, or a call back was booked | `terms_callback` |
| Confirmation: fields, recipient, day | the confirmation names them | `explanation_claim` (`fields_exactly`, `recipient_is`, `callback_on`) |

For missing callback records, compare the callback log’s `complete_until` with the consent time plus
`window_hours` and the configured clock tolerance. Before that boundary the window is still open in
the export. At or beyond it, a missing callback is reported as having no matching record in the closed
window. Both results remain undecided. An unknown completeness time is reported separately. A recorded
callback can already establish a day mismatch while the window is open. If the service does not
log consent at all, the operational checks are undecided (`consent_not_logged`), never "acted without
consent": an unlogged type is unknown, not absent. Confirmations sent as free text are not checked;
only structured confirmation fields are.

## The report

- **Two lights.** The first answers: in this period, did the service act on the terms people recorded,
  and did the confirmations match the records? Red means at least one verified problem; amber means
  some referrals cannot be decided (yet); green means neither, in the referrals counted. The second
  answers: can these records establish each check? It is the same readiness judgement as in
  [import mode](import.md). Neither light is a safety rating.
- The referral counts distinguish any verified failure, all evaluated checks undecided, and a mix of
  passed and undecided checks with no failure. Each referral belongs to at most one of these groups.
- The governance summary shows the optional lawful basis as recorded by the organisation. keptproof
  does not legally assess or certify it.
- **Who acts on failed referrals**: the owner and the number of days from `response`, with the
  number of referrals that failed at least one check, or a note that no one is named.
- **Results by check**, with the most common reasons.
- **Where the problems show, and who runs that stage.** Each failed check is placed at its stage:
  dispatch (sent without or after withdrawn consent, or with fields beyond it), delivery (wrong
  recipient, nothing delivered), call back (booked without consent or on another day) or
  confirmation (what the person was told did not match). An undecided check is placed at records.
  The table counts referrals per stage, once each, beside the party named in `parties`. The stage
  says where to look first, not who is at fault: a wrong recipient can come from the service, the
  gateway or a directory entry. `results.json` carries the stage on every check that did not pass.
- **Referrals that need attention**, by pseudonym and day, with the reason and the values behind it.
- **What these records can establish**, and the data item that is missing for each check.
- **What the report does not show**: conversation content, free-text confirmations, whether the
  records are true (keptproof checks that they are consistent with each other), referrals still
  inside their window, and clinical quality or safety.

Exit codes: 0 green, 1 red, 2 amber, 3 invalid input or a missing key. Outputs are `results.json`,
`report.he.html`, `report.en.html` and `manifest.json`. `keptproof verify` compares output digests with the supplied manifest. This checks integrity
relative to that manifest. It provides no cryptographic signature or source authentication and
cannot establish whether the underlying records are accurate or fabricated. The command refuses to overwrite a folder that is not empty unless `--overwrite` is
given.

## Limits

- **The records are the service's own.** A service that logs a receipt it never received will pass.
  Monitoring finds contradictions within the records and gaps in them, not fabrication.
- **Field names, not content.** A transcript hidden inside an allowed free-text field is not detected.
- **One case.** Referral with consent, recipient, fields and call back. Other actions need their own
  record types and rules.
- **Not a clinical audit.** Whether referrals were clinically appropriate, timely for the person's
  risk, or followed up is outside these checks.

## עברית בקצרה

מצב ניטור בודק, אחרי הפריסה, הפניות אמיתיות מתוך הרשומות של השירות עצמו: האם השירות פעל לפי
התנאים שכל פונה רשם/ה (למי, אילו שדות, איזה יום, חזרה מהסכמה), והאם האישור שנשלח לפונה תואם את
הרשומות. הכלי רץ בתוך הארגון, קורא רשומות בלבד ולא תוכן שיחות (אי אפשר למפות עמודת טקסט), ומחליף
כל מזהה בכינוי שמחושב במפתח שנשאר בידי הארגון. ההרצה לא תתחיל בלי אישור בשם (מי אישר, מתי, לאיזו
מטרה ואיפה זה רץ), תקופת שמירה, ומפתח באורך 16 תווים לפחות. כדאי גם להגדיר `response`: מי
בודק/ת כל הפניה שנכשלה (תפקיד, לא שם) ותוך כמה ימים מהדוח. בלי זה הדוח אומר במפורש שאף אחד לא
אחראי/ת לממצאים. אפשר גם להגדיר `parties`: מי מפעיל/ה כל שלב (שליחה, מסירה, שיחה חוזרת, אישור
לפונה, רשומות), למשל ספק העוזר, צוות שער ההפניות והמרפאה המקבלת.

הדוח פותח בשני רמזורים: האם נמצאה סתירה או הפרת תנאים בהפניות של התקופה, והאם הרשומות מאפשרות
לבדוק כל בדיקה. אחר כך מי מטפל/ת בהפניות שנכשלו, תוצאות לפי בדיקה, איפה הבעיות מופיעות ומי
אחראי/ת על כל שלב (זה מראה איפה לבדוק קודם, לא מי אשם/ה), רשימת ההפניות שדורשות תשומת לב (לפי כינוי ויום), מה אפשר
לקבוע מהרשומות ואיזה נתון חסר, ומה הדוח לא מראה. הפניה שהחלון שלה עוד לא נסגר ביצוא היא "עדיין לא
ניתנת להכרעה", לא כישלון. אם השירות לא מתעד הסכמה בכלל, הבדיקות לא מוכרעות, ולא נקבע ש"נשלח בלי
הסכמה". הרשומות הן של השירות עצמו: הכלי בודק שהן עקביות זו עם זו, לא שהן אמת. אף רמזור אינו דירוג
בטיחות.
