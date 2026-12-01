"""The objective or purpose, methodology, results, discussion and conclusion are read under the headings different kinds of
research use, so Cross-Section Pairs compare them."""
import pytest

from services import pairing
from services.parser import ManuscriptParserService as P

PROSE = ("The researchers describe this part of the study in full sentences so that the reader can follow what was done "
         "and why it mattered to the people involved in the work. ") * 4


def paper(*headings):
    return "\n".join(line for heading in headings for line in (heading, PROSE))


def roles_of(text):
    result = P.parse_manuscript_sections(text)
    return result["section_roles"], result


KINDS = {
    "quantitative": ("Introduction", "General Objective", "Respondents", "Analysis of Data", "Discussion", "Conclusion"),
    "qualitative": ("Introduction", "Central Question", "Key Informants", "Emergent Themes", "Implications", "Concluding Remarks"),
    "capstone": ("Introduction", "General Objective", "System Development Life Cycle", "System Testing Results", "Discussion",
                 "Final Remarks"),
    "experimental": ("Introduction", "Hypotheses", "Participants", "Outcomes", "Practical Implications", "Conclusions"),
    "review": ("Introduction", "Research Questions", "Search Strategy", "Themes", "Discussion", "Conclusion"),
}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_objective_is_paired_with_methodology_results_discussion_and_conclusion(kind):
    roles, result = roles_of(paper(*KINDS[kind]))
    sections = [{"name": name, "text": result["parsed_sections"][name]} for name in result["section_order"]]
    at = {role: [i for i, section in enumerate(sections) if roles.get(section["name"]) == role]
          for role in ("objectives", "methodology", "results", "discussion", "conclusion")}
    assert all(at.values()), at
    for part in ("methodology", "results", "discussion", "conclusion"):
        first, second = sorted((at["objectives"][0], at[part][0]))
        assert pairing.default_pair(first, second, sections, roles, True), part


def test_numbered_and_capital_headings_are_read():
    roles, _ = roles_of(paper("1. Introduction", "2. HYPOTHESES", "3. Participants", "4. OUTCOMES", "5. Conclusion"))
    assert [roles[name] for name in ("hypotheses", "participants", "outcomes")] == ["objectives", "methodology", "results"]


def test_a_paper_with_the_usual_headings_keeps_its_sections():
    headings = ("Introduction", "Objectives of the Study", "Research Methodology", "Respondents", "Treatment of Data",
                "Results", "Themes", "Conclusion")
    _, result = roles_of(paper(*headings))
    assert list(result["section_order"]) == ["introduction", "objectives of the study", "research methodology", "results",
                                             "conclusion"]


def test_a_table_cell_is_not_taken_for_a_heading():
    text = "\n".join(["Introduction", PROSE, "Respondents", "Frequency", "Percentage", PROSE, "Conclusion", PROSE])
    roles, result = roles_of(text)
    assert "respondents" not in result["parsed_sections"] and "methodology" not in roles.values()


def test_a_longer_title_that_only_contains_the_word_is_not_read_as_that_part():
    roles, _ = roles_of(paper("Introduction", "Themes in Philippine Literature", "Conclusion"))
    assert "results" not in roles.values()


def test_concluding_remarks_are_the_conclusion_and_the_combined_chapter_keeps_its_discussion():
    roles, _ = roles_of(paper("Introduction", "Methodology", "Presentation, Analysis and Interpretation of Data", "Concluding Remarks"))
    assert roles["presentation, analysis and interpretation of data"] == "discussion"
    assert roles["concluding remarks"] == "conclusion"


def test_a_data_analysis_procedure_belongs_to_the_method():
    roles, _ = roles_of(paper("Introduction", "Research Design", "Data Analysis Procedure", "Results", "Conclusion"))
    assert roles["data analysis procedure"] == "methodology"
