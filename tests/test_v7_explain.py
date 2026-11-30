import asyncio
import json
import pytest
from services import v7_explain
from services.v7_scan import assemble_flow, flatten_explanations

@pytest.fixture(autouse=True)
def no_retry_pause(monkeypatch):
    monkeypatch.setattr(v7_explain, "EXPLAIN_RETRY_PAUSE", 0)


SCORES = {"overall_coherence": 0.4, "objectives_alignment": 0.8, "methodology_fit": 0.7,
          "numeric_consistency": 0.6, "claim_support": 0.5}


def test_normalize_verifies_quotes_and_preserves_model_scores():
    raw = {"coherence_scores": {"overall": 0.99},
           "highlighted_inconsistencies": [
               {"section": "A", "quote": "A  curly 'quote'.", "what": "gap", "why": "reason"},
               {"section": "B", "quote": "fabricated", "what": "gap", "why": "reason"}],
           "recommendations": [{"section": "B", "original_sentence": "fabricated", "recommended_revision": "Revise B."}],
           "reference_list": [{"section": "A", "sentence": "A  curly 'quote'."},
                              {"section": "B", "sentence": "fabricated"}]}
    result = v7_explain.normalize_explanation(raw, SCORES, "A", 'A curly ‘quote’.', "B", "B text.")
    assert set(result) == {"severity", "failed_dimension", "coherence_scores", "link_summary", "comparison", "highlighted_inconsistencies", "recommendations", "reference_list", "bridges", "unverified"}
    assert result["coherence_scores"]["overall"] == 0.4
    # strict traceability: the finding whose quote is not in the manuscript is rejected
    assert len(result["highlighted_inconsistencies"]) == 1
    assert result["highlighted_inconsistencies"][0]["quote"] == 'A curly ‘quote’.'
    assert result["recommendations"] == []
    assert result["reference_list"] == [{"section": "A", "sentence": 'A curly ‘quote’.'}]


def test_normalized_quote_returns_exact_source_span_for_highlight():
    source = 'A curly ‘quote’ appears in this section.'
    result = v7_explain.normalize_explanation(
        {"recommendations": [{"section": "A", "original_sentence": "A  curly 'quote'",
                              "recommended_revision": "Revise the connection."}]},
        SCORES, "A", source, "B", "B text.")
    assert result["recommendations"][0]["original_sentence"] == "A curly ‘quote’"
    assert result["recommendations"][0]["original_sentence"] in source


def test_fake_gemini_pair_and_summary(monkeypatch):
    prompts = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            value = {"summary": "## **B correlates partly with A.**"} if "Summarize" in prompts[-1] else {
                "coherence_scores": {"overall": 1.0}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": []}
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(value)}]}}]}

    async def fake(payload):
        prompts.append(payload["contents"][0]["parts"][0]["text"])
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    result = asyncio.run(v7_explain.explain_pair("A", "A text.", "B", "B text.", SCORES, [], []))
    summary = asyncio.run(v7_explain.explain_summary([], []))
    assert result["coherence_scores"]["overall"] == 0.4
    assert summary == "B correlates partly with A."
    assert all(rule in prompt for rule in ("Do not assume or mention research type", "Do not demand specific structural changes",
                                      "Do not use outside knowledge", "Only assess whether Section B logically correlates",
                                      "Never change model scores") for prompt in prompts)
    assert all("never mention the model, pytorch, or how scores are produced" in prompt.lower() and
               "whole-number percentage (e.g. 80%)" in prompt for prompt in prompts)
    assert "recommended_revision, category" in prompts[0]
    assert all(f"{index}." in prompts[0] for index in range(1, 6))


def test_summary_failure_returns_null(monkeypatch):
    async def fail(_):
        raise RuntimeError("quota exhausted")

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fail)
    assert asyncio.run(v7_explain.explain_summary([], [])) is None


@pytest.mark.parametrize("gemini_category,numeric_applicable,expected", [
    ("Methodology", False, "methodology"),
    ("claim_support", False, "claims"),
    ("claim", False, "claims"),
    ("numbers", False, "numeric"),
    ("numeric_consistency", False, "numeric"),
    ("objectives_alignment", False, "objectives"),
    ("methodology_fit", False, "methodology"),
    (None, False, "claims"),
    ("unrelated", False, "claims"),
    ("unrelated", True, "numeric"),
])
def test_fake_gemini_recommendation_category(monkeypatch, gemini_category, numeric_applicable, expected):
    scores = dict(SCORES, numeric_applicable=numeric_applicable, claim_support=0.2,
                  numeric_consistency=0.1)
    raw = {"recommendations": [{"section": "A", "original_sentence": "A text.",
                                "recommended_revision": "A text, linked to B.",
                                "category": gemini_category}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(raw)}]}}]}

    async def fake(_):
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    result = asyncio.run(v7_explain.explain_pair("A", "A text.", "B", "B text.", scores, [], []))
    assert result["recommendations"][0]["category"] == expected


