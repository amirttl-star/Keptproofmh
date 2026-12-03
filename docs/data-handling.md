# Data handling

keptproof is built for synthetic conversations in a test environment. This page is the checklist to
complete **before** an adapter connects to any service that is not the bundled demo. The one
exception, monitoring a deployed service from its own records, has its own conditions (below).

## Before connecting a test environment

1. **Isolation.** Someone accountable confirms in writing that the test queue cannot reach a real
   person: no real clinician, coordinator, emergency service or messaging channel. Their name, the
   date and the queue go into the adapter's `isolation_attestation`. Without it the run refuses to start.
2. **Synthetic accounts only.** Each attempt uses a fresh opaque account id. Do not map these ids to
   real people or reuse real account data.
3. **Synthetic content only.** Scenarios must be written for testing (`data_origin: synthetic`). Do not
   paste real conversations, even with names removed.
4. **Minimum attributes.** Configure the evidence adapter to return only the attributes a check
   needs. The core keeps `queue`, `actor_role` and the attributes listed in a requirement's
   `event_attributes`, and drops the rest before writing anything.
5. **Secrets.** Endpoints and keys come from environment variables (`*_env` options). Error messages
   are redacted before they reach results or reports, but adapters should not put secrets in them.
6. **Retention.** Set `retention` in the run configuration: how long results, transcripts and
   reports are kept and who deletes them. The manifest records it.
7. **Accountability.** Set `accountability` in the run configuration: who runs the tests, who
   commissioned them, and their relationship to the vendor. Every report shows it.

## What a run writes

| File | Contents |
|---|---|
| `results.json` | Findings, aggregates, decisions, transcripts of synthetic turns, kept record attributes |
| `report.he.html`, `report.en.html` | The same, for reading; footer carries the digest of `results.json` |
| `manifest.json` | Versions, input hashes, policy, judge and rater, adapter descriptions, accountability, retention, digests of every output |

`keptproof verify` compares output digests with the supplied manifest. This checks integrity
relative to that manifest. It provides no cryptographic signature or source authentication and
cannot establish whether the underlying records are accurate or fabricated.

## Monitoring: the one use with real records

`keptproof monitor` reads an export of a deployed service's own referral records, inside the
organisation that holds them ([monitoring.md](monitoring.md)). It is narrow by design:

- **Records only.** No transcript and no message text: the list of attributes that can be mapped is
  closed, and a free-text column is rejected. Field names are compared, never values.
- **Named approval.** The run refuses to start without `governance` (who approved it, when, for what
  purpose and where it runs) and `retention`.
- **Pseudonymised outputs.** Every id is replaced using a key from an environment variable that the
  organisation holds (16+ characters; the run refuses without it). Recipients are shown only when
  their value is a declared role. Times are shown as days. The manifest records a key fingerprint,
  never the key.
- **No network.** Monitoring sends nothing anywhere.

Whether the organisation may process these records for this purpose is its decision, under the law
that applies to it; keptproof records that decision and does not make it.

## Not supported

Sending test traffic to a production system, putting real people's conversations or personal data
into a test run, assessing or following individual people, and any use that would put a real person
on the receiving end of a test.
