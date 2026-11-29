"""Two fixed-rule checks the AI review missed on a real thesis (2026-11-29, scoring-2026-11-29.9): a number written in words and in
digits that disagree, and a cause-and-effect claim in a correlational study. docs/SCORING.md section 21."""
from services.v7_scan import (apply_causal_claim_conflicts, apply_words_digits_conflicts, causal_claims, number_to_words,
                              words_digits_mismatches, words_to_number)

KEYS = ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")


def pair(order, index_a, index_b):
    return {"order": order, "index_a": index_a, "index_b": index_b, "adjacent": index_b == index_a + 1,
            "section_a": f"S{index_a}", "section_b": f"S{index_b}", "scores": {key: 0.9 for key in KEYS},
            "severity": "None", "numeric_applicable": False, "explanation": None}


def test_number_words_are_read_the_way_theses_write_them():
    assert words_to_number("one thousand ninety-three") == 1093
    assert words_to_number("two hundred ninety-two") == 292
    assert words_to_number("one hundred and twenty") == 120
    assert words_to_number("thirty-two") == 32 and words_to_number("fifteen") == 15
    assert words_to_number("four three") is None and words_to_number("twenty thirty") is None   # two numbers, not one
    assert number_to_words(1081) == "one thousand eighty-one" and number_to_words(292) == "two hundred ninety-two"


def test_words_and_digits_that_disagree_are_found_and_matching_ones_are_left_alone():
    text = ("The total population of second-year students was one thousand ninety-three (1,081) students in twenty-two (22) sections. "
            "A sample of two hundred ninety-two (292) respondents was used. Items four (4) and five (5) were reverse scored.")
    assert [(m[2], m[3]) for m in words_digits_mismatches(text)] == [(1093, "1,081")]
    assert words_digits_mismatches("Thirty (30) students took the pilot test. The first (1st) part had fifteen (15) items.") == []


def test_a_number_written_two_ways_is_a_minor_finding_in_numbers_and_data_with_the_words_rewritten():
    sections = [{"name": "significance", "text": "This study helps instructors."},
                {"name": "research design", "text": "The total population was one thousand ninety-three (1,081) students."}]
    flow = [pair(1, 0, 1)]
    apply_words_digits_conflicts(flow, sections)
    explanation = flow[0]["explanation"]
    assert explanation["severity"] == "Minor" and explanation["failed_dimension"] == "numeric_consistency"
    assert flow[0]["numeric_applicable"] is True
    fix = explanation["recommendations"][0]
    assert fix["section"] == "research design"
    assert fix["recommended_revision"] == "The total population was one thousand eighty-one (1,081) students."


DESIGN = "This study used a descriptive-correlational research design to examine the relationship between leadership and engagement."
TITLE = "LEADERSHIP STYLES OF CLINICAL INSTRUCTORS AND ITS EFFECTS ON THE LEARNING ENGAGEMENT OF NURSING STUDENTS"


def nursing(design=DESIGN, summary="This study determined how instructors' leadership styles affect students' learning engagement."):
    sections = [{"name": "abstract", "text": TITLE + "\nThis study aimed to determine the relationship between leadership and engagement."},
                {"name": "research design", "text": design},
                {"name": "summary", "text": summary}]
    roles = {"abstract": "abstract", "research design": "methodology", "summary": "conclusion"}
    return sections, roles


def test_a_correlational_study_that_claims_an_effect_is_a_moderate_finding_in_logical_support():
    sections, roles = nursing()
    flow = [pair(1, 0, 1), pair(2, 1, 2)]
    apply_causal_claim_conflicts(flow, sections, roles)
    title_pair, summary_pair = flow[0]["explanation"], flow[1]["explanation"]
    assert title_pair["severity"] == "Moderate" and title_pair["failed_dimension"] == "claim_support"
    assert title_pair["highlighted_inconsistencies"][0]["quote"] == TITLE
    assert title_pair["reference_list"][0] == {"section": "research design", "sentence": DESIGN}
    assert "ITS RELATIONSHIP WITH THE LEARNING ENGAGEMENT" in title_pair["recommendations"][0]["recommended_revision"]
    assert summary_pair["recommendations"][0]["recommended_revision"] == \
        "This study determined how instructors' leadership styles relate to students' learning engagement."


def test_no_effect_finding_for_an_experiment_for_a_negated_claim_or_for_other_studies():
    sections, roles = nursing(design=DESIGN + " A pre-test and post-test were given to a control group.")
    assert causal_claims(sections, roles) is None                                      # an experiment can show an effect
    sections, roles = nursing(summary="The relationship found in this study did not establish that leadership affects engagement.")
    sections[0]["text"] = "Leadership and engagement of nursing students\nThis study examined their relationship."
    assert causal_claims(sections, roles) is None                                      # negated, and the title claims no effect
    sections, roles = nursing(summary="Smith (2020) found that leadership affects engagement.")
    sections[0]["text"] = "Leadership and engagement of nursing students\nThis study examined their relationship."
    assert causal_claims(sections, roles) is None                                      # about another study, not this one


