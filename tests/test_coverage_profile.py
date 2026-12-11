"""Profile coverage_v1 (services/coverage.py): every area gets its own review, a pass has to be quoted, and a number is never a
fake pass. The AI is replaced by canned answers; these tests say nothing about how good a real model's judgement is."""
import asyncio

import pytest

from services import coverage, objective_check
from services.v7_scan import manuscript_score

NAMES = ("context_alignment", "operational_alignment", "evidence_consistency", "logical_support")
OBJ = "This study aims to build a mobile reviewer for senior high school students."
METHOD = "The study participants were forty senior high school students from one school."
RESULT = "A total of 40 respondents rated the mobile reviewer as very acceptable."
CONCLUSION = "The mobile reviewer is acceptable to the students who tried it."
SECTIONS = [{"name": "Objectives", "role": "objectives", "text": OBJ}, {"name": "Method", "role": "methodology", "text": METHOD},
            {"name": "Results", "role": "results", "text": RESULT}, {"name": "Conclusion", "role": "conclusion", "text": CONCLUSION}]
ROLES = {s["name"]: s["role"] for s in SECTIONS}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1,coverage_v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")   # the AI itself is faked below


def answers(monkeypatch, reply):
    asked = []

    async def fake(prompt):
        asked.append(prompt)
        return reply(prompt)

    monkeypatch.setattr(objective_check, "_ask", fake)
    return asked


def comparison(a, b, verdict="agree", severity="Minor"):
    return {"what": "same students", "quote_a": a, "quote_b": b, "verdict": verdict, "severity": severity, "why": "because", "fix": "fix it"}