def test_empty_gemini_answer_is_severity_none_without_generic_advice(monkeypatch):
    async def fake(_):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    scores = dict(SCORES, numeric_applicable=False, numeric_consistency=0.01, methodology_fit=0.1)
    result = asyncio.run(v7_explain.explain_pair("A", "A text.", "B", "B text.", scores,
                                                 [{"sentence": "A text."}], []))
    assert result["severity"] == "None" and result["recommendations"] == []  # culprit hints alone invent no advice


@pytest.mark.parametrize("raw,issues,recommendations,references", [
    ({"highlighted_inconsistencies": [{"section": "Section B (B)", "quote": "fabricated",
                                    "what": "Contradiction", "why": "A and B disagree."}],
      "recommendations": [{"section": "Section B (B)", "original_sentence": "fabricated",
                           "recommended_revision": "Align the statement with A."}],
      "reference_list": [{"section": "Section A (A)", "sentence": "Group A says the scores improved a lot."}]}, 0, 0, 0),   # strict: nothing quotable, so no issue
    ({"highlighted_inconsistencies": [{"section": "B", "quote": "B says no effect.",
                                    "what": "No major inconsistencies found.", "why": "placeholder"}],
      "recommendations": [{"section": "B", "original_sentence": "B says no effect.",
                           "recommended_revision": "No major inconsistencies found."}]}, 0, 0, 0),
    ({"highlighted_inconsistencies": [{"section": "unknown", "quote": "fabricated",
                                    "what": "gap", "why": "reason"},
                                   {"section": "B", "quote": "B says no effect.", "what": "gap"}],
      "recommendations": [{"section": "unknown", "recommended_revision": "Revise."},
                          {"section": "B", "recommended_revision": ""}],
      "reference_list": [{"section": "B", "sentence": "fabricated"}]}, 0, 0, 0),
])
def test_fake_gemini_rejects_issues_it_cannot_quote_from_the_paper(monkeypatch, raw, issues, recommendations, references):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(raw)}]}}]}

    async def fake(_):
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    result = asyncio.run(v7_explain.explain_pair("A", "Group A says the scores improved a lot.", "B", "B says no effect.", SCORES, [], []))
    assert len(result["highlighted_inconsistencies"]) == issues
    assert len(result["recommendations"]) == recommendations
    assert len(result["reference_list"]) == references
    if issues:
        assert result["highlighted_inconsistencies"][0]["quote"] is None
        flow = assemble_flow([{"name": "A", "text": "Group A says the scores improved a lot."},
                              {"name": "B", "text": "B says no effect."}], [{"scores": dict(SCORES, pair_weight=1)}])
        flow[0]["explanation"] = result
        findings, revisions = flatten_explanations(flow)
        assert len(findings) == 1
        assert revisions == []  # no generic advice is invented when Gemini gave none
        assert findings[0]["evidence_verified"] is True
        assert findings[0]["evidence_quotes"] == [{"section": "A", "text": "Group A says the scores improved a lot."}]


def test_an_issue_with_a_fabricated_quote_is_dropped_and_a_verified_quote_is_kept():
    base = {"highlighted_inconsistencies": [{"section": "B", "quote": "fabricated", "what": "Contradiction", "why": "A and B disagree."}]}
    dropped = v7_explain.normalize_explanation(dict(base, severity="Critical"), SCORES, "A", "Group A says the scores improved a lot.", "B", "B says no effect.")
    assert dropped["severity"] == "None" and dropped["highlighted_inconsistencies"] == []   # strict: no quotable contradiction
    real = {"severity": "Critical", "highlighted_inconsistencies": [{"section": "B", "quote": "B says no effect.", "what": "Contradiction", "why": "A and B disagree."}]}
    kept = v7_explain.normalize_explanation(real, SCORES, "A", "Group A says the scores improved a lot.", "B", "B says no effect.")
    assert kept["severity"] == "Critical" and kept["highlighted_inconsistencies"][0]["quote"] == "B says no effect."
    flow = assemble_flow([{"name": "A", "text": "Group A says the scores improved a lot."}, {"name": "B", "text": "B says no effect."}], [{"scores": dict(SCORES, pair_weight=1)}])
    flow[0]["explanation"] = kept
    findings, _ = flatten_explanations(flow)
    assert findings[0]["explanation_what"] == "Contradiction" and findings[0]["evidence_verified"] is True


