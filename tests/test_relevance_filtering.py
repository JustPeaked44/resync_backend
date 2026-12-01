"""Supporting text is filtered out of what is read; the research itself is still checked strictly (scoring-2026-11-30.8).

The ten cases of the 2026-12-01 review: captions, illustration descriptions and data-dictionary entries never produce a finding of their
own, while a real contradiction, a methodology mismatch and a numeric disagreement in the research still cost points; a pair mixing
prose and captions is judged on its prose; a pair with nothing to judge costs nothing; and one problem is charged once."""
from services import v7_scan
from services.v7_scan import (assemble_flow, apply_figure_conflicts, clean_analysis_text, comparable_sections_report, descriptive_line,
                              enforce_severity, link_expected, manuscript_score, senseless_recommendation)

PROSE = ("The researchers surveyed the students about how they write their research papers and what makes revising them difficult. "
         "Their answers show which parts of a manuscript most often disagree with one another. ")
KEYS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")


def flow_of(sections, rating=0.8, adjacent_only=True):
    pairs = [(a, a + 1) for a in range(len(sections) - 1)] if adjacent_only else \
        [(a, b) for a in range(len(sections)) for b in range(a + 1, len(sections))]
    raw = [{"index_a": a, "index_b": b, "scores": {"pair_weight": 1, "overall_coherence": rating, **{k: rating for k in KEYS}}} for a, b in pairs]
    return assemble_flow(sections, raw)


def finding(pair, severity, dimension, quote_a, quote_b, what="The two parts disagree"):
    explanation = {"severity": severity, "failed_dimension": dimension, "also_failed": {}, "coherence_scores": {},
                   "highlighted_inconsistencies": [{"section": pair["section_a"], "quote": quote_a, "what": what, "why": "w"},
                                                   {"section": pair["section_b"], "quote": quote_b, "what": what, "why": "w"}],
                   "recommendations": [{"section": pair["section_b"], "original_sentence": quote_b, "recommended_revision": "Fix it."}],
                   "reference_list": [], "bridges": []}
    enforce_severity(explanation, (pair["section_a"], pair["section_b"]))
    pair.update(explanation=explanation, severity=explanation["severity"], failed_dimension=explanation["failed_dimension"])
    return pair


# 1. a diagram caption
def test_a_diagram_caption_never_becomes_a_recommendation():
    caption = "Figure 4. Functional decomposition diagram of the Resync system."
    assert descriptive_line(caption)
    assert senseless_recommendation({"original_sentence": caption})
    assert caption not in clean_analysis_text([{"name": "Methodology", "text": PROSE + "\n" + caption}])[0]["text"]


# 2. an illustration description
def test_an_illustration_description_alone_never_becomes_a_recommendation():
    description = "The figure above illustrates the functionalities and interactions between the users and the system."
    assert descriptive_line(description) == "figure"
    assert senseless_recommendation({"original_sentence": description})


# 3. a data dictionary
def test_data_dictionary_entries_are_not_read_as_research_text():
    dictionary = ("The User table stores account and profile information for registered users.\n"
                  "user_id is the primary key and email is a varchar field that is not null.\n"
                  "The Manuscript table stores each submitted paper and the text taken from it.")
    cleaned = clean_analysis_text([{"name": "Database Design", "text": PROSE + "\n" + dictionary}])[0]["text"]
    assert "table stores" not in cleaned and "primary key" not in cleaned and cleaned.strip() == PROSE.strip()
    assert senseless_recommendation({"original_sentence": "The User table stores account and profile information for registered users."})
    # a part made only of a data dictionary has nothing to compare, so it is not compared at all
    kept, excluded = comparable_sections_report({"data dictionary": dictionary}, ["data dictionary"], {"data dictionary": "methodology"})
    assert kept == [] and excluded


