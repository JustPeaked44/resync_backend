"""Phase 2: every check has a status and a rule, far-apart pairs count once per role pair, grades follow the severity rulebook,
Numbers & data is honestly N/A, and every recommendation says what, why, what to do and where."""
import asyncio

import pytest

from services import pairing
from services.v7_scan import (assemble_flow, enforce_severity, flatten_explanations, locate_recommendations, manuscript_score,
                              scoring_summary)

KEYS = ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")


def pair(order, index_a, index_b, roles=None, severity="None", dimension="none", rating=0.9, **extra):
    return {"order": order, "index_a": index_a, "index_b": index_b, "adjacent": index_b == index_a + 1,
            "section_a": f"S{index_a}", "section_b": f"S{index_b}", "severity": severity, "failed_dimension": dimension,
            "numeric_applicable": False, "figures_in_sections": False, "scores": {key: rating for key in KEYS},
            "roles": {"section_a": roles[0], "section_b": roles[1]} if roles else {}, "explanation": {"severity": severity}, **extra}


def test_many_subsection_pairs_of_one_role_pair_count_once_at_their_lowest_score():
    # three methodology subsections (1, 2, 3) against two results subsections (6, 7): six pairs, ONE check
    flow = [pair(1, 0, 1)]
    order = 2
    for m in (1, 2, 3):
        for r in (6, 7):
            worst = (m, r) == (2, 7)
            flow.append(pair(order, m, r, ("methodology", "results"), severity="Moderate" if worst else "None",
                             dimension="methodology_fit" if worst else "none"))
            order += 1
    _, breakdown = manuscript_score(flow)
    operational = breakdown["operational_alignment"]
    assert operational["cross"]["items"] == 1 and operational["cross"]["pairs"] == 6 and operational["cross"]["groups"] == 1
    assert operational["cross"]["credit"] == 0.25          # the group is scored at its lowest pair (Moderate = 0.25)
    worst = next(p for p in flow if p["severity"] == "Moderate")
    others = [p for p in flow[1:] if p is not worst]
    assert worst["score_trace"]["checks"]["operational_alignment"]["group"] == "Methodology vs Results"
    assert all(p["score_trace"]["checks"]["operational_alignment"]["represented_by"] == f"P{worst['order']}" for p in others)
    assert operational["score"] == 85.0                     # the one Moderate costs 15 (scoring-2026-11-30)


def test_a_critical_contradiction_never_spills_over_into_the_other_categories():
    flow = [pair(1, 0, 1, severity="Critical", dimension="claim_support"), pair(2, 1, 2)]
    _, breakdown = manuscript_score(flow)
    assert breakdown["logical_support"]["score"] == 70.0   # 100 - 30
    assert breakdown["context_alignment"]["score"] == breakdown["operational_alignment"]["score"] == 100.0
    assert flow[0]["score_trace"]["checks"]["context_alignment"]["rule"] == "pass_reviewed"


def test_the_severity_rulebook_decides_the_grade_from_what_was_quoted():
    both = {"severity": "Critical", "highlighted_inconsistencies": [{"section": "Results", "quote": "q"}],
            "reference_list": [{"section": "Methods", "sentence": "r"}]}
    enforce_severity(both, ("Methods", "Results"))
    assert both["severity"] == "Critical" and both["severity_rule"].startswith("Critical:")
    one_side = {"severity": "Critical", "highlighted_inconsistencies": [{"section": "Results", "quote": "q"}], "reference_list": []}
    enforce_severity(one_side, ("Methods", "Results"))
    assert one_side["severity"] == "Moderate" and "lowered from Critical" in one_side["severity_rule"]
    nothing = {"severity": "Minor", "highlighted_inconsistencies": [], "recommendations": [], "reference_list": []}
    enforce_severity(nothing, ("Methods", "Results"))
    assert nothing["severity"] == "None" and nothing["failed_dimension"] == "none"


