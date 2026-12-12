"""Objective-first check (services/objective_trace.py, 2026-11-30): every stated aim is traced through the manuscript, and an aim the
paper never answers is a quoted Moderate finding in Context Alignment, with a note on what to report."""
from services import objective_trace
from services.v7_scan import apply_objective_conflicts, flatten_explanations, manuscript_score

SOP = """This study sought to determine the relationship between leadership styles and learning engagement.
Specifically, this study seeks to answer the following sub-problems:
1. What is the profile of the respondents in terms of:
1.1. gender;
1.2. age; and
1.3. marital status?
2. What is the level of students' learning engagement in terms of:
2.1. behavioral engagement;
2.2. emotional engagement; and
2.3. cognitive engagement?
3. Is there a significant relationship between the leadership style and the
level of students' learning engagement?
Statement of Null Hypotheses
H01: There is no significant relationship between leadership style and engagement."""
RESULTS = ("Most respondents were female and aged 20. Behavioral engagement was highest (3.21), followed by emotional engagement "
           "(3.14). Leadership style had a weak negative relationship with learning engagement (r = -0.198).")
CONCLUSION = "Leadership styles were related to learning engagement, and behavioral engagement was the highest."
KEYS = ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")


def paper(results=RESULTS):
    sections = [{"name": "statement of the problem", "text": SOP}, {"name": "methodology", "text": "A descriptive-correlational design was used."},
                {"name": "results", "text": results}, {"name": "conclusion", "text": CONCLUSION}]
    roles = {"statement of the problem": "objectives", "methodology": "methodology", "results": "results", "conclusion": "conclusion"}
    return sections, roles


def pair(order, a, b):
    return {"order": order, "index_a": a, "index_b": b, "adjacent": b == a + 1, "section_a": f"S{a}", "section_b": f"S{b}",
            "scores": {key: 0.9 for key in KEYS}, "severity": "None", "failed_dimension": "none", "numeric_applicable": False,
            "pair_weight": 1, "pair_score": 0.9, "culprit_sentences": {"section_a": [], "section_b": []},
            "explanation": {"severity": "None", "highlighted_inconsistencies": [], "recommendations": [], "reference_list": [], "bridges": []}}


def test_numbered_objectives_and_their_sub_items_are_read_with_wrapped_lines():
    items = objective_trace.objective_items(SOP)
    assert [item["number"] for item in items] == ["1", "2", "3"]
    assert [sub["number"] for sub in items[0]["subs"]] == ["1.1", "1.2", "1.3"]
    assert items[2]["text"].endswith("level of students' learning engagement?")   # the wrapped line is joined; the hypotheses are not


def test_every_aim_is_traced_and_only_the_unanswered_one_is_flagged():
    sections, roles = paper()
    general = {"section": "statement of the problem", "sentence": SOP.splitlines()[0]}
    result = objective_trace.trace(sections, roles, general)
    answered = {aim["number"] or aim["kind"]: aim["answered"] for aim in result["aims"]}
    assert answered == {"general": True, "1.1": True, "1.2": True, "1.3": False, "2.1": True, "2.2": True, "2.3": False, "3": True}
    assert [aim["text"] for aim in objective_trace.unanswered(result)] == ["marital status", "cognitive engagement"]


def test_an_unanswered_objective_is_a_quoted_moderate_finding_with_a_note_and_its_source():
    sections, roles = paper()
    flow = [pair(1, 0, 1), pair(2, 1, 2), pair(3, 2, 3), pair(4, 0, 2), pair(5, 0, 3)]
    for p in flow:
        p["adjacent"] = p["index_b"] == p["index_a"] + 1
    apply_objective_conflicts(flow, sections, roles, {"section": "statement of the problem", "sentence": SOP.splitlines()[0]})
    for p in flow:
        p["severity"] = p["explanation"]["severity"]
        p["failed_dimension"] = p["explanation"].get("failed_dimension")
    flagged = [p for p in flow if p["severity"] == "Moderate"]
    assert {(p["index_a"], p["index_b"]) for p in flagged} <= {(0, 2), (0, 3)}       # the objectives part and a results part
    quotes = [item["quote"] for p in flagged for item in p["explanation"]["highlighted_inconsistencies"]]
    assert quotes == ["1.3. marital status?", "2.3. cognitive engagement?"]
    _, breakdown = manuscript_score(flow)
    assert breakdown["context_alignment"]["score"] == 70.0                            # two Moderate problems: 100 - 15 - 15
    for p in flow:
        p["section_a"], p["section_b"] = sections[p["index_a"]]["name"], sections[p["index_b"]]["name"]
    _, recommendations = flatten_explanations(flow, sections)
    notes = [r for r in recommendations if r["kind"] == "note"]
    assert len(notes) == 2 and all(r["found_by"].startswith("Objective trace") for r in notes)
    assert notes[0]["recommended_revision"].startswith("Report the result for this objective") and notes[0]["original_sentence"] == "1.3. marital status?"


def test_a_whole_paper_with_answered_objectives_is_not_flagged():
    sections, roles = paper(RESULTS + " None of the respondents were married. Cognitive engagement was lowest (3.12).")
    result = objective_trace.trace(sections, roles, None)
    assert objective_trace.unanswered(result) == []
