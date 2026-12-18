"""Profile proof_v1 (OFF by default): no points without a finding that can be shown.

Before anything is scored, every finding must have (design choice, pending expert validation):
  1. an exact quote from both sides, or both conflicting fragments inside one sentence;
  2. for something missing: the promise, the list of sections searched, and a pairing on its area's list (services/applicability.py);
  3. evidence from this scan: a finding carried over from an earlier version is not re-checked, so it costs nothing.
A finding that fails is not dropped: it is listed under "To check", with the reason, and takes no points.
"""
import re
from typing import Any, Dict, List

from services import applicability

STALE = "From an earlier version and not re-checked in this scan."
ONE_SIDE = "Only one side is quoted, so the problem is not shown."
NOT_LISTED = "These two sections are not a listed pairing for this area."
# What a table of a proposed action plan is headed with. Two or more: its "objectives" are the plan's, not the study's.
PLAN_MARKERS = (r"persons?\s*(?:\(s\))?\s*responsible", r"success\s+indicators?", r"activities\s*/\s*strategies", r"time\s*frame",
                r"resources\s+needed")


# an old finding says it was "kept"; here it is held back, so that sentence would be wrong
_KEPT_NOTE = re.compile(r"\s*\(This could not be re-checked[^)]*\)")


def _squash(text) -> str:
    return " ".join((text or "").split())


def is_action_plan(text) -> bool:
    return sum(bool(re.search(marker, text or "", re.IGNORECASE)) for marker in PLAN_MARKERS) >= 2


def plan_roles(sections, roles) -> Dict[str, str]:
    """A proposed action plan is something the paper recommends, so its objectives are not compared as the study's own."""
    out = dict(roles)
    for section in sections:
        if (out.get(section["name"]) or section.get("role")) == "objectives" and is_action_plan(section.get("text")):
            out[section["name"]] = "recommendations"
    return out


def _real(section, quote, texts) -> bool:
    return bool(quote) and _squash(quote) in texts.get(section, "")


def _same(a, b) -> bool:
    a, b = _squash(a), _squash(b)
    return bool(a and b) and (a in b or b in a)


def _carried(item) -> bool:
    # Only what the revisions_v1 profile brings from an AI reading of the previous version is held as stale. A finding the rescan baseline
    # (services/carry_over.py) puts back is NOT: its quoted sentences are checked word for word against the current paper, below, like any other.
    return item.get("source") == "revision" or str(item.get("source") or "").startswith("Carried over")


HEDGED = "The sentence calls the result borderline, so it does not claim significance outright."
SUBGROUP = "This count is for a subgroup, not the whole sample."
CITED = "This count belongs to a cited study, not to this one."
GRADE = "A grade or year level was read as a number of people."


def doubtful(item, other=None):
    """Why a fixed rule's finding is likely a false alarm (seen on the unmodified papers of the test set), or None."""
    what = str(item.get("what") or "")
    found = [item] + ([other] if other else [])
    if what == "A result above p = 0.05 is called significant":
        if re.search(r"\b(borderline|marginal(ly)?|trend(s|ed|ing)? toward|approach(es|ed|ing) significance)\b", str(item.get("quote")), re.I):
            return HEDGED
    if what.startswith("Different number of"):
        # "Grade 10 students" is a level, not ten students: without it, the two sentences state the same count
        level = r"\b(grade|year|level|phase|batch)\s+\d+(\s+(and|to|or)\s+(grade\s+)?\d+)?"
        quotes = [str(side.get("quote") or "") for side in found]
        if len(quotes) == 2 and any(re.search(level, q, re.I) for q in quotes):
            counts = [set(re.findall(r"\b\d[\d,]*\b(?![.%]\d)", re.sub(level, " ", q, flags=re.I))) for q in quotes]
            if counts[0] & counts[1]:
                return GRADE
        for side in found:
            quote = str(side.get("quote") or "")
            if re.search(r"\balthough\s+\d+\s+(of the\s+)?(respondents|participants)\b|\bcompris\w+\s+only\b|\bof whom\b", quote, re.I):
                return SUBGROUP
            if (re.search(r"introduction|literature|background", str(side.get("section")), re.I)
                    and re.search(r"\bet al\.|\([^()]*\b(19|20)\d{2}[a-z]?\s*\)", quote)):
                return CITED
    return None


def other_side(item, explanation, texts):
    """The quote from another section that this finding conflicts with: {"section", "quote"} or None."""
    candidates = [(r.get("section"), r.get("sentence")) for r in explanation.get("reference_list") or []]
    candidates += [(o.get("section"), o.get("quote")) for o in explanation.get("highlighted_inconsistencies") or []
                   if o is not item and o.get("why") == item.get("why") and not _carried(o)]
    for section, quote in candidates:
        if section != item.get("section") and _squash(quote) != _squash(item.get("quote")) and _real(section, quote, texts):
            return {"section": section, "quote": quote}
    return None


