"""No advice under a description, a table or a diagram (scoring-2026-12-02.5, owner decision 2026-12-02).

A card in "To fix" must be about the argument of the paper. Text under a part headed as a description, table, diagram, figure, chart,
matrix or screenshot is supporting material: no recommendation is kept for it and no linking sentence is asked for next to it."""
import pytest

from services.v7_scan import (SCORING_VERSION, assemble_flow, enforce_severity, flatten_explanations, link_expected, manuscript_score,
                              under_supporting_part)

PROSE = ("The researchers surveyed the students about how they write their research papers and what makes revising them difficult. "
         "Their answers show which parts of a manuscript most often disagree with one another. ")
KEYS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")
CLAIM = "Resync is designed to benefit anyone involved in the academic research process."


@pytest.mark.parametrize("name", ["Turnitin description", "Comparative Matrix", "Use Case Diagram", "Table 3 Profile of the respondents",
                                  "Figure 2", "Screenshots", "Project description (2)", "System Architecture Diagram", "Description",
                                  "Diagram of the framework", "Summary Table"])
def test_a_heading_that_describes_or_shows_something_is_a_supporting_part(name):
    assert under_supporting_part(name)


@pytest.mark.parametrize("name", ["Related Studies", "Research Methodology", "Description of the Respondents", "Statement of the Problem",
                                  "Results and Discussion", "Conclusion", "Tabulation of Results", "Figurative language review", ""])
def test_an_argument_part_is_not(name):
    assert not under_supporting_part(name)


def flow_of(sections):
    raw = [{"index_a": a, "index_b": a + 1, "scores": {"pair_weight": 1, "overall_coherence": 0.8, **{k: 0.8 for k in KEYS}}}
           for a in range(len(sections) - 1)]
    return assemble_flow(sections, raw)


def minor(pair, section, quote, other_quote=None):
    other = pair["section_a"] if section == pair["section_b"] else pair["section_b"]
    other_quote = other_quote or PROSE.split(". ")[0] + "."
    explanation = {"severity": "Minor", "failed_dimension": "claim_support", "also_failed": {}, "coherence_scores": {},
                   "highlighted_inconsistencies": [{"section": other, "quote": other_quote, "what": "Broad claim", "why": "w"},
                                                   {"section": section, "quote": quote, "what": "Broad claim", "why": "w"}],
                   "recommendations": [{"section": section, "original_sentence": quote, "recommended_revision": "Fix it.", "issue": "Too broad."}],
                   "reference_list": [], "bridges": []}
    enforce_severity(explanation, (pair["section_a"], pair["section_b"]))
    pair.update(explanation=explanation, severity=explanation["severity"], failed_dimension=explanation["failed_dimension"])


def test_advice_under_a_description_is_not_given_and_costs_nothing():
    sections = [{"name": "Related Studies", "text": PROSE}, {"name": "Research Methodology", "text": CLAIM + " " + PROSE},
                {"name": "Turnitin description", "text": CLAIM + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], "Research Methodology", CLAIM)      # an argument part: shown and charged
    minor(flow[1], "Turnitin description", CLAIM)      # a description part: no advice, so no charge
    _, recommendations = flatten_explanations(flow, sections)
    assert [r["section"] for r in recommendations] == ["Research Methodology"]
    assert flow[1]["severity"] == "None" and flow[1]["advice_filtered"] == "Minor"
    _, breakdown = manuscript_score(flow)
    assert sum(len(entry["deductions"]) for entry in breakdown.values()) == 1


def test_a_description_label_entry_is_never_advised():
    entry = "Description: The user enters the registered email and the password to log in to the system."
    sections = [{"name": "Related Studies", "text": PROSE}, {"name": "Research Methodology", "text": entry + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], "Research Methodology", entry)
    _, recommendations = flatten_explanations(flow, sections)
    assert recommendations == [] and flow[0]["advice_filtered"] == "Minor"


def test_no_linking_sentence_is_asked_for_next_to_a_description_or_table():
    sections = [{"name": "Related Studies", "text": PROSE * 4}, {"name": "Comparative Matrix", "text": PROSE * 4}]
    flow = flow_of(sections)
    flow[0]["scores"] = {key: 0.3 for key in flow[0]["scores"]}
    assert not link_expected(flow[0])
    plain = flow_of([{"name": "Related Studies", "text": PROSE * 4}, {"name": "Research Methodology", "text": PROSE * 4}])
    plain[0]["scores"] = {key: 0.3 for key in plain[0]["scores"]}
    assert link_expected(plain[0])


def test_the_scoring_version_names_the_rule():
    assert SCORING_VERSION == "scoring-2026-12-02.5"
