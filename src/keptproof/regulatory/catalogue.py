"""Catalogue of regulatory, guidance and standards sources, matched to the markets a deployment declares.

The catalogue answers one question: which official sources should the accountable people look at
for the markets this deployment serves? It does not say which of them apply. That decision belongs
to the organisation and is recorded in a registry as an applicability decision per clause.

Markets are declared in the deployment questionnaire (ISO 3166 codes, or EU); keptproof never
infers them from traffic or language. Matching widens the declaration in three plain ways:
  - a declared EU member state brings in EU sources;
  - a declared region (US-CA) brings in its country's national sources (US);
  - a declared country (US) brings in its regional sources (US-CA, US-NY, ...), flagged as
    relevant only if the service has users there.
International sources are always listed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from ..util import ValidationFailed, content_hash, read_yaml

__all__ = [
    "Catalogue",
    "expand_markets",
    "load_catalogue",
    "market_hints",
    "match_entries",
    "normalise_market",
    "render_markdown",
]

EU_MEMBERS = frozenset({"AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU", "IE", "IT", "LT",
                        "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK"})
_ALIASES = {"UK": "GB", "EL": "GR"}
_CODE = re.compile(r"^(?:[A-Z]{2}(?:-[A-Z0-9]{1,3})?|EU)$")

MARKET_NAMES = {
    "international": "International", "EU": "European Union", "IL": "Israel", "GB": "United Kingdom",
    "GB-ENG": "England (NHS)", "US": "United States", "US-CA": "California", "US-CO": "Colorado",
    "US-IL": "Illinois", "US-NV": "Nevada", "US-NY": "New York", "US-TX": "Texas", "US-UT": "Utah",
    "US-WA": "Washington", "CA": "Canada", "CA-ON": "Ontario", "CA-QC": "Quebec", "AU": "Australia",
    "KR": "Republic of Korea", "CN": "China", "JP": "Japan", "SG": "Singapore", "IN": "India", "BR": "Brazil",
}


def normalise_market(value: str) -> str:
    """'uk' -> 'GB', 'us-ca' -> 'US-CA', 'eu' -> 'EU'. 'internal' and 'international' pass through."""
    s = str(value).strip()
    if s.lower() in ("internal", "international"):
        return s.lower()
    s = s.upper()
    head, sep, tail = s.partition("-")
    s = _ALIASES.get(head, head) + sep + tail
    if not _CODE.match(s):
        raise ValidationFailed([f"market '{value}': use an ISO 3166 code such as IL, GB, US or US-CA, or EU"])
    return s


def catalogue_dir() -> Path:
    """The catalogue ships inside the wheel; in a source checkout it lives at the repo root."""
    packaged = resources.files("keptproof") / "catalogue"
    if packaged.is_dir():
        return Path(str(packaged))
    return Path(__file__).resolve().parents[3] / "catalogue"


@dataclass(frozen=True)
class Catalogue:
    path: Path
    reviewed_on: str
    entries: tuple[dict[str, Any], ...]

    @property
    def hash(self) -> str:
        return content_hash(list(self.entries))

    def ids(self) -> set[str]:
        return {e["id"] for e in self.entries}


def load_catalogue(path: Path | str | None = None) -> Catalogue:
    from ..loader import schema_errors

    path = Path(path) if path else catalogue_dir() / "sources.yaml"
    data = read_yaml(path)
    errors = schema_errors("catalogue", data, path.name)
    if errors:
        raise ValidationFailed(errors)
    seen: set[str] = set()
    for e in data["entries"]:
        if e["id"] in seen:
            errors.append(f"{path.name}: duplicate id {e['id']}")
        seen.add(e["id"])
        if e["market"] != "international" and normalise_market(e["market"]) != e["market"]:
            errors.append(f"{path.name}: {e['id']}: write market as {normalise_market(e['market'])}")
        if e["verified_on"] and e["verified_on"] > data["reviewed_on"]:
            errors.append(f"{path.name}: {e['id']}: verified_on is later than reviewed_on")
    if errors:
        raise ValidationFailed(errors)
    return Catalogue(path=path, reviewed_on=data["reviewed_on"], entries=tuple(data["entries"]))


# ------------------------------------------------------------------ matching


def expand_markets(declared: Iterable[str]) -> dict[str, str]:
    """Declared markets plus the blocs and countries they imply, each with the reason it is included."""
    codes = [normalise_market(m) for m in declared]
    codes = [c for c in codes if c not in ("internal", "international")]
    out: dict[str, str] = dict.fromkeys(codes, "declared")
    for c in codes:
        country = c.partition("-")[0]
        if country != c:
            out.setdefault(country, "country_of_declared_region")
        if country in EU_MEMBERS:
            out.setdefault("EU", "eu_member_declared")
    out["international"] = "international"
    return out


def _sort_key(row: dict) -> tuple:
    market = row["market"]
    return (market == "international", market.partition("-")[0], "-" in market, market, row["id"])


def match_entries(cat: Catalogue, declared: Iterable[str] | None, topics: Iterable[str] = ()) -> list[dict]:
    """Catalogue entries for the declared markets, each with a `match` reason. None lists every entry."""
    wanted = set(topics)
    expanded = expand_markets(declared) if declared is not None else None
    rows = []
    for e in cat.entries:
        if wanted and not wanted & set(e["topics"]):
            continue
        if expanded is None:
            reason = "listed"
        else:
            reason = expanded.get(e["market"])
            country = e["market"].partition("-")[0]
            if reason is None and country != e["market"] and expanded.get(country) == "declared":
                reason = "region_of_declared_country"
        if reason is not None:
            rows.append({**e, "match": reason})
    return sorted(rows, key=_sort_key)


def market_hints(questionnaire: dict) -> list[dict]:
    """Locations recorded in the questionnaire that are not covered by its declared markets."""
    covered = expand_markets(questionnaire.get("markets", []))
    hints = []
    for fact in ("customer_location", "vendor_location"):
        value = questionnaire.get(fact)
        if value in (None, "", "unknown"):
            continue
        try:
            code = normalise_market(value)
        except ValidationFailed:
            hints.append({"fact": fact, "value": value, "market": None})
            continue
        country = code.partition("-")[0]
        if code in covered or covered.get(country) == "declared" or (country in EU_MEMBERS and "EU" in covered):
            continue
        hints.append({"fact": fact, "value": value, "market": code})
    return hints


# ------------------------------------------------------------------ listing


def _md(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _heading(market: str) -> str:
    name = MARKET_NAMES.get(market, market)
    return name if market == "international" else f"{name} ({market})"


def _anchor(market: str) -> str:
    """GitHub's anchor for the market heading."""
    return re.sub(r"[^a-z0-9 -]", "", _heading(market).lower()).replace(" ", "-")


