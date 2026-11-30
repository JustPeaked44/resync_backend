"""scoring-2026-11-30.5: only the main parts are compared, every neighbour pair is rated, the AI reports real Minor differences, and a
result above p = 0.05 read as a relationship is a Minor problem."""
from services import pairing, v7_explain, v7_scan


def test_a_result_above_005_read_as_a_link_is_found_and_a_correct_one_is_not():
    text = ("Lastly, LASSI showed a weak negative correlation (r = -0.221, p = 0.448), suggesting that study strategies had a small "
            "inverse link with academic performance.\n"
            "ADS displayed a weak correlation (r = 0.216, p = 0.459), which was not statistically significant.\n"
            "Motivation was significantly related to grades (r = 0.51, p = 0.001), indicating that motivated students performed better.\n"
            "AMS showed a very weak correlation (r = 0.06, p = 0.838), suggesting negligible influence of motivation on retention.")
    assert v7_scan.nonsignificant_claims(text) == [
        "Lastly, LASSI showed a weak negative correlation (r = -0.221, p = 0.448), suggesting that study strategies had a small "
        "inverse link with academic performance."]


def test_table_labels_and_short_statements_are_not_compared():
    long_text = "The respondents answered a questionnaire about their study habits and their grades. " * 4
    parsed = {"methodology": long_text, "variables r-value p-value interpretation": "Variables r-value p-value interpretation Workload 0.21",
              "funding information": "The authors received no specific funding for this work.", "conclusion": long_text}
    roles = {"methodology": "methodology", "variables r-value p-value interpretation": "discussion", "funding information": "body",
             "conclusion": "conclusion"}
    kept, excluded = v7_scan.comparable_sections_report(parsed, list(parsed), roles)
    assert [section["name"] for section in kept] == ["methodology", "conclusion"]
    assert {item["name"] for item in excluded} == {"variables r-value p-value interpretation", "funding information"}


def test_every_neighbour_pair_is_rated_even_when_the_worker_left_one_out():
    sections = [{"name": name, "text": "text"} for name in ("Introduction", "Methodology", "Results", "Conclusion")]
    roles = {"Introduction": "introduction", "Methodology": "methodology", "Results": "results", "Conclusion": "conclusion"}
    have = {(0, 1), (2, 3), (1, 2 + 1)}
    required = pairing.rule_pairs_to_rate(sections, roles, have)
    assert (1, 2) in required                       # the missing neighbour
    assert (2, 3) not in required and (0, 1) not in required


def test_the_ai_is_told_that_a_real_quotable_difference_is_a_minor_issue():
    prompt = v7_explain.BATCH_PROMPT.replace("{rules}", v7_explain.STRICT_RULES)
    assert "A \"Minor\" issue needs only a real, quotable difference" in prompt
    assert "If it makes sense, pass it." not in prompt


def test_a_continued_table_or_a_database_table_description_joins_the_part_before_it():
    """2026-11-30: "Recommendation" (a data-dictionary entry, "The Recommendation table stores ...") and "Comparative Matrix Summary
    Cont'd" got the Conclusion role from their headings, and the AI compared a database table with the Results."""
    prose = "The researchers designed the database for the system and describe each table that the system uses in this part. " * 3
    parsed = {"database design": prose, "recommendation": "The Recommendation table stores suggested improvements produced by an "
              "analysis run, with an optional target section and a priority for each one of them in the system.",
              "findings": "Most respondents rated the system as very useful and easy to use in the survey that was conducted. " * 2,
              "comparative matrix summary cont'd": "Table 2.2 continues the comparison of the six systems reviewed in this study above, feature by feature."}
    roles = {"database design": "methodology", "recommendation": "conclusion", "findings": "results",
             "comparative matrix summary cont'd": "conclusion"}
    kept, excluded = v7_scan.comparable_sections_report(parsed, list(parsed), roles)
    assert [section["name"] for section in kept] == ["database design", "findings"]
    # both are supporting text (a data-dictionary entry and a sentence describing a table, scoring-2026-11-30.8): they are filtered out of
    # what is read and the two parts are left out, so neither is ever compared as a Conclusion
    assert "Table 2.2 continues" not in kept[1]["text"] and "The Recommendation table stores" not in kept[0]["text"]
    assert kept[1]["text"].startswith("Most respondents rated the system")
    assert {item["name"] for item in excluded} == {"recommendation", "comparative matrix summary cont'd"}


def test_advice_that_only_rewrites_a_table_description_or_a_figure_introduction_is_dropped():
    assert v7_scan.senseless_recommendation({"original_sentence": "The Payment Transaction table stores credit purchase records."})
    assert v7_scan.senseless_recommendation({"original_sentence": "The following figures presented here show the user interface."})
    assert not v7_scan.senseless_recommendation({"original_sentence": "Table 2 shows that 45% of the respondents were female."})
    assert not v7_scan.senseless_recommendation({"original_sentence": "The study surveyed 120 students from two schools in Cebu."})


def test_the_ai_is_told_that_tables_figures_and_lists_are_supporting_context():
    assert "12. Relevance of tables, figures and other structured content (every kind of manuscript" in v7_explain.STRICT_RULES
