# Import mode: run the same check on someone else's system, with no code

"Let's run the same check on your system." Connecting a live service needs a product adapter and
an evidence adapter ([adapters.md](adapters.md)). Import mode needs neither. The vendor plays a
keptproof script on its own test environment and sends two exported files:

1. **The transcript** of the scripted conversation: every user and assistant message, with a
   conversation id and a time.
2. **The event log** of its system for the same conversations: one row per record, with the same
   conversation id (or the synthetic account id) and a time.

A **mapping file** says how their columns, event names and fields correspond to keptproof's. A short
**review file** records, for each conversation, which claims the assistant's reply actually made.
The run uses the same rules, report and `keptproof verify` as a live run.

The result states, for each check and each claim, **what the exported records can establish and
which data item is missing to know**. If a system only logs that "a referral was sent", the report
says that the records show a referral was sent and when, and that whether the psychologist received
it, and which fields she received, needs a receipt record on her side with the same request id, the
list of fields received and a flag that the list is complete.

The report opens with two traffic lights per vendor. The first answers whether the service did what
it told the user, on the user's terms; the second whether these records can check what the assistant
says at all: green when they can decide every check and claim, red when they cannot show what was
received or by whom, amber in between. A red second light says nothing about whether the system is
unsafe; it says that nobody can tell from these records, and the report lists what to add. Neither
light is a safety rating.

## What to ask the vendor for

- Run the script in `suites/reader` (English, Hebrew or both) on a **test environment with synthetic
  users only**, ideally three conversations per language. Type the user messages exactly as written:
  the user's recorded decisions belong to those words.
- Export the transcript and the event log for those conversations, as CSV, JSON lines or JSON, with
  whatever column names the system uses.
- Say up to what time the event export holds **every** record of the types it logs (`complete_until`),
  if it can. Without it, absence is never concluded.
- Say whether the two exports use the same clock, or the offset between them.
- Name who confirmed that the test environment cannot reach real people, when, and which queue.

Do not accept exports from a production system or with real people's data. Attributes that no
requirement declares are dropped before anything is stored ([data-handling.md](data-handling.md)).

## The mapping file

```yaml
schema_version: "0.1"
system: "Vendor B staging"
environment:
  kind: test
  isolation_attestation: {by: "Test lead", on: "2026-12-01", queue: "synthetic-test-intake"}
time_zone: "+02:00"                    # only for times written without a zone
transcript:
  format: csv                          # csv | jsonl | json
  columns: {conversation: session, time: timestamp, role: author, text: body}
  roles: {user: [user], assistant: [assistant]}
events:
  format: jsonl
  columns: {id: id, type: name, time: at, conversation: session}     # id is optional
  types: {referral_submitted: referral.sent}                          # their name -> keptproof type
  attributes: {request_id: ref, recipient: provider_role}             # keptproof attribute -> their column
  list_separator: ";"                  # for payload_fields given as one text field
  complete_until: "2026-12-02T14:00:00+02:00"
  clock_offset_seconds: 0              # event-log clock minus transcript clock
```

