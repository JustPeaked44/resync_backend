"""The four-area category rulebook: what Gemini is asked, how its answer is checked, and which card is charged. No request is sent."""
import asyncio
import json

import pytest

from services import full_check, v7_explain, v7_scan
from services.parser import ManuscriptParserService

A = "The study aims to determine reading speed. All 40 pupils will be observed in class."
B = "Only an online form was used. The 55 pupils answered it. The method clearly raises grades everywhere."
SCORES = {"overall_coherence": 0.4, "objectives_alignment": 0.6, "methodology_fit": 0.5, "numeric_consistency": 0.7,
          "claim_support": 0.55, "numeric_applicable": True, "pair_score": 0.55}
RULEBOOK_KEYS = {"context_alignment": "objectives_alignment", "methodology_fit": "methodology_fit",
                 "numeric_consistency": "numeric_consistency", "claim_support": "claim_support"}
CARDS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")


def answer(dimension, quote="The 55 pupils answered it.", category="claims", severity="Moderate"):
    return {"severity": severity, "failed_dimension": dimension, "link_summary": "x", "comparison": {"a_says": "a", "b_says": "b"},
            "highlighted_inconsistencies": [{"section": "results", "quote": quote, "what": "w", "why": "y"}],
            "recommendations": [{"section": "results", "original_sentence": quote, "issue": "i",
                                 "recommended_revision": "A corrected sentence.", "category": category}],
            "reference_list": [], "bridges": []}


def normalize(raw, scores=SCORES):
    return v7_explain.normalize_explanation(raw, scores, "objectives", A, "results", B, False)


def area_source(raw, scores=SCORES):
    result = normalize(raw, scores)
    return v7_explain.choose_area(raw, result["severity"], result["highlighted_inconsistencies"], result["recommendations"], scores)[1]


@pytest.mark.parametrize("asked, stored", RULEBOOK_KEYS.items())
def test_each_category_charges_only_its_own_card_and_colours_the_finding_the_same(asked, stored):
    result = normalize(answer(asked, category="claims"))   # the advice named a different area: the charged one wins
    assert result["failed_dimension"] == stored and area_source(answer(asked)) == "ai"
    assert [v7_explain.CATEGORY_SCORES[r["category"]] for r in result["recommendations"]] == [stored]
    pair = {"severity": "Moderate", "failed_dimension": stored, "explanation": result, "scores": SCORES, "numeric_applicable": True}
    assert [key for key in CARDS if v7_scan._check(pair, key)[1] == "contradiction"] == [stored]


@pytest.mark.parametrize("spelled, stored", [("Context Alignment", "objectives_alignment"), ("objectives_alignment", "objectives_alignment"),
                                             ("Operational Alignment", "methodology_fit"), ("evidence-consistency", "numeric_consistency"),
                                             ("Logical Support", "claim_support")])
def test_card_names_and_stored_keys_are_read_as_the_same_area(spelled, stored):
    assert normalize(answer(spelled))["failed_dimension"] == stored


@pytest.mark.parametrize("bad", ["", None, "style", "methodology_fit, claim_support", ["claim_support"]])
def test_an_unusable_area_is_never_moved_to_another_card_in_silence(bad, monkeypatch):
    from_advice = normalize(answer(bad, category="methodology"))
    assert from_advice["failed_dimension"] == "methodology_fit" and area_source(answer(bad, category="methodology")) == "ai_recommendation"
    raw = answer(bad, category=bad)
    nothing = normalize(raw)
    assert area_source(raw) == "model_fallback" and nothing["failed_dimension"] in CARDS
    asked = []

    async def generate(prompt, max_tokens=None):
        asked.append(prompt)
        return {"failed_dimension": "context_alignment"}

    monkeypatch.setattr(v7_explain, "_generate", generate)
    settled = asyncio.run(v7_explain._settle_category(nothing, raw, SCORES))
    assert settled["failed_dimension"] == "objectives_alignment" and len(asked) == 1
    assert [r["category"] for r in settled["recommendations"]] == ["objectives"] and "55 pupils" in asked[0]


def test_numbers_apply_only_when_there_are_figures_to_compare():
    no_figures = dict(SCORES, numeric_applicable=False)
    quoted = normalize(answer("numeric_consistency"), no_figures)   # the quoted line holds a figure
    assert quoted["failed_dimension"] == "numeric_consistency"
    words = normalize(answer("numeric_consistency", quote="Only an online form was used."), no_figures)
    assert words["failed_dimension"] != "numeric_consistency"
    assert area_source(answer("numeric_consistency", quote="Only an online form was used."), no_figures) != "ai"


def test_a_clean_pair_has_no_category():
    result = normalize({"severity": "None", "failed_dimension": "claim_support"})
    assert result["failed_dimension"] == "none"


def test_every_review_prompt_carries_the_same_rulebook_whatever_the_sections_are_called():
    must = "You MUST select exactly ONE of the four permitted categories"
    for prompt in (v7_explain.PAIR_PROMPT, v7_explain.BATCH_PROMPT, full_check.CROSS_PROMPT, v7_explain.CATEGORY_PROMPT):
        text = prompt.replace("{rules}", v7_explain.STRICT_RULES)
        assert v7_explain.CATEGORY_RULES in text and must in text and '"objectives_alignment"' not in text
    assert all(f'"{key}"' in v7_explain.CATEGORY_RULES for key in RULEBOOK_KEYS)
    assert "{max}" in full_check.CROSS_PROMPT and full_check.CROSS_PROMPT.format(max=3, ledger="x")


# ---- with and without a department template ------------------------------------------------------------------------------------

PAPER = ("CHAPTER I\nObjectives of the Study\nThe study aims to determine reading speed. All 40 pupils will be observed in class.\n\n"
         "CHAPTER IV\nResults and Discussion\nOnly an online form was used. The 55 pupils answered it. The method raises grades.\n")


@pytest.mark.parametrize("template", [None, ["Objectives of the Study", "Results and Discussion"]])
@pytest.mark.parametrize("asked, stored", RULEBOOK_KEYS.items())
def test_the_same_inconsistency_gets_the_same_category_with_and_without_a_template(template, asked, stored, monkeypatch):
    """Gemini is replaced by a fixed answer: this shows the app's handling does not depend on the template, not what Gemini decides."""
    sections = ManuscriptParserService.parse_for_scan(PAPER, template)["parsed_sections"]
    names = [name for name in sections]
    first = next(n for n in names if "40 pupils" in sections[n])
    second = next(n for n in names if "55 pupils" in sections[n])
    prompts = []

    async def generate(prompt, max_tokens=None):
        prompts.append(prompt)
        raw = answer(asked)
        raw["highlighted_inconsistencies"][0]["section"] = raw["recommendations"][0]["section"] = second
        return raw

    monkeypatch.setattr(v7_explain, "_generate", generate)
    result = asyncio.run(v7_explain.explain_pair(first, sections[first], second, sections[second], SCORES, [], [], False))
    assert result["failed_dimension"] == stored and v7_explain.CATEGORY_RULES in prompts[0] and len(prompts) == 1


def test_a_paper_with_readable_headings_is_split_the_same_way_with_or_without_a_template():
    """So the pairs Gemini is sent, and the whole prompt, are the same."""
    template = ["Objectives of the Study", "Results and Discussion"]
    assert (ManuscriptParserService.parse_for_scan(PAPER, template)["parsed_sections"]
            == ManuscriptParserService.parse_for_scan(PAPER, None)["parsed_sections"])
