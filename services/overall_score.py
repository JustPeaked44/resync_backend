"""One Overall Score from the evaluated pairings (scoring-2026-12-15). The four categories label pairings; they have no score.

The formula (profile penalty_v1, the server default):

    Overall = 100 - (points of every distinct confirmed problem), never below 0.

* A problem is a pairing whose two quoted statements cannot both stand. Its points follow its grade: Critical 15, Moderate 5, Minor 1
  (v7_scan.PENALTY_POINTS). A pairing is charged ONCE, at its worst grade, even when two categories both found it.
* A sentence already charged to another pairing is a duplicate: listed, never charged again (v7_scan.duplicate_issue_orders).
* An aligned pairing costs nothing. It earns the right to show a score: with nothing evaluated there is no score.
* A pairing that was not selected, not rated, not reviewed, outside every list or held for checking is listed and never counts as a problem.
* If any listed pairing could not be evaluated, no number is shown (coverage.py): the points found so far are reported instead.

Points are absolute, not divided by the number of pairings, so a longer paper is not marked down for having more sections and a short
one is not marked up for having fewer. A longer paper can still contain more problems. Whether to divide by length is an open decision
that needs a measurement choice from the adviser (docs/PAIRING_FRAMEWORK.md): every divisor would add a constant nobody has validated.
"""
from typing import Any, Dict, List, Optional

from services import applicability, pairing_framework

MODEL = "overall_pairings_v1"
CATEGORY_NAME = {"context_alignment": "Context", "operational_alignment": "Operational",
                 "logical_support": "Logical", "evidence_consistency": "Evidence"}
_PASS_RULES = ("pass_reviewed", "pass_model", "matched_quantity", "no_figure_conflict", "advice_filtered")


def _points(severity: Optional[str]) -> float:
    from services import v7_scan
    return float(v7_scan.PENALTY_POINTS.get(severity, 0.0))


def _evidence(pair: Dict[str, Any]) -> List[Dict[str, str]]:
    seen, out = set(), []
    both = [] if _on_a_list(pair) else pair.get("two_sided") or []   # a cross-check is shown with the sentence from each side
    for item in both + ((pair.get("explanation") or {}).get("highlighted_inconsistencies") or []):
        key = (item.get("section"), item.get("quote"))
        if item.get("quote") and key not in seen:
            seen.add(key)
            out.append({"section": item.get("section") or "", "quote": item["quote"]})
    return out


def _published(pair: Dict[str, Any]) -> set:
    """The category names for which a VERIFIED published source backs comparing this pair. It decides how the pairing is described
    (published source or Resync design rule, pending expert validation); it does not decide whether the pairing counts."""
    roles = applicability.pair_roles(pair)
    names = set()
    for key in applicability.parts_for(*roles):
        label = pairing_framework.LABEL_OF_KEY.get(key)
        if label and pairing_framework.basis_for(key, *roles)["kind"] == "literature":
            names.add(label)
    return names


def _on_a_list(pair: Dict[str, Any]) -> bool:
    """A pairing counts when it is on one of the category lists (docs/PAIRING_MATRIX.md): with a verified source, or as a Resync design rule."""
    roles = applicability.pair_roles(pair)
    return any(key in pairing_framework.LABEL_OF_KEY for key in applicability.parts_for(*roles))


def _classify(pair: Dict[str, Any]) -> Dict[str, Any]:
    """result, severity, points, charged category for one pairing, from the checks the scoring already made."""
    checks = ((pair.get("score_trace") or {}).get("checks") or {})
    if not _on_a_list(pair):   # a whole-manuscript cross-check: it costs points only for a conflict quoted from both sections
        confirmed = [(n, e) for n, e in checks.items() if e.get("rule") == "contradiction" and e.get("counted")
                     and e.get("severity") and (e.get("category_points_lost") or 0) > 0]
        if not confirmed:
            return {"result": "outside_lists", "severity": None, "points": 0.0, "charged": None}
        if not pair.get("two_sided"):
            return {"result": "held", "severity": None, "points": 0.0, "charged": None}   # one side only: noted, no points
        name, entry = max(confirmed, key=lambda item: _points(item[1]["severity"]))
        return {"result": "problem", "severity": entry["severity"], "points": _points(entry["severity"]),
                "charged": CATEGORY_NAME.get(name)}
    if pair["scores"].get("overall_coherence") is None:
        return {"result": "not_evaluated", "severity": None, "points": 0.0, "charged": None}
    found = [(name, e) for name, e in checks.items() if e.get("rule") == "contradiction" and e.get("severity")]
    counted = [(n, e) for n, e in found if e.get("counted") and (e.get("category_points_lost") or 0) > 0]
    if counted:   # one charge for the pairing: its worst grade, whichever categories found it
        name, entry = max(counted, key=lambda item: _points(item[1]["severity"]))
        return {"result": "problem", "severity": entry["severity"], "points": _points(entry["severity"]),
                "charged": CATEGORY_NAME.get(name)}
    rules = {e.get("rule") for e in checks.values()}
    if "same_issue" in rules:
        return {"result": "duplicate", "severity": None, "points": 0.0, "charged": None}
    if found:
        return {"result": "duplicate", "severity": None, "points": 0.0, "charged": None}
    if "not_selected" in rules:
        return {"result": "not_selected", "severity": None, "points": 0.0, "charged": None}
    if rules & set(_PASS_RULES):
        return {"result": "aligned", "severity": None, "points": 0.0, "charged": None}
    if rules and rules <= {"not_applicable_for_pair", "no_figures", "whole_paper_other_category", "provisional_pair"}:
        return {"result": "outside_lists", "severity": None, "points": 0.0, "charged": None}
    return {"result": "not_evaluated", "severity": None, "points": 0.0, "charged": None}


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split()).strip(" .\"'")


