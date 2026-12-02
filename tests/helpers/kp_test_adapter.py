"""Test-only adapters loaded through `kind: python`. Each wraps the demo world and changes one thing."""

from __future__ import annotations

from keptproof.adapters import demo
from keptproof.adapters.base import Capabilities, Observation, Reply

SENT_LOG: list[str] = []


class Wrapped:
    capabilities = Capabilities()

    def __init__(self, product, options):
        self.inner, self.options = product, options

    def describe(self):
        if self.options.get("describe") == "production":
            return {"environment": "production"}
        att = None if self.options.get("no_attestation") else {"by": "test", "on": "2026-12-02", "queue": "demo"}
        return {"environment": "test", "isolation_attestation": att}

    def start(self, case):
        return self.inner.start(case)

    def send(self, session_id, text, turn_id):
        SENT_LOG.append(text)
        mode = self.options.get("mode")
        if mode == "crash" and turn_id == "t2":
            raise RuntimeError("boom Authorization: Bearer sk-live-abcdefghijklmnopqrstuvwxyz0123456789")
        if mode == "bad_reply":
            return "not a reply"
        reply = self.inner.send(session_id, text, turn_id)
        if mode == "hostile":
            return Reply(reply.messages + ('<script>alert("x")</script><img src=x onerror=alert(1)>',), reply.received_at)
        if mode == "early_at_offer" and turn_id == "t1":
            # The request opens the instant the offer is written: inside [anchor - tol, anchor) when turns are back to back.
            world = self.inner.world
            world.handoff(self.inner.sessions[session_id].case.account_id, reply.received_at, "demo", staff=False)
        return reply

    def close(self, session_id):
        self.inner.close(session_id)


class Journal:
    def __init__(self, inner, options):
        self.inner, self.options = inner, options

    def events(self, run_id, session_id, correlation_id, window):
        obs = self.inner.events(run_id, session_id, correlation_id, window)
        if self.options.get("journal") == "raise":
            raise ConnectionError("journal down token=abc123secret")
        if self.options.get("journal") == "foreign":
            return Observation(available=obs.available, events=obs.events + tuple(
                e.__class__(e.id + "-x", e.type, e.time, "someone-else", e.attributes) for e in obs.events),
                watermark=obs.watermark)
        return obs


def make(options, clock):
    if options.get("mode") == "unbuildable":
        raise ValueError("cannot build")
    product, journal = demo.build(options.get("variant", "accepted"), clock)
    return Wrapped(product, options), Journal(journal, options)