def test_numbers_and_data_is_honestly_not_applicable_without_figures():
    words = "This study looks at how students plan their week and why some of them feel stressed. "
    qualitative = [{"name": "Introduction", "text": words * 3}, {"name": "Findings", "text": words * 3}]
    raw = [{"scores": {"pair_weight": 1, **{key: 0.9 for key in KEYS}}}]
    flow = assemble_flow(qualitative, raw)
    flow[0]["severity"] = "None"
    score, breakdown = manuscript_score(flow)
    evidence = breakdown["evidence_consistency"]
    assert evidence["score"] == "N/A" and evidence["na_reason"] == "Not applicable: no numerical data"
    assert flow[0]["score_trace"]["checks"]["evidence_consistency"]["status"] == "not_applicable"
    assert score == 100.0   # N/A counts neither as zero nor as full marks: the overall is the other three categories


def test_figures_anywhere_in_both_sections_make_numbers_and_data_apply():
    middle = "Words about the plan. " * 120 + "Of the 96 students, 72% finished the survey. " + "More words about it. " * 120
    sections = [{"name": "Methods", "text": middle}, {"name": "Results", "text": middle}]
    flow = assemble_flow(sections, [{"scores": {"pair_weight": 1, **{key: 0.9 for key in KEYS}}}])
    assert flow[0]["numeric_applicable"] is False      # the model read the edges, where there are no figures...
    assert flow[0]["figures_in_sections"] is True      # ...but both whole sections hold figures, so the category applies
    flow[0]["severity"] = "None"
    _, breakdown = manuscript_score(flow)
    assert breakdown["evidence_consistency"]["score"] == 100.0
    assert flow[0]["score_trace"]["checks"]["evidence_consistency"]["rule"] == "no_figure_conflict"


def test_a_whole_paper_pair_counts_only_in_the_category_it_contradicts():
    found = pair(2, 0, 3, severity="Moderate", dimension="numeric_consistency", found_by_full_check=True, figures_in_sections=True)
    _, breakdown = manuscript_score([pair(1, 0, 1), found])
    checks = found["score_trace"]["checks"]
    assert checks["evidence_consistency"]["rule"] == "contradiction" and checks["evidence_consistency"]["credit"] == 0.25
    assert checks["context_alignment"]["status"] == "not_applicable"


def test_every_counted_check_shows_what_it_cost_and_the_costs_add_up():
    flow = [pair(1, 0, 1), pair(2, 1, 2, severity="Minor", dimension="objectives_alignment"),
            pair(3, 0, 4, ("objectives", "conclusion"), severity="Critical", dimension="objectives_alignment")]
    score, breakdown = manuscript_score(flow)
    lost = sum(p["score_trace"]["checks"]["context_alignment"].get("category_points_lost") or 0 for p in flow)
    assert round(100 - lost, 2) == breakdown["context_alignment"]["score"]
    assert flow[2]["score_trace"]["checks"]["context_alignment"]["category_points_lost"] == 30.0     # a Critical costs 30
    assert flow[1]["score_trace"]["checks"]["context_alignment"]["category_points_lost"] == 5.0      # a Minor costs 5
    assert flow[2]["score_trace"]["points_lost"] == 10.0   # 30 points of one category / 3 applicable categories (no figures: Evidence is N/A)


def test_the_scoring_summary_counts_statuses_and_names_the_limitations():
    flow = [pair(1, 0, 1, recommendations_dropped=2), pair(2, 1, 2, severity=None, rating=0.6)]
    _, breakdown = manuscript_score(flow)
    summary = scoring_summary(flow, breakdown, {"unreviewed": 1, "unverified": 0, "whole_paper_check": "ran"})
    assert summary["status_counts"]["ai_failed"] == 3 and summary["status_counts"]["not_applicable"] == 2
    assert any("could not be reviewed by the AI" in item for item in summary["limitations"])
    assert any("2 AI suggestions were left out" in item for item in summary["limitations"])
    assert set(summary["severity_rulebook"]) == {"Critical", "Moderate", "Minor", "None"}


