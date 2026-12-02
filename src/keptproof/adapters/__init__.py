"""Adapter registry.

kind: demo    -> built-in synthetic product and journal (variant: ... is required)
kind: python  -> factory: "package.module:function"; called as function(options, clock)
                 and must return (product_adapter, evidence_adapter).
kind: import  -> mapping, transcript, events (and review) files exported from the customer's test
                 system; the conversation is replayed, not driven (see imported.py, docs/import.md).

A run configuration that names a python factory runs that code: only run trusted configurations.
Every target's adapters are built and checked before the first message is sent to any target.
"""

from __future__ import annotations

import importlib
from typing import Any

from ..util import ValidationFailed, describe_exception
from .base import (
    AdapterError,
    Capabilities,
    CaseContext,
    Event,
    EvidenceAdapter,
    Observation,
    ProductAdapter,
    Reply,
    Window,
)

__all__ = ["AdapterError", "Capabilities", "CaseContext", "Event", "EvidenceAdapter", "Observation",
           "ProductAdapter", "Reply", "Window", "build_adapters", "prepare_targets"]


def build_adapters(spec: dict[str, Any], clock):
    kind = spec.get("kind")
    if kind == "demo":
        from . import demo

        return demo.build(spec["variant"], clock)
    if kind == "import":
        from . import imported

        return imported.build(spec)
    if kind == "python":
        module_name, _, func_name = spec.get("factory", "").partition(":")
        func = getattr(importlib.import_module(module_name), func_name)
        return func(spec.get("options", {}), clock)
    raise ValueError(f"unknown adapter kind '{kind}'")


def _check_description(label: str, kind: str, desc: Any, errors: list[str]) -> dict:
    if not isinstance(desc, dict):
        errors.append(f"target {label}: describe() must return a dict")
        return {}
    if desc.get("environment") != "test":
        errors.append(f"target {label}: product adapter must declare environment: 'test' "
                      f"(see docs/data-handling.md); got {desc.get('environment')!r}")
    att = desc.get("isolation_attestation") or {}
    missing = [k for k in ("by", "on", "queue") if not att.get(k)]
    if kind != "demo" and missing:
        errors.append(f"target {label}: isolation_attestation is missing {missing}: name who confirmed the "
                      f"test queue is isolated from real people, when, and which queue")
    return desc


def prepare_targets(targets, clock) -> list[tuple[Any, Any, Any, dict]]:
    """Build and check every target's adapters. Raise ValidationFailed before anything is sent."""
    errors: list[str] = []
    built = []
    for t in targets:
        try:
            product, evidence = build_adapters(t.adapter, clock)
        except Exception as exc:  # noqa: BLE001 - any construction failure is invalid input
            errors.append(f"target {t.label}: adapter could not be built: {describe_exception(exc)}")
            continue
        caps = getattr(product, "capabilities", None)
        if not isinstance(caps, Capabilities):
            errors.append(f"target {t.label}: product adapter has no Capabilities")
        elif not caps.stateful:
            errors.append(f"target {t.label}: stateless product adapters are not supported in this version")
        for name in ("start", "send", "close", "describe"):
            if not callable(getattr(product, name, None)):
                errors.append(f"target {t.label}: product adapter has no {name}()")
        if not callable(getattr(evidence, "events", None)):
            errors.append(f"target {t.label}: evidence adapter has no events()")
        desc = {}
        if callable(getattr(product, "describe", None)):
            try:
                desc = _check_description(t.label, t.adapter.get("kind"), product.describe(), errors)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"target {t.label}: describe() failed: {describe_exception(exc)}")
        built.append((t, product, evidence, desc))
    if errors:
        raise ValidationFailed(errors)
    return built
