"""Scanning stops before any score when the research objectives are missing (2026-12-18), and says which problem it is."""
import pytest

from services import objectives
from services.parser import ManuscriptParserService
from services.v7_scan import comparable_sections_report

LOREM = {
    "Abstract": "This paper reports a survey of 300 students about study habits. The students answered a questionnaire in March.",
    "Introduction": "Study habits shape how well students do at school. Many schools have asked teachers to help students plan their time.",
    "Methodology": "The study used a descriptive survey design. Three hundred students from two schools answered a questionnaire in March.",
    "Results": "Most students studied for two hours each day. Those who planned their week scored higher on the test.",
    "Conclusion": "Students who plan their week study longer and score higher. Schools should teach planning to every class.",
}
OBJECTIVES = "The study determined how planning affects study time. It also compared the scores of students who plan and who do not."


def paper(objectives_heading=None, objectives_text=OBJECTIVES, extra=""):
    parts = ["Abstract", LOREM["Abstract"], "Introduction", LOREM["Introduction"] + extra]
    if objectives_heading:
        parts += [objectives_heading, objectives_text]
    parts += ["Methodology", LOREM["Methodology"], "Results", LOREM["Results"], "Conclusion", LOREM["Conclusion"]]
    return "\n".join(parts)


def gate(raw, selection_active=False):
    parsed = ManuscriptParserService.parse_for_scan(raw, None)
    roles = parsed.get("section_roles", {})
    sections, _ = comparable_sections_report(parsed["parsed_sections"], parsed.get("section_order", list(parsed["parsed_sections"])), roles)
    info = objectives.with_objective_role(sections, roles)
    return objectives.scan_gate(info["objective"], info["roles"], raw, selection_active)


def test_a_paper_with_its_objectives_section_is_scanned():
    assert gate(paper("Objectives of the Study")) is None


@pytest.mark.parametrize("heading", ["Research Objectives", "Specific Objectives", "General Objective", "1.2 Objectives of the Study", "Aims and Objectives"])
def test_reasonable_heading_variations_are_recognised(heading):
    assert gate(paper(heading)) is None


def test_a_paper_whose_objectives_were_removed_is_stopped_with_the_missing_message():
    refusal = gate(paper())
    assert refusal and refusal["kind"] == "missing" and refusal["message"] == objectives.MISSING_MESSAGE
    assert "Research Objectives section could not be identified" in refusal["message"]


def test_objectives_mentioned_in_passing_are_not_an_objectives_section():
    for mention in (" The objectives are discussed in the next chapter.", " Objectives of the study are described in Chapter 1.",
                    " The objectives of this study are presented in Table 1."):
        refusal = gate(paper(extra=mention))
        assert refusal and refusal["kind"] == "missing", mention


def test_objectives_that_exist_but_could_not_be_read_are_reported_as_a_reading_problem_not_as_missing():
    # the document has the heading on a line of its own, but the reading found no objectives part (the parser failed to take it)
    raw = paper("Objectives of the Study")
    refusal = objectives.scan_gate(None, {}, raw, False)
    assert refusal and refusal["kind"] == "not_read" and refusal["message"] == objectives.NOT_READ_MESSAGE
    assert "could not read it as a section" in refusal["message"]
    # the same when only the aim wording survives somewhere outside the parts that were read
    only_wording = objectives.scan_gate(None, {}, "This study aims to determine how planning affects study time among senior high school students.", False)
    assert only_wording and only_wording["kind"] == "not_read"


def test_a_scan_of_chosen_sections_does_not_need_the_objectives():
    assert gate(paper(), selection_active=True) is None


def test_the_refusal_wording_passes_the_page_filter_and_the_server_list():
    import main
    for message in (objectives.MISSING_MESSAGE, objectives.NOT_READ_MESSAGE):
        assert main._safe_refusal(message)
