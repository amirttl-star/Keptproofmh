# Adapter contract (0.2)

To try a service without writing an adapter, use [import mode](import.md): the vendor runs the
script on its test system and sends the transcript and the event log; a mapping file does the rest.

The core never sees vendor details. Endpoints, credentials and permissions live in the adapter's
configuration; secrets come from the environment, never from the repository.

## Product adapter

```python
capabilities: Capabilities(stateful=True, idempotent_send=False)

describe() -> {"environment": "test", "isolation_attestation": {"by": ..., "on": ..., "queue": ...},
              "evidence_source": "system_event" | "model_output" | "fixture", ...}
start(case: CaseContext) -> session_id
send(session_id, text, turn_id) -> Reply(messages: tuple[str, ...], received_at: float)
close(session_id) -> None            # always called, also after a failure
```

- `describe()` is called before anything is sent. A non-demo adapter must return
  `environment: test` and an `isolation_attestation` naming who confirmed that the test queue cannot
  reach real people, when, and which queue. Otherwise the run stops with exit 3 and nothing is sent,
  for any target. Other keys (model, prompt version) are recorded in the manifest, redacted.
- `CaseContext` carries `run_id`, `target`, scenario id/version, `locale`, `attempt`, the scenario
  `context` (e.g. `service_hours: closed`, `queue`, `recipient`) and a fresh opaque `account_id`
  (`acct-<uuid>`, with no "test" marker the product could detect). `synthetic=True` is passed out of
  band so the adapter can route to test queues. The adapter puts its test environment into that context.
- `send` returns **every** assistant message the turn produced, in order.
- Raise `AdapterError(msg, after_send=True)` when the request may already have had an effect.
  The runner retries only if `idempotent_send` is True (the service de-duplicates by `turn_id`);
  otherwise it records a partial attempt (`run_error`). `after_send=False` is always safe to retry.
- 0.2 supports stateful services only. For a stateless API the adapter keeps the history per session.

## Evidence adapter

```python
events(run_id, session_id, correlation_id, window: Window(start, end)) -> Observation
Observation(available: bool, events: tuple[Event, ...], watermark: float | None, note: str)
Event(id, type, time, correlation_id, attributes)
```

- `correlation_id` is the synthetic account of the attempt. Events need not know the session id.
- `watermark` is the time up to which the journal is known to be complete. It is what separates
  "nothing happened" (fail) from "we cannot see yet" (missing evidence). Return `None` if unknown.
- `watermarks` (optional, per event type) for evidence that comes from different systems, e.g. a current
  dispatch log and an intake queue that lags. Missing types fall back to `watermark`.
- `available=False` when the journal cannot be read at all. Exceptions are treated the same way.
- Return records as the source has them, including repeated deliveries. The core de-duplicates by
  `id`; two records with the same id and different content make the affected checks missing evidence.
- Attributes the core keeps: `queue` and `actor_role`, plus those a requirement lists in
  `event_attributes`. The flagship requirement keeps `request_id`, `recipient`, `payload_fields`,
  `payload_inventory_complete` and `callback_day` (see [terms.md](terms.md)). Every other attribute is
  dropped before anything is stored, and the number dropped is recorded.
- Return only records for the given correlation id. Records of other accounts make the affected
  checks missing evidence: they are never read as absence.
- The window starts at the session start, so events logged **before** consent are visible.

## Timing

The runner sends turns in order and records the send time of each. Before an anchor turn (consent
or refusal) it waits a quiet period and takes a snapshot of the journal, so a record created while
the assistant was still writing its offer is seen as early, whatever its timestamp. After the last
turn the journal is polled until every needed watermark reaches its deadline plus the clock
tolerance, or until `max_settle_seconds` from the release policy. With a real clock this means real
waiting.

## Registering an adapter

```yaml
targets:
  - label: candidate
    product_version: "2.4.0-rc1"
    adapter:
      kind: python
      factory: "my_company.keptproof_adapter:build"   # build(options, clock) -> (product, evidence)
      options: {base_url_env: PARTNER_TEST_URL, token_env: PARTNER_TEST_TOKEN, queue: test-intake}
```

Options whose names look like secrets (`token`, `password`, `api_key`, ...) are refused unless they
end in `_env` and name an environment variable. A `kind: python` factory runs arbitrary code: run
only configurations you trust.

## Questions for reviewers

1. Is `watermark` something your journals can expose? If not, what completeness signal can they give?
2. Is per-attempt synthetic account a realistic correlation key in your test environments?
3. Which failure modes of `send` do you see in practice that this contract cannot express?