# 4. research prose next to a technical part is still read
def test_a_research_paragraph_next_to_a_technical_part_is_still_evaluated():
    sections = [{"name": "Database Design", "text": PROSE + "\nFigure 42 presents the Entity Relationship Diagram of the system."},
                {"name": "Results", "text": PROSE}]
    kept, _ = comparable_sections_report({s["name"]: s["text"] for s in sections}, [s["name"] for s in sections],
                                         {"Database Design": "methodology", "Results": "results"})
    assert [s["name"] for s in kept] == ["Database Design", "Results"]
    assert "surveyed the students" in kept[0]["text"] and "Entity Relationship Diagram" not in kept[0]["text"]


# 5. a real contradiction between the objectives and the conclusion
def test_a_real_objectives_conclusion_contradiction_is_still_flagged_and_capped():
    sections = [{"name": "Objectives", "text": "This study aims to determine the effect of tutoring on reading scores. " + PROSE},
                {"name": "Conclusion", "text": "This study concludes that tutoring has no relation to attendance. " + PROSE}]
    pair = flow_of(sections, rating=0.6, adjacent_only=False)[0]
    pair["adjacent"] = False
    finding(pair, "Critical", "objectives_alignment", "This study aims to determine the effect of tutoring on reading scores.",
            "This study concludes that tutoring has no relation to attendance.")
    score, breakdown = manuscript_score([pair])
    assert pair["severity"] == "Critical" and breakdown["context_alignment"]["score"] == 0.0 and score <= 69.0   # its one check earns 0


# 6. a methodology mismatch
def test_a_genuine_methodology_mismatch_still_costs_operational_alignment():
    sections = [{"name": "Methodology", "text": "Data were gathered through a survey questionnaire. " + PROSE},
                {"name": "Results", "text": "The interviews with ten teachers revealed three themes. " + PROSE}]
    pair = flow_of(sections)[0]
    finding(pair, "Moderate", "methodology_fit", "Data were gathered through a survey questionnaire.",
            "The interviews with ten teachers revealed three themes.")
    score, breakdown = manuscript_score([pair])
    assert breakdown["operational_alignment"]["score"] == 25.0 and score <= 84.0   # its one check keeps 0.25


# 7. a numeric disagreement
def test_a_relevant_numeric_disagreement_is_still_detected():
    sections = [{"name": "methodology", "text": "We recruited 96 students for the study."},
                {"name": "results", "text": "A total of 120 students were analysed in the study."}]
    flow = flow_of(sections, rating=0.7)
    apply_figure_conflicts(flow, sections)
    assert flow[0]["explanation"]["highlighted_inconsistencies"]


# 8. a pair mixing prose and captions is judged on its prose
def test_a_pair_with_prose_and_captions_is_still_checked_for_a_missing_link():
    raw = {"Results": (PROSE * 3) + "\nThe NOTIFICATION table stores the in-app notifications sent to users.",
           "Discussion": "Figure 5 shows the bar chart of the responses.\n" + (PROSE * 3)}
    kept, _ = comparable_sections_report(raw, list(raw), {"Results": "results", "Discussion": "discussion"})
    pair = flow_of(kept, rating=0.3)[0]
    pair.update(explanation={"severity": "None", "highlighted_inconsistencies": [], "recommendations": [], "bridges": []}, severity="None")
    assert link_expected(pair)                                    # the check is not skipped because of the table description
    _, breakdown = manuscript_score([pair])
    assert pair["score_trace"]["checks"]["logical_support"]["rule"] == "loose_link"
    assert breakdown["logical_support"]["score"] == 30.0          # a weak link between the two parts' prose keeps its rating (0.3)


# 9. nothing to judge
def test_a_pair_with_insufficient_evidence_costs_nothing():
    sections = [{"name": "A", "text": PROSE}, {"name": "B", "text": PROSE}]
    pair = flow_of(sections)[0]
    pair["scores"] = {key: None for key in pair["scores"]}       # too little text to rate
    score, breakdown = manuscript_score([pair])
    assert all(check["status"] == "insufficient_evidence" for check in pair["score_trace"]["checks"].values())
    assert all(entry["score"] == "N/A" for entry in breakdown.values()) and pair["score_trace"]["points_lost"] == 0


