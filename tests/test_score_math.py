"""The scoring maths, end to end, from known pair results (audit Section 7). Every expected number is worked out by hand in the
test, so a change to the formula shows up here. docs/SCORING.md describes the same rules."""
import copy
import json
import math
from pathlib import Path

import pytest

from services.v7_scan import manuscript_score, overall_from, score_cap, scoring_summary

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


def test_points_per_grade():
    """1 for no issue, 0.5 Minor, 0.25 Moderate, 0 Critical: one neighbouring check each. A missing link costs 3 points (11-30.3)."""
    for severity, credit in (("Minor", 0.5), ("Moderate", 0.25), ("Critical", 0.0)):
        flow = [pair(1, 0, 1, severity=severity, dimension="claim_support")]
        manuscript_score(flow)
        assert flow[0]["score_trace"]["checks"]["logical_support"]["credit"] == credit
    loose = [pair(1, 0, 1, rating=0.4)]   # AI reviewed, no inconsistency, but the two parts are only loosely linked as a whole
    manuscript_score(loose)
    checks = loose[0]["score_trace"]["checks"]
    assert checks["logical_support"]["rule"] == "loose_link" and checks["logical_support"]["severity"] is None
    # scoring-2026-11-30.3: a missing link is recorded once, in Logical Support, and costs 3 points there and nothing elsewhere
    assert checks["logical_support"]["category_points_lost"] == 3.0
    assert all(check["credit"] == 1.0 for name, check in checks.items() if name != "logical_support")


def test_a_missing_link_costs_3_points_for_at_most_3_links_and_never_after_an_abstract():
    """scoring-2026-11-30.3: each missing link costs Logical Support 3 points, the weakest-rated 3 only; an abstract stands on its own."""
    flow = [pair(n, n - 1, n, rating=0.30 + n / 100) for n in range(1, 6)]
    _, breakdown = manuscript_score(flow)
    logical = breakdown["logical_support"]
    assert logical["score"] == 91.0 and [d["order"] for d in logical["deductions"]] == [1, 2, 3]
    assert {d["severity"] for d in logical["deductions"]} == {"Missing link"}
    assert [p["score_trace"]["checks"]["logical_support"]["category_points_lost"] for p in flow] == [3.0, 3.0, 3.0, 0.0, 0.0]
    assert all(breakdown[name]["score"] == 100.0 for name in ("context_alignment", "operational_alignment"))
    after_abstract = pair(1, 0, 1, rating=0.30)
    after_abstract["section_a"] = "Abstract"
    _, breakdown = manuscript_score([after_abstract])
    assert after_abstract["score_trace"]["checks"]["logical_support"]["rule"] != "loose_link"
    assert breakdown["logical_support"]["score"] == 100.0


def test_a_missing_link_is_decided_by_the_whole_pair_not_one_area():
    """scoring-2026-11-29.3: one area rated below 0.5 used to flag a pair that reads fine (e.g. overall 0.58, Operational 0.45)."""
    one_area = pair(1, 0, 1, rating=0.58)
    one_area["scores"]["methodology_fit"] = 0.45
    whole = pair(2, 1, 2, rating=0.44)
    manuscript_score([one_area, whole])
    assert all(c["credit"] == 1.0 for c in one_area["score_trace"]["checks"].values())
    assert whole["score_trace"]["checks"]["logical_support"]["rule"] == "loose_link"


def test_a_part_too_short_to_judge_is_never_flagged_for_a_missing_link():
    """scoring-2026-11-29.4: a heading, one line and a table ("Workload Interpretation") has no text to link, so no half point is lost."""
    from services.v7_scan import weak_link
    short = pair(1, 0, 1, rating=0.3, words_a=250, words_b=12)
    long = pair(2, 1, 2, rating=0.3, words_a=250, words_b=40)
    manuscript_score([short, long])
    assert all(c["credit"] == 1.0 for c in short["score_trace"]["checks"].values()) and not weak_link(short)
    assert long["score_trace"]["checks"]["logical_support"]["rule"] == "loose_link" and weak_link(long)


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