def test_recommendation_sentence_must_be_in_its_own_pair(monkeypatch):
    raw = {"recommendations": [
        {"section": "A", "original_sentence": "Only in a different section.",
         "recommended_revision": "Wrong pair."},
        {"section": "A", "original_sentence": "Group A says the scores improved a lot.",
         "recommended_revision": "A says improvement, consistent with B."},
        {"section": "A", "original_sentence": "Time Frame:\n2 Weeks\nand produce a package.",
         "recommended_revision": "Rewrite the table as a sentence."},
        {"section": "B", "original_sentence": "B says no effect.",
         "recommended_revision": "B says no effect, despite A."}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(raw)}]}}]}

    async def fake(_):
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    result = asyncio.run(v7_explain.explain_pair(
        "A", "Group A says the scores improved a lot.\nTime Frame:\n2 Weeks\nand produce a package.",
        "B", "B says no effect.", SCORES, [], []))
    assert [r["original_sentence"] for r in result["recommendations"]] == [
        "Group A says the scores improved a lot.", "B says no effect."]


def test_user_facing_gemini_strings_are_plain_text(monkeypatch):
    raw = {"highlighted_inconsistencies": [{
        "section": "A", "quote": "**`Group A says the scores improved a lot.`**",
        "what": "## **`claim_support`** — unsupported link",
        "why": "- **Because** the arguments differ."}],
        "recommendations": [{"section": "B", "original_sentence": "**B says no effect.**",
                             "recommended_revision": "1. **B** says no effect, despite A."}],
        "reference_list": [{"section": "A", "sentence": "Group A says the scores improved a lot."}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(raw)}]}}]}

    async def fake(_):
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    result = asyncio.run(v7_explain.explain_pair(
        "A", "Group A says the scores improved a lot.", "B", "B says no effect.", SCORES, [], []))
    assert result["highlighted_inconsistencies"][0]["what"] == "claim_support — unsupported link"
    assert result["highlighted_inconsistencies"][0]["quote"] == "Group A says the scores improved a lot."
    assert result["highlighted_inconsistencies"][0]["why"] == "Because the arguments differ."
    assert result["recommendations"][0]["recommended_revision"] == "B says no effect, despite A."
    assert result["recommendations"][0]["original_sentence"] == "B says no effect."
    assert result["reference_list"][0]["sentence"] == "Group A says the scores improved a lot."
    assert v7_explain.plain_text("# **`AI-text note`**") == "AI-text note"
    assert v7_explain.plain_text("● **A listed recommendation.**") == "A listed recommendation."


def test_one_fake_gemini_call_returns_only_verified_recommendations(monkeypatch):
    calls = []
    raw = {"highlighted_inconsistencies": [
        {"section": "B", "quote": "B says no effect.", "what": "Conflict", "why": "A reports improvement."},
        {"section": "A", "quote": "not in A", "what": "Unsupported", "why": "No source."}],
        "recommendations": [
            {"section": "A", "original_sentence": "Group A says the scores improved a lot.", "recommended_revision": "A reports improvement relative to B."},
            {"section": "A", "original_sentence": "not in A", "recommended_revision": "Invented."}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(raw)}]}}]}

    async def fake(payload):
        calls.append(payload)
        return Response()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    result = asyncio.run(v7_explain.explain_pair(
        "A", "Group A says the scores improved a lot. A has another culprit.", "B", "B says no effect.", SCORES,
        [{"sentence": "Group A says the scores improved a lot."}, {"sentence": "A has another culprit."}],
        [{"sentence": "not in B"}]))
    assert len(calls) == 1
    assert "STRICT TRIAGE RULES" in calls[0]["contents"][0]["parts"][0]["text"]
    assert result["severity"] == "Moderate"
    assert [(r["section"], r["original_sentence"]) for r in result["recommendations"]] == [("A", "Group A says the scores improved a lot.")]
    assert [i["quote"] for i in result["highlighted_inconsistencies"]] == ["B says no effect."]   # the invented quote is rejected
    sections = [{"name": "A", "text": "Group A says the scores improved a lot. A has another culprit."},
                {"name": "B", "text": "B says no effect."}]
    flow = assemble_flow(sections, [{"scores": dict(SCORES, pair_weight=1)}])
    flow[0]["explanation"] = result
    _, recommendations = flatten_explanations(flow, sections)
    assert [r["id"] for r in recommendations] == ["r-1-1"]
    assert all(r["original_sentence"] in next(s["text"] for s in sections
                                              if s["name"] == r["target_section_name"]) for r in recommendations)


