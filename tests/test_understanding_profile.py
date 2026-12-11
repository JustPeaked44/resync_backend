"""Profile understanding_v1 (services/understanding.py): sections are understood before they are compared. The AI is faked."""
import asyncio

import pytest

from services import applicability, objective_check, understanding, v7_explain

NAMES = ["introduction", "statement of the problem", "research design", "results and discussion", "conclusion", "appendix notes"]
ROLES = dict(zip(NAMES, ("introduction", "objectives", "methodology", "results", "conclusion", "body")))


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1,understanding_v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")   # the AI itself is faked


def test_a_template_heading_worded_differently_keeps_the_section_that_is_that_part():
    kept = understanding.template_sections(["Introduction", "Objectives of the Study", "Methodology", "Findings"], NAMES, ROLES)
    assert kept == ["introduction", "statement of the problem", "research design", "results and discussion"]


def test_a_part_named_by_heading_is_not_widened_to_its_neighbours():
    names = ["introduction", "definition of terms", "findings"]
    roles = {"introduction": "introduction", "definition of terms": "introduction", "findings": "results"}
    assert understanding.template_sections(["Introduction", "Findings"], names, roles) == ["introduction", "findings"]


def test_a_template_that_names_too_little_suggests_nothing():
    assert understanding.template_sections(["Acknowledgement"], NAMES, ROLES) == []
    assert understanding.template_sections([], NAMES, ROLES) == []


def test_an_unrecognised_section_gets_a_part_only_with_a_real_quote(monkeypatch):
    sections = [{"name": "what we saw", "role": "body", "text": "Thirty students rated the app as very acceptable overall."},
                {"name": "odds and ends", "role": "body", "text": "Some other writing that is here."},
                {"name": "introduction", "role": "introduction", "text": "The problem."}]
    asked = []

    async def fake(prompt):
        asked.append(prompt)
        return {"sections": [{"number": 1, "part": "results", "quote": "Thirty students rated the app as very acceptable overall."},
                             {"number": 2, "part": "conclusion", "quote": "A sentence that is not in the section."},
                             {"number": 9, "part": "results", "quote": "x"}, {"number": 2, "part": "poetry", "quote": "x"}]}

    monkeypatch.setattr(objective_check, "_ask", fake)
    found, roles = asyncio.run(understanding.classify(sections, {s["name"]: s["role"] for s in sections}))
    assert len(asked) == 1 and "introduction" not in asked[0].split("<sections>")[1]
    assert [s["role"] for s in found] == ["results", "body", "introduction"] and roles["what we saw"] == "results"
    assert sections[0]["role"] == "body"                                     # the caller's list is not changed


def test_nothing_is_asked_when_every_section_is_recognised(monkeypatch):
    async def fake(prompt):
        raise AssertionError("no request expected")

    monkeypatch.setattr(objective_check, "_ask", fake)
    asyncio.run(understanding.classify([{"name": "conclusion", "role": "conclusion", "text": "x"}], {"conclusion": "conclusion"}))


def test_the_matrix_says_for_every_comparison_why_and_what_each_side_must_show():
    rows = applicability.matrix()
    assert {r["part"] for r in rows} == set(applicability.PARTS)
    for row in rows:
        assert row["why"] and row["basis"] and "what it says" not in row["expected_source"] + row["expected_target"], row
    shared = {}
    for row in rows:
        shared.setdefault((row["source"], row["target"]), []).append(row)
    for same in shared.values():                                             # a shared pair has its own reason and evidence per part
        assert len({(r["why"], r["expected_source"], r["expected_target"]) for r in same}) == len(same)


def test_the_review_is_told_the_expected_evidence_of_its_own_parts_only():
    v7_explain.SECTION_ROLES.set({"A": "results", "B": "conclusion"})
    note = v7_explain._focus_note("A", "B", True)
    assert 'For "claim_support"' in note and 'For "numeric_consistency"' in note and 'For "methodology_fit"' not in note


def test_each_recommendation_says_why_its_area_matters():
    items = [{"category": c, "issue": "x"} for c in ("objectives", "methodology", "numeric", "claims")]
    understanding.why_it_matters(items)
    understanding.why_it_matters(items)
    assert len({i["issue"] for i in items}) == 4 and all(i["issue"].count("Why it matters") == 1 for i in items)
