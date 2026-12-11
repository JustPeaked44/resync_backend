"""Profile evidence_v1 (OFF by default): screen steps, objective answers, API failures and saved answers. The texts are invented."""
import asyncio

import httpx
import pytest

from services import evidence, full_check, gemini, objective_check, v7_explain, v7_scan
from services.verdict_cache import VerdictCache
from tests.test_gemini_rate import clock, ok_response, script_sends  # noqa: F401  (clock is a fixture)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1")


STEPS = "\n".join(f"{n}. Tap the button to open the result screen {n}." for n in range(1, 8))
ROADMAP = ("The project roadmap for June to October covers requirements, design, testing and deployment of the system in five phases, "
           "each with its own deliverable and review date agreed with the adviser.")
PHASES = "\n".join(f"{n}. Phase {n}: the team completes the planned deliverable." for n in range(1, 5))


# ---------------------------------------------------------------- mixed content
def test_only_the_screen_steps_are_removed_from_a_mixed_section():
    text = f"Guided Tour\nHow to use it\n{STEPS}\n{ROADMAP}\n{PHASES}"
    kept = evidence.strip_walkthrough(text)
    assert ROADMAP in kept and "Phase 3" in kept and "Tap the button" not in kept and "How to use it" not in kept


def test_a_screen_named_section_with_a_roadmap_is_compared_as_methodology():
    sections = [{"name": "Finding Sheet", "text": f"Finding Sheet\n{STEPS}\n{ROADMAP}"}, {"name": "Guide", "text": f"Guide\n{STEPS}"},
                {"name": "Results", "text": "Most users rated the system as useful."}]
    kept, roles = evidence.review_sections(sections, {"Finding Sheet": "results", "Guide": "body", "Results": "results"})
    assert [s["name"] for s in kept] == ["Finding Sheet", "Results"]
    assert roles["Finding Sheet"] == "methodology" and roles["Results"] == "results"
    assert ROADMAP in kept[0]["text"] and "Tap" not in kept[0]["text"] and "Tap" in sections[0]["text"]


def test_a_research_procedure_is_not_a_screen_walkthrough():
    text = "Procedure\n1. The researchers asked permission from the dean.\n2. The respondents answered the form.\n3. The data were tallied."
    assert evidence.strip_walkthrough(text) == text


# ---------------------------------------------------------------- objectives
GATHER = "to gather data on the common coherence problems that students encounter;"
BUILD = "to develop an application that compares manuscript sections;"
PILOT = "The pilot survey of 33 students found that objectives often do not match the methodology."
BUILT = "The application compares manuscript sections with a language model."
EVALUATION = "The system evaluation of 21 respondents gave a mean of 4.45."
CLOSING = "The application was rated useful by its users."
PAPER = [{"name": "Objectives", "text": f"1. {GATHER}\n2. {BUILD}"}, {"name": "Methodology", "text": f"{PILOT} {BUILT}"},
         {"name": "Findings", "text": EVALUATION}, {"name": "Conclusion", "text": CLOSING}]
ROLES = {"Objectives": "objectives", "Methodology": "methodology", "Findings": "results", "Conclusion": "conclusion"}


def part(answered, quote=""):
    return {"answered": answered, "quote": quote}


def first_answer(findings="no", conclusion="no"):
    return {"objectives": [
        {"number": 1, "methods": part("yes", PILOT), "findings": part(findings), "conclusion": part(conclusion)},
        {"number": 2, "methods": part("yes", BUILT), "findings": part("no"), "conclusion": part("yes", CLOSING)}]}


def answers(monkeypatch, *replies):
    queue = list(replies)

    async def generate(prompt, max_tokens=None):
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(v7_explain, "_generate", generate)
    monkeypatch.setattr("services.verdict_cache._memory", type(__import__("services.verdict_cache").verdict_cache._memory)())
    return queue


def judge():
    return asyncio.run(objective_check.judge(PAPER, ROLES))


def test_a_data_gathering_objective_reported_only_in_the_methodology_is_found(on, monkeypatch):
    answers(monkeypatch, first_answer(), {"items": [{"number": 1, "addressed": False}, {"number": 2, "addressed": False}]})
    out = judge()
    assert out["status"] == "ran"
    [finding] = out["findings"]          # the build objective is described and concluded, so it is not reported
    assert finding["objective"]["quote"].endswith(GATHER) and finding["missing"] == ["findings", "conclusion"]
    assert finding["in_methods"] and finding["severity"] == "Minor" and finding["reference"]["sentence"] == PILOT


@pytest.mark.parametrize("second", [{"items": [{"number": 1, "addressed": True}, {"number": 2, "addressed": True}]}, {"items": []}])
def test_a_gap_the_second_reading_does_not_confirm_is_dropped(on, monkeypatch, second):
    answers(monkeypatch, first_answer(), second)
    assert judge() == {"status": "ran", "findings": []}


@pytest.mark.parametrize("replies", [[RuntimeError("503")], [{}], [first_answer(), RuntimeError("503")]])
def test_a_failed_objective_check_is_reported_as_failed_not_as_clean(on, monkeypatch, replies):
    answers(monkeypatch, *replies)
    assert judge() == {"status": "failed", "findings": []}


def test_an_unsure_answer_is_never_charged(on, monkeypatch):
    answers(monkeypatch, first_answer("unsure", "unsure"))
    assert judge() == {"status": "ran", "findings": []}


