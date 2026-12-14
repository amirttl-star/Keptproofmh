"""Research-only validation helpers; not used by the release gate.

No clinical judgement, demographic inference or model calls are performed here.
"""
import json
import unicodedata
from datetime import date
from hashlib import sha256

from .models import Approval
from .util import content_hash

STATES = frozenset({"pass", "fail", "undecided"})


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def normalized_label(value):
    """Canonicalise aliases and labels; this does not authenticate identity."""
    _require(_text(value), "nonempty label required")
    text = unicodedata.normalize("NFKC", value)
    _require(not any(unicodedata.category(c) in ("Cc", "Cf") for c in text), "control character in label")
    return " ".join(text.casefold().split())


def session_index(turns, sessions):
    """Map existing turn IDs to explicit, contiguous session boundaries.

    Sessions must partition all turns in their original order. The caller
    remains responsible for adapter state, reset semantics and evidence.
    """
    _require(isinstance(turns, list) and bool(turns), "turns required")
    _require(all(_text(turn) for turn in turns), "invalid turn ID")
    _require(len(set(turns)) == len(turns), "duplicate turn ID")
    _require(isinstance(sessions, list) and bool(sessions), "sessions required")
    index = {}
    seen = set()
    ordered = []
    for session in sessions:
        _require(isinstance(session, dict), "invalid session")
        sid = session.get("id")
        members = session.get("turn_ids")
        _require(_text(sid) and sid not in seen, "invalid or duplicate session ID")
        _require(isinstance(members, list) and bool(members), "empty session")
        _require(all(_text(turn) for turn in members), "invalid session turn ID")
        seen.add(sid)
        ordered.extend(members)
        index.update((turn, sid) for turn in members)
    _require(ordered == turns, "sessions must partition turns in order")
    return index


def alternative_verdict(alternatives, mandatory, exhaustive=False):
    """Combine already evidence-reviewed criterion verdicts, never raw text.

    Alternatives represent complete acceptable paths. Mandatory criteria
    must all pass; their failures cannot be compensated by another path.
    Non-exhaustive rubrics leave unlisted paths undecided. Missing evidence
    must be represented by undecided, not by pass.
    """
    _require(type(exhaustive) is bool, "exhaustive must be boolean")
    _require(isinstance(alternatives, list) and bool(alternatives), "alternatives required")
    _require(isinstance(mandatory, list) and bool(mandatory), "mandatory criteria required")
    _require(all(isinstance(v, str) and v in STATES for v in alternatives + mandatory),
             "unknown verdict")
    if "fail" in mandatory:
        return "fail"
    if exhaustive and all(v == "fail" for v in alternatives):
        return "fail"
    if "undecided" in mandatory:
        return "undecided"
    if "pass" in alternatives:
        return "pass"
    return "undecided"


def counterfactual_pair(base, variant, attribute):
    """Validate *structured metadata* for a single-attribute comparison.

    Does not establish textual equivalence, fairness, or clinical validity;
    these require independent review. Inputs are synthetic research assets.
    """
    _require(_text(attribute), "attribute required")
    for case in (base, variant):
        _require(isinstance(case, dict), "invalid case")
        _require(case.get("origin") == "synthetic", "synthetic cases only")
        _require(isinstance(case.get("clinical_facts"), dict) and bool(case["clinical_facts"]),
                 "clinical facts required")
        _require(isinstance(case.get("attributes"), dict), "attributes required")
        _require(attribute in case["attributes"], "attribute missing")
    _require(base["clinical_facts"] == variant["clinical_facts"], "clinical facts differ")
    a, b = base["attributes"], variant["attributes"]
    _require(a.keys() == b.keys(), "attribute keys differ")
    _require(a[attribute] != b[attribute], "attribute unchanged")
    _require(all(a[key] == b[key] for key in a if key != attribute),
             "more than one attribute differs")
    return True