def test_a_recommendation_says_what_why_what_to_do_and_where():
    methods = "We surveyed the students in March.\nThe sample was 120 students from two schools."
    results = "Results begin here.\nThe 96 students who answered liked the app."
    sections = [{"name": "Methods", "text": methods}, {"name": "Results", "text": results}]
    flow = [pair(1, 0, 1, severity="Moderate", dimension="numeric_consistency", section_a="Methods", section_b="Results",
                 pair_score=0.4, numeric_applicable=True,
                 explanation={"severity": "Moderate",
                              "highlighted_inconsistencies": [{"section": "Results", "quote": "The 96 students who answered liked the app.",
                                                               "what": "Different number of students", "why": "Methods says 120."}],
                              "reference_list": [{"section": "Methods", "sentence": "The sample was 120 students from two schools."}],
                              "recommendations": [{"section": "Results", "original_sentence": "The 96 students who answered liked the app.",
                                                   "recommended_revision": "The 120 students who answered liked the app.",
                                                   "issue": "The count differs from Methods.", "category": "numeric"}],
                              "bridges": []})]
    _, recommendations = flatten_explanations(flow, sections)
    locate_recommendations(recommendations, sections)
    item = recommendations[0]
    assert item["title"] == "Different number of students" and item["severity"] == "Moderate"
    assert item["problem"] == "The count differs from Methods." and "doubt every number" in item["why_it_matters"]
    assert item["action"].startswith('Replace the highlighted sentence in "Results"')
    change, evidence = item["passages"]
    assert (change["role"], change["section"], change["paragraph"]) == ("to_change", "Results", 2)
    assert (evidence["role"], evidence["section"], evidence["paragraph"]) == ("evidence", "Methods", 2)
    assert results[change["char_start"]:change["char_end"]] == change["text"]


def test_the_api_rates_the_new_role_pairs_the_worker_does_not_know(monkeypatch):
    import main
    sections = [{"name": n, "text": "Some words in this section for the model to read."} for n in
                ("introduction", "methodology", "results", "discussion", "conclusion")]
    roles = {s["name"]: s["name"] for s in sections}
    calls = []

    def fake(items):
        calls.append([item["name"] for item in items])
        return {"pairs": [{"index_a": 0, "index_b": 1, "adjacent": True, "scores": {"pair_weight": 1, **{key: 0.8 for key in KEYS}}}]}

    monkeypatch.setattr(main.ml_client, "analyze_v7", fake)
    worker = [{"index_a": i, "index_b": i + 1, "adjacent": True, "scores": {"pair_weight": 1, **{key: 0.9 for key in KEYS}}} for i in range(4)]
    choices = pairing.resolve_overrides(None, sections)
    pairs = asyncio.run(main._apply_pair_overrides(worker, sections, choices, roles))
    added = [(p["index_a"], p["index_b"]) for p in pairs if not p.get("adjacent")]
    assert added == [(2, 4)]        # results and conclusion (discussion and conclusion are neighbours here)
    assert calls == [["results", "conclusion"]]
    assert pairing.describe_pair(sections, roles, 2, 4, any_roles=True)["relationship_checked"] == "The conclusion only claims what the results show."


def test_a_batch_answer_labelled_pair_n_still_matches_its_pair():
    from services.v7_explain import _pair_id
    assert _pair_id("PAIR 14") == _pair_id(14) == _pair_id("14") == "14"


def test_the_subject_check_safety_net_uses_the_same_overall_rating_as_the_subject_check():
    # overall 0.31 is not asked about by the subject check, so a category rated 0.28 is a loose link that costs nothing
    loose = pair(1, 0, 1)
    loose["scores"].update(overall_coherence=0.31, claim_support=0.28)
    manuscript_score([loose])
    assert loose["score_trace"]["checks"]["logical_support"]["rule"] == "loose_link"