def test_the_gap_is_recorded_once_on_context_alignment(on, monkeypatch):
    answers(monkeypatch, first_answer(), {"items": [{"number": 1, "addressed": False}, {"number": 2, "addressed": False}]})
    flow = [{"order": 1, "section_a": "Objectives", "section_b": "Findings", "index_a": 0, "index_b": 2, "explanation": None,
             "scores": {"overall_coherence": 0.9}}]
    assert asyncio.run(objective_check.apply(flow, PAPER, ROLES)) == "ran"
    out = flow[0]["explanation"]
    assert out["failed_dimension"] == "objectives_alignment" and out["severity"] == "Minor"
    assert out["highlighted_inconsistencies"][0]["quote"].endswith(GATHER) and len(out["recommendations"]) == 1


# ---------------------------------------------------------------- API errors
UNAVAILABLE = '{"error":{"status":"UNAVAILABLE","message":"high demand"}}'


def test_an_unavailable_answer_is_retried_with_growing_pauses_then_given_back(on, monkeypatch, clock):
    script_sends(monkeypatch, clock, [httpx.Response(503, text=UNAVAILABLE)] * gemini.SERVER_ATTEMPTS)
    response = asyncio.run(gemini.post_gemini_with_retry({}))
    assert response.status_code == 503 and clock.waits == [2.0, 4.0, 8.0]


def test_an_unavailable_answer_can_recover(on, monkeypatch, clock):
    script_sends(monkeypatch, clock, [httpx.Response(500, text="boom"), ok_response()])
    assert asyncio.run(gemini.post_gemini_with_retry({})).status_code == 200


def test_a_pair_nobody_reviewed_earns_neither_a_pass_nor_a_failure(on):
    pair = {"scores": {"objectives_alignment": 0.99, "overall_coherence": 0.99}, "severity": None, "explanation": None,
            "figures_in_sections": False, "numeric_applicable": False}
    report = v7_scan.scoring_summary([], {}, {"unreviewed": 0, "reused_pair_answers": 3, "reused_whole_paper_answers": 2,
                                              "objective_check": "failed"})
    text = " ".join(report["limitations"])
    assert "3 pair answers were reused" in text and "2 saved answers" in text and "could not finish" in text
    assert pair["severity"] is None


def test_saved_whole_paper_answers_are_counted(on, monkeypatch):
    async def get_many(keys):
        return {key: {"severity": "None", "facts": []} for key in keys}

    monkeypatch.setattr(VerdictCache, "get_many", get_many)
    run = {"failed": set(), "chunks_total": 1, "chunks_failed": 0, "compared": False}
    token = full_check._run.set(run)
    try:
        assert asyncio.run(full_check._extract("Results", "Some text.")) == []
    finally:
        full_check._run.reset(token)
    assert full_check._outcome(run, [])["reused"] == 1


# ---------------------------------------------------------------- the instructions
def test_the_instructions_ask_for_real_problems_without_forcing_one(on):
    prompt = evidence.neutral(v7_explain.STRICT_RULES)
    assert "never perfectly aligned" not in prompt and "small problems" in prompt
    assert "Never report" not in evidence.REVIEW_NOTE and "none that they do not" in evidence.REVIEW_NOTE
    token = v7_explain.SECTION_ROLES.set({"Method": "methodology", "Results": "results"})
    try:
        note = v7_explain._focus_note("Method", "Results", False)
    finally:
        v7_explain.SECTION_ROLES.reset(token)
    assert "check only" not in note and "is still reported" in note


def test_the_shared_instructions_are_unchanged_when_the_profile_is_off(monkeypatch):
    monkeypatch.delenv("SCORING_PROFILES", raising=False)
    assert evidence.neutral(v7_explain.STRICT_RULES) == v7_explain.STRICT_RULES


# ---------------------------------------------------------------- the summary says no more than the reviews did
FLOW = [{"order": 1, "section_a": "Objectives", "section_b": "Methodology", "pair_score": 0.18, "scores": {"overall_coherence": 0.18}}]


def test_with_no_finding_the_summary_is_fixed_and_claims_no_mismatch(on, monkeypatch):
    async def generate(prompt, max_tokens=None):
        raise AssertionError("no request is needed")

    monkeypatch.setattr(v7_explain, "_generate", generate)
    summary = asyncio.run(v7_explain.explain_summary(FLOW, []))
    assert "did not confirm any inconsistency in the 1 section pair" in summary and "mismatch" not in summary


def test_a_summary_with_findings_is_not_given_the_model_scores(on, monkeypatch):
    async def generate(prompt, max_tokens=None):
        assert "0.18" not in prompt and "pair_score" not in prompt
        return {"summary": "One finding."}

    monkeypatch.setattr(v7_explain, "_generate", generate)
    finding = {"explanation_what": "x", "coherence_score": 0.18}
    assert asyncio.run(v7_explain.explain_summary(FLOW, [finding])) == "One finding."


# ---------------------------------------------------------------- a contradiction between two parts with no listed pairing
SPEC = "The researchers chose Android version 8.0 and above for the target users."
MANUAL = "The device must run Android 7.0 or later."


def whole_paper_pair(reference):
    return {"order": 1, "section_a": "Network design", "section_b": "User manual", "found_by_full_check": True, "explanation": {
        "severity": "Moderate", "failed_dimension": "numeric_consistency", "recommendations": [],
        "highlighted_inconsistencies": [{"section": "Network design", "quote": SPEC, "why": "Two minimum versions."}],
        "reference_list": [{"section": "User manual", "sentence": reference}] if reference else []}}


@pytest.mark.parametrize("reference, severity", [(MANUAL, "Moderate"), (None, "None"), ("An invented sentence.", "None")])
def test_a_contradiction_quoted_from_both_parts_stands_on_any_pair(on, reference, severity):
    sections = [{"name": "Network design", "text": SPEC}, {"name": "User manual", "text": MANUAL}]
    pair = whole_paper_pair(reference)
    evidence.hold_unjustified([pair], sections, {"Network design": "methodology", "User manual": "methodology"})
    assert pair["explanation"]["severity"] == severity