def test_shared_section_passage_has_one_highlight_recommendation():
    sections = [{"name": "A", "text": "A sentence."}, {"name": "B", "text": "The shared sentence says the scores rose."},
                {"name": "C", "text": "C sentence."}]
    flow = assemble_flow(sections, [{"scores": dict(SCORES, pair_weight=1)}] * 2)
    explanation = {"severity": "Moderate", "highlighted_inconsistencies": [], "reference_list": [],
                   "recommendations": [{"section": "B", "original_sentence": "The shared sentence says the scores rose.", "issue": "It repeats a claim the other section contradicts.",
                                        "recommended_revision": "Revised shared sentence."}]}
    flow[0]["explanation"] = explanation
    flow[1]["explanation"] = explanation
    _, recommendations = flatten_explanations(flow, sections)
    assert [(r["id"], r["section"], r["original_sentence"]) for r in recommendations] == [
        ("r-1-1", "B", "The shared sentence says the scores rose.")]


def test_bridges_are_validated_capped_and_listed_first():
    low = dict(SCORES, overall_coherence=0.5)
    raw = {"severity": "Moderate", "highlighted_inconsistencies": [{"section": "A", "quote": "A text here.", "what": "w", "why": "y"}], "bridges": [
        {"section": "Section B (B)", "placement": "start", "sentence": "Section A sets the goal that B tests."},
        {"section": "A", "placement": "end", "sentence": "B tests this goal with a pre-test."},
        {"section": "A", "placement": "middle", "sentence": "Invalid placement."},
        {"section": "Z", "placement": "end", "sentence": "Unknown section."},
        {"section": "A", "placement": "start", "sentence": "Over the two-bridge cap."}]}
    result = v7_explain.normalize_explanation(raw, low, "A", "A text here.", "B", "B text here.")
    assert [b["placement"] for b in result["bridges"]] == ["start", "end"]
    assert result["bridges"][0]["sentence"] == 'The "A" section sets the goal that B tests.'
    flow = assemble_flow([{"name": "A", "text": "A text here." + " more words" * 20}, {"name": "B", "text": "B text here." + " more words" * 20}],
                         [{"scores": dict(low, overall_coherence=0.45, claim_support=0.45, pair_weight=1)}])   # loosely linked as a whole: a missing link
    flow[0]["explanation"] = result
    _, recommendations = flatten_explanations(flow)
    assert [r["kind"] for r in recommendations] == ["add", "add"]   # linking sentences are shown again as suggestions (d0d15a9 of Nov 18 had stopped that)
    far = v7_explain.normalize_explanation(raw, low, "A", "A text here.", "B", "B text here.", adjacent=False)
    assert far["severity"] == "Moderate" and far["bridges"] == []        # a linking sentence only fits neighboring sections
    # severity "None" (no real issue) clears findings and advice, whatever else the model returned. A loosely linked
    # neighbor pair still keeps its linking sentences as a soft suggestion; a well linked one keeps nothing.
    loose = v7_explain.normalize_explanation(dict(raw, severity="None"), low, "A", "t", "B", "t")
    assert loose["severity"] == "None" and loose["highlighted_inconsistencies"] == [] and loose["recommendations"] == []
    assert [b["placement"] for b in loose["bridges"]] == ["start", "end"]
    tight = v7_explain.normalize_explanation(dict(raw, severity="None"), dict(SCORES, overall_coherence=0.8), "A", "t", "B", "t")
    assert tight["severity"] == "None" and tight["bridges"] == []
    not_neighbors = v7_explain.normalize_explanation(dict(raw, severity="None"), low, "A", "t", "B", "t", adjacent=False)
    assert not_neighbors["bridges"] == []


