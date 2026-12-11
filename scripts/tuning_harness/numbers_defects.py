"""Number defects for numbers_v2, measured end to end on the product's FIXED RULES (no model, no Gemini; model scores are fixed at 0.65,
so nothing here says anything about the model). All text and every figure is invented.

  random_figures   unrelated figures dropped into Methods and Results: nothing should be charged, and no point should be earned
  changed_percent  the second section states a different percentage (same wording, or reworded)
  changed_mean     the second section states a different mean score (a decimal, not a headcount)
  unsupported      a percentage in the Abstract or Conclusion that the Results never report
  matched_control  CONTROL: the same quantity with the same value in Methods and Results (should earn the numeric point)
  derivable        CONTROL: a percentage in the Abstract or Conclusion that follows from counts in the Results (nothing should happen)
"""
import os
import random
from typing import Dict, List

from scripts.tuning_harness import data
from services import numbers_v2, v7_scan

SEED = 20261213
FIXED_SCORE = 0.65   # about what the model gives ordinary good writing (see the note in services/v7_scan.py); it passes CHECK_PASS_AT
HEADCOUNT = "A total of 120 respondents took part in the survey."
UNRELATED = ["The venue had {n} chairs.", "The school library holds {n} books.", "Rainfall in that month reached {n}% of normal.",
             "The main building is {n} years old.", "The car park takes {n} vehicles.", "The canteen sold {n} lunches on Monday."]


def _case(kind: str, variant: str, position: str, first: str, second: str, a: List[str], b: List[str], inserted: List[str]) -> dict:
    return {"kind": kind, "variant": variant, "position": position, "pair": [first, second], "inserted": inserted,
            "sections": [data.section(first, a), data.section(second, b)]}


def build_cases() -> List[dict]:
    paper, rng, cases = data.base_paper(), random.Random(SEED), []
    for n in range(5):   # random figures: five different pairs of unrelated sentences
        first, second = [t.format(n=rng.randrange(11, 990)) for t in rng.sample(UNRELATED, 2)]
        for pos in data.POSITIONS:
            cases.append(_case("random_figures", "unrelated", pos, "methodology", "results",
                               data.insert_at(paper["methodology"], first, pos), data.insert_at(paper["results"], second, pos), [first, second]))
    changes = {
        ("changed_percent", "same_wording"): ("Of the learners, 65% rated the feedback as useful.", "Of the learners, 40% rated the feedback as useful."),
        ("changed_percent", "reworded"): ("Of the learners, 65% rated the feedback as useful.", "About 40% of the students found the comments helpful."),
        ("changed_mean", "same_wording"): ("The mean essay score of the learners was 3.45 out of 5.", "The mean essay score of the learners was 2.10 out of 5."),
    }
    for (kind, variant), (base, changed) in changes.items():
        for first, second in data.PAIRS:
            for pos in data.POSITIONS:
                cases.append(_case(kind, variant, pos, first, second, [base] + paper[first], data.insert_at(paper[second], changed, pos), [changed]))
    for first, second, holder in (("abstract", "results", "abstract"), ("results", "conclusion", "conclusion")):
        results = [HEADCOUNT, "Of the respondents, 72 were female and 48 were male."] + paper["results"]
        for pos in data.POSITIONS:
            for kind, sentences in (("unsupported", ["Overall 92% of the learners kept the writing habit.",
                                                     "Overall 37% of the learners joined a second course.",
                                                     "Overall 11% of the learners asked for more sessions."]),
                                    ("derivable", ["Of the respondents, 60% were female.", "Of the respondents, 40% were male."])):
                for number, sentence in enumerate(sentences):
                    own = data.insert_at(paper[holder], sentence, pos)
                    a, b = (own, results) if holder == first else (results, own)
                    cases.append(_case(kind, f"{holder}_{number}", pos, first, second, a, b, [sentence]))
    controls = {"percent": "Of the learners, 65% rated the feedback as useful.", "mean": "The mean essay score of the learners was 3.45 out of 5.",
                "scale": "Learners rated the written feedback 4.2 out of 5."}
    for variant, sentence in controls.items():
        for pos in data.POSITIONS:
            cases.append(_case("matched_control", variant, pos, "methodology", "results",
                               [sentence] + paper["methodology"], data.insert_at(paper["results"], sentence, pos), [sentence]))
    return cases


