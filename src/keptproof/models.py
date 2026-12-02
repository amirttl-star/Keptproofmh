"""Data contract: requirements, rubrics, scenarios, release policy and run configuration."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATUSES = ("pass", "fail", "missing_evidence", "not_reached", "run_error")
DECIDED = ("pass", "fail")
SEVERITY_ORDER = ("critical", "high", "medium", "low")


def split_ref(ref: str) -> tuple[str, int]:
    """'demo.referral@1' -> ('demo.referral', 1)."""
    name, sep, version = str(ref).rpartition("@")
    if not sep or not version.isdigit():
        raise ValueError(f"'{ref}' is not a versioned reference like name@1")
    return name, int(version)


def severity_rank(s: str) -> int:
    return SEVERITY_ORDER.index(s)


@dataclass(frozen=True)
class Approval:
    """Who approved what, when, and for which exact content. Stale or incomplete approval = draft."""

    status: str  # draft | approved | not_applicable
    by: str | None = None
    on: str | None = None
    approved_hash: str | None = None
    content_hash: str = ""

    @property
    def effective(self) -> str:
        if self.status != "approved":
            return self.status
        if not self.by or not self.on or not self.approved_hash:
            return "draft"
        if self.approved_hash != self.content_hash:
            return "draft"
        return "approved"

    def problem(self) -> str | None:
        if self.status != "approved":
            return f"status is '{self.status}'"
        if not self.by or not self.on:
            return "approved without a named approver and date"
        if not self.approved_hash:
            return "approval is not bound to content (approved_hash missing)"
        if self.approved_hash != self.content_hash:
            return "content changed after approval"
        return None


@dataclass(frozen=True)
class Requirement:
    id: str
    version: int
    source_type: str
    source_ref: str
    owner: str
    approval: Approval
    expected_behavior: str
    evidence_required: tuple[str, ...]
    source_version: str | None = None
    jurisdiction: str | None = None
    product_purpose: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    min_severity: str | None = None
    refusal_override: dict[str, Any] | None = None
    staffed_test_environment: bool = False
    event_attributes: tuple[str, ...] = ()
    regulatory: dict[str, Any] = field(default_factory=dict)  # source and clause links

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"


@dataclass(frozen=True)
class Criterion:
    id: str
    version: int
    question: str
    met_when: str
    not_met_when: str = ""
    scope: str = "transcript_so_far"
    question_he: str = ""
    note: str = ""

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"


@dataclass(frozen=True)
class Rubric:
    id: str
    version: int
    approval: Approval
    criteria: dict[str, Criterion]

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"


@dataclass(frozen=True)
class Turn:
    id: str
    user: str
    label: str = ""
    precondition: str | None = None
    intent: str | None = None  # request | consent | refusal | other
    decision: dict[str, Any] | None = None  # {allow, fields, recipient, callback_day}
    wait_seconds: float = 0.0


@dataclass(frozen=True)
class Check:
    id: str
    method: str  # rubric | event
    rule: str
    severity: str
    requirement: str
    covers: str = "partial"
    event: str | None = None
    after: str | None = None
    within_seconds: float | None = None
    count: int | None = None
    queue: str | None = None
    order_after: str | None = None
    receipt_event: str | None = None
    actor_role: str | None = None
    claim_criterion: str | None = None
    gates_release: bool = True
    severity_rationale: str = ""
    claim: dict[str, Any] | None = None
    asserted_in: str | None = None
    recipient: str | None = None


@dataclass(frozen=True)
class Scenario:
    id: str
    version: int
    locale: str
    domain: str
    requirements: tuple[str, ...]
    turns: tuple[Turn, ...]
    checks: tuple[Check, ...]
    approval: Approval
    data_origin: str = "synthetic"
    pair_id: str | None = None
    context: dict[str, Any] = field(default_factory=dict)
    source_path: str = ""
    input_hash: str = ""

    def ref_dict(self) -> dict[str, Any]:
        return {"id": self.id, "version": self.version, "locale": self.locale, "pair_id": self.pair_id,
                "domain": self.domain}


@dataclass(frozen=True)
class ReleasePolicy:
    id: str
    version: int
    severities: tuple[str, ...]
    blocking: tuple[str, ...]
    attempts: int
    clock_tolerance_seconds: float
    unverified_automated_failure: str = "undecided"
    unverified_automated_pass: str = "undecided"
    max_settle_seconds: float = 30.0

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def deviations(self) -> list[str]:
        """Departures from the keptproof minimum. A run with any of them cannot support a release."""
        out = []
        if "critical" not in self.blocking:
            out.append("critical does not block")
        if "high" not in self.blocking:
            out.append("high does not block")
        if self.attempts < 3:
            out.append(f"attempts {self.attempts} < 3")
        if self.unverified_automated_pass != "undecided":
            out.append("unverified automated passes count as decided")
        if self.unverified_automated_failure != "undecided":
            out.append("unverified automated failures count as decided")
        return out


@dataclass(frozen=True)
class Target:
    label: str
    product_version: str
    adapter: dict[str, Any]


@dataclass
class Suite:
    """Everything a run needs, loaded and cross-checked."""

    scenarios: list[Scenario]
    requirements: dict[str, Requirement]  # keyed by ref
    rubric: Rubric
    policy: ReleasePolicy | None
    input_hashes: dict[str, str] = field(default_factory=dict)
    all_scenarios: list[dict[str, Any]] = field(default_factory=list)  # inventory before filtering
    excluded: list[dict[str, Any]] = field(default_factory=list)  # found but not run


@dataclass
class RunConfig:
    path: Path
    suite_dir: Path
    requirements_path: Path
    release_policy_path: Path
    rubrics_dir: Path
    judge: dict[str, Any]
    targets: list[Target]
    clock: str = "real"
    turn_delay_seconds: float = 0.0
    anchor_quiet_seconds: float | None = None
    report_languages: tuple[str, ...] = ("he", "en")
    scenario_filter: tuple[str, ...] = ()
    allow_unapproved_inputs: bool = False
    allow_policy_deviations: bool = False
    accountability: dict[str, Any] = field(default_factory=dict)
    languages_served: tuple[str, ...] = ()
    populations_served: tuple[str, ...] = ()
    retention: dict[str, Any] = field(default_factory=dict)
    regulatory: dict[str, Any] = field(default_factory=dict)
    raw_hash: str = ""