def _verdicts(flow) -> List[Dict[str, Any]]:
    """_classify for every pairing, then one more rule: a sentence is charged once. When two problems quote the same sentence they are one
    underlying inconsistency, so only the worst-graded (then the first) is charged and the others are listed as duplicates."""
    verdicts = [_classify(pair) for pair in flow]
    order = sorted((i for i, v in enumerate(verdicts) if v["result"] == "problem"), key=lambda i: (-verdicts[i]["points"], not _on_a_list(flow[i]), i))
    charged: set = set()
    for i in order:
        quotes = {_norm(item["quote"]) for item in _evidence(flow[i])}
        if quotes & charged:
            verdicts[i] = {"result": "duplicate", "severity": None, "points": 0.0, "charged": None}
        else:
            charged |= quotes
    return verdicts


def ledger(flow, review_status=None) -> List[Dict[str, Any]]:
    """One row per pairing: why it was compared, which category validates it, what happened and what it cost."""
    rows = []
    for pair, verdict in zip(flow, _verdicts(flow)):
        roles = applicability.pair_roles(pair)
        listed = applicability.parts_for(*roles)
        categories = [pairing_framework.LABEL_OF_KEY[key] for key in listed if key in pairing_framework.LABEL_OF_KEY]
        if verdict["charged"] and verdict["charged"] not in categories:   # a problem quoted from both sections shows the part it is about
            categories.append(verdict["charged"])
        backed = _published(pair)
        charged = verdict["charged"] or next((c for c in categories if c in backed), None) or (categories[0] if categories else None)
        key = pairing_framework.KEY_OF_LABEL.get(charged) if charged else None
        if key and charged not in backed and backed:   # the finding is labelled with a category that has no source for this pair; the pair's own source is shown
            key = pairing_framework.KEY_OF_LABEL[sorted(backed)[0]]
        basis = pairing_framework.basis_for(key, *roles) if key else {"kind": "design-decision", "strength": None, "sources": [],
                                                                      "note": f"Not on any list ({pairing_framework.DESIGN})."}
        rows.append({
            "order": pair.get("order"), "section_a": pair.get("section_a", ""), "section_b": pair.get("section_b", ""),
            "categories": categories, "charged": verdict["charged"],
            "cross_check": not _on_a_list(pair),
            "why": (listed.get(key, "") if key else "") if _on_a_list(pair) else
                   "A cross-check found a conflict, quoted from both sections." if verdict["result"] in ("problem", "duplicate") else
                   "Only one side of the suspected conflict could be quoted, so it takes no points." if verdict["result"] == "held" else
                   "Cross-checked for contradictions.",
            "relationship": pairing_framework.CATEGORIES[pairing_framework.LABEL_OF_KEY[key]]["principle"] if key else "",
            "basis": basis, "result": verdict["result"], "severity": verdict["severity"], "points": verdict["points"],
            "counts": verdict["result"] == "problem",
            "reviewed": (pair.get("explanation") or {}).get("severity") is not None,   # the AI answered for this pairing
            "evidence": _evidence(pair) if verdict["result"] in ("problem", "duplicate", "held") else [],
            **({"within": pair["within_section"]} if pair.get("within_section") else {})})
    for item in (review_status or {}).get("to_check") or []:   # held back: listed for the author, no points
        rows.append({"order": None, "cross_check": False, "section_a": item.get("section_a", ""), "section_b": item.get("section_b", ""),
                     "categories": [pairing_framework.LABEL_OF_KEY.get(item.get("part"), "")], "charged": None,
                     "why": item.get("reason", ""), "relationship": "", "basis": {"kind": "design-decision", "strength": None, "sources": [],
                     "note": "A suspected problem the second reading did not confirm."}, "result": "held", "severity": None,
                     "points": 0.0, "counts": False,
                     "evidence": [{"section": item.get("section_a", ""), "quote": item["quote"]}] if item.get("quote") else []})
    return rows