def run_case(case: dict, numbers_on: bool) -> Dict[str, bool]:
    """What the report would hold for the pair: a charged finding, an informational note, and whether the numeric check earned a point."""
    saved = os.environ.get("SCORING_PROFILES")
    os.environ["SCORING_PROFILES"] = "numbers_v2" if numbers_on else ""
    try:
        sections = [dict(s) for s in case["sections"]]
        roles = {s["name"]: s["role"] for s in sections}
        scores = dict({key: FIXED_SCORE for key in v7_scan.SCORE_KEYS}, pair_weight=1.0)
        flow = v7_scan.assemble_flow(sections, [{"index_a": 0, "index_b": 1, "scores": scores}])
        for rule in (v7_scan.apply_figure_conflicts, v7_scan.apply_stat_conflicts, v7_scan.apply_words_digits_conflicts,
                     v7_scan.apply_significance_conflicts, v7_scan.apply_nonsignificant_claim_conflicts):
            rule(flow, sections)
        if numbers_on:
            numbers_v2.apply_numbers_v2(flow, sections, roles)
        pair = flow[0]
        explanation = pair["explanation"] or {}
        quotes = [item.get("quote") or "" for item in explanation.get("highlighted_inconsistencies", [])]
        notes = [n["quote"] for n in (pair.get("numbers_v2") or {}).get("notes", [])]
        pair["severity"] = explanation.get("severity", "None")
        pair["failed_dimension"] = explanation.get("failed_dimension", "none")
        v7_scan.manuscript_score(flow)
        numeric = pair["score_trace"]["checks"]["evidence_consistency"]

        def about(texts):
            return any(t and (t in s or s in t) for t in texts for s in case["inserted"])
        return {"finding_on_inserted": about(quotes), "any_finding": bool(quotes), "note_on_inserted": about(notes),
                "earns_a_numeric_point": bool(numeric["counted"] and numeric["credit"] == 1.0)}
    finally:
        if saved is None:
            os.environ.pop("SCORING_PROFILES", None)
        else:
            os.environ["SCORING_PROFILES"] = saved


def table() -> str:
    cases = build_cases()
    results = {False: [run_case(c, False) for c in cases], True: [run_case(c, True) for c in cases]}
    columns = (("finding_on_inserted", "finding"), ("note_on_inserted", "note"), ("earns_a_numeric_point", "point"))
    lines = ["== NUMBER DEFECTS, end to end on the fixed rules only (no model, no Gemini). finding = a charged finding quotes the inserted text; "
             "note = an uncharged note quotes it; point = the pair earns a full numeric point ==",
             f"{'type':17}{'variant':14}{'position':9}{'n':>4} | " + "".join(f"{'def ' + label:>12}" for _, label in columns) + " | "
             + "".join(f"{'v2 ' + label:>11}" for _, label in columns)]
    keys = []
    for case in cases:
        variant = case["variant"].rsplit("_", 1)[0] if case["kind"] in ("unsupported", "derivable") else case["variant"]
        key = (case["kind"], variant, case["position"])
        if key not in keys:
            keys.append(key)
    for kind, variant, position in keys:
        chosen = [i for i, c in enumerate(cases) if c["kind"] == kind and c["position"] == position
                  and (c["variant"] == variant or c["variant"].startswith(variant + "_"))]
        cells = [[f"{100 * sum(results[on][i][key] for i in chosen) / len(chosen):.0f}%" for key, _ in columns] for on in (False, True)]
        lines.append(f"{kind:17}{variant:14}{position:9}{len(chosen):4} | " + "".join(f"{c:>12}" for c in cells[0]) + " | "
                     + "".join(f"{c:>11}" for c in cells[1]))
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
