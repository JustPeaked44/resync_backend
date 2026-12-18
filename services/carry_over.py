"""Findings of the author's previous scan that the author has not edited (2026-12-18).

A rescan reads the paper again, and the AI review can differ from one reading to the next, so a problem nobody touched could vanish
from the list and the score would rise by more than the fixes are worth. The author's own browser therefore sends, with a rescan, a
short list of the problems the previous report listed: the sections each was between, its grade, and a hash of each quoted sentence
(never the text of the paper; see src/lib/revisionLabels.ts). Resync keeps nothing between scans: this list lives for one scan only.

For every listed problem the NEW paper decides, with no AI and no guessing:
  addressed   a quoted sentence was changed or removed: nothing is carried, the new reading decides what is left
  still_found the new reading already reports it: counted once, as before
  carried     every quoted sentence is still, word for word, in its section and the new reading did not report it: it is put back
              with its earlier grade, so it is shown and scored exactly once
  not_compared a section it belongs to is not part of this scan: not carried

So editing one recommendation of five leaves four, and the score changes only by the points of the one that was addressed.
The text that comes back is always taken from the new paper (the sentence whose hash matches), never from the browser.
"""
import re
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

PREVIOUS_FINDINGS: ContextVar = ContextVar("previous_findings", default=None)
MAX_FINDINGS = 80     # a report lists far fewer; a cap so a request cannot make the scan do unbounded work
MAX_ANCHORS = 6
GRADES = ("Critical", "Moderate", "Minor")
DIMENSION = {"Context Alignment": "objectives_alignment", "Operational Alignment": "methodology_fit",
             "Logical Support": "claim_support", "Evidence Consistency": "numeric_consistency",
             "Context": "objectives_alignment", "Operational": "methodology_fit", "Logical": "claim_support", "Evidence": "numeric_consistency"}
CATEGORY = {"objectives_alignment": "objectives", "methodology_fit": "methodology", "claim_support": "claims", "numeric_consistency": "numeric"}
SOURCE = "Carried over from your previous scan: this sentence has not been edited since."


def squash(text: Any) -> str:
    """The same normalisation as the website's `squash` (lower case, every run of non letters and digits becomes one space)."""
    return " ".join("".join(ch if ch.isalnum() else " " for ch in str(text or "").lower()).split())


def hash_text(text: Any) -> str:
    """FNV-1a of the normalised sentence in base 36: the same value the website computes (see tests/test_carry_over.py)."""
    h = 0x811C9DC5
    for ch in squash(text):
        h = ((h ^ ord(ch)) * 0x01000193) & 0xFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        h, rest = divmod(h, 36)
        out = digits[rest] + out
        if not h:
            return out


def sentences(text: Any) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")) if squash(s)]


def section_key(name: Any) -> str:
    return re.sub(r" \d+$", "", squash(name))


def clean(value: Any) -> Optional[List[Dict[str, Any]]]:
    """The list a client sent (a list, or a JSON array in a form field) as safe findings, or None when there is nothing usable."""
    import json
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, list):
        return None
    out = []
    for item in value[:MAX_FINDINGS]:
        if not isinstance(item, dict) or item.get("severity") not in GRADES:
            continue
        anchors = [{"section": str(a["section"])[:300], "hash": a["hash"]} for a in (item.get("anchors") or [])[:MAX_ANCHORS]
                   if isinstance(a, dict) and isinstance(a.get("section"), str) and isinstance(a.get("hash"), str)
                   and re.fullmatch(r"[0-9a-z]{1,8}", a["hash"])]
        if not anchors:
            continue
        out.append({"severity": item["severity"], "part": str(item.get("part") or "")[:60], "anchors": anchors,
                    "label": str(item.get("label") or "")[:200]})
    return out or None


def _quoted(flow) -> List[str]:
    return [q for pair in flow for item in ((pair.get("explanation") or {}).get("highlighted_inconsistencies") or [])
            if (q := squash(item.get("quote")))]


