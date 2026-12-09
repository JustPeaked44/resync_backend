"""The scoring maths, end to end, from known pair results (audit Section 7). Every expected number is worked out by hand in the
test, so a change to the formula shows up here. docs/SCORING.md describes the same rules."""
import copy
import json
import math
from pathlib import Path

import pytest

from services.v7_scan import manuscript_score, overall_from, rating_credit, score_cap, scoring_summary

KEYS = ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")
AREAS = ("context_alignment", "operational_alignment", "evidence_consistency", "logical_support")


def pair(order, index_a, index_b, rating=0.9, severity="None", dimension="none", roles=None, figures=True, **extra):
    return {"order": order, "index_a": index_a, "index_b": index_b, "adjacent": index_b == index_a + 1,
            "section_a": f"S{index_a}", "section_b": f"S{index_b}", "scores": {key: rating for key in KEYS},
            "severity": severity, "failed_dimension": dimension, "numeric_applicable": figures, "figures_in_sections": figures,
            "roles": {"section_a": roles[0], "section_b": roles[1]} if roles else {},
            "explanation": {"severity": severity} if severity is not None else None, **extra}


def uncapped(breakdown):
    return overall_from([entry["score"] for entry in breakdown.values() if entry["score"] != "N/A"])


def test_every_check_earning_its_full_point_scores_100():
    flow = [pair(1, 0, 1), pair(2, 1, 2), pair(3, 0, 2, roles=("objectives", "conclusion"))]
    score, breakdown = manuscript_score(flow)
    assert score == 100.0 and all(entry["score"] == 100.0 for entry in breakdown.values())
    assert all(check["credit"] == 1.0 for p in flow for check in p["score_trace"]["checks"].values())




@pytest.mark.parametrize("rating, credit", [(0.0, 0.0), (0.1, 0.0), (0.124, 0.0), (0.125, 0.25), (0.3, 0.25), (0.374, 0.25),
                                            (0.375, 0.5), (0.45, 0.5), (0.499, 0.5)])
def test_a_rating_becomes_the_nearest_of_the_credits_the_rules_name(rating, credit):
    """scoring-2026-12-02.4 (owner decision 2026-12-02): a weak link, an unfinished review or an unconfirmed subject earns 0.5, 0.25 or 0.0."""
    assert rating_credit(rating) == credit


def test_every_check_of_a_real_paper_earns_one_of_the_four_credits():
    flow = copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["pairs"])
    manuscript_score(flow)
    credits = {c["credit"] for p in flow for c in p["score_trace"]["checks"].values() if c["counted"]}
    assert credits <= {1.0, 0.5, 0.25, 0.0}
    mixed = [pair(1, 0, 1, rating=0.3), pair(2, 1, 2, rating=0.45), pair(3, 2, 3, rating=0.05, severity=None, dimension=None)]
    manuscript_score(mixed)
    assert {c["credit"] for p in mixed for c in p["score_trace"]["checks"].values() if c["counted"]} <= {1.0, 0.5, 0.25, 0.0}






def test_a_paper_that_lost_any_point_never_rounds_up_to_100():
    """scoring-2026-11-29.6: (100 + 100 + 98.33 + 100) / 4 = 99.58 used to round up to 100 although a finding cost points."""
    assert overall_from([100.0, 100.0, 98.33, 100.0]) == 99.0
    assert overall_from([100.0, 100.0, 100.0, 100.0]) == 100.0
    assert overall_from([98.0, 97.5, 99.0, 98.2]) == 99.0                    # ordinary rounding up below 100 is unchanged


def test_a_test_statistic_reported_two_ways_is_found_and_fixed_in_the_shorter_section():
    """The abstract said F(6, 88.04) = 8.054 and the results F(6, 86.87) = 8.054 (a real thesis, 2026-11-29); the AI missed it."""
    from services.v7_scan import apply_stat_conflicts
    abstract = "Intrinsic motivation also differed by program, F(6, 88.04) = 8.054, p < .001, with means from 4.886 to 6.060."
    results = ("By Degree Program: Highly significant differences, F(6, 86.87) = 8.054, p < .001. " + "Results words here. " * 60
               + "By Year Level: no differences, F(3, 119.7) = 1.262, p = .291.")
    sections = [{"name": "abstract", "text": abstract}, {"name": "results", "text": results}]
    flow = [pair(1, 0, 1, rating=0.9)]
    flow[0]["explanation"] = None
    apply_stat_conflicts(flow, sections)
    explanation = flow[0]["explanation"]
    assert explanation["severity"] == "Minor" and explanation["failed_dimension"] == "numeric_consistency"
    fix = explanation["recommendations"][0]
    assert fix["section"] == "abstract" and "F(6, 86.87) = 8.054" in fix["recommended_revision"]   # the abstract repeats the results
    same = [pair(1, 0, 1, rating=0.9)]
    same[0]["explanation"] = None
    apply_stat_conflicts(same, [{"name": "abstract", "text": abstract}, {"name": "results", "text": abstract + " More."}])
    assert same[0]["explanation"] is None                                    # reported the same way: nothing to flag