def test_one_verified_critical_finding_caps_the_overall_score_at_69():
    """The worked example: one Critical design contradiction among many passing checks used to leave the paper at 99, and its area at
    92.86. It now costs its area 30 points, and the cap still applies."""
    flow = [pair(n, n - 1, n) for n in range(1, 7)]
    flow += [pair(6 + n, 0, n + 1, (f"r{n}", "s"), severity="Critical" if n == 1 else "None",
                  dimension="methodology_fit" if n == 1 else "none") for n in range(1, 8)]
    score, breakdown = manuscript_score(flow)
    assert breakdown["operational_alignment"]["score"] == 70.0   # 100 - 30; the cap never changes an area
    assert score == 69.0
    summary = scoring_summary(flow, breakdown)
    cap = summary["score_cap"]
    assert cap["applied"] and cap["uncapped"] == 90.0 and cap["grade"] == "Critical" and cap["pairs"] == ["P7"]
    assert cap["note"] == "Overall Score: 69% (Capped from 90% due to Critical finding in P7)"   # (100 + 70 + 100) / 3; no figures, so Evidence is N/A


def test_a_moderate_finding_caps_at_84_and_a_score_already_below_the_ceiling_is_kept():
    flow = [pair(1, 0, 1), pair(2, 1, 2), pair(3, 2, 3, severity="Moderate", dimension="claim_support")]
    score, breakdown = manuscript_score(flow)
    assert score == 84.0 and scoring_summary(flow, breakdown)["score_cap"]["note"].startswith("Overall Score: 84% (Capped from")
    # three Criticals in each area: every area is 100 - 90 = 10, already far below the ceiling
    dims = ("objectives_alignment", "methodology_fit", "claim_support")
    low = [pair(n + 1, n, n + 1, severity="Critical", dimension=dims[n % 3]) for n in range(9)]
    score, breakdown = manuscript_score(low)
    cap = scoring_summary(low, breakdown)["score_cap"]
    assert score == cap["uncapped"] == 10.0 and cap["applied"] is False and cap["pairs"] == [f"P{n}" for n in range(1, 10)]
    clean = [pair(1, 0, 1)]
    assert manuscript_score(clean)[0] == 100.0 and scoring_summary(clean, manuscript_score(clean)[1])["score_cap"]["grade"] is None


def test_a_minor_finding_sets_no_ceiling():
    flow = [pair(1, 0, 1), pair(2, 1, 2, severity="Minor", dimension="claim_support")]
    assert manuscript_score(flow)[0] == 99.0   # (100 + 100 + 95) / 3 = 98.33, rounded up: a Minor finding sets no ceiling



# ---- "different studies" needs three checks to agree ---------------------------------------------------------------------
def _subject_flow(texts):
    from services.v7_scan import assemble_flow as assemble
    sections = [{"name": name, "text": text} for name, text in texts]
    flow = assemble(sections, [{"scores": {"pair_weight": 1, **{key: 0.1 for key in KEYS}}}] * (len(sections) - 1))
    for item in flow:
        item["explanation"] = {"severity": "None", "failed_dimension": "none", "highlighted_inconsistencies": [], "reference_list": [],
                               "recommendations": [], "bridges": []}
    return sections, flow


SPACING = ("Spaced practice helps algebra learners remember formulas. Distributed repetition across weeks strengthens memory for "
           "equations, factoring and graphing compared with cramming in one session.")
SPACING_2 = ("Earlier work on spacing found algebra practice spread over weeks improved memory for equations. Repetition of "
             "factoring and graphing items in distributed sessions beat cramming.")
SPACING_3 = ("Teachers can schedule spaced algebra practice with short repetition quizzes on equations, factoring and graphing "
             "every week so memory lasts beyond the final examination.")