def proof_of(item, explanation, texts):
    """({"quotes": [...], "within": section|None, "searched": [...]}, None) when the finding is shown, else (None, why not)."""
    if _carried(item):
        return None, STALE
    section, quote = item.get("section"), item.get("quote")
    if not _real(section, quote, texts):
        return None, "The quoted words are not in the current paper."
    own = {"section": section, "quote": quote}
    if doubtful(item, other_side(item, explanation, texts)):
        return None, doubtful(item, other_side(item, explanation, texts))
    if item.get("within"):
        return {"quotes": [own], "within": section, "searched": []}, None
    if item.get("searched"):
        return {"quotes": [own], "within": None, "searched": list(item["searched"])}, None
    other = other_side(item, explanation, texts)
    if not other:
        return None, ONE_SIDE
    return {"quotes": [own, other], "within": None, "searched": []}, None


def _once(shown, failed):
    """One conflict is charged once: the same quoted words are not charged again under a second area."""
    counted, seen = [], {}
    for item, found, part in sorted(shown, key=lambda entry: entry[2] != failed):
        key = (frozenset(_squash(q["quote"]) for q in found["quotes"]),
               item.get("what") if found["within"] or found["searched"] else None)
        if seen.setdefault(key, part) == part:
            counted.append((item, found, part))
    return counted


def apply(flow, sections, roles) -> Dict[str, List[Dict[str, Any]]]:
    """Removes every charge that is not shown. Returns {"proof": what each charge rests on, "to_check": what was held back}."""
    from services.v7_explain import SHORT_CATEGORY
    texts = {s["name"]: _squash(s.get("text")) for s in sections}
    part_of = {category: part for part, category in SHORT_CATEGORY.items()}
    proof, to_check = [], []
    for pair in flow:
        explanation = pair.get("explanation")
        if not explanation or pair.get("severity") not in ("Critical", "Moderate", "Minor"):
            continue
        names = (pair["section_a"], pair["section_b"])
        kinds = [roles.get(n) or next((s.get("role") for s in sections if s["name"] == n), None) for n in names]
        listed = applicability.parts_for(*kinds)
        charges = {pair.get("failed_dimension"): pair["severity"], **(explanation.get("also_failed") or {})}
        charges = {part: grade for part, grade in charges.items() if part in SHORT_CATEGORY}
        recs = explanation.get("recommendations") or []
        shown, held = [], []   # (item, its proof, its area) and (item, why not, its area)
        for item in explanation.get("highlighted_inconsistencies") or []:
            part = next((part_of.get(r.get("category")) for r in recs if _same(r.get("original_sentence"), item.get("quote"))), None)
            part = part if part in charges else pair.get("failed_dimension")
            found, why_not = proof_of(item, explanation, texts)
            # a conflict quoted from both sides counts wherever it is (owner decision 2026-12-11); the list still holds the rest
            if found and not found["within"] and len(found["quotes"]) < 2 and part not in listed:
                found, why_not = None, NOT_LISTED
            (shown if found else held).append((item, found or why_not, part))
        counted = _once(shown, pair.get("failed_dimension"))
        # a conflict quoted, word for word, from each of the two sections: what a cross-check needs before it may cost points
        both = next((found["quotes"] for _, found, _ in counted if {q["section"] for q in found["quotes"]} == set(names)), None)
        if both:
            pair["two_sided"] = [{"section": q["section"], "quote": q["quote"]} for q in both]
        kept = {}
        for part, grade in charges.items():
            mine = [entry for entry in counted if entry[2] == part]   # an area is charged only for a finding of its own
            if mine:
                kept[part] = grade
                item, found, _ = mine[0]
                proof.append({"part": part, "severity": grade, "section_a": names[0], "section_b": names[1], "what": item.get("what"),
                              "rationale": None if found["within"] else listed.get(part),
                              "basis": None if found["within"] or part not in listed else applicability.basis(part, *kinds), **found})
        bad_quotes = [item.get("quote") for item, _, _ in held]
        for item, why_not, part in held:
            to_check.append({"part": part, "section_a": names[0], "section_b": names[1], "section": item.get("section"),
                             "quote": item.get("quote"), "what": _KEPT_NOTE.sub("", str(item.get("what") or "")), "reason": why_not})
        if charges and not recs and not shown and not held:
            to_check.append({"part": pair.get("failed_dimension"), "section_a": names[0], "section_b": names[1], "section": None,
                             "quote": None, "what": explanation.get("link_summary"), "reason": ONE_SIDE})
        explanation["highlighted_inconsistencies"] = [item for item, _, _ in shown]
        explanation["recommendations"] = [r for r in recs if part_of.get(r.get("category")) in kept
                                          and not any(_same(r.get("original_sentence"), q) for q in bad_quotes)]
        order = {"Critical": 3, "Moderate": 2, "Minor": 1}
        main = max(kept, key=lambda p: (order[kept[p]], p == pair.get("failed_dimension"))) if kept else None
        pair["severity"] = explanation["severity"] = kept[main] if main else "None"
        pair["failed_dimension"] = explanation["failed_dimension"] = main or "none"
        explanation["also_failed"] = {p: g for p, g in kept.items() if p != main}
        inside = {found["within"] for _, found, _ in shown}
        if kept and len(inside) == 1 and None not in inside:
            pair["within_section"] = inside.pop()
    return {"proof": proof, "to_check": to_check}