def test_one_critical_issue_costs_only_its_area():
    flow = [pair(1, 0, 1), pair(2, 1, 2), pair(3, 0, 2, roles=("methodology", "results"), severity="Critical", dimension="methodology_fit")]
    score, breakdown = manuscript_score(flow)
    assert breakdown["operational_alignment"]["exact"] == 66.67         # (1 + 1 + 0) / 3 checks
    assert breakdown["context_alignment"]["score"] == 100.0             # no spillover
    assert uncapped(breakdown) == 92.0                                  # (100 + 66.67 + 100 + 100) / 4 = 91.67, rounded up
    assert score == 92.0 and score_cap(flow, 92.0)["applied"] is False   # no ceilings since scoring-2026-12-02.2


def test_minor_and_moderate_issues():
    flow = [pair(1, 0, 1, severity="Minor", dimension="objectives_alignment"), pair(2, 1, 2),
            pair(3, 0, 2, roles=("objectives", "conclusion"), severity="Moderate", dimension="claim_support")]
    score, breakdown = manuscript_score(flow)
    assert breakdown["context_alignment"]["exact"] == 83.33              # (0.5 + 1 + 1) / 3 checks
    assert breakdown["logical_support"]["score"] == 75.0                 # (1 + 1 + 0.25) / 3 checks
    assert uncapped(breakdown) == 90.0                                   # (83.33 + 100 + 100 + 75) / 4 = 89.58 -> 90
    assert score == 90.0                                                 # no ceiling since scoring-2026-12-02.2


def test_missing_and_inapplicable_areas_leave_the_denominator():
    """Not applicable and not-rated checks are not counted at all: neither 0 nor full marks."""
    no_figures = pair(1, 0, 1, figures=False)
    not_rated = pair(2, 1, 2)
    not_rated["scores"] = {key: None for key in KEYS}
    unfinished = pair(3, 2, 3, rating=0.4, severity=None, dimension=None)   # the AI review did not finish: model rating, marked
    score, breakdown = manuscript_score([no_figures, not_rated, unfinished])
    assert no_figures["score_trace"]["checks"]["evidence_consistency"]["status"] == "not_applicable"
    assert all(c["status"] == "insufficient_evidence" and not c["counted"] for c in not_rated["score_trace"]["checks"].values())
    assert unfinished["score_trace"]["checks"]["context_alignment"] == {**unfinished["score_trace"]["checks"]["context_alignment"],
                                                                      "status": "ai_failed", "credit": 0.5, "counted": True}
    assert breakdown["context_alignment"]["items"] == 2                  # P1 and P3 only
    assert breakdown["context_alignment"]["score"] == 75.0               # (1 + 0.5) / 2: rated 0.4, earns 0.5
    assert breakdown["evidence_consistency"]["items"] == 1 and breakdown["evidence_consistency"]["score"] == 50.0
    assert breakdown["context_alignment"]["estimated"] == 1


def test_an_area_with_no_countable_check_is_not_applicable_and_left_out_of_the_overall():
    flow = [pair(1, 0, 1, figures=False), pair(2, 1, 2, figures=False)]
    score, breakdown = manuscript_score(flow)
    assert breakdown["evidence_consistency"]["score"] == "N/A"
    assert breakdown["evidence_consistency"]["na_reason"] == "Not applicable: no numerical data"
    assert score == 100.0                                                # the average of the 3 areas that apply






@pytest.mark.parametrize("areas, overall", [([90.0, 90.0, 90.0, 90.0], 90.0), ([90.0, 90.0, 90.0, 90.04], 91.0),
                                             ([84.52, 91.67, 93.75, 91.67], 91.0), ([99.999999, 100, 100, 100], 100.0)])
def test_rounding_the_overall_score_up(areas, overall):
    """Area scores are kept to 2 decimals; the overall is their average rounded UP to a whole number (6-decimal guard)."""
    assert overall_from(areas) == overall


def test_an_empty_or_unrated_analysis_is_no_score_not_a_zero():
    for flow in ([], [dict(pair(1, 0, 1), scores={key: None for key in KEYS})]):
        score, breakdown = manuscript_score(flow)
        assert all(entry["score"] == "N/A" for entry in breakdown.values())
        summary = scoring_summary(flow, breakdown)
        assert summary["no_score"] is True and summary["score_cap"]["note"].startswith("No score")
        assert score == 0.0   # the numeric field stays 0 for old clients; the report shows "No score" from scoring.no_score




# ---- the real paper: 11_BAD_Operational_Alignment.docx (verdicts only, no manuscript text) -----------------------------
FIXTURE = Path(__file__).parent / "fixtures" / "paper11_pairs.json"






# ---- the two formulas compared (owner decision 2026-11-29: Option A replaced the average of the two rates) ---------------
def previous_area(entry):
    """scoring-2026-11-29: (neighbour points / neighbour checks + far-apart points / far-apart groups) / 2."""
    rates = [entry[kind]["credit"] / entry[kind]["items"] for kind in ("flow", "cross") if entry[kind]["items"]]
    return sum(rates) / len(rates) * 100










def test_an_area_score_is_a_whole_number_and_never_rounds_up_to_100():
    """scoring-2026-12-01.3: areas are shown as whole numbers, rounded half up; an area that lost any point stays at most 99."""
    from services.v7_scan import whole_percent
    assert [whole_percent(v) for v in (95.7, 94.43, 94.5, 72.5, 99.6, 100.0, 0.0)] == [96.0, 94.0, 95.0, 73.0, 99.0, 100.0, 0.0]
    flow = [pair(1, 0, 1, rating=0.4), pair(2, 1, 2), pair(3, 2, 3)]
    _, breakdown = manuscript_score(flow)
    assert all(float(entry["score"]).is_integer() for entry in breakdown.values() if entry["score"] != "N/A")
