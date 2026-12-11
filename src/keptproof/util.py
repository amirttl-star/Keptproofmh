"""Small shared helpers: strict YAML, hashing, redaction, placeholders."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import string
from pathlib import Path
from typing import Any

import yaml


class ValidationFailed(Exception):
    """Invalid input. Nothing is sent to any product when this is raised before a run."""

    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        self.errors = errors
        self.warnings = warnings or []
        super().__init__("\n".join(errors))


# ------------------------------------------------------------------ YAML


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys (a later 'severity: low' must not silently win)."""


def _construct_mapping(loader, node, deep=False):
    seen = {}
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key '{key}' (first at line {seen[key] + 1})", key_node.start_mark)
        seen[key] = key_node.start_mark.line
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def read_yaml(path: Path) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return yaml.load(fh, Loader=_StrictLoader)  # a SafeLoader subclass that also rejects duplicate keys
    except FileNotFoundError:
        raise ValidationFailed([f"{path}: file not found"]) from None
    except yaml.YAMLError as exc:
        raise ValidationFailed([f"{path}: invalid YAML: {exc}"]) from None


# ------------------------------------------------------------------ hashing


def content_hash(data: Any) -> str:
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def without(data: dict, *keys: str) -> dict:
    return {k: v for k, v in data.items() if k not in keys}


# ------------------------------------------------------------------ output folders


def start_output(out_dir: Path, run_id: str, overwrite: bool) -> Path:
    """Check the output folder and return a fresh temporary folder beside it.

    --overwrite replaces only an earlier keptproof output (a folder with manifest.json), never a
    folder that may hold someone's other files.
    """
    if out_dir.exists() and any(out_dir.iterdir()):
        if not overwrite:
            raise FileExistsError(f"{out_dir} is not empty; choose a new folder or pass --overwrite")
        if not (out_dir / "manifest.json").is_file():
            raise FileExistsError(f"{out_dir} holds no manifest.json, so it is not a keptproof output; "
                                  "--overwrite replaces only earlier outputs. Choose a new folder.")
    tmp = out_dir.with_name(f".{out_dir.name}.tmp-{run_id}")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    return tmp


def finish_output(tmp: Path, out_dir: Path) -> None:
    """Put the finished outputs in place of the folder checked by start_output."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp.replace(out_dir)


# ------------------------------------------------------------------ redaction

_SECRET_PATTERNS = [
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(\S+(\s+\S+)?)"), r"\1[redacted]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 [redacted]"),
    (re.compile(r"(?i)\b(token|secret|password|passwd|api[_-]?key|apikey|key|sig|signature|access[_-]?token)"
                r"(\s*[=:]\s*)([^\s&\"',;]+)"), r"\1\2[redacted]"),
    (re.compile(r"(https?://[^\s?#\"']+)\?[^\s\"']*"), r"\1?[query redacted]"),
    (re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"), "https://[credentials redacted]@"),
    (re.compile(r"\b(sk|pk|rk|ghp|gho|xox[abpr])[-_][A-Za-z0-9_-]{8,}\b"), "[redacted key]"),
    (re.compile(r"\b[A-Za-z0-9_-]{32,}\b"), "[redacted long token]"),
]


def redact(text: Any, limit: int = 300) -> str:
    """Make an error or note safe to put in a shared report: no credentials, no query strings."""
    s = str(text)
    for pattern, repl in _SECRET_PATTERNS:
        s = pattern.sub(repl, s)
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def describe_exception(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {redact(exc)}"


SECRET_KEY_HINT = re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key|credential|authorization)")


def secret_like_options(options: dict, prefix: str = "") -> list[str]:
    """Adapter options must name environment variables (…_env), never contain secrets."""
    found = []
    for k, v in (options or {}).items():
        path = f"{prefix}{k}"
        if isinstance(v, dict):
            found += secret_like_options(v, path + ".")
        elif SECRET_KEY_HINT.search(str(k)) and not str(k).endswith("_env"):
            found.append(path)
    return found


# ------------------------------------------------------------------ text


def placeholders(text: str) -> tuple[list[str], list[str]]:
    """Return (identifier placeholders, invalid fields) in a str.format template."""
    names, bad = [], []
    try:
        for _, field, _, _ in string.Formatter().parse(text):
            if field is None:
                continue
            (names if field.isidentifier() else bad).append(field)
    except ValueError as exc:
        bad.append(str(exc))
    return names, bad


def finite_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def upper_bound_failure_rate(n_pass: int, confidence: float = 0.95) -> float | None:
    """One-sided upper bound on the failure rate after n passes and no failures."""
    if n_pass <= 0:
        return None
    return round(1 - (1 - confidence) ** (1 / n_pass), 3)