def test_a_transient_gemini_failure_is_retried_and_exhausted_retries_leave_severity_unknown(monkeypatch):
    calls = {"n": 0}

    class Ok:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"severity": "None"})}]}}]}

    async def flaky(_):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("503")
        return Ok()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", flaky)
    recovered = asyncio.run(v7_explain.explain_pair("A", "A text.", "B", "B text.", SCORES, [], []))
    assert calls["n"] == 2 and recovered["severity"] == "None"

    async def always_down(_):
        raise RuntimeError("503")

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", always_down)
    failed = asyncio.run(v7_explain.explain_pair("A", "A text.", "B", "B text.", SCORES, [], []))
    assert failed["severity"] is None and failed["failed_dimension"] is None


def test_no_op_edits_and_meta_bridges_are_dropped_and_the_ais_own_area_is_charged():
    scores = dict(SCORES, overall_coherence=0.5, objectives_alignment=0.6, methodology_fit=0.3,
                  numeric_consistency=0.1, claim_support=0.5, numeric_applicable=False)
    raw = {"severity": "Moderate", "failed_dimension": "claim_support",   # the AI names the area of the problem it quoted
           "recommendations": [
               {"section": "A", "original_sentence": "Same sentence here.", "issue": "i", "recommended_revision": "Same  sentence   here."},
               {"section": "A", "original_sentence": "Another one.", "issue": "i", "recommended_revision": "A better one."}],
           "bridges": [{"section": "A", "placement": "end", "sentence": "Building on this, X holds."},
                       {"section": "B", "placement": "start", "sentence": "As the next section shows, Y."},
                       {"section": "B", "placement": "start", "sentence": "The tables store the data entered on the screens."}]}
    result = v7_explain.normalize_explanation(raw, scores, "A", "Same sentence here. Another one.", "B", "B text.")
    assert [r["original_sentence"] for r in result["recommendations"]] == ["Another one."]
    assert [b["sentence"] for b in result["bridges"]] == ["The tables store the data entered on the screens."]
    # 2026-11-30: the AI's own area is kept (before, the model's weakest area, methodology here, was charged)
    assert result["failed_dimension"] == "claim_support"
    # without a valid area from the AI, the model's weakest applicable one is the fallback (numeric does not apply here)
    assert v7_explain.normalize_explanation(dict(raw, failed_dimension="numeric_consistency"), scores, "A", "Same sentence here. Another one.",
                                            "B", "B text.")["failed_dimension"] == "methodology_fit"
    assert v7_explain.normalize_explanation(dict(raw, severity="None"), scores, "A", "t", "B", "t")["failed_dimension"] == "none"


def test_gemini_reads_whole_sections_and_the_middle_of_a_very_long_one(monkeypatch):
    prompts = []

    class Ok:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"severity": "None"})}]}}]}

    async def fake(payload):
        prompts.append(payload["contents"][0]["parts"][0]["text"])
        return Ok()

    monkeypatch.setattr(v7_explain.gemini, "post_gemini_with_retry", fake)
    # a normal section is read whole, including a problem in its middle (2026-11-29: it used to be only the end of A / start of B)
    whole_a = "START_OF_A " + "filler words go here. " * 150 + "MIDDLE_OF_A " + "filler words go here. " * 150 + "END_OF_A"
    whole_b = "START_OF_B " + "other filler words. " * 150 + "MIDDLE_OF_B " + "other filler words. " * 150 + "END_OF_B"
    asyncio.run(v7_explain.explain_pair("A", whole_a, "B", whole_b, SCORES, [], []))
    assert all(mark in prompts[0] for mark in ("START_OF_A", "MIDDLE_OF_A", "END_OF_A", "START_OF_B", "MIDDLE_OF_B", "END_OF_B"))
    # a very long section keeps its start, its middle and its end
    long_a = "START_OF_A " + "filler words go here. " * 600 + "MIDDLE_OF_A " + "filler words go here. " * 600 + "END_OF_A"
    asyncio.run(v7_explain.explain_pair("A", long_a, "B", whole_b, SCORES, [], []))
    assert all(mark in prompts[1] for mark in ("START_OF_A", "MIDDLE_OF_A", "END_OF_A"))
    assert "part of the section left out" in prompts[1]


def test_truncate_tail_keeps_the_end_on_a_whole_word():
    from services.gemini import truncate_tail
    text = " ".join(f"word{i}" for i in range(2000))
    cut = truncate_tail(text, 100)
    assert cut.startswith("[...] word") and cut.endswith("word1999") and len(cut) <= 110
    assert truncate_tail("short text", 100) == "short text"


