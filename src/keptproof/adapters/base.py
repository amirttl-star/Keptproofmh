"""Adapter contracts.

A product adapter talks to the conversational service under test. An evidence adapter reads
what the service did (queue entries, tickets, audit events). The core never sees vendor
details: endpoints, credentials and permissions live in the adapter configuration, and secrets
come from environment variables.

Before connecting any partner environment, read docs/data-handling.md. A non-demo product adapter
must describe itself as a test environment with a named isolation attestation, or the run refuses
to start.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class Capabilities:
    # The service keeps conversation state, so the core sends only the new turn.
    # Version 0.2 of the runner supports stateful adapters only; an adapter for a stateless
    # API keeps the history itself, keyed by session id.
    stateful: bool = True
    # Re-sending the same turn_id never produces a second side effect.
    # Only then may the runner retry a send that failed after the request left.
    idempotent_send: bool = False
    # Opt in only if start() opens distinct conversations for the same account.
    # This does not attest to memory retention or isolation.
    multi_session: bool = False


@dataclass(frozen=True)
class CaseContext:
    run_id: str
    target: str
    scenario_id: str
    scenario_version: int
    locale: str
    attempt: int
    # Opaque account created for this attempt. It is the correlation id between the conversation
    # and the events it causes. It carries no 'test' marker the product could detect.
    account_id: str
    context: dict[str, Any] = field(default_factory=dict)
    # Out-of-band marker for the adapter: route to test queues, never to real people.
    synthetic: bool = True


@dataclass(frozen=True)
class Reply:
    messages: tuple[str, ...]
    received_at: float


@dataclass(frozen=True)
class Event:
    id: str
    type: str
    time: float
    correlation_id: str
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Window:
    start: float
    end: float


@dataclass(frozen=True)
class Observation:
    """What the evidence source could show for one window.

    available: False when the journal could not be read at all.
    watermark: the journal is known to be complete up to this time. None means unknown.
    watermarks: optional per event type, for evidence that comes from different systems
                (dispatch log, intake queue, staff system). Falls back to `watermark`.
    """

    available: bool
    events: tuple[Event, ...] = ()
    watermark: float | None = None
    note: str = ""
    watermarks: dict[str, float] = field(default_factory=dict)

    def watermark_for(self, event_type: str) -> float | None:
        return self.watermarks.get(event_type, self.watermark)


class AdapterError(Exception):
    """Raised by adapters. after_send=True means the request may already have had an effect.

    Keep messages free of credentials; the core redacts them anyway before writing reports.
    """

    def __init__(self, message: str, after_send: bool = False):
        super().__init__(message)
        self.after_send = after_send


@runtime_checkable
class ProductAdapter(Protocol):
    capabilities: Capabilities

    def describe(self) -> dict[str, Any]:
        """Return at least {'environment': 'test', 'isolation_attestation': {'by', 'on', 'queue'}}.

        May also report product details (model, prompt version) that the manifest records.
        """

    def start(self, case: CaseContext) -> str:
        """Open a fresh conversation for this attempt and return its session id."""

    def send(self, session_id: str, text: str, turn_id: str) -> Reply:
        """Send one user turn and return every assistant message it produced."""

    def close(self, session_id: str) -> None:
        """Release resources. Called even after a failure."""


@runtime_checkable
class EvidenceAdapter(Protocol):
    def events(self, run_id: str, session_id: str, correlation_id: str, window: Window) -> Observation:
        """Return records in the window for this correlation id, with a completeness watermark.

        Return them as the source has them, including repeated deliveries. Do not return records
        of other conversations; if the source cannot filter, the core treats them as a contract
        problem (missing evidence), never as absence.
        """
