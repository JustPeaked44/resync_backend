"""Profile evidence_v1 (OFF by default). The texts are invented."""
import asyncio

import pytest

from services import evidence, pairing, v7_scan
from tests.test_applicability_profile import one_pair

WALKTHROUGH = "Finding Sheet\n" + "\n".join(f"{n}. Tap the button to open screen {n}." for n in range(1, 7))
OBJECTIVES = "\n".join(f"{n}. To determine factor {n} of reading speed." for n in range(1, 7))


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1")


def section(name, role, text):
    return {"name": name, "role": role, "text": text}


def reviewed(a, b, quote, reference=None, why="The two parts disagree.", grade="Moderate", dimension="methodology_fit", **extra):
    return dict({"order": 1, "section_a": a, "section_b": b, "explanation": {
        "severity": grade, "failed_dimension": dimension,
        "highlighted_inconsistencies": [{"section": a, "quote": quote, "what": "x", "why": why}],
        "recommendations": [{"section": a, "original_sentence": quote, "issue": why, "recommended_revision": "x"}],
        "reference_list": [{"section": b, "sentence": reference}] if reference else []}}, **extra)


def screen(pair, sections):
    asyncio.run(evidence.screen_review(pair, sections, {s["name"]: s["role"] for s in sections}))
    return pair["explanation"]


PLAN = "The team will conduct weekly interviews with twelve teachers."
RESULT = "Scores from the reading test rose in every class."
SECTIONS = [section("Method", "methodology", PLAN), section("Results", "results", RESULT)]


def test_a_supported_disagreement_is_kept_and_a_one_sided_one_is_held():
    assert screen(reviewed("Method", "Results", PLAN, RESULT), SECTIONS)["severity"] == "Moderate"
    held = screen(reviewed("Method", "Results", PLAN), SECTIONS)
    assert held["severity"] == "None" and held["recommendations"] == [] == held["highlighted_inconsistencies"]


@pytest.mark.parametrize("answer, kept", [({"found": False}, True), ({"found": True}, False), ({}, False), (RuntimeError(), False)])
def test_missing_promised_content_is_charged_only_when_confirmed(monkeypatch, answer, kept):
    from services import v7_explain

    async def generate(prompt, max_tokens=None):
        assert RESULT in prompt and PLAN in prompt
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(v7_explain, "_generate", generate)
    pair = reviewed("Method", "Results", PLAN, why="The results never report the interviews.", grade="Critical")
    out = screen(pair, SECTIONS)
    assert out["severity"] == ("Moderate" if kept else "None")


def test_absence_abstains_without_a_promise_a_target_section_or_when_the_words_are_there(monkeypatch):
    from services import v7_explain

    async def generate(prompt, max_tokens=None):
        raise AssertionError("no request should be made")

    monkeypatch.setattr(v7_explain, "_generate", generate)
    roles = {"Method": "methodology", "Results": "results"}
    check = lambda sentence, role, sections: asyncio.run(evidence.confirmed_absent(sentence, role, sections, roles))
    assert not check("The room was painted blue.", "methodology", SECTIONS)          # not a promise
    assert not check(PLAN, "results", SECTIONS)                                       # not a part that promises
    assert not check(PLAN, "methodology", [SECTIONS[0]])                              # nowhere to look
    there = section("Results", "results", "Weekly interviews with the twelve teachers were conducted by the team.")
    assert not check(PLAN, "methodology", [SECTIONS[0], there])


def test_pilot_and_evaluation_counts_are_not_one_quantity():
    pilot = "The pilot survey involved 33 respondents."
    assert evidence.different_counts(pilot, "A total of 21 respondents evaluated the system.")
    assert evidence.different_counts("The study had 20 teachers.", "In all, 35 students answered.")
    assert not evidence.different_counts("The study had 120 respondents.", "In all, 150 participants answered.")
    sections = [section("Method", "methodology", pilot), section("Results", "results", "A total of 21 respondents evaluated the system.")]
    out = screen(reviewed("Method", "Results", pilot, sections[1]["text"], dimension="numeric_consistency"), sections)
    assert out["severity"] == "None"


@pytest.mark.parametrize("line", ["Figure 4 presents the use case diagram of the system.", "Table 2. Data dictionary",
                                  "name | VARCHAR(100) | The name of the user", "Tap \"Got it\" to close the sheet and keep reading."])
def test_a_caption_table_row_or_screen_step_carries_no_finding(line):
    sections = [section("Method", "methodology", line), section("Results", "results", RESULT)]
    assert screen(reviewed("Method", "Results", line, RESULT), sections)["severity"] == "None"