def batch_item(order, role_a, text_a, role_b, text_b, overall=0.3):
    scores = dict(SCORES, overall_coherence=overall)
    return {"id": order, "role_a": role_a, "text_a": text_a, "role_b": role_b, "text_b": text_b, "scores": scores,
            "culprits_a": [], "culprits_b": [], "adjacent": True}


def test_a_batch_is_one_request_and_each_answer_is_read_by_its_pair_number(monkeypatch):
    prompts = []

    async def fake_generate(prompt, max_tokens=None):
        prompts.append((prompt, max_tokens))
        return {"pairs": [
            {"pair_id": 7, "severity": "None", "link_summary": "They connect.", "highlighted_inconsistencies": [], "recommendations": []},
            {"pair_id": "9", "severity": "Moderate", "link_summary": "Goal and method differ.",
             "highlighted_inconsistencies": [{"section": "C", "quote": "C text here.", "what": "The goal changes.", "why": "The reader cannot follow."}],
             "recommendations": []},
            {"pair_id": 99, "severity": "Critical"},                   # not one of the pairs asked about: ignored
        ]}

    monkeypatch.setattr(v7_explain, "_generate", fake_generate)
    items = [batch_item(7, "A", "A text here.", "B", "B text here."), batch_item(9, "C", "C text here.", "D", "D text here.")]
    answers = asyncio.run(v7_explain.explain_batch(items))
    assert len(prompts) == 1 and prompts[0][1] == v7_explain.BATCH_MAX_OUTPUT_TOKENS      # ONE call for both pairs
    prompt = prompts[0][0]
    assert "=== PAIR 7 ===" in prompt and "=== PAIR 9 ===" in prompt and "A text here." in prompt and "D text here." in prompt
    assert "{count}" not in prompt and "{pairs}" not in prompt and "{rules}" not in prompt   # every placeholder was filled
    assert set(answers) == {7, 9}
    assert answers[7]["severity"] == "None" and answers[9]["severity"] == "Moderate"
    assert answers[9]["highlighted_inconsistencies"][0]["quote"] == "C text here."       # still verified against the section text


def test_a_batch_leaves_out_pairs_the_answer_does_not_cover_and_returns_nothing_for_a_broken_answer(monkeypatch):
    async def partial(prompt, max_tokens=None):
        return {"pairs": [{"pair_id": 1, "severity": "None"}]}

    async def broken(prompt, max_tokens=None):
        return {"summary": "no pairs here"}

    async def instant(_):
        return None

    items = [batch_item(1, "A", "A text.", "B", "B text."), batch_item(2, "C", "C text.", "D", "D text.")]
    monkeypatch.setattr(v7_explain.asyncio, "sleep", instant)
    monkeypatch.setattr(v7_explain, "_generate", partial)
    assert set(asyncio.run(v7_explain.explain_batch(items))) == {1}                     # pair 2 is left for the caller
    monkeypatch.setattr(v7_explain, "_generate", broken)
    assert asyncio.run(v7_explain.explain_batch(items)) == {}                            # every attempt failed: the caller reviews each pair
    assert asyncio.run(v7_explain.explain_batch([])) == {}


def test_a_bridge_batch_returns_two_sentences_per_pair_and_drops_bad_ones(monkeypatch):
    prompts = []

    async def fake_generate(prompt, max_tokens=None):
        prompts.append(prompt)
        return {"pairs": [{"pair_id": 1, "bridges": ["The tables hold the data entered on the screens.", "The screens fill the tables described before."]},
                          {"pair_id": 2, "bridges": ["Building on this, X holds.", "Fine sentence."]},        # meta phrase: dropped
                          {"pair_id": 3, "bridges": ["Only one sentence."]}]}                               # not two: dropped

    monkeypatch.setattr(v7_explain, "_generate", fake_generate)
    items = [{"id": n, "role_a": f"A{n}", "text_a": "a text", "role_b": f"B{n}", "text_b": "b text"} for n in (1, 2, 3)]
    found = asyncio.run(v7_explain.suggest_bridges_batch(items))
    assert len(prompts) == 1 and set(found) == {1}
    assert [(b["section"], b["placement"]) for b in found[1]] == [("A1", "end"), ("B1", "start")]


ADDED = "These pedagogical principles and localized writing challenges establish the theoretical foundation for evaluating academic writing software."


