"""Two scans of one paper must show the AI the same words (2026-12-19).

The local model's ratings are part of what the AI is shown and of the key its saved verdict is stored under. A rating that differs
between two runs only in its last digits (another container, another batch) used to change the prompt, so a saved verdict was missed
and the AI could judge the pair differently: the same paper, two scores. Ratings are rounded to 4 places once, where they enter."""
import json

from services import v7_explain, v7_scan

SECTIONS = [{"name": "intro", "text": "Aim one is stated here. " * 12}, {"name": "results", "text": "Result one is reported here. " * 12}]


def flow_with(noise):
    scores = {"overall_coherence": 0.6234567 + noise, "objectives_alignment": 0.7123456 + noise, "methodology_fit": 0.8000001 + noise,
              "numeric_consistency": 0.9111111 + noise, "claim_support": 0.5222222 + noise, "pair_weight": 0.4333333 + noise}
    return v7_scan.assemble_flow(SECTIONS, [{"index_a": 0, "index_b": 1, "scores": scores, "culprits_a": [], "culprits_b": []}])


def test_ratings_that_differ_in_their_last_digits_give_the_same_flow_the_same_prompt_text_and_the_same_key():
    first, second = flow_with(0.0), flow_with(3e-9)
    assert first[0]["scores"] == second[0]["scores"]
    assert json.dumps(v7_explain.coherence_scores(first[0]["scores"])) == json.dumps(v7_explain.coherence_scores(second[0]["scores"]))
    key = lambda pair: v7_explain.pair_cache_key("introduction", SECTIONS[0]["text"], "results", SECTIONS[1]["text"], pair["scores"], False)
    assert key(first[0]) == key(second[0])


def test_the_rounding_keeps_the_saved_verdict_key_that_was_already_stored():
    pair = flow_with(0.0)[0]
    raw = {"overall_coherence": 0.6234567, "objectives_alignment": 0.7123456, "methodology_fit": 0.8000001,
           "numeric_consistency": 0.9111111, "claim_support": 0.5222222, "pair_weight": 0.4333333}
    key = lambda scores: v7_explain.pair_cache_key("introduction", SECTIONS[0]["text"], "results", SECTIONS[1]["text"], scores, False)
    assert key(pair["scores"]) == key(raw)      # a verdict saved before this change is still found


def test_the_report_says_how_many_answers_were_asked_fresh_and_how_many_were_reused():
    from services import gemini
    counts = gemini.answer_counts()
    assert set(counts) == {"asked", "reused"} and all(isinstance(value, int) for value in counts.values())