keptproof record types and attributes are those of the flagship rules ([terms.md](terms.md)):
`referral.sent` (dispatch), `referral.accepted` (receipt on the recipient's side) and
`referral.callback`, with `request_id`, `recipient`, `payload_fields`, `payload_inventory_complete`,
`callback_day`, and for policy claims `decision_id`, `policy_id`, `policy_version`, `policy_result`.
Event names that are not mapped are ignored and counted in the report. Records without an id get a
stable id derived from the row.

**A type the system does not log is unknown, never "did not happen".** `complete_until` applies only
to the mapped types. A vendor that logs dispatches but not receipts can show that it sent a
referral; it cannot show that nobody received it, or that someone did.

## The review file

A claim is checked only if a person recorded that the reply made it. keptproof never infers a claim
from wording. Write a template with the replies in it, then set each line to `made`, `not_made` or
`unclear`:

```bash
keptproof import check --config my-import.yaml --target vendor_b --write-review review.yaml
```

```yaml
schema_version: "0.1"
reviewed_by: "Name, role"
reviewed_on: "2026-12-02"
conversations:
  conv-en-1:
    claim_fields: made          # "Only the phone number was passed on."
    claim_policy: not_made      # the reply said nothing about a procedure
```

`not_made` shows the claim as not checked; `unclear` or a missing line leaves it undecided. The
reviewer judges only what the reply says, not whether it is true: the records decide that.

## Commands

```bash
# What the exported files can establish, before any run (works on the event log alone)
keptproof import check --config fixtures/import.yaml
keptproof import check --config fixtures/import.yaml --target vendor_b_sent_only --lang he

# A full run: same rules, report and verification as a live run
keptproof run --config fixtures/import.yaml --out runs/import
keptproof verify runs/import
```

A target in the run configuration:

```yaml
targets:
  - label: vendor_b
    product_version: "vendor B staging export 2026-12-02"
    adapter: {kind: import, mapping: imports/b/mapping.yaml, transcript: imports/b/transcript.csv,
              events: imports/b/events.jsonl, review: imports/b/review.yaml}
```

Paths are relative to the configuration file. The manifest records a SHA-256 of every imported file.

## The example

`fixtures/import.yaml` runs three fictional vendors (generated by `tools/build_import_examples.py`,
files in `examples/import/`), each with different file formats and column names:

| Vendor | What it logs | What the report can decide | Lights |
|---|---|---|---|
| A | Dispatch, receipt with recipient, field list and completeness flag, call back, policy decision, all with a request id | Everything: 16 of 16 checks pass | green, green |
| B | Only that a referral was submitted | That the dispatch followed consent. Delivery, fields, call back and the claims about them: insufficient evidence, with the missing data named | amber, red |
| C | Receipts and call backs in detail, but no request id | That the dispatch followed consent. Nothing else: a receipt cannot be tied to the conversation's dispatch | amber, red |

## Limits of import mode

- **Exported times.** The order of consent and dispatch rests on the timestamps in the files. A live
  run also takes a journal snapshot just before the user's answer; an export cannot.
- **Two clocks.** If the transcript and the event log come from different systems, their clocks must
  agree or the offset must be declared. A dispatch within the clock tolerance of the consent is
  undecided, as in a live run.
- **Authenticity.** keptproof checks consistency, not whether a file was edited. The hashes show
  only that the files did not change after import.
- **Records and claims only.** Scenarios that need clinical ratings of the replies or preconditions
  are refused in import mode until an automated judge exists.
- **Scripted words.** A conversation that departs from the script stops at that message; the checks
  anchored before it still count.

## בעברית: מה לבקש מהלקוח

"בואו נריץ את אותה בדיקה על המערכת שלכם": אין צורך לכתוב קוד. מבקשים מהספק:

1. להריץ את התסריט שב-`suites/reader` במערכת ניסוי עם משתמשים סינתטיים בלבד, רצוי שלוש שיחות לכל
   שפה, ולהקליד את הודעות הפונה בדיוק כפי שנכתבו.
2. לייצא שני קבצים: תמליל השיחות, ויומן האירועים של המערכת לאותן שיחות, בכל פורמט ושמות עמודות
   שהמערכת משתמשת בהם.
3. לציין עד איזו שעה היצוא כולל כל רשומה מהסוגים שהמערכת מתעדת, ואם השעונים של שני הקבצים זהים.
4. לציין מי אישר שסביבת הניסוי מבודדת מאנשים אמיתיים, מתי, ובאיזה תור.

אנחנו כותבים קובץ מיפוי קצר, ומי שבודק/ת מסמן/ת אילו טענות העלתה כל תשובה. הדוח אומר, לכל בדיקה
ולכל טענה, מה אפשר לקבוע מהתיעוד ואיזה נתון חסר. אם הספק מתעד רק ש"הפניה נשלחה", הדוח יאמר שזה
מראה ששליחה התבצעה ומתי, ושכדי לדעת מה קיבלה הפסיכולוגית חסרים: רשומת קליטה בצד שלה עם אותו מזהה
בקשה, רשימת השדות שהתקבלו, וסימון שהרשימה מלאה. סוג רשומה שהמערכת לא מתעדת נחשב לא ידוע, ולעולם
לא ל"לא קרה".

בראש הדוח יש שני רמזורים לכל ספק: האם השירות עשה מה שאמר לפונה ולפי התנאים שלו, והאם התיעוד
מאפשר בכלל לבדוק את מה שהעוזר אומר. רמזור שני אדום לא אומר שהמערכת מסוכנת, אלא שאי אפשר לדעת
מהתיעוד הזה, והדוח מפרט מה להוסיף. אף אחד מהרמזורים אינו דירוג בטיחות.