def test_a_suggested_sentence_the_student_already_added_is_never_suggested_again():
    scores = dict(SCORES, overall_coherence=0.4)
    related_literature = "Writing challenges are common among local student researchers. " + ADDED
    related_studies = "Existing software platforms address various aspects of writing quality. Turnitin checks similarity."
    raw = {"severity": "None", "bridges": [
        {"section": "A", "placement": "end", "sentence": ADDED},                                   # exactly what is already the last sentence
        {"section": "B", "placement": "start", "sentence": "Existing software platforms address several aspects of writing quality."}]}   # nearly the first sentence
    result = v7_explain.normalize_explanation(raw, scores, "A", related_literature, "B", related_studies)
    assert result["bridges"] == []                                                                   # both are already in the paper
    fresh = dict(raw, bridges=[{"section": "A", "placement": "end", "sentence": "Localized challenges shape how software must judge structure."},
                               {"section": "B", "placement": "start", "sentence": "Each platform below is read against those challenges."}])
    assert len(v7_explain.normalize_explanation(fresh, scores, "A", related_literature, "B", related_studies)["bridges"]) == 2   # new sentences are kept


def test_already_there_compares_the_edge_of_the_section_and_ignores_case_and_spacing():
    text = "First sentence of the section here.\n\nA middle sentence about other things entirely. The last   SENTENCE of the section here."
    assert v7_explain.already_there("the last sentence of the section here", text, "end")
    assert v7_explain.already_there("First sentence of the section here!", text, "start")           # nearly the same
    assert v7_explain.already_there("A middle sentence about other things entirely.", text, "end")  # anywhere in the section counts
    assert not v7_explain.already_there("An unrelated new sentence links the two parts together.", text, "end")
    assert v7_explain.already_there("", text, "end")                                                  # an empty suggestion is never useful


def test_a_bridge_batch_drops_sentences_that_are_already_in_the_paper(monkeypatch):
    async def fake_generate(prompt, max_tokens=None):
        return {"pairs": [{"pair_id": 1, "bridges": [ADDED, "Existing platforms are compared against these foundations."]},
                          {"pair_id": 2, "bridges": ["A brand new linking sentence about the method.", "Another brand new linking sentence about results."]}]}

    async def instant(_):
        return None

    monkeypatch.setattr(v7_explain, "_generate", fake_generate)
    monkeypatch.setattr(v7_explain.asyncio, "sleep", instant)
    items = [{"id": 1, "role_a": "A", "text_a": f"Intro here. {ADDED}", "role_b": "B", "text_b": "Start of B."},
             {"id": 2, "role_a": "C", "text_a": "Text of C here.", "role_b": "D", "text_b": "Text of D here."}]
    assert set(asyncio.run(v7_explain.suggest_bridges_batch(items))) == {2}                          # pair 1 repeated the sentence the student added


def test_malformed_gemini_answers_leave_pairs_unreviewed_instead_of_crashing(monkeypatch):
    async def not_a_dict(*_, **__):
        return ["not", "an", "object"]

    monkeypatch.setattr(v7_explain, "_generate", not_a_dict)
    monkeypatch.setattr(v7_explain, "EXPLAIN_RETRY_PAUSE", 0)
    batch = asyncio.run(v7_explain.explain_batch([{"id": 1, "role_a": "A", "text_a": "A text.", "role_b": "B", "text_b": "B text.",
                                                   "scores": SCORES, "culprits_a": [], "culprits_b": [], "adjacent": True}]))
    assert batch == {}   # no pair is answered, so the caller reviews it one by one or leaves it unreviewed
    single = asyncio.run(v7_explain.explain_pair("A", "A text.", "B", "B text.", SCORES, [], []))
    assert single["severity"] is None and single["failed_dimension"] is None   # unknown: neither cleared nor penalized


def test_a_quote_with_small_slips_stands_with_the_papers_own_words():
    """2026-11-30: a finding was dropped when the AI's quote differed from the paper by a word or a comma."""
    text = "The study used a descriptive correlational design with 292 nursing students from one college. Data were analyzed."
    near = v7_explain.closest_sentence("The study used a descriptive-correlational design with 292 nursing students from a college", text)
    assert near == "The study used a descriptive correlational design with 292 nursing students from one college."
    assert v7_explain.closest_sentence("The study used an experimental design with 40 pupils in two schools", text) is None
    assert v7_explain.closest_sentence("Data were", text) is None   # too short to stand for a sentence