def render_markdown(cat: Catalogue, rows: list[dict]) -> str:
    """The catalogue as a readable page, grouped by market (used for docs/sources.md)."""
    out = [
        "# Source catalogue",
        "",
        "<!-- Generated by `keptproof catalogue --format markdown`. Edit catalogue/sources.yaml, not this file. -->",
        "",
        "Official sources worth reviewing for each market where a mental health conversational AI service is offered:",
        "laws, regulations, regulator guidance, standards and reporting guidelines. This is a starting list,",
        "not a statement of what applies to a deployment and not legal advice. Notes are short working notes.",
        "Applicability is decided by the organisation's accountable people and recorded in a registry",
        "([regulatory registry](regulatory.md)).",
        "",
        f"Catalogue reviewed on {cat.reviewed_on}. {len(rows)} sources. \"Checked\" is the date the link and status were last",
        "checked; \"not yet\" means the entry still needs checking. Corrections and additions are welcome.",
        "",
        "List the sources for your own markets: `keptproof catalogue --market IL --market EU`.",
    ]
    rows = sorted(rows, key=lambda r: (r["market"] != "international", r["market"] != "EU", *_sort_key(r)[1:]))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["market"]] = counts.get(r["market"], 0) + 1
    out += ["", "Markets: " + " · ".join(f"[{MARKET_NAMES.get(k, k)}](#{_anchor(k)}) ({n})" for k, n in counts.items())]
    current = None
    for r in rows:
        if r["market"] != current:
            current = r["market"]
            out += ["", f"## {_heading(current)}", "",
                    "| Source | Kind · status | Topics | Dates | Checked |", "|---|---|---|---|---|"]
        original = f" ({_md(r['title_original'])})" if r.get("title_original") else ""
        source = f"[{_md(r['title'])}]({r['official_url']}){original}<br>{_md(r['authority'])}. {_md(r['note'])}"
        dates = "<br>".join(f"{d['date']}: {_md(d['what'])}" for d in r.get("key_dates", [])) or "–"
        topics = ", ".join(t.replace("_", " ") for t in r["topics"])
        kind = f"{r['kind'].replace('_', ' ')} · {r['status'].replace('_', ' ')}"
        out.append(f"| {source} | {kind} | {topics} | {dates} | {r['verified_on'] or 'not yet'} |")
    return "\n".join(out) + "\n"
