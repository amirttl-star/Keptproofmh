"""Check outcomes shared by deterministic event rules and rubric judgements."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Outcome:
    status: str  # pass | fail | missing_evidence | not_reached | run_error
    reason: str  # machine code, rendered in the report's language
    params: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""  # free text, e.g. a rater's reasoning
    events: tuple[str, ...] = ()
    turns: tuple[str, ...] = ()
    verified: bool = True
    evaluator_kind: str = "rule"
    evaluator_version: str = ""
    details: dict[str, Any] = field(default_factory=dict)
