"""Offline audit of one saved scan: does every deduction, recommendation and pairing connect end to end?

    python scripts/audit_traceability.py <trace.json> [<trace.json> ...]

A trace is the saved result of a real scan (flow + report). Nothing is sent to any AI service. The chain checked is
manuscript passage -> pairing -> source -> evidence -> finding -> recommendation -> score contribution -> Overall Score.
Every failure is listed; nothing is repaired or invented here.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import overall_score  # noqa: E402


def norm(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip(" .\"'“”")


def audit(path):  # noqa: C901
    trace = json.loads(Path(path).read_text(encoding="utf-8"))
    report = trace.get("report") or (trace if "manuscript_flow" in trace else {})   # a scan trace, or a saved report on its own
    flow = trace.get("flow") or report.get("manuscript_flow") or []
    if not any((p.get("score_trace") or {}).get("checks") for p in flow):
        return {"file": Path(path).name, "pairs": len(flow), "results": {}, "coverage": "no score trace saved", "points_lost": 0, "score": None,
                "recommendations": len(report.get("recommendations") or []), "findings": 0, "failures": [], "unscored_findings": [], "design_rule_points": []}
    sections = {norm(s.get("name")): s.get("text") or "" for s in report.get("manuscript_sections") or []}
    rows = overall_score.ledger(flow)
    cov = overall_score.coverage(rows)
    recs = overall_score.tie_recommendations([dict(r) for r in report.get("recommendations") or []], rows)   # what the pipeline now does
    found = report.get("inconsistencies") or []
    failures, unscored, design = [], [], []
    by_order = {r["order"]: r for r in rows}
    problems = [r for r in rows if r["result"] == "problem"]
    # 1 every deduction has a verified finding with a quoted passage that is really in the manuscript
    for row in problems:
        if not row["evidence"]:
            failures.append(f"deduction on pair {row['order']} ({row['severity']}, -{row['points']}) has no quoted passage")
        for quote in row["evidence"]:
            body = sections.get(norm(quote["section"]), "")
            if body and norm(quote["quote"]) not in norm(body):
                failures.append(f"pair {row['order']}: quoted passage is not in section '{quote['section']}'")
        if row["basis"]["kind"] != "literature":
            design.append(f"pair {row['order']} ({row['section_a']} <> {row['section_b']}): -{row['points']:g} on a Resync design rule")
        if not any(rec.get("pair_order") == row["order"] for rec in recs) and not any(f.get("pair_order") == row["order"] for f in found):
            failures.append(f"deduction on pair {row['order']} has no recommendation or finding that explains it")
    # 2 every recommendation corresponds to a ledger row that is a problem (or is shown as a note without a deduction)
    tips = [rec for rec in recs if rec.get("kind") == "add"]   # "add a linking sentence": a writing tip, never a finding, never a deduction
    recs = [rec for rec in recs if rec.get("kind") != "add"]
    for rec in recs:
        row = by_order.get(rec.get("pair_order"))
        if row is None:
            failures.append(f"recommendation {rec.get('id')} points at pair {rec.get('pair_order')}, which is not in the ledger")
        elif row["result"] == "held" and rec.get("kind") in ("note", "edit"):
            unscored.append(f"recommendation {rec.get('id')} (pair {row['order']}) is a confirmed finding with no verified source: shown, 0 points")
        elif row["result"] != "problem":
            failures.append(f"recommendation {rec.get('id')} (pair {row['order']}) has result '{row['result']}': advice with no deduction, kind={rec.get('kind')}")
        if not rec.get("original_sentence"):
            failures.append(f"recommendation {rec.get('id')} quotes no passage")
        elif sections and not any(norm(rec["original_sentence"]) in norm(body) for body in sections.values()):
            failures.append(f"recommendation {rec.get('id')}: its quoted sentence is not found in any section")
    # 3 the same advice repeated across pairs
    issue_counts = Counter(norm(rec.get("issue"))[:120] for rec in recs)
    for text, count in issue_counts.items():
        if count > 1:
            failures.append(f"the same recommendation text appears {count} times: {text[:70]}")
    # 4 no pairing eligibility depends on score; rows without a published source never carry points
    for row in rows:
        if row["result"] in ("not_evaluated", "not_selected", "outside_lists", "held", "duplicate") and row["points"]:
            failures.append(f"pair {row['order']} has result {row['result']} but carries points")
    score = None if cov["state"] in ("incomplete", "none") else max(0.0, 100 - cov["points_lost"])
    # 5 the report's own number is the ledger's number
    shown = report.get("overall_coherence_score")
    if score is not None and shown is not None and abs(shown - score) > 0.01 and report.get("scoring", {}).get("scoring_version", "").endswith("12-15"):
        failures.append(f"the report shows {shown} but the ledger gives {score}")
    return {"file": Path(path).name, "pairs": len(flow), "results": dict(Counter(r["result"] for r in rows)), "coverage": cov["state"],
            "points_lost": cov["points_lost"], "score": score, "recommendations": len(recs), "tips": len(tips), "findings": len(found), "failures": failures, "unscored_findings": unscored, "design_rule_points": design}


if __name__ == "__main__":
    bad = 0
    for p in sys.argv[1:]:
        out = audit(p)
        bad += len(out["failures"])
        print(json.dumps({k: v for k, v in out.items() if k not in ("failures", "unscored_findings", "design_rule_points")}))
        for line in out["design_rule_points"]:
            print("   DESIGN-RULE POINTS:", line)
        for line in out["unscored_findings"]:
            print("   UNSCORED:", line)
        for line in out["failures"]:
            print("   FAIL:", line)
    print(f"{bad} failure(s)")
    sys.exit(1 if bad else 0)