def test_a_part_too_short_to_rate_keeps_the_ai_reviews_verdict():
    """scoring-2026-11-29.5: Workload Interpretation (11 words) -> Attention Design was rated 0.18 overall. The AI review found no
    problem, but the safety net for very low ratings used the rating as an estimate and the pair lost about 0.78 of a point in three areas."""
    short = pair(1, 0, 1, rating=0.18, words_a=11, words_b=758)
    short["explanation"] = {"severity": "None", "link_summary": "fine"}
    manuscript_score([short])
    assert all(c["credit"] == 1.0 and c["status"] == "evaluated" for c in short["score_trace"]["checks"].values())
    unrelated = pair(2, 1, 2, rating=0.18, words_a=300, words_b=758)   # long parts the AI cleared still need the same-study check
    unrelated["explanation"] = {"severity": "None", "link_summary": "fine"}
    manuscript_score([unrelated])
    assert unrelated["score_trace"]["checks"]["context_alignment"]["rule"] == "subject_not_checked"


def test_one_critical_issue_costs_only_its_area_and_caps_the_score_at_69():
    flow = [pair(1, 0, 1), pair(2, 1, 2), pair(3, 0, 2, roles=("methodology", "results"), severity="Critical", dimension="methodology_fit")]
    score, breakdown = manuscript_score(flow)
    assert breakdown["operational_alignment"]["score"] == 70.0          # 100 - 30 for the Critical (scoring-2026-11-30)
    assert breakdown["context_alignment"]["score"] == 100.0             # no spillover
    assert uncapped(breakdown) == 93.0                                  # (100 + 70 + 100 + 100) / 4 = 92.5, rounded up
    assert score == 69.0 and score_cap(flow, 93.0)["note"] == "Overall Score: 69% (Capped from 93% due to Critical finding in P3)"


def test_minor_and_moderate_issues_and_the_84_cap():
    flow = [pair(1, 0, 1, severity="Minor", dimension="objectives_alignment"), pair(2, 1, 2),
            pair(3, 0, 2, roles=("objectives", "conclusion"), severity="Moderate", dimension="claim_support")]
    score, breakdown = manuscript_score(flow)
    assert breakdown["context_alignment"]["score"] == 95.0               # 100 - 5 for the Minor
    assert breakdown["logical_support"]["score"] == 85.0                 # 100 - 15 for the Moderate
    assert uncapped(breakdown) == 95.0                                   # (95 + 100 + 100 + 85) / 4 = 95
    assert score == 84.0                                                 # a Moderate finding caps at 84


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
                                                                      "status": "ai_failed", "credit": 0.4, "counted": True}
    assert breakdown["context_alignment"]["items"] == 2                  # P1 and P3 only
    assert breakdown["context_alignment"]["score"] == 70.0               # (1 + 0.4) / 2
    assert breakdown["evidence_consistency"]["items"] == 1 and breakdown["evidence_consistency"]["score"] == 40.0
    assert breakdown["context_alignment"]["estimated"] == 1


def test_an_area_with_no_countable_check_is_not_applicable_and_left_out_of_the_overall():
    flow = [pair(1, 0, 1, figures=False), pair(2, 1, 2, figures=False)]
    score, breakdown = manuscript_score(flow)
    assert breakdown["evidence_consistency"]["score"] == "N/A"
    assert breakdown["evidence_consistency"]["na_reason"] == "Not applicable: no numerical data"
    assert score == 100.0                                                # the average of the 3 areas that apply


def test_a_problem_costs_the_same_however_many_checks_the_area_has():
    """scoring-2026-11-30: one Critical used to cost 1/12 of the area here (91.67) and 1/2 in a two-pair paper (50). It now costs 30
    in both: a long paper with many passing pairs no longer hides a serious problem."""
    weak = [pair(1, 0, 1, severity="Critical", dimension="objectives_alignment"), pair(2, 1, 2)]
    far = [pair(n, 0, n - 7, roles=(f"r{n}", "conclusion")) for n in range(10, 20)]   # ten different role groups, all passing
    _, long_paper = manuscript_score(weak + far)
    _, short_paper = manuscript_score(copy.deepcopy(weak))
    context = long_paper["context_alignment"]
    assert (context["flow"]["items"], context["cross"]["items"]) == (2, 10)
    assert context["score"] == short_paper["context_alignment"]["score"] == 70.0
    assert context["points"]["earned"] == 11 and context["points"]["total"] == 12   # the checks are still counted and shown
    assert context["deductions"] == [{"order": 1, "section_a": "S0", "section_b": "S1", "severity": "Critical", "points": 30.0}]


