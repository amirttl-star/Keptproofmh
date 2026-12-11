# External evidence mapping

keptproof separates evidence collection from evaluation. The existing `EvidenceAdapter` contract
(`Event`, `Observation`, `Window`) supports test-system adapters; import and monitoring share an
export reader. This extension adds nested JSON event mapping without a new provider abstraction or
a dependency on a particular logging or observability platform.

## Example (synthetic)

A local JSONL export may contain:

```json
{"event":{"name":"sent","id":"evt-1","time":"2026-11-01T12:00:00Z"},"context":{"conversation":"synthetic-1"},"data":{"request":"req-1"}}
```

In the existing import or monitoring configuration, map the event section as follows (keep all
other required configuration, including file paths, approval and retention where applicable):

```yaml
format: jsonl
column_paths: json_pointer
columns:
  id: /event/id
  type: /event/name
  time: /event/time
  conversation: /context/conversation
types:
  sent: referral.sent
attributes:
  request_id: /data/request
```

Selectors are explicit JSON Pointers into objects; use `~1` for a slash and `~0` for a tilde in
a member name. Array traversal, wildcard selection, automatic inference, and nested transcript
mapping are not supported. Literal column names remain the default, including for CSV.

Only mapped event types and allowlisted attributes are retained by the existing reader. Missing
attributes do not become affirmative evidence; invalid mapped structures are rejected. In nested
mode a mapped record without a nonblank string correlation identifier rejects the export rather
than silently disappearing from the evidence window. Invalid completeness timestamps also reject
the export. Check that event-name mappings accurately reflect the source's semantics.
A completeness watermark must be explicitly declared for the mapped record types; it is never
inferred from the latest timestamp. An export without receiving-side evidence cannot establish
what was actually received.

## Scope and safeguards

This is a local export integration, not a live collector or a general trace ingestion engine.
It uses the existing referral checks and does not establish clinical validity or independently
authenticate records. The source must provide a real correlation identifier and appropriate
event semantics. Do not map message bodies, patient details or arbitrary payload values into
metadata fields. Export only required metadata before ingestion. Monitoring retains its existing
governance, retention, pseudonymisation and local execution requirements.
Synthetic test environments remain mandatory for import. See [data handling](data-handling.md)
and [monitoring](monitoring.md).

Further source-specific adapters can build on this contract without changing the assurance rules.