def test_at_most_two_effect_claims_are_reported_most_visible_first():
    sections, roles = nursing()
    sections.append({"name": "objectives", "text": "This study sought to determine the effects of leadership on engagement."})
    roles["objectives"] = "objectives"
    method, _, claims = causal_claims(sections, roles)
    assert method == 1 and [sections[i]["name"] for i, _ in claims] == ["abstract", "objectives"]


def test_each_fixed_rule_finding_goes_on_its_own_pair():
    """2026-11-29: the number written two ways and the effect claim in the title were both put on Abstract <-> Research Design, and
    the card showed the number's heading with the title's quote."""
    sections, roles = nursing(design=DESIGN + " The total population was one thousand ninety-three (1,081) students.")
    sections.insert(1, {"name": "significance", "text": "This study helps nursing instructors and students."})
    roles["significance"] = "introduction"
    flow = [pair(1, 0, 1), pair(2, 0, 2), pair(3, 1, 2), pair(4, 2, 3)]   # abstract-significance, abstract-design, significance-design, design-summary
    apply_causal_claim_conflicts(flow, sections, roles)
    apply_words_digits_conflicts(flow, sections)
    findings = {p["order"]: [item["what"] for item in (p["explanation"] or {}).get("highlighted_inconsistencies", [])] for p in flow}
    assert findings[2] == ["An effect is claimed, but the design can only show a relationship"]        # title vs methods
    assert findings[3] == ["A number is written two different ways"]                                   # a free neighbouring pair
    assert all(len(items) <= 1 for items in findings.values())


# ---- scoring-2026-11-30 --------------------------------------------------------------------------------------------------
def test_a_result_above_p_005_called_significant_is_found_and_reported_as_not_significant():
    from services.v7_scan import significance_mismatches
    listed = ("Self-awareness was significantly correlated with household income (F = 5.70, p = 0.004), working status (t = 2.66, "
              "p = 0.088), online respect (r = 0.213, p < 0.001), and online civic engagement (r = 0.376, p < 0.001).")
    (sentence, p_text, revision), = significance_mismatches(listed)
    assert p_text == "p = 0.088"
    assert "working status" not in revision.split(".")[0] and revision.endswith("Working status was not significant (t = 2.66, p = 0.088).")
    assert significance_mismatches("Age was significantly related to stress (r = .21, p = .12).")[0][2] == \
        "Age was not significantly related to stress (r = .21, p = .12)."
    for fine in ("Age was not significantly related to stress (p = .12).", "Income was significant (p = 0.004) but age was not (p = 0.31).",
                 "Sex was significantly related to anxiety (t = 3.1, p < 0.001).", "The trend approached significance (p = 0.06)."):
        assert significance_mismatches(fine) == [], fine


def test_an_effect_claim_in_the_abstract_or_conclusion_is_found_without_this_study():
    """2026-11-30: "a graduate's score ... has an impact on their success" and "BLEPT performance affects teaching performance"."""
    sections = [{"name": "abstract", "text": "Licensure results matter for schools. The study evaluated the quality of graduates. As a result, a "
                                             "graduate's score on the licensure exam has an impact on their success in teaching."},
                {"name": "methodology", "text": "This study used a descriptive cross-sectional correlational design with 2,680 teachers."},
                {"name": "conclusion", "text": "The performance of graduates in the BLEPT affects performance in the first three years of teaching."}]
    roles = {"abstract": "abstract", "methodology": "methodology", "conclusion": "conclusion"}
    _, _, claims = causal_claims(sections, roles)
    assert [sections[i]["name"] for i, _ in claims] == ["abstract", "conclusion"]
    sections[0]["text"] = "Emerging evidence indicates that stress affects learning. The study evaluated the quality of graduates."
    sections[2]["text"] = "Future studies should examine how licensure performance may affect teaching. Smith et al. (2020) found it affects pay."
    assert causal_claims(sections, roles) is None   # background, other studies and hedged sentences are not this study's claim


def test_a_paragraph_that_starts_with_the_table_name_is_kept_and_a_caption_is_removed():
    from services.ingestion import DocumentIngestionService
    text = ("Table 2. Bivariate correlations of the variables\n"
            "Table 2 shows the bivariate correlations. Self-awareness was significantly correlated with income (p = 0.004).\n"
            "Figure 1 Conceptual framework")
    cleaned = DocumentIngestionService.strip_document_noise(text)
    assert "Table 2 shows the bivariate correlations" in cleaned
    assert "Bivariate correlations of the variables" not in cleaned and "Conceptual framework" not in cleaned