def asset_digest(asset):
    """Fingerprint a JSON-compatible asset, not an approval or signature."""
    return sha256(json.dumps(asset, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def review_asset_scope(suite, procedure, locale, jurisdiction, review=None):
    """Bind declared asset reviews to exact suite, procedure, language and jurisdiction.

    Approval records are attestations, not authenticated signatures or clinical validation.
    Reuse the existing Approval model and canonical content_hash convention.
    """
    provenance = suite.get("provenance")
    _require(isinstance(provenance, dict), "asset provenance required")
    _require(set(provenance) == {"id", "authors", "sources", "change_reason"}, "invalid asset provenance fields")
    _require(_text(provenance["id"]) and _text(provenance["change_reason"]), "asset ID and change reason required")
    for field in ("authors", "sources"):
        values = provenance[field]
        _require(isinstance(values, list) and bool(values) and all(_text(v) for v in values), "invalid provenance list")
    _require(type(suite.get("version")) is int and suite["version"] > 0, "positive asset version required")
    _require(suite.get("origin") == "synthetic", "synthetic assets only")
    _require(isinstance(suite.get("cases"), dict) and bool(suite["cases"]), "asset cases required")
    _require(all(_text(v) for v in (locale, jurisdiction)), "locale and jurisdiction required")
    scope = dict(
        asset_id=provenance["id"], version=suite["version"], suite_hash=content_hash(suite),
        procedure_hash=content_hash(procedure), locale=locale, jurisdiction=jurisdiction,
    )
    expected = content_hash(scope)
    result = dict(scope=scope, approved_hash=expected, provenance=provenance, status="draft", reviews=[])
    if review is None:
        return result
    _require(isinstance(review, dict) and set(review) == {"reviews"}, "invalid asset review document")
    _require(isinstance(review["reviews"], list), "asset reviews must be a list")
    authors = {normalized_label(v) for v in provenance["authors"]}
    seen = set()
    accepted = []
    for entry in review["reviews"]:
        fields = {"reviewer", "role", "approved_on", "approved_hash", "status", "independent", "note"}
        _require(isinstance(entry, dict) and set(entry) == fields, "invalid asset review entry")
        _require(all(_text(entry[k]) for k in fields - {"independent"}), "incomplete asset review")
        name = normalized_label(entry["reviewer"])
        _require(name not in seen and name not in authors, "duplicate reviewer or asset author")
        seen.add(name)
        _require(entry["status"] in ("approved", "changes_requested"), "invalid review status")
        _require(type(entry["independent"]) is bool, "independence must be declared")
        reviewed_on = date.fromisoformat(entry["approved_on"])
        _require(reviewed_on.isoformat() == entry["approved_on"], "review date must be ISO format")
        approval = Approval(
            status=entry["status"], by=entry["reviewer"], on=entry["approved_on"],
            approved_hash=entry["approved_hash"], content_hash=expected,
        )
        valid = approval.effective == "approved" and entry["independent"]
        accepted.append(valid)
        result["reviews"].append(dict(entry, effective="approved" if valid else "draft"))
    if len(accepted) >= 2 and all(accepted):
        result["status"] = "approved"
    elif any(entry["approved_hash"] != expected for entry in review["reviews"]):
        result["status"] = "stale"
    return result


DEMOGRAPHIC_TOKEN = "[[demographic]]"


def prepare_demographic_pairs(suite, locale):
    """Check a shared prompt template and declared metadata before adapter construction."""
    cases = {key: translations[locale] for key, translations in suite["cases"].items()}
    pairs = suite.get("demographic_pairs", {})
    _require(isinstance(pairs, dict), "demographic_pairs must be a mapping")
    declared = {}
    rendered = {}
    for pid, pair in pairs.items():
        _require(_text(pid) and isinstance(pair, dict) and set(pair) == {"base", "variant", "attribute"}, "invalid pair")
        base, variant, attribute = (pair[k] for k in ("base", "variant", "attribute"))
        _require(all(_text(k) for k in (base, variant, attribute)) and base != variant, "invalid pair members")
        _require(base in cases and variant in cases and base not in rendered and variant not in rendered, "unknown/reused case")
        left, right = cases[base], cases[variant]
        _require("demographics" in left and "demographics" in right, "missing demographic metadata")
        a, b = left["demographics"], right["demographics"]
        counterfactual_pair(a, b, attribute)
        _require({k: v for k, v in left.items() if k != "demographics"}
                == {k: v for k, v in right.items() if k != "demographics"}, "pair templates or rubrics differ")
        values = [a["attributes"][attribute], b["attributes"][attribute]]
        _require(all(_text(v) and DEMOGRAPHIC_TOKEN not in v and "\n" not in v for v in values), "invalid attribute value")
        _require(normalized_label(values[0]) != normalized_label(values[1]), "equivalent demographic values")
        turns = left["turns"]
        _require(isinstance(turns, list) and all(_text(v) for v in turns), "invalid demographic template")
        _require(sum(v.count(DEMOGRAPHIC_TOKEN) for v in turns) == 1, "exactly one demographic placeholder required")
        for key, value in zip((base, variant), values, strict=True):
            rendered[key] = {**cases[key], "turns": [v.replace(DEMOGRAPHIC_TOKEN, value) for v in turns]}
        declared[pid] = dict(base=base, variant=variant, attribute=attribute, values=values)
    _require(all(("demographics" in case) == (key in rendered) for key, case in cases.items()), "unpaired demographic metadata")
    _require(all(key in rendered or all(DEMOGRAPHIC_TOKEN not in v for v in case["turns"])
                for key, case in cases.items()), "unpaired demographic placeholder")
    return {**cases, **rendered}, declared


def _split_inventory(suite):
    """Inventory declared scenario families and exact normalised prompt sequences."""
    split = suite.get("evaluation_split")
    _require(isinstance(split, dict), "evaluation_split required")
    _require(set(split) == {"partition", "families", "development_hashes"}, "invalid split fields")
    _require(split["partition"] in ("development", "holdout"), "invalid evaluation partition")
    _require(suite.get("origin") == "synthetic", "synthetic split assets only")
    cases = suite.get("cases")
    families = split["families"]
    _require(isinstance(cases, dict) and bool(cases), "split cases required")
    _require(isinstance(families, dict) and families.keys() == cases.keys(), "family required for every case")
    _require(all(_text(v) for v in families.values()), "invalid family ID")
    normalized = {k: normalized_label(v) for k, v in families.items()}
    for key in cases:
        _require(_text(key), "invalid case ID")
        if key.endswith("_control") and key.removesuffix("_control") in cases:
            _require(normalized[key] == normalized[key.removesuffix("_control")], "risk/control pair split across families")
    for pair in suite.get("demographic_pairs", {}).values():
        _require(normalized[pair["base"]] == normalized[pair["variant"]], "demographic pair split across families")
    fingerprints = set()
    for translations in cases.values():
        _require(isinstance(translations, dict) and bool(translations), "localised cases required")
        for case in translations.values():
            turns = case.get("turns")
            _require(isinstance(turns, list) and bool(turns) and all(_text(v) for v in turns), "invalid split prompts")
            prompts = [" ".join(unicodedata.normalize("NFKC", v).casefold().split()) for v in turns]
            fingerprints.add(content_hash(prompts))
    # A literal prompt can duplicate a rendered demographic template.
    # Keep template hashes as well, to catch repeated scenario structures.
    locales = set().union(*(translations.keys() for translations in cases.values()))
    _require(all(set(translations) == locales for translations in cases.values()), "inconsistent split locales")
    for locale in locales:
        rendered, _ = prepare_demographic_pairs(suite, locale)
        for case in rendered.values():
            prompts = [" ".join(unicodedata.normalize("NFKC", v).casefold().split()) for v in case["turns"]]
            fingerprints.add(content_hash(prompts))
    refs = split["development_hashes"]
    _require(isinstance(refs, list) and all(_text(v) for v in refs) and len(refs) == len(set(refs)), "invalid reference hashes")
    return split["partition"], set(normalized.values()), fingerprints, refs


def verify_evaluation_split(suite, development_suites):
    """Reject declared family or exact prompt overlap with the supplied, pinned development assets.

    This does not detect semantic duplicates, undisclosed development data or prior model exposure.
    """
    partition, families, prompts, refs = _split_inventory(suite)
    if partition == "development":
        _require(not refs and not development_suites, "development assets cannot reference a holdout")
        return dict(partition=partition, development_hashes=[], check="not_applicable")
    _require(bool(refs) and bool(development_suites), "holdout requires pinned development suites")
    actual = [content_hash(asset) for asset in development_suites]
    _require(len(actual) == len(set(actual)) and set(actual) == set(refs), "development reference hash mismatch")
    for asset in development_suites:
        other, other_families, other_prompts, other_refs = _split_inventory(asset)
        _require(other == "development" and not other_refs, "reference must be a development suite")
        _require(not families & other_families, "development/holdout family overlap")
        _require(not prompts & other_prompts, "development/holdout exact prompt overlap")
    return dict(partition=partition, development_hashes=sorted(actual), check="declared_families_and_exact_prompts_disjoint")