# 10. one problem, charged once
def test_the_same_problem_found_by_two_pairs_is_charged_once():
    sections = [{"name": "Methodology", "text": "Data were gathered through a survey questionnaire. " + PROSE},
                {"name": "Results", "text": "The interviews with ten teachers revealed three themes. " + PROSE},
                {"name": "Conclusion", "text": PROSE}]
    first, second = flow_of(sections, adjacent_only=False)[:2]   # Methodology-Results and Methodology-Conclusion
    for pair in (first, second):
        finding(pair, "Moderate", "methodology_fit", "Data were gathered through a survey questionnaire.",
                "The interviews with ten teachers revealed three themes." if pair["section_b"] == "Results" else PROSE.split(". ")[0] + ".")
    second["explanation"]["highlighted_inconsistencies"][0]["quote"] = "Data were gathered through a survey questionnaire."
    second["explanation"]["highlighted_inconsistencies"] = second["explanation"]["highlighted_inconsistencies"][:1]
    first["explanation"]["highlighted_inconsistencies"] = first["explanation"]["highlighted_inconsistencies"][:1]
    _, breakdown = manuscript_score([first, second])
    assert breakdown["operational_alignment"]["score"] == 25.0   # one check at 0.25: the second pair is the same issue, not counted


def test_a_results_sentence_about_a_table_is_never_filtered():
    for sentence in ("Table 2 shows that 45% of the respondents were female.",
                     "Table 2 shows the mean scores of the respondents on each indicator.",
                     "Table 1 shows that the majority of the"):
        assert descriptive_line(sentence) is None and not senseless_recommendation({"original_sentence": sentence})


def test_a_data_dictionary_line_without_a_full_stop_is_filtered_only_at_the_end_of_its_paragraph():
    entry = "The NOTIFICATION table stores the in-app notifications sent to users"
    assert entry not in clean_analysis_text([{"name": "Database Design", "text": PROSE + "\n" + entry}])[0]["text"]
    # a PDF line cut mid-sentence, with its sentence going on below, is kept
    cut = "The following table lists the mean scores of the"
    assert cut in clean_analysis_text([{"name": "Results", "text": cut + "\nrespondents on every indicator of the study.\n" + PROSE}])[0]["text"]


def test_no_missing_link_is_asked_of_a_part_that_describes_screens_or_diagrams():
    """2026-12-01: a linking sentence was suggested between Analysis-Design Phase (a use case diagram walked through) and User Interface
    Design (its screens described one by one). The pair is still reviewed for contradictions; only the missing link is not asked for."""
    sections = [{"name": "Analysis-Design Phase", "text": PROSE * 3}, {"name": "User Interface Design", "text": PROSE * 3},
                {"name": "Related Literature", "text": PROSE * 3}, {"name": "Related Studies", "text": PROSE * 3}]
    design, _, research = flow_of(sections, rating=0.3)
    assert not link_expected(design) and not v7_scan.weak_link(design)
    assert link_expected(research)                                # a gap between two research parts is still a missing link
    for pair in (design, research):
        pair.update(explanation={"severity": "None", "highlighted_inconsistencies": [], "recommendations": [], "bridges": []}, severity="None")
    manuscript_score([design, research])
    assert design["score_trace"]["checks"]["logical_support"]["rule"] != "loose_link"
    assert research["score_trace"]["checks"]["logical_support"]["rule"] == "loose_link"


def test_the_ai_is_told_a_short_name_or_acronym_of_the_same_name_is_not_an_issue():
    from services import v7_explain
    assert "A shortened form, an acronym or the full title of the same name" in v7_explain.STRICT_RULES