def _already_reported(reported, located) -> bool:
    """True when the new reading quotes one of the located sentences (or part of one) in a finding of its own."""
    wanted = [squash(sentence) for _, sentence in located]
    return any(quote in sentence or sentence in quote for quote in reported for sentence in wanted)


def apply(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], findings: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Accounts for every earlier finding in `findings` (default: the ones set for this scan). Returns what became of each."""
    from services import full_check, v7_scan
    findings = findings if findings is not None else PREVIOUS_FINDINGS.get()
    if not findings:
        return []
    index: Dict[str, int] = {}
    for position, section in enumerate(sections):
        index.setdefault(section_key(section["name"]), position)
    by_hash: Dict[int, Dict[str, str]] = {}
    reported = _quoted(flow)   # what the new reading found by itself: taken before anything is carried, so a carried problem never hides another
    outcomes, added = [], False
    for finding in findings:
        keys = [section_key(a["section"]) for a in finding["anchors"]]
        if any(key not in index for key in keys):
            outcomes.append({**_brief(finding), "status": "not_compared"})
            continue
        located = []
        for anchor, key in zip(finding["anchors"], keys):
            position = index[key]
            if position not in by_hash:
                by_hash[position] = {hash_text(s): s for s in sentences(sections[position].get("text"))}
            sentence = by_hash[position].get(anchor["hash"])
            if sentence is None:
                break
            located.append((position, sentence))
        if len(located) < len(finding["anchors"]):
            outcomes.append({**_brief(finding), "status": "addressed"})
            continue
        if _already_reported(reported, located):
            outcomes.append({**_brief(finding), "status": "still_found"})
            continue
        if _carry(flow, sections, finding, located, full_check, v7_scan):
            added = True
            outcomes.append({**_brief(finding), "status": "carried"})
        else:
            outcomes.append({**_brief(finding), "status": "not_compared"})
    if added:
        flow.sort(key=lambda p: (p["index_a"], p["index_b"]))
        for position, pair in enumerate(flow, 1):
            pair["order"] = position
    return outcomes


def _brief(finding) -> Dict[str, Any]:
    return {"label": finding["label"], "severity": finding["severity"]}


def _carry(flow, sections, finding, located, full_check, v7_scan) -> bool:
    positions = sorted({position for position, _ in located})
    if len(positions) > 2:
        return False
    if len(positions) == 1:
        pair = v7_scan._pair_with(flow, positions[0])
        inside = sections[positions[0]]["name"]
    else:
        pair, inside = full_check._ensure_pair(flow, sections, *positions), None
    if pair is None:
        return False
    dimension = DIMENSION.get(finding["part"], "claim_support")
    explanation = pair["explanation"] or v7_scan._empty_explanation()
    issue = "A problem found in your previous scan is still here: the quoted sentences have not been edited."
    first_position, first = located[0]
    for position, sentence in located:
        explanation["highlighted_inconsistencies"].append({
            "section": sections[position]["name"], "quote": sentence, "what": finding["label"] or issue, "why": issue,
            "source": "previous scan", **({"within": True} if inside else {})})
        explanation["reference_list"].append({"section": sections[position]["name"], "sentence": sentence})
    others = [(sections[p]["name"], s) for p, s in located[1:]]
    advice = (f'Make this sentence agree with "{others[0][0]}": "{others[0][1]}", or explain the difference.' if others
              else "Edit this sentence so it no longer contradicts the rest of this section, or explain the difference.")
    explanation["recommendations"].append({
        "section": sections[first_position]["name"], "original_sentence": first, "kind": "note", "recommended_revision": advice,
        "action": advice, "issue": issue, "category": CATEGORY[dimension], "source": SOURCE})
    v7_scan.charge_dimension(explanation, dimension, finding["severity"])
    if dimension == "numeric_consistency":
        pair["numeric_applicable"] = True
    if inside:
        pair["within_section"] = inside
    pair["explanation"] = explanation
    return True