def test_far_apart_pairs_with_the_same_two_roles_are_one_check_at_their_lowest_score():
    group = [pair(2, 0, 3, roles=("methodology", "results")), pair(3, 1, 3, roles=("methodology", "results"), severity="Moderate", dimension="methodology_fit"),
             pair(4, 2, 4, roles=("methodology", "results"))]
    flow = [pair(1, 0, 1)] + group
    _, breakdown = manuscript_score(flow)
    operational = breakdown["operational_alignment"]
    assert operational["cross"] == {"items": 1, "passed": 0, "credit": 0.25, "pairs": 3, "groups": 1}
    assert operational["score"] == 85.0                                  # 100 - 15 for the one Moderate
    assert [p["score_trace"]["checks"]["operational_alignment"].get("represented_by") for p in group] == [ "P3", None, "P3"]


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


def test_failures_say_why_points_were_lost():
    flow = [pair(1, 0, 1, severity="Moderate", dimension="objectives_alignment"), pair(2, 1, 2, rating=0.4),
            pair(3, 2, 3, rating=0.4, severity=None, dimension=None)]
    _, breakdown = manuscript_score(flow)
    reasons = {(f["order"], f["reason"]) for f in breakdown["context_alignment"]["failures"]}
    assert reasons == {(1, "contradiction"), (3, "estimate")}
    assert (2, "loose_link") in {(f["order"], f["reason"]) for f in breakdown["logical_support"]["failures"]}   # a missing link: 3 points
    assert scoring_summary(flow, breakdown)["scoring_version"] == "scoring-2026-12-01.1"


# ---- the real paper: 11_BAD_Operational_Alignment.docx (verdicts only, no manuscript text) -----------------------------
FIXTURE = Path(__file__).parent / "fixtures" / "paper11_pairs.json"


def test_paper_11_from_its_pairs_to_its_final_score():
    flow = copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["pairs"])
    score, breakdown = manuscript_score(flow)
    checks = [c for p in flow for c in p["score_trace"]["checks"].values()]
    # 13 pairs x 4 areas = 52 possible checks; Evidence does not apply to P5 and P7 (no figures), so 50 are counted
    assert len(checks) == 52
    assert sum(not c["counted"] for c in checks) == 2
    assert sorted(c["credit"] for c in checks if c["counted"]).count(1.0) == 48
    # P13 Discussion -> Conclusion (overall 0.495) is a missing link; P1 (0.496) is not, because it starts at the Abstract
    assert sorted(c["credit"] for c in checks if c["counted"]).count(0.5) == 1
    assert sorted(c["credit"] for c in checks if c["counted"]).count(0.0) == 1      # P2 Operational: the Critical design conflict
    # areas: 100 minus 30 for each Critical, 15 for each Moderate, 5 for each Minor (scoring-2026-11-30) and 3 for a missing link (11-30.3)
    expected = {"context_alignment": 100.0, "operational_alignment": 70.0, "evidence_consistency": 100.0, "logical_support": 97.0}
    assert {name: entry["score"] for name, entry in breakdown.items()} == expected
    for name, entry in breakdown.items():
        assert entry["score"] == 100 - entry["penalty"]
        # the points every check shows add up to the area score
        assert math.isclose(sum(p["score_trace"]["checks"][name].get("category_points") or 0 for p in flow), entry["score"], abs_tol=0.01)
    assert uncapped(breakdown) == 92.0                                    # (100 + 70 + 100 + 97) / 4 = 91.75 -> 92
    assert score == 69.0
    assert scoring_summary(flow, breakdown)["score_cap"]["note"] == "Overall Score: 69% (Capped from 92% due to Critical finding in P2)"
    # what each pair cost the overall score adds up to 100 minus the exact (unrounded) average
    lost = sum(p["score_trace"]["points_lost"] for p in flow)
    assert math.isclose(lost, 100 - sum(expected.values()) / 4, abs_tol=0.02)


def test_what_each_pair_of_paper_11_cost_matches_the_documented_numbers():
    flow = copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["pairs"])
    manuscript_score(flow)
    cost = {p["order"]: round(p["score_trace"]["points_lost"], 2) for p in flow if p["score_trace"]["points_lost"]}
    assert cost == {2: 7.5, 13: 0.75}                 # 30 points of one area / 4 areas; the missing link 3 / 4 (docs/SCORING.md 22, 24)