def pair(a, b, rating=0.9, severity="None", dimension="none"):
    return {"order": 1, "index_a": a, "index_b": b, "section_a": SECTIONS[a]["name"], "section_b": SECTIONS[b]["name"],
            "scores": {k: rating for k in ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")},
            "severity": severity, "failed_dimension": dimension, "numeric_applicable": True, "figures_in_sections": True,
            "roles": {"section_a": SECTIONS[a]["role"], "section_b": SECTIONS[b]["role"]},
            "explanation": {"severity": severity} if severity is not None else None}


def scored(flow, areas, **status):
    _, breakdown = manuscript_score(flow)
    return coverage.finalize(breakdown, flow, {"area_review": areas, **status})


def area(status="ran", agree=0, conflict=0):
    return {"status": status, "agree": agree, "conflict": conflict, "unclear": 0, "comparisons": []}


def flow_of_three(**kw):
    return [pair(0, 1, **kw), pair(1, 2, **kw), pair(2, 3, **kw)]


def test_each_area_is_asked_on_its_own_with_its_own_sections_and_principle(monkeypatch):
    asked = answers(monkeypatch, lambda p: {"comparisons": []})
    asyncio.run(coverage.review([], SECTIONS, ROLES))
    assert len(asked) == 4 and len({p.split("\n")[1] for p in asked}) == 4
    assert all("Compare by meaning" in p for p in asked)
    context = next(p for p in asked if "CONTEXT:" in p)
    assert "## Objectives" in context and "## Method" not in context


def test_a_pass_needs_two_real_quotes_from_different_sections():
    raw = {"comparisons": [comparison(METHOD, RESULT),                                  # paraphrase: participants / respondents
                           comparison(METHOD, "An invented sentence nobody wrote anywhere."),
                           comparison(METHOD, METHOD), {"verdict": "agree"}]}
    assert len(coverage.verified(raw, range(4), SECTIONS)) == 1


def test_a_conflict_is_charged_only_in_its_area_and_only_after_the_second_reading(monkeypatch):
    def reply(prompt):
        if "A first reviewer says" in prompt:
            return {"items": [{"number": 1, "genuine": True}]}
        return {"comparisons": [comparison(RESULT, CONCLUSION, "conflict", "Moderate")] if "SUPPORT:" in prompt else []}

    answers(monkeypatch, reply)
    flow = []
    report = asyncio.run(coverage.review(flow, SECTIONS, ROLES))
    assert report["claim_support"]["conflict"] == 1 and len(flow) == 1
    flow[0].update(severity=flow[0]["explanation"]["severity"], failed_dimension=flow[0]["explanation"]["failed_dimension"])   # as the pipeline does
    _, breakdown = manuscript_score(flow)
    breakdown, overall = coverage.finalize(breakdown, flow, {"area_review": report})
    assert breakdown["logical_support"]["coverage"]["state"] == "inconsistency" and breakdown["logical_support"]["score"] < 100
    assert overall == breakdown["logical_support"]["score"]                              # the other three were not verified
    assert flow[0]["explanation"]["recommendations"][0]["original_sentence"] == CONCLUSION


@pytest.mark.parametrize("second", [{"items": [{"number": 1, "genuine": False}]}, {"items": []}])
def test_a_doubted_conflict_is_dropped(monkeypatch, second):
    answers(monkeypatch, lambda p: second if "A first reviewer says" in p else
            {"comparisons": [comparison(RESULT, CONCLUSION, "conflict")]})
    flow = []
    asyncio.run(coverage.review(flow, SECTIONS, ROLES))
    assert flow == []


def test_different_study_activities_are_not_a_figure_conflict(monkeypatch):
    sections = [{"name": "Method", "role": "methodology", "text": "The needs survey was answered by 30 students."},
                {"name": "Results", "role": "results", "text": "The acceptability evaluation was answered by 40 students."}]
    asked = answers(monkeypatch, lambda p: {"items": [{"number": 1, "genuine": False}]} if "A first reviewer says" in p else
                    {"comparisons": [comparison(sections[0]["text"], sections[1]["text"], "conflict")]})
    flow = []
    asyncio.run(coverage.review(flow, sections, {"Method": "methodology", "Results": "results"}))
    assert flow == [] and all("Figures of different activities" in p for p in asked if "A first reviewer" not in p)


def test_every_area_has_a_number_and_a_quoted_pass_scores_100():
    breakdown, overall = scored(flow_of_three(), {p: area(agree=3) for p in coverage.NAMES})
    assert [breakdown[n]["coverage"]["state"] for n in NAMES] == ["checked"] * 4
    assert [breakdown[n]["score"] for n in NAMES] == [100] * 4 and overall == 100


def test_no_proof_gives_an_estimate_below_100_that_is_left_out_of_the_overall():
    areas = {p: area(agree=3) for p in coverage.NAMES}
    areas["claim_support"] = area()
    breakdown, overall = scored(flow_of_three(rating=0.99), areas)
    entry = breakdown["logical_support"]
    assert entry["coverage"]["state"] == "insufficient" and entry["coverage"]["confidence"] == "estimate"
    assert isinstance(entry["score"], (int, float)) and entry["score"] < 100 and overall == 100


@pytest.mark.parametrize("failed", ["area", "pair"])
def test_a_failed_request_never_gives_a_pass_or_an_overall_score(failed):
    flow = flow_of_three(rating=0.99, severity=None if failed == "pair" else "None", dimension=None if failed == "pair" else "none")
    areas = {p: area("failed") if failed == "area" else area(agree=3) for p in coverage.NAMES}
    breakdown, overall = scored(flow, areas)
    states = [breakdown[n]["coverage"]["state"] for n in NAMES]
    assert "incomplete" in states and all(breakdown[n]["score"] < 100 for n in NAMES if breakdown[n]["coverage"]["state"] == "incomplete")
    if failed == "area":
        assert overall is None


def test_without_a_key_nothing_is_sent_and_nothing_passes(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    asked = answers(monkeypatch, lambda p: {"comparisons": [comparison(METHOD, RESULT)]})
    report = asyncio.run(coverage.review([], SECTIONS, ROLES))
    assert asked == [] and {r["status"] for r in report.values()} == {"failed"}


def test_a_problem_counted_elsewhere_is_said_so_and_is_not_a_pass():
    areas = {p: area(agree=3) for p in coverage.NAMES}
    areas["methodology_fit"] = area(agree=2, conflict=1)
    breakdown, _ = scored(flow_of_three(), areas)
    note = breakdown["operational_alignment"]["coverage"]
    assert note["confidence"] == "estimate" and "already counted under another area" in note["note"]


def test_the_review_is_asked_for_agreements_as_well_as_conflicts():
    assert 'at least three comparisons whose verdict is "agree"' in coverage.PROMPT and "DIFFERENT headings" in coverage.PROMPT


def test_an_empty_scan_has_no_invented_number():
    breakdown, overall = scored([], {p: area("skipped") for p in coverage.NAMES})
    assert overall is None and all(breakdown[n]["score"] == "N/A" for n in NAMES)
    assert all("rated no pair" in breakdown[n]["coverage"]["note"] for n in NAMES)


def test_estimates_count_in_the_overall_only_when_that_profile_is_on(monkeypatch):
    areas = {part: area() for part in coverage.NAMES}
    areas["objectives_alignment"] = area(agree=2)
    monkeypatch.setenv("SCORING_PROFILES", "")
    left_out, overall = scored(flow_of_three(), areas)
    estimates = [entry for entry in left_out.values() if entry["coverage"]["confidence"] == "estimate"]
    assert estimates and not any(entry["coverage"].get("counted") for entry in estimates)

    monkeypatch.setenv("SCORING_PROFILES", "count_estimates_v1")
    counted, with_estimates = scored(flow_of_three(), areas)
    values = [entry["score"] for entry in counted.values() if entry["score"] != "N/A"]
    assert all(entry["coverage"]["counted"] for entry in counted.values() if entry["coverage"]["confidence"] == "estimate")
    from services import v7_scan
    assert with_estimates == v7_scan.overall_from(values) and with_estimates != overall

