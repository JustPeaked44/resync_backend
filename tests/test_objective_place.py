"""An unanswered objective: the card points at the findings, not at the objective."""
import asyncio

from services import objective_check


def section(name, role, text):
    return {"name": name, "role": role, "text": text}


STUDY = [section("objectives", "objectives", "To determine the reading level of the Grade 7 learners."),
         section("results and discussion", "results", "The learners enjoyed the sessions held in the library. Attendance stayed high across the whole term."),
         section("conclusion", "conclusion", "The sessions were welcomed by the learners and their teachers.")]


def test_the_card_marks_the_findings_and_names_the_objective(monkeypatch):
    async def judged(sections, roles):
        objective = {"number": 1, "index": 0, "section": "objectives", "quote": sections[0]["text"]}
        return {"status": "ran", "findings": [{"objective": objective, "missing": ["findings"], "searched": [1], "in_methods": False,
                                               "reference": None, "severity": "Moderate", "answer_indexes": [1]}]}

    monkeypatch.setattr(objective_check, "judge", judged)
    flow = [{"index_a": 0, "index_b": 1, "section_a": "objectives", "section_b": "results and discussion", "explanation": None}]
    from services import v7_scan
    monkeypatch.setattr(v7_scan, "_pair_with", lambda f, a, b: f[0])
    asyncio.run(objective_check.apply(flow, STUDY, {}))
    card = flow[0]["explanation"]["recommendations"][0]
    assert card["section"] == "results and discussion"
    assert card["original_sentence"] == "Attendance stayed high across the whole term."
    assert card["evidence_sentence"] == STUDY[0]["text"]
    assert card["action"] == "Report the result for this objective here, or remove the objective."