def points_lost(flow) -> float:
    return float(sum(v["points"] for v in _verdicts(flow)))


def coverage(rows, review_status=None) -> Dict[str, Any]:
    count = lambda name: sum(r["result"] == name for r in rows)
    aligned, problems, duplicates = count("aligned"), count("problem"), count("duplicate")
    not_evaluated, not_selected, held, outside = count("not_evaluated"), count("not_selected"), count("held"), count("outside_lists")
    evaluated = aligned + problems + duplicates
    eligible = evaluated + not_evaluated + not_selected
    notes = []
    if not_evaluated:
        notes.append(f"{not_evaluated} listed {'pairing' if not_evaluated == 1 else 'pairings'} could not be evaluated, so no score is shown.")
    if not_selected:
        notes.append(f"{not_selected} listed {'pairing was' if not_selected == 1 else 'pairings were'} not reviewed (review limit); "
                     "they are not counted as problems.")
    unsourced = sum(r["result"] == "held" and r.get("order") is not None for r in rows)
    if unsourced:   # confirmed in the text, but no verified source asks for this comparison: the author is told, the score is not changed
        notes.append(f"{unsourced} suspected {'conflict' if unsourced == 1 else 'conflicts'} from a cross-check could be quoted from one section only, "
                     "so it took no points.")
    if held - unsourced:
        notes.append(f"{held - unsourced} suspected {'problem is' if held - unsourced == 1 else 'problems are'} listed to check and took no points.")
    if outside:
        notes.append(f"{outside} whole-manuscript cross-{'check' if outside == 1 else 'checks'} found no verified conflict and took no points.")
    status = review_status or {}
    area = status.get("area_review") or {}
    if any(a.get("status") == "failed" for a in area.values()) or status.get("objective_check") == "failed":
        notes.append("An extra whole-paper check did not finish, so there may be more problems.")
    state = ("none" if not evaluated else "incomplete" if not_evaluated else
             "limited" if (not_selected or held or [n for n in notes if "cross-check" not in n or "one section" in n]) else "complete")
    return {"state": state, "eligible": eligible, "evaluated": evaluated, "aligned": aligned, "problems": problems,
            "duplicates": duplicates, "held": held, "not_evaluated": not_evaluated, "not_selected": not_selected,
            "outside_lists": outside, "points_lost": float(sum(r["points"] for r in rows)), "notes": notes}


def tie_recommendations(recommendations, rows):
    """Connects every recommendation to the ledger row behind it. Advice about a pair the ledger calls a duplicate (the same sentence is
    already charged and advised on another pair) is dropped, so one inconsistency is advised once. Each kept recommendation says what it
    did to the score: its points, 'no points: no verified source asks for this comparison', or 'writing tip'."""
    by_order = {row["order"]: row for row in rows if row.get("order") is not None}
    kept = []
    for rec in recommendations:
        row = by_order.get(rec.get("pair_order"))
        if rec.get("kind") == "add":
            rec["score_effect"] = "Writing tip: no points."
        elif row is None:
            rec["score_effect"] = "No points."
        elif row["result"] == "duplicate":
            continue
        elif row["result"] == "problem":
            rec["score_effect"] = f"{row['severity']}: -{row['points']:g} points."
        elif row["result"] == "held":
            rec["score_effect"] = "No points: the conflict is not quoted from both sections."
        else:
            rec["score_effect"] = "No points."
        kept.append(rec)
    return kept


def summary(flow, review_status=None) -> Dict[str, Any]:
    """What the report's `scoring` block carries beside the older fields."""
    rows = ledger(flow, review_status)
    critical = sum(r["result"] == "problem" and r.get("severity") == "Critical" for r in rows)
    return {"model": MODEL, "ledger": rows, "coverage": dict(coverage(rows, review_status), critical_issues=critical),
            "formula": ("One Overall Score. It starts at 100 and loses the points of every distinct confirmed problem found in a "
                        "listed pairing, or in a whole-manuscript cross-check where both sections are quoted (Critical 15, Moderate 5, "
                        "Minor 1). A pairing is charged once, at its worst grade. Aligned, duplicate, held, unreviewed and no-conflict "
                        "checks never cost points. The four categories explain why a pairing is compared and are not scored."),
            "framework": pairing_framework.framework_report()}