# ---- the two formulas compared (owner decision 2026-11-29: Option A replaced the average of the two rates) ---------------
def previous_area(entry):
    """scoring-2026-11-29: (neighbour points / neighbour checks + far-apart points / far-apart groups) / 2."""
    rates = [entry[kind]["credit"] / entry[kind]["items"] for kind in ("flow", "cross") if entry[kind]["items"]]
    return sum(rates) / len(rates) * 100


def test_paper_11_under_both_formulas_and_why_the_pooled_figure_is_not_the_score():
    flow = copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["pairs"])
    _, breakdown = manuscript_score(flow)
    previous = {name: round(previous_area(entry), 2) for name, entry in breakdown.items()}
    assert previous == {"context_alignment": 100.0, "operational_alignment": 92.86, "evidence_consistency": 100.0, "logical_support": 95.83}
    assert overall_from(list(previous.values())) == 98.0                  # the halves formula on the same checks: 97.17 -> 98
    assert uncapped(breakdown) == 92.0                                    # the fixed-cost score (scoring-2026-11-30.3): 91.75 -> 92
    # 49 / 50 pools all checks across areas, so the Evidence area (11 checks) weighs less than the others (13): not the score
    earned = sum(entry["points"]["earned"] for entry in breakdown.values())
    total = sum(entry["points"]["total"] for entry in breakdown.values())
    assert (earned, total) == (48.5, 50) and earned / total * 100 == 97.0


def test_the_two_formulas_differ_by_exactly_the_documented_amount():
    """previous - Option A = (neighbour rate - far-apart rate) x (groups - neighbour checks) / (2 x checks), in every area."""
    flows = [copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["pairs"]),
             [pair(1, 0, 1, rating=0.4), pair(2, 1, 2)] + [pair(n, 0, n - 7, roles=(f"r{n}", "conclusion")) for n in range(10, 16)],
             [pair(1, 0, 1), pair(2, 1, 2), pair(3, 2, 3)] + [pair(9, 0, 4, roles=("objectives", "conclusion"), severity="Moderate", dimension="objectives_alignment")]]
    for flow in flows:
        _, breakdown = manuscript_score(flow)
        for entry in breakdown.values():
            if entry["score"] == "N/A" or not entry["flow"]["items"] or not entry["cross"]["items"]:
                continue
            n, g = entry["flow"]["items"], entry["cross"]["items"]
            rate_n, rate_g = entry["flow"]["credit"] / n, entry["cross"]["credit"] / g
            option_a = (entry["flow"]["credit"] + entry["cross"]["credit"]) / (n + g) * 100
            assert math.isclose(previous_area(entry) - option_a, (rate_n - rate_g) * (g - n) / (2 * (n + g)) * 100, abs_tol=1e-9)
            assert math.isclose(entry["points"]["earned"] / entry["points"]["total"] * 100, option_a, abs_tol=0.005)


def test_the_two_formulas_agree_exactly_when_there_are_as_many_neighbour_checks_as_far_apart_groups():
    flow = [pair(1, 0, 1, rating=0.4), pair(2, 1, 2), pair(3, 0, 3, roles=("objectives", "conclusion")),
            pair(4, 1, 3, roles=("methodology", "conclusion"), severity="Minor", dimension="objectives_alignment")]
    _, breakdown = manuscript_score(flow)
    context = breakdown["context_alignment"]
    assert (context["flow"]["items"], context["cross"]["items"]) == (2, 2)
    points = context["points"]["earned"] / context["points"]["total"] * 100
    assert points == round(previous_area(context), 2) == 87.5            # (1 + 1 + 1 + 0.5) / 4 = (1 + 0.75) / 2
    assert context["score"] == 95.0                                      # the score itself: 100 - 5 for the Minor


def test_repeating_one_role_pair_never_changes_the_score():
    """Grouping is what keeps Option A safe: ten more methodology x results pairs are still one check."""
    base = [pair(1, 0, 1), pair(2, 1, 2), pair(3, 0, 2, roles=("methodology", "results"), severity="Moderate", dimension="methodology_fit")]
    repeated = base + [pair(10 + k, 3 + k, 20, roles=("methodology", "results")) for k in range(10)]
    first, second = manuscript_score(copy.deepcopy(base))[1], manuscript_score(repeated)[1]
    assert first["operational_alignment"]["score"] == second["operational_alignment"]["score"] == 85.0   # 100 - 15
    assert second["operational_alignment"]["cross"]["pairs"] == 11 and second["operational_alignment"]["cross"]["groups"] == 1