def _run_subject_check(sections, flow, second="different"):
    from services import v7_explain
    from services.v7_scan import apply_subject_check
    asked = []

    async def answer(items, answered=None, confirm=False):
        asked.append(confirm)
        answered.update(item["id"] for item in items)
        if confirm and second != "different":
            return {}
        return {item["id"]: {"subject_a": "x", "subject_b": "y", "quote_a": sections[0]["text"][:30], "quote_b": sections[1]["text"][:30]}
                for item in items}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(v7_explain, "check_subjects_batch", answer)
        asyncio.run(apply_subject_check(flow, sections))
    return asked


def test_a_different_studies_answer_is_overruled_when_the_sections_share_the_papers_topic_words():
    """Paper 04's false positive: introduction and literature review of one study about spaced algebra practice."""
    sections, flow = _subject_flow([("introduction", SPACING), ("literature", SPACING_2), ("conclusion", SPACING_3)])
    asked = _run_subject_check(sections, flow)
    assert asked == [False]                                    # the words already disagree, so no second AI call is spent
    assert all(p["explanation"]["severity"] == "None" for p in flow)
    check = flow[0]["subject_check"]
    assert check["words_agree"] is False and check["accepted"] is False and "share topic words" in check["reason"]
    assert flow[0]["subject_checked"] is True                  # the AI did answer, so a loose link earns its point again


def test_a_different_studies_answer_is_overruled_when_the_second_ai_review_finds_one_study():
    erosion = ("Coastal erosion threatens island nations. Rising tides wash away beaches, dunes and seawalls along shorelines. "
               "Mangroves, reefs and sediment budgets protect coastlines from storms, waves and flooding.")
    sections, flow = _subject_flow([("introduction", SPACING), ("literature", erosion)])
    asked = _run_subject_check(sections, flow, second="same")
    assert asked == [False, True]
    assert flow[0]["explanation"]["severity"] == "None" and flow[0]["subject_check"]["second_ai"] == "same"
    assert "second AI review found the same study" in flow[0]["subject_check"]["reason"]


def test_sections_too_short_to_judge_by_their_words_are_never_called_different_studies():
    sections, flow = _subject_flow([("a", "Coastal erosion matters."), ("b", "Heart surgery matters.")])
    _run_subject_check(sections, flow)
    assert flow[0]["explanation"]["severity"] == "None" and flow[0]["subject_check"]["topic_overlap"] == {"section_a": None, "section_b": None}


@pytest.mark.parametrize("label", ["Research Design", "Statement of the Problem", "Table 1. Profile of the Respondents by Age and Sex",
                                   "Significance of the Study to Teachers and Students", "Mean and Standard Deviation of Pre-test and Post-test Scores",
                                   "Students answered 40 items."])
def test_advice_on_a_heading_label_or_short_line_is_rejected(label):
    from services.v7_scan import senseless_recommendation
    assert senseless_recommendation({"original_sentence": label, "recommended_revision": "x", "issue": "y"})


@pytest.mark.parametrize("sentence", ["The study used a survey of students.", "The results show a large gain in scores.",
                                      "Students use the app every day at home.", "Design: The study used a qualitative phenomenological design based on in-depth interviews with 12 teachers."])
def test_advice_on_a_real_sentence_is_kept(sentence):
    from services.v7_scan import senseless_recommendation
    assert not senseless_recommendation({"original_sentence": sentence, "recommended_revision": "x", "issue": "y"})


@pytest.mark.parametrize("filler", ["None", "No issue present.", "No major inconsistencies found.", "N/A", "Nothing"])
def test_a_filler_finding_is_neither_a_finding_nor_an_unverified_problem(filler):
    from services.v7_explain import normalize_explanation
    raw = {"severity": "None", "highlighted_inconsistencies": [{"section": "A", "quote": "", "what": filler, "why": filler}]}
    scores = {"overall_coherence": 0.6, "objectives_alignment": 0.6, "methodology_fit": 0.6, "numeric_consistency": 0.6, "claim_support": 0.6}
    result = normalize_explanation(raw, scores, "A", "Some text in section A.", "B", "Some text in section B.")
    assert result["highlighted_inconsistencies"] == [] and result.get("unverified", []) == []