def test_provisional_pairs_are_not_compared_charged_or_advised(on):
    assert len(evidence.PROVISIONAL) == 5
    for roles, entry in evidence.PROVISIONAL.items():
        assert entry["purpose"] and "ICMJE" in entry["guideline"] and not evidence.justified(*roles)
    sections = [section("Abstract", "abstract", "The aim is reading speed."), section("Intro", "introduction", "Speed matters."),
                section("Conclusion", "conclusion", "Speed rose."), section("Method", "methodology", "A survey was used.")]
    roles = {s["name"]: s["role"] for s in sections}
    kept = {(sections[i]["name"], sections[j]["name"]) for i, j in pairing.rule_pairs(sections, roles)}
    assert kept == {("Conclusion", "Method")}
    added = reviewed("Intro", "Conclusion", "Speed matters.", "Speed rose.")   # for example a pair the user added
    evidence.hold_unjustified([added], sections, roles)
    assert added["explanation"]["severity"] == "None" and added["explanation"]["recommendations"] == []
    assert v7_scan.flatten_explanations is not None


def test_walkthroughs_are_not_compared_and_default_pairing_is_unchanged(on, monkeypatch):
    assert evidence.is_walkthrough(WALKTHROUGH) and not evidence.is_walkthrough(OBJECTIVES)
    sections = [section("Aims", "objectives", OBJECTIVES), section("Design", "methodology", "A survey was used."),
                section("Finding sheet", "results", WALKTHROUGH), section("Findings", "results", "Speed rose.")]
    roles = {s["name"]: s["role"] for s in sections}
    assert len(pairing.rule_pairs(sections, roles)) == 3
    monkeypatch.delenv("SCORING_PROFILES")
    assert len(pairing.rule_pairs(sections, roles)) == 6


def numbered(order, grade, roles=("results", "conclusion")):
    return dict(one_pair(*roles, "claim_support" if grade != "None" else "none", grade, weak="claim_support"), order=order)


def logical(flow):
    return v7_scan.manuscript_score(flow)[1]["logical_support"]


def test_cost_follows_severity_and_never_exceeds_a_third_of_an_area(on):
    assert [logical([numbered(1, g)])["score"] for g in ("Minor", "Moderate", "Critical")] == [83, 75, 67]
    three = [numbered(1, "Critical", ("results", "conclusion")), numbered(2, "None", ("results", "discussion")),
             numbered(3, "None", ("discussion", "conclusion"))]
    assert logical(three)["score"] == 67                                       # from three checks up nothing changes


def test_one_problem_seen_from_both_ends_is_counted_once(on):
    quotes = ("The sample was 40 pupils.", "Fifty pupils were tested.")

    def pair(order, first, second):
        out = numbered(order, "Moderate", (("results", "conclusion"), ("results", "discussion"))[order - 1])
        out["explanation"] = {"severity": "Moderate", "highlighted_inconsistencies": [{"section": "a", "quote": first}],
                              "reference_list": [{"section": "b", "sentence": second}]}
        return out

    flow = [pair(1, *quotes), pair(2, *quotes[::-1])]
    assert v7_scan.same_evidence_orders(flow) == {2}
    assert logical(flow)["items"] == 1


def test_only_provisional_pairs_left_are_compared_but_count_nothing(on):
    sections = [section("Abstract", "abstract", "The aim is reading speed."), section("Aims", "objectives", "To measure reading speed.")]
    roles = {s["name"]: s["role"] for s in sections}
    assert pairing.rule_pairs(sections, roles) == [(0, 1)]                     # not refused
    flow = [numbered(1, "Critical", ("abstract", "objectives"))]
    score, breakdown = v7_scan.manuscript_score(flow)
    assert all(entry["score"] == "N/A" for entry in breakdown.values())        # neither a pass nor a deduction
    assert {c["rule"] for c in flow[0]["score_trace"]["checks"].values()} == {"provisional_pair"}
    assert "provisional_pair" in v7_scan.check_rules_for_report()


def test_a_left_out_pair_says_why(on):
    sections = [section("Abstract", "abstract", "x"), section("Results", "results", "y"), section("Intro", "introduction", "z")]
    assert "held for review" in evidence.why_not_compared(*sections[:2], "abstract", "results")
    assert "No source" in evidence.why_not_compared(sections[2], sections[1], "introduction", "results")
    assert "screen steps" in evidence.why_not_compared(section("W", "results", WALKTHROUGH), sections[2], "results", "introduction")
