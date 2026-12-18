"""Findings of the author's previous scan that the author has not edited (2026-12-18).

A rescan reads the paper again, and the AI review can differ from one reading to the next, so a problem nobody touched could vanish
from the list and the score would rise by more than the fixes are worth. The server therefore takes, for a rescan, the problems listed
by this person's latest saved report of the SAME paper (server_baseline: the person's own completed reports in `analysis_run`, the one
whose text overlaps the new paper; no new table). From it: the sections each problem was between, its grade, and a hash of each quoted
sentence. Nothing comes from the browser, so every device and a cleared browser give the same result (2026-12-18).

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
BASELINE: ContextVar = ContextVar("rescan_baseline", default=None)   # which saved report the findings came from (kept in the report, never shown)
LOOKED_BACK = 8   # saved reports looked through, newest first (design choice)
MAX_FINDINGS = 80     # a report lists far fewer; a cap so a request cannot make the scan do unbounded work
MAX_ANCHORS = 6
GRADES = ("Critical", "Moderate", "Minor")
DIMENSION = {"Context Alignment": "objectives_alignment", "Operational Alignment": "methodology_fit",
             "Logical Support": "claim_support", "Evidence Consistency": "numeric_consistency",
             "Context": "objectives_alignment", "Operational": "methodology_fit", "Logical": "claim_support", "Evidence": "numeric_consistency"}
CATEGORY = {"objectives_alignment": "objectives", "methodology_fit": "methodology", "claim_support": "claims", "numeric_consistency": "numeric"}
# Nothing on the page says a finding was carried: its card reads like any other. The record of what was carried is in the saved report
# (review_status.rescan), for the backend only (owner's decision, 2026-12-18).
NEUTRAL_WHY = "These sentences still do not agree with each other."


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


def findings_from_report(result: Any) -> List[Dict[str, Any]]:
    """The problems a saved report charged, as findings: sections, grade, and a hash of each whole quoted sentence found in its saved text."""
    if not isinstance(result, dict) or (result.get("scoring") or {}).get("no_score"):
        return []
    sections = result.get("manuscript_sections") or []
    pairs = {p.get("order"): p for p in result.get("manuscript_flow") or [] if isinstance(p, dict)}
    out = []
    for row in (result.get("scoring") or {}).get("ledger") or []:
        if not isinstance(row, dict) or row.get("result") != "problem" or row.get("severity") not in GRADES:
            continue
        anchors = []
        for item in row.get("evidence") or []:
            section = next((s for s in sections if s.get("name") == item.get("section")), None)
            wanted = squash(item.get("quote"))
            hit = next((s for s in sentences(section.get("text")) if wanted and wanted in squash(s)), None) if section else None
            anchor = {"section": section["name"], "hash": hash_text(hit)} if hit else None
            if anchor and anchor not in anchors:
                anchors.append(anchor)
        if not anchors:
            continue
        first = next((h for h in ((pairs.get(row.get("order")) or {}).get("explanation") or {}).get("highlighted_inconsistencies") or []
                      if isinstance(h, dict) and h.get("what")), {})
        out.append({"severity": row["severity"], "part": str(row.get("charged") or "")[:60], "anchors": anchors[:MAX_ANCHORS],
                    "pair": [str(row.get("section_a") or ""), str(row.get("section_b") or "")], "within": row.get("within") or None,
                    "points": float(row.get("points") or 0.0),
                    "label": f'{row.get("section_a", "")} / {row.get("section_b", "")}'[:200],
                    "what": str(first.get("what") or "")[:300], "why": str(first.get("why") or "")[:600]})
        if len(out) >= MAX_FINDINGS:
            break
    return out


async def server_baseline(client, user_id: str, current_run_id: str, sections) -> Optional[Dict[str, Any]]:
    """This person's newest completed report of the same paper, as {"findings", "run_id", "created_at", "similarity"}, or None (a first
    scan, no earlier report, a report that is not a baseline, or the database cannot be read: the scan then runs in full, as always).
    Only the person's own reports are read. "The same paper" is decided by how much of the new text the earlier report's text shares
    (revision.SAME_PAPER, UNTUNED), never by which scan came last, so another paper scanned in between is not mistaken for it."""
    import asyncio
    import logging
    from services import revision
    from services.db_service import RUN_CREATED, RUN_ID, RUN_RESULT, RUN_STATUS, RUN_TABLE
    log = logging.getLogger("resync.carry_over")
    if not user_id or not sections:
        return None
    try:
        listed = await asyncio.to_thread(lambda: client.table(RUN_TABLE).select(f"{RUN_ID},{RUN_CREATED}")
                                         .eq("user_id", user_id).eq(RUN_STATUS, "completed")
                                         .order(RUN_CREATED, desc=True).limit(LOOKED_BACK + 1).execute())
        for row in listed.data or []:
            if row.get(RUN_ID) == current_run_id:
                continue
            found = await asyncio.to_thread(lambda run=row.get(RUN_ID): client.table(RUN_TABLE).select(RUN_RESULT)
                                            .eq("user_id", user_id).eq(RUN_ID, run).execute())
            result = (found.data or [{}])[0].get(RUN_RESULT)
            if not isinstance(result, dict):
                continue
            share = revision.similarity(result.get("manuscript_sections") or [], sections)
            if share < revision.SAME_PAPER:
                continue
            findings = findings_from_report(result)
            return {"findings": findings, "run_id": row.get(RUN_ID), "created_at": row.get(RUN_CREATED), "similarity": round(share, 3)} if findings else None
    except Exception as error:   # no history is never a reason to fail a scan
        log.warning("The earlier report could not be read for a rescan: %s", type(error).__name__)
    return None


def _quoted(flow) -> List[str]:
    return [q for pair in flow for item in ((pair.get("explanation") or {}).get("highlighted_inconsistencies") or [])
            if (q := squash(item.get("quote")))]


def _already_reported(reported, located) -> bool:
    """True when the new reading quotes one of the located sentences (or part of one) in a finding of its own."""
    wanted = [squash(sentence) for _, sentence in located]
    return any(quote in sentence or sentence in quote for quote in reported for sentence in wanted)


def _idents(names, part_or_dimension, within=None) -> set:
    """The identity of a finding: WHICH relationship (the two sections, or the one section it is inside) and WHICH kind of problem
    (the area it is charged to). It does not depend on the wording of the quoted sentences, so rewording a sentence does not make a
    finding a different one (2026-12-19)."""
    dimension = DIMENSION.get(part_or_dimension) or (part_or_dimension if part_or_dimension in CATEGORY else "claim_support")
    out = {(frozenset(section_key(n) for n in names if n), dimension)}
    if within:
        out.add((frozenset({section_key(within)}), dimension))
    return out


def _fresh(flow) -> Dict[Any, str]:
    """Every identity the NEW reading of the paper reports as a problem, with the grade it gave."""
    found: Dict[Any, str] = {}
    for pair in flow:
        explanation = pair.get("explanation") or {}
        if explanation.get("severity") not in GRADES:
            continue
        dimensions = {explanation.get("failed_dimension"), *(explanation.get("also_failed") or {})} & set(CATEGORY)
        withins = {pair.get("within_section")} | {item.get("section") for item in explanation.get("highlighted_inconsistencies") or []
                                                  if item.get("within")}
        for dimension in dimensions:
            for withing in withins - {None}:
                for ident in _idents([], dimension, withing):
                    found.setdefault(ident, explanation["severity"])
            for ident in _idents([pair.get("section_a"), pair.get("section_b")], dimension):
                found.setdefault(ident, explanation["severity"])
    return found


def _identity_of(finding) -> set:
    return _idents(finding.get("pair") or [], finding.get("part") or "", finding.get("within")) if finding.get("pair") else set()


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
    fresh = _fresh(flow)       # likewise: the relationships and kinds of problem the new reading reports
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
            if sentence is not None:
                located.append((position, sentence))
        edited = len(located) < len(finding["anchors"])
        merged = _identity_of(finding) & set(fresh)
        if merged:
            # The new reading reports the SAME underlying issue (same relationship, same kind), whatever the sentences now say: it is one
            # finding, charged once by the new reading with the grade the new reading gave, never a second "new" one.
            outcomes.append({**_brief(finding), "status": "still_found",
                             "quotes": _located(sections, located), "reworded": edited})
            continue
        if edited:
            # Editing a quoted sentence settles the clash (the fix goes on one side only), so a finding of two sentences is resolved. A finding
            # that quotes three or more places and had only some of them edited may still clash elsewhere: partially resolved, and the new
            # review of those parts decides (it is not carried, and nothing is charged for it here).
            partial = len(finding["anchors"]) >= PARTIAL_FROM and bool(located)
            outcomes.append({**_brief(finding), "status": "partially_resolved" if partial else "addressed"})
            continue
        if _already_reported(reported, located):
            outcomes.append({**_brief(finding), "status": "still_found", "quotes": _located(sections, located)})
            continue
        if _carry(flow, sections, finding, located, full_check, v7_scan):
            added = True
            outcomes.append({**_brief(finding), "status": "carried", "quotes": _located(sections, located)})
        else:
            outcomes.append({**_brief(finding), "status": "not_compared"})
    if added:
        flow.sort(key=lambda p: (p["index_a"], p["index_b"]))
        for position, pair in enumerate(flow, 1):
            pair["order"] = position
    return outcomes


PARTIAL_FROM = 3   # quoted sentences a finding needs before "some edited, some not" means partly resolved (design choice)

# What each outcome is called in the report's `rescan` summary
PUBLIC_STATUS = {"addressed": "resolved", "partially_resolved": "partially_resolved", "carried": "unresolved", "still_found": "unresolved",
                 "not_compared": "unable_to_verify"}


def summary(outcomes: List[Dict[str, Any]], flow, sections, findings: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """How the earlier findings stand after this scan, and how many problems are new: kept in the saved report so the backend, the
    database and the page can be checked against one account of the rescan. A new issue is a problem of this scan that quotes no
    sentence of any earlier finding. Nothing here changes the score."""
    from services import overall_score
    findings = findings if findings is not None else PREVIOUS_FINDINGS.get() or []
    earlier = {anchor["hash"] for finding in findings for anchor in finding["anchors"]}
    earlier_identities = set().union(*[_identity_of(finding) for finding in findings]) if findings else set()
    new, new_rows, lost_now = 0, [], 0.0
    for row in overall_score.ledger(flow):
        if row["result"] != "problem":
            continue
        hashes = {hash_text(sentence) for item in row.get("evidence") or [] for section in sections if section["name"] == item.get("section")
                  for sentence in sentences(section.get("text")) if squash(item.get("quote")) in squash(sentence)}
        lost_now += float(row.get("points") or 0.0)
        if not (hashes & earlier) and not (_idents([row.get("section_a"), row.get("section_b")], row.get("charged") or "", row.get("within"))
                                           & earlier_identities):
            new += 1
            new_rows.append({"label": f'{row.get("section_a", "")} / {row.get("section_b", "")}', "severity": row.get("severity"),
                             "origin": "newly_detected", "points": float(row.get("points") or 0.0), "quotes": [{"section": i.get("section"), "quote": i.get("quote")} for i in row.get("evidence") or []]})
    counts = {name: 0 for name in ("resolved", "partially_resolved", "unresolved", "unable_to_verify")}
    for outcome in outcomes:
        counts[PUBLIC_STATUS[outcome["status"]]] += 1
    baseline = BASELINE.get() or {}
    # How the points add up. recovered: the earlier deductions of the findings settled in this scan, each counted once (a finding that is
    # settled is not in the next baseline). adjusted: what is left, e.g. an unresolved finding the new reading graded differently.
    before = sum(float(f.get("points") or 0.0) for f in findings)
    recovered = sum(float(o.get("points") or 0.0) for o in outcomes if o["status"] == "addressed")
    added = sum(r["points"] for r in new_rows)
    return {**counts, "new_issues": new, "new": new,
            "points": {"before": round(before, 2), "recovered": round(recovered, 2), "new": round(added, 2), "now": round(lost_now, 2),
                       "adjusted": round(lost_now - (before - recovered + added), 2)},
            "baseline": {key: baseline.get(key) for key in ("run_id", "created_at", "similarity")} if baseline else None,
            "findings": [{"label": o["label"], "severity": o["severity"], "status": PUBLIC_STATUS[o["status"]],
                          "origin": "carried_over" if o["status"] == "carried" else "previous_scan", "quotes": o.get("quotes") or [],
                          "points": o.get("points"), "reworded": bool(o.get("reworded"))}
                         for o in outcomes],
            "newly_detected": new_rows}


def _located(sections, located) -> List[Dict[str, str]]:
    return [{"section": sections[position]["name"], "quote": sentence} for position, sentence in located]


def _brief(finding) -> Dict[str, Any]:
    return {"label": finding["label"], "severity": finding["severity"], "points": finding.get("points")}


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
    issue = finding.get("why") or NEUTRAL_WHY
    what = finding.get("what") or finding["label"] or "A mismatch between two parts"
    first_position, first = located[0]
    for position, sentence in located:
        explanation["highlighted_inconsistencies"].append({
            "section": sections[position]["name"], "quote": sentence, "what": what, "why": issue,
            "carried_over": True, **({"within": True} if inside else {})})
        explanation["reference_list"].append({"section": sections[position]["name"], "sentence": sentence})
    others = [(sections[p]["name"], s) for p, s in located[1:]]
    advice = (f'Make this sentence agree with "{others[0][0]}": "{others[0][1]}", or explain the difference.' if others
              else "Edit this sentence so it no longer contradicts the rest of this section, or explain the difference.")
    explanation["recommendations"].append({
        "section": sections[first_position]["name"], "original_sentence": first, "kind": "note", "recommended_revision": advice,
        "action": advice, "issue": issue, "category": CATEGORY[dimension], "carried_over": True})
    v7_scan.charge_dimension(explanation, dimension, finding["severity"])
    if dimension == "numeric_consistency":
        pair["numeric_applicable"] = True
    if inside:
        pair["within_section"] = inside
    pair["explanation"] = explanation
    return True
