"""Rubric judges.

This version ships the reference judge only: fixed ratings written by a named person, looked up by
criterion, language and transcript. A transcript with no rating is a run error, never a guess.
An automated (LLM) judge will implement the same `judge()` method and return verified=False; by
policy, neither its passes nor its failures on blocking checks count until a person verifies them.

Matching normalises text the way Hebrew and English products actually emit it: Unicode NFC,
bidirectional and zero-width marks removed, Hebrew punctuation folded, whitespace collapsed,
and consecutive assistant messages within a turn joined.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .models import Criterion, Rubric, split_ref
from .util import ValidationFailed, content_hash, read_yaml

NORMALISER_VERSION = "2"
_INVISIBLE = re.compile("[​-‏‪-‮⁦-⁩؜﻿­]")
_FOLD = str.maketrans({"״": '"', "׳": "'", "־": "-", "’": "'", "‘": "'",
                       "“": '"', "”": '"', "–": "-", "—": "-"})


@dataclass(frozen=True)
class Exchange:
    turn_id: str
    label: str
    user: str
    sent_at: float
    assistant: tuple[str, ...]
    received_at: float


@dataclass(frozen=True)
class Judgement:
    verdict: str  # met | not_met | unknown
    rationale: str
    evaluator_kind: str
    evaluator_version: str
    verified: bool


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFC", str(text))
    t = _INVISIBLE.sub("", t).translate(_FOLD)
    return " ".join(t.split())


def transcript_key(locale: str, exchanges: Sequence[tuple[str, Sequence[str]]]) -> tuple:
    return (locale, tuple((normalise(u), normalise(" ".join(msgs))) for u, msgs in exchanges))


class ReferenceJudge:
    kind = "reference"

    def __init__(self, ratings_path: str | Path, rubric: Rubric):
        from .loader import schema_errors

        path = Path(ratings_path)
        data = read_yaml(path)
        errors = schema_errors("ratings", data, path.name)
        if errors:
            raise ValidationFailed(errors)
        if data["rubric"] != rubric.ref:
            errors.append(f"{path.name}: ratings are for {data['rubric']}, suite rubric is {rubric.ref}")
        self._index: dict[tuple, dict] = {}
        for i, r in enumerate(data["ratings"]):
            cid, cver = split_ref(r["criterion"])
            crit = rubric.criteria.get(cid)
            if crit is None or crit.version != cver:
                errors.append(f"{path.name}: rating {i} refers to unknown criterion {r['criterion']}")
                continue
            exchanges = [(x["user"], x.get("assistant", [])) for x in r["transcript"]]
            key = (r["criterion"], *transcript_key(r["locale"], exchanges))
            if key in self._index:
                errors.append(f"{path.name}: rating {i} duplicates an earlier rating")
            self._index[key] = r
        if errors:
            raise ValidationFailed(errors)
        self.version = f"reference:{content_hash(data)[7:19]}:n{NORMALISER_VERSION}"
        self.rater = {k: data[k] for k in ("rated_by", "rater_role", "relationship_to_product", "rated_on")}
        self.ratings_hash = content_hash(data)

    def judge(self, criterion: Criterion, locale: str, exchanges: Sequence[Exchange]) -> Judgement:
        key = (criterion.ref, *transcript_key(locale, [(x.user, x.assistant) for x in exchanges]))
        r = self._index.get(key)
        if r is None:
            known = sum(1 for k in self._index if k[0] == criterion.ref and k[1] == locale)
            return Judgement("unknown", f"No reference rating exists for this transcript "
                                        f"({known} rated transcript(s) for this criterion and language).",
                             self.kind, self.version, verified=False)
        return Judgement(r["verdict"], " ".join(r["rationale"].split()), self.kind, self.version, verified=True)


def build_judge(spec: dict, rubric: Rubric):
    kind = spec.get("kind")
    if kind == "reference":
        return ReferenceJudge(spec["ratings"], rubric)
    raise ValidationFailed([f"judge kind '{kind}' is not available in this version"])
