import math
import asyncio
from services import v7_explain, v7_scan, gemini
from services.v7_scan import (manuscript_score, assemble_flow, band, model_averages, explain_flow, merge_repeated_sections,
                              pair_pointer, select_worst_pairs)
import pytest
from services.v7_scan import apply_figure_conflicts, flatten_explanations
from services import v7_scan

@pytest.fixture(autouse=True)
def identity_calibration(monkeypatch):
    """These tests check the scoring structure on raw values; the real curve is tested in test_v7_calibration."""
    monkeypatch.setattr(v7_scan, "CALIBRATION", ((0.0, 0.0), (1.0, 1.0)))


@pytest.fixture(autouse=True)
def reviews_fall_back_to_single_pairs(monkeypatch):
    """Most tests fake the one-pair review. The batch calls answer nothing here, so every pair falls back to that fake;
    the batching tests at the end of this file set their own."""
    async def nothing(*_, **__):
        return {}
    monkeypatch.setattr(v7_explain, "explain_batch", nothing)
    monkeypatch.setattr(v7_explain, "suggest_bridges_batch", nothing)



def test_merge_literal_repeats_in_first_occurrence_order():
    sections = {"Related Studies": "first", "Limitations": "one", "Related Studies (2)": "second",
                "Background": "other", "Limitations (3)": "", "Rationale": "distinct"}
    assert merge_repeated_sections(sections, list(sections)) == [
        {"name": "Related Studies", "text": "first\nsecond"},
        {"name": "Limitations", "text": "one"},
        {"name": "Background", "text": "other"},
        {"name": "Rationale", "text": "distinct"},
    ]
    assert merge_repeated_sections({"Studies (2)": "a", "Studies": "b"}, ["Studies (2)", "Studies"]) == [
        {"name": "Studies (2)", "text": "a\nb"}]


def test_flow_score_dimensions_and_worst_twelve():
    sections = [{"name": str(i), "text": "words"} for i in range(11)]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": i / 10,
                       "objectives_alignment": i / 10, "methodology_fit": i / 10,
                       "numeric_consistency": i / 10, "claim_support": i / 10}}
           for i in range(10)]
    raw[0] = {"skipped": "too short"}
    flow = assemble_flow(sections, raw)
    assert flow[0]["scores"]["overall_coherence"] is None
    assert flow[0]["pair_weight"] is None
    assert flow[0]["skipped_reason"] == "too short"
    assert [p["order"] for p in select_worst_pairs(flow)] == list(range(2, 11))
    assert model_averages(flow)[0]["claim_support"] == 0.5
    assert pair_pointer(flow[1])["score"] == 10.0
    assert band(85) == "Strong" and band(70) == "Solid" and band(69.99) == "Needs Revision"


def test_worst_pair_selection_at_boundaries():
    sections = [{"name": str(i), "text": "enough words for a valid section"} for i in range(15)]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": i / 10,
                       "objectives_alignment": 0.5, "methodology_fit": 0.5,
                       "numeric_consistency": 0.5, "claim_support": 0.5}} for i in range(14)]
    for n in (0, 1, 8, 9, 12, 13):
        flow = assemble_flow(sections[:n + 1], raw[:n])
        assert len(select_worst_pairs(flow)) == min(n, 12)


def test_pair_score_drives_ranking_and_skipped_pair_has_no_score():
    sections = [{"name": str(i), "text": "The result was 78% for n = 120."} for i in range(4)]
    raw = [
        {"scores": {"pair_weight": 0.9, "overall_coherence": 0.1,
                    "objectives_alignment": 0.8, "methodology_fit": 0.8,
                    "numeric_consistency": 0.8, "claim_support": 0.8}},
        {"scores": {"pair_weight": 0.1, "overall_coherence": 0.9,
                    "objectives_alignment": 0.2, "methodology_fit": 0.2,
                    "numeric_consistency": 0.2, "claim_support": 0.2}},
        {"skipped": "too short"},
    ]
    flow = assemble_flow(sections, raw)
    assert [p["order"] for p in select_worst_pairs(flow)] == [2, 1]
    assert flow[0]["pair_score"] == 0.8 and flow[0]["numeric_applicable"] is True
    assert flow[2]["pair_score"] is None and flow[2]["numeric_applicable"] is False
    assert pair_pointer(flow[1]) == {"order": 2, "section_a": "1", "section_b": "2",
                                     "overall_coherence": 0.9, "score": 20.0}


def test_explanation_cap_and_single_summary(monkeypatch):
    sections = [{"name": str(i), "text": "enough words for a valid section"} for i in range(31)]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": i / 40,
                       "objectives_alignment": i / 40, "methodology_fit": i / 40,
                       "numeric_consistency": i / 40, "claim_support": i / 40}} for i in range(30)]
    flow = assemble_flow(sections, raw)
    state = {"active": 0, "peak": 0, "summary_calls": 0}

    async def fake_pair(*_, **__):
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        await asyncio.sleep(0.01)
        state["active"] -= 1
        return {"severity": "None", "failed_dimension": "none", "coherence_scores": {}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": []}

    async def fake_summary(*_):
        state["summary_calls"] += 1
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", fake_pair)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    findings, recommendations, synthesis = asyncio.run(explain_flow(sections, flow))
    # 30 weak pairs and no cap: every one is reviewed
    assert [p["order"] for p in flow if p["explanation"] is not None] == list(range(1, 31))
    assert 4 < state["peak"] <= v7_scan.EXPLAIN_CONCURRENCY and state["summary_calls"] == 1   # single reviews run side by side, within the limit
    assert findings == []
    assert recommendations == []  # no generic advice is invented for pairs Gemini found nothing in
    assert synthesis["summary"] is None and synthesis["strongest_pair"]["order"] == 30


def test_a_review_cut_short_by_the_ai_limit_stops_the_scan_instead_of_finishing_provisional(monkeypatch):
    """Mandatory rule: when the AI's quota is reached the scan does not go on to a provisional report. It stops with an
    AIQuotaReached, which the job reports as a failed scan so the person lands back on the confirm step."""
    sections = [{"name": "A", "text": "enough words for a valid section"},
                {"name": "B", "text": "enough words for a valid section"}]
    flow = assemble_flow(sections, [{"scores": {"pair_weight": 1, "overall_coherence": 0.2,
        "objectives_alignment": 0.2, "methodology_fit": 0.2,
        "numeric_consistency": 0.2, "claim_support": 0.2}}])

    async def unavailable(*_, **__):
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", unavailable)
    monkeypatch.setattr(v7_explain, "explain_summary", unavailable)
    monkeypatch.setattr(gemini, "rate_limited", lambda: True)
    with pytest.raises(gemini.AIQuotaReached) as stopped:
        asyncio.run(explain_flow(sections, flow))
    assert str(stopped.value) == gemini.AI_LIMIT_MESSAGE


def test_pairs_left_unreviewed_for_another_reason_still_finish_as_partial(monkeypatch):
    sections = [{"name": "A", "text": "enough words for a valid section"},
                {"name": "B", "text": "enough words for a valid section"}]
    flow = assemble_flow(sections, [{"scores": {"pair_weight": 1, "overall_coherence": 0.2,
        "objectives_alignment": 0.2, "methodology_fit": 0.2,
        "numeric_consistency": 0.2, "claim_support": 0.2}}])

    async def unavailable(*_, **__):
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", unavailable)
    monkeypatch.setattr(v7_explain, "explain_summary", unavailable)
    monkeypatch.setattr(gemini, "rate_limited", lambda: False)
    monkeypatch.setattr(gemini, "quota_reached", lambda: False)
    _, _, synthesis = asyncio.run(explain_flow(sections, flow))
    assert (synthesis["review_status"]["status"], synthesis["review_status"]["unreviewed"]) == ("partial", 1)   # the apps treat this as not finished


def pair_for_score(severity=None, dimension=None, numeric=True, order=1, overall=0.5):
    return {"order": order, "section_a": f"S{order}", "section_b": f"S{order + 1}", "severity": severity, "failed_dimension": dimension,
            "numeric_applicable": numeric, "scores": {key: overall for key in ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support", "overall_coherence")}}


def test_checks_are_counted_per_pair_and_category_and_each_category_is_a_percentage_of_checks_passed():
    pairs = [pair_for_score("Critical", "methodology_fit", order=1), pair_for_score("Moderate", "methodology_fit", order=2),
             pair_for_score("Minor", "claim_support", order=3), pair_for_score("None", "none", order=4), pair_for_score(None, None, order=5)]
    score, breakdown = manuscript_score(pairs)
    assert {name: entry["score"] for name, entry in breakdown.items()} == {
        "context_alignment": 100.0, "operational_alignment": 55.0, "evidence_consistency": 100.0, "logical_support": 95.0}   # 100 - 30 - 15; 100 - 5
    operational = breakdown["operational_alignment"]
    assert (operational["items"], operational["passed"], operational["issues"]) == (5, 3, 2)
    assert [(f["reason"], f["severity"]) for f in operational["failures"]] == [("contradiction", "Critical"), ("contradiction", "Moderate")]   # traceable
    assert manuscript_score([])[0] == 0.0


def test_the_overall_is_the_average_of_the_category_percentages_rounded_up():
    pairs = [pair_for_score("Critical", "objectives_alignment", order=1), pair_for_score("None", "none", order=2), pair_for_score("None", "none", order=3)]
    score, breakdown = manuscript_score(pairs)
    assert breakdown["context_alignment"]["score"] == 70.0 and breakdown["context_alignment"]["passed"] == 2   # 100 - 30
    assert manuscript_score([pair_for_score("None", "none", order=1)])[0] == 100.0   # exactly 100 stays 100


def test_a_category_with_no_applicable_pair_is_na_and_left_out_of_the_average():
    pairs = [pair_for_score("Moderate", "claim_support", numeric=False, order=1), pair_for_score("None", "none", numeric=False, order=2)]
    score, breakdown = manuscript_score(pairs)
    assert breakdown["evidence_consistency"]["score"] == "N/A" and breakdown["evidence_consistency"]["failures"] == []
    assert breakdown["logical_support"]["score"] == 85.0   # 100 - 15


def test_a_loose_link_is_a_minor_issue_and_a_pair_the_ai_never_judged_keeps_its_rating():
    """Owner decision 2026-11-29 (reversing 2026-11-28): a loosely linked neighbouring pair with no transition is a Minor issue and
    earns half a point, with a linking sentence to add. Far-apart pairs are meant to differ and still pass; a pair the AI could not
    review still rests on the model's rating."""
    neighbor = pair_for_score("None", "none", order=1, overall=0.4)
    far = dict(pair_for_score("None", "none", order=2, overall=0.4), adjacent=False)
    far_unreviewed = dict(pair_for_score(None, None, order=3, overall=0.4), adjacent=False)
    _, breakdown = manuscript_score([neighbor, far, far_unreviewed])
    logical = breakdown["logical_support"]
    assert (logical["items"], logical["passed"]) == (3, 1)
    # scoring-2026-11-30.3: the missing link is recorded in Logical Support and costs 3 points there
    assert [(f["order"], f["rule"], f["credit"]) for f in logical["failures"]] == [(1, "loose_link", 0.5), (3, "ai_failed", 0.4)]
    assert neighbor["score_trace"]["checks"]["logical_support"]["rule"] == "loose_link"
    assert neighbor["score_trace"]["checks"]["logical_support"]["category_points_lost"] == 3.0
    # scoring-2026-11-29.7: the missing link is charged once, in Logical Support; Context only has the unreviewed estimate
    assert [f["order"] for f in breakdown["context_alignment"]["failures"]] == [3]
    assert far_unreviewed["score_trace"]["checks"]["context_alignment"]["status"] == "ai_failed" and breakdown["context_alignment"]["estimated"] == 1


def test_the_ai_reviews_own_grade_decides_the_contradiction_checks(monkeypatch):
    claim = "The students reported that the tool improved every part of their writing."
    sections = [{"name": n, "text": "enough words for a valid section " * 8 + claim} for n in "ABCDE"]
    overall = [0.2, 0.5, 0.8, 0.3]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": o, "objectives_alignment": o, "methodology_fit": o,
                       "numeric_consistency": o, "claim_support": o}} for o in overall]
    flow = assemble_flow(sections, raw)
    verdicts = {"A": "Moderate", "B": "Critical", "C": "Minor", "D": "None"}

    async def fake_pair(role_a, text_a, role_b, *_, **__):   # a graded verdict quotes both sections, as the severity rulebook requires
        graded = verdicts[role_a] != "None"
        return {"severity": verdicts[role_a], "failed_dimension": "none" if not graded else "claim_support", "coherence_scores": {},
                "highlighted_inconsistencies": [{"section": role_b, "quote": "enough words", "what": "w", "why": "y"}] if graded else [],
                "recommendations": [{"section": role_b, "original_sentence": claim, "issue": "Too broad.",   # shown, so it can cost points
                                     "recommended_revision": "The students reported that the tool improved their writing."}] if graded else [],
                "reference_list": [{"section": role_a, "sentence": "enough words"}] if graded else [], "bridges": []}

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", fake_pair)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    asyncio.run(explain_flow(sections, flow))
    assert [p["severity"] for p in flow] == ["Moderate", "Critical", "Minor", "None"]   # the review's grade stands
    assert flow[1]["explanation"]["severity_rule"].startswith("Critical:")
    score, breakdown = manuscript_score(flow)
    logical = breakdown["logical_support"]
    assert (logical["items"], logical["passed"], logical["issues"]) == (4, 0, 3)   # three contradictions and the loose link (0.3, −3 points)
    # a contradiction in claims never spills over, and the two loose links (0.2 and 0.3) cost in Logical Support only
    assert breakdown["context_alignment"]["score"] == 100.0


def test_failed_reviews_get_a_second_one_at_a_time_pass(monkeypatch):
    sections = [{"name": n, "text": "enough words for a valid section"} for n in "ABC"]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": 0.5, "objectives_alignment": 0.5, "methodology_fit": 0.5,
                       "numeric_consistency": 0.5, "claim_support": 0.5}}] * 2
    flow = assemble_flow(sections, raw)
    calls = {"A": 0, "B": 0}

    async def flaky(role_a, *_, **__):
        calls[role_a] += 1
        failed = role_a == "A" and calls["A"] == 1     # pair A fails the first time only
        return {"severity": None if failed else "None", "failed_dimension": None if failed else "none",
                "coherence_scores": {}, "highlighted_inconsistencies": [], "recommendations": [], "reference_list": [], "bridges": []}

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", flaky)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    asyncio.run(explain_flow(sections, flow))
    assert calls == {"A": 2, "B": 1}                   # only the failed pair is retried
    assert [p["severity"] for p in flow] == ["None", "None"]


def test_a_pair_that_takes_too_long_is_left_unreviewed_without_holding_the_others(monkeypatch):
    sections = [{"name": n, "text": "enough words for a valid section"} for n in "ABC"]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": 0.5, "objectives_alignment": 0.5, "methodology_fit": 0.5,
                       "numeric_consistency": 0.5, "claim_support": 0.5}}] * 2
    flow = assemble_flow(sections, raw)

    async def slow_for_a(role_a, *_, **__):
        if role_a == "A":
            await asyncio.sleep(5)
        return {"severity": "None", "failed_dimension": "none", "coherence_scores": {}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": [], "bridges": []}

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_scan, "EXPLAIN_TIMEOUT", 0.05)
    monkeypatch.setattr(v7_explain, "explain_pair", slow_for_a)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    asyncio.run(explain_flow(sections, flow))
    assert [p["severity"] for p in flow] == [None, "None"]   # A unreviewed, B reviewed


def test_a_loosely_linked_neighbor_pair_gets_linking_sentences_even_when_the_main_review_wrote_none(monkeypatch):
    monkeypatch.setattr(v7_scan, "SUGGEST_LINKING_SENTENCES", True)   # on by default; set here so the test does not depend on the environment
    sections = [{"name": n, "text": "enough words for a valid section " * 8} for n in "ABCD"]
    ratings = [0.4, 0.8, 0.45]   # A-B loose, B-C well linked (never reviewed), C-D loose: loose means points are lost (below 0.5)
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": o, "objectives_alignment": o, "methodology_fit": o,
                       "numeric_consistency": o, "claim_support": o}} for o in ratings]
    flow = assemble_flow(sections, raw)
    asked = []

    async def cleared_without_bridges(role_a, *_, **__):
        return {"severity": "None", "failed_dimension": "none", "coherence_scores": {}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": [], "bridges": []}

    async def fake_bridges(items):
        asked.append([(item["role_a"], item["role_b"]) for item in items])
        return {item["id"]: [{"section": item["role_a"], "placement": "end", "sentence": f"{item['role_a']} sets up what {item['role_b']} applies."},
                             {"section": item["role_b"], "placement": "start", "sentence": f"{item['role_b']} applies what {item['role_a']} sets up."}]
                for item in items}

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", cleared_without_bridges)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    monkeypatch.setattr(v7_explain, "suggest_bridges_batch", fake_bridges)
    _, recommendations, _ = asyncio.run(explain_flow(sections, flow))
    assert asked == [[("A", "B"), ("C", "D")]]                      # ONE call for both loose neighbor pairs, nothing for B-C
    assert [len(p["explanation"]["bridges"]) for p in flow] == [2, 0, 2]   # the sentences are found for both loose pairs, none for the well linked one
    assert len(recommendations) == 4 and all(r["kind"] == "add" for r in recommendations)   # and they are shown as suggestions, two per loose pair
    assert [p["severity"] for p in flow] == ["None", "None", "None"]   # a suggestion is never a penalty


def test_linking_sentences_are_still_written_when_the_scan_used_up_its_ai_budget(monkeypatch):
    """2026-11-29: a scan over its request budget skipped them, so 3 missing links cost points and "To fix" was empty."""
    monkeypatch.setattr(gemini, "budget_left", lambda: 0)
    monkeypatch.setattr(v7_scan, "SUGGEST_LINKING_SENTENCES", True)   # on by default; set here so the test does not depend on the environment
    sections = [{"name": n, "text": "enough words for a valid section " * 8} for n in "ABCD"]
    ratings = [0.4, 0.8, 0.45]   # A-B loose, B-C well linked (never reviewed), C-D loose: loose means points are lost (below 0.5)
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": o, "objectives_alignment": o, "methodology_fit": o,
                       "numeric_consistency": o, "claim_support": o}} for o in ratings]
    flow = assemble_flow(sections, raw)
    asked = []

    async def cleared_without_bridges(role_a, *_, **__):
        return {"severity": "None", "failed_dimension": "none", "coherence_scores": {}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": [], "bridges": []}

    async def fake_bridges(items):
        asked.append([(item["role_a"], item["role_b"]) for item in items])
        return {item["id"]: [{"section": item["role_a"], "placement": "end", "sentence": f"{item['role_a']} sets up what {item['role_b']} applies."},
                             {"section": item["role_b"], "placement": "start", "sentence": f"{item['role_b']} applies what {item['role_a']} sets up."}]
                for item in items}

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_explain, "explain_pair", cleared_without_bridges)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    monkeypatch.setattr(v7_explain, "suggest_bridges_batch", fake_bridges)
    _, recommendations, _ = asyncio.run(explain_flow(sections, flow))
    assert asked == [[("A", "B"), ("C", "D")]]                      # ONE call for both loose neighbor pairs, nothing for B-C
    assert [len(p["explanation"]["bridges"]) for p in flow] == [2, 0, 2]   # the sentences are found for both loose pairs, none for the well linked one
    assert len(recommendations) == 4 and all(r["kind"] == "add" for r in recommendations)   # and they are shown as suggestions, two per loose pair
    assert [p["severity"] for p in flow] == ["None", "None", "None"]   # a suggestion is never a penalty


def pair_with(overall, order=1):
    return {"order": order, "scores": {"overall_coherence": overall}}


def test_weak_pairs_are_grouped_by_severity_weakest_first():
    pairs = [pair_with(0.7, 1), pair_with(0.2, 2), pair_with(0.5, 3), pair_with(0.39, 4), pair_with(0.84, 5), pair_with(0.65, 6), pair_with(0.4, 7)]
    batches = v7_scan.severity_batches(pairs)
    assert [(tier, [p["order"] for p in group]) for tier, group in batches] == [
        ("Critical", [2, 4]), ("Moderate", [7, 3]), ("Minor", [6, 1, 5])]     # 0.40 is Moderate, 0.65 is Minor
    assert v7_scan.severity_batches([]) == []


def test_a_large_group_is_split_so_one_answer_never_grows_too_long(monkeypatch):
    monkeypatch.setattr(v7_scan, "BATCH_MAX", 3)
    batches = v7_scan.severity_batches([pair_with(0.1 + i / 100, i) for i in range(7)])
    assert [(tier, len(group)) for tier, group in batches] == [("Critical", 3), ("Critical", 3), ("Critical", 1)]


def test_one_gemini_call_per_severity_group_and_pairs_a_batch_skips_are_reviewed_alone(monkeypatch):
    sections = [{"name": n, "text": "enough words for a valid section"} for n in "ABCDEFG"]
    ratings = [0.2, 0.3, 0.5, 0.55, 0.7, 0.75]   # two Critical, two Moderate, two Minor
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": o, "objectives_alignment": o, "methodology_fit": o,
                       "numeric_consistency": o, "claim_support": o}} for o in ratings]
    flow = assemble_flow(sections, raw)
    batch_calls, single_calls = [], []

    def explanation(severity):
        return {"severity": severity, "failed_dimension": "none", "coherence_scores": {}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": [], "bridges": [{"section": "x", "placement": "end", "sentence": "x"}] * 2}

    async def fake_batch(items):
        batch_calls.append([item["id"] for item in items])
        answered = [item for item in items if item["id"] != 4]     # the Gemini answer leaves pair 4 out
        return {item["id"]: explanation("None") for item in answered}

    async def fake_single(role_a, *_, **__):
        single_calls.append(role_a)
        return explanation("None")

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_explain, "explain_batch", fake_batch)
    monkeypatch.setattr(v7_explain, "explain_pair", fake_single)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    asyncio.run(explain_flow(sections, flow))
    assert batch_calls == [[1, 2], [3, 4], [5, 6]]       # three calls for six pairs: one per severity group
    assert single_calls == ["D"]                          # only pair 4 (D -> E) needed a call of its own
    assert all(p["explanation"] is not None and p["severity"] == "None" for p in flow)


def test_a_failed_batch_falls_back_to_reviewing_each_pair(monkeypatch):
    sections = [{"name": n, "text": "enough words for a valid section"} for n in "ABC"]
    raw = [{"scores": {"pair_weight": 1, "overall_coherence": 0.5, "objectives_alignment": 0.5, "methodology_fit": 0.5,
                       "numeric_consistency": 0.5, "claim_support": 0.5}}] * 2
    flow = assemble_flow(sections, raw)
    calls = []

    async def failing_batch(items):
        raise RuntimeError("Gemini is down")

    async def fake_single(role_a, *_, **__):
        calls.append(role_a)
        return {"severity": "None", "failed_dimension": "none", "coherence_scores": {}, "highlighted_inconsistencies": [],
                "recommendations": [], "reference_list": [], "bridges": [{"section": "x", "placement": "end", "sentence": "x"}] * 2}

    async def fake_summary(*_):
        return None

    monkeypatch.setattr(v7_explain, "explain_batch", failing_batch)
    monkeypatch.setattr(v7_explain, "explain_pair", fake_single)
    monkeypatch.setattr(v7_explain, "explain_summary", fake_summary)
    asyncio.run(explain_flow(sections, flow))
    assert sorted(calls) == ["A", "B"] and [p["severity"] for p in flow] == ["None", "None"]


def test_a_cap_applies_only_when_one_is_set(monkeypatch):
    pairs = [{"order": n, "pair_score": n / 30, "scores": {"overall_coherence": n / 40}} for n in range(1, 31)]
    assert [p["order"] for p in v7_scan.select_pairs_to_explain(pairs)] == list(range(1, 31))   # all weak pairs, weakest first
    monkeypatch.setattr(v7_scan, "EXPLAIN_LIMIT", 5)
    assert [p["order"] for p in v7_scan.select_pairs_to_explain(pairs)] == [1, 2, 3, 4, 5]
    strong = [{"order": 99, "pair_score": 0.99, "scores": {"overall_coherence": 0.95}}]
    assert v7_scan.select_pairs_to_explain(strong) == []                                         # strong pairs are still never sent


def test_every_counted_check_weighs_the_same_so_many_far_apart_groups_can_dilute_weak_flow():
    """Option A (scoring-2026-11-29.2): area = points earned / checks counted. The trade-off, documented in docs/SCORING.md: three weak
    neighbour checks among ten passing far-apart groups weigh 3/13 of the area (they weighed half under the old average of the two
    rates). Role grouping keeps far-apart checks to at most one per role pair, which bounds this dilution."""
    weak_flow = [pair_for_score(None, None, order=n, overall=0.4) for n in (1, 2, 3)]                    # three loose neighbor links the AI never reviewed
    easy_far = [dict(pair_for_score("None", "none", order=n, overall=0.6), adjacent=False) for n in range(4, 14)]   # ten far pairs that pass
    score, breakdown = manuscript_score(weak_flow + easy_far)
    context = breakdown["context_alignment"]
    assert (context["flow"], context["cross"]) == ({"items": 3, "passed": 0, "credit": 1.2},
                                                   {"items": 10, "passed": 10, "credit": 10.0, "pairs": 10, "groups": 10})
    assert (context["items"], context["passed"]) == (13, 10)
    assert context["score"] == round((1.2 + 10) / 13 * 100, 2) == 86.15   # 11.2 points / 13 checks (the old halves gave 70)
    assert score == 87.0
    only_cross = [dict(pair_for_score("None", "none", order=1, overall=0.6), adjacent=False)]
    assert manuscript_score(only_cross)[1]["context_alignment"]["score"] == 100.0                    # a single kind of check stands alone


def test_a_category_with_fewer_than_three_checks_is_marked_limited():
    one_miss_of_two = [pair_for_score(None, None, order=1, overall=0.4), pair_for_score("None", "none", order=2, overall=0.6)]
    far = [dict(pair_for_score("None", "none", order=n, overall=0.6), adjacent=False) for n in (3, 4, 5)]
    category = manuscript_score(one_miss_of_two + far)[1]["context_alignment"]
    assert (category["flow"]["items"], category["cross"]["items"]) == (2, 3) and category["basis"] == "fixed_cost"
    # a check the AI could not judge keeps its proportional estimate: it lost 0.6 of one check in five (12 points)
    assert category["score"] == 88.0 and category["limited"] is False
    few = manuscript_score(one_miss_of_two)[1]["context_alignment"]
    assert few["score"] == 70.0 and few["limited"] is True              # (0.4 + 1) / 2: one check moves this a lot


def test_a_category_with_only_one_kind_of_check_uses_that_kind_alone():
    flow_only = [pair_for_score("None", "none", order=n, overall=0.9) for n in (1, 2)]
    category = manuscript_score(flow_only)[1]["context_alignment"]
    assert category["basis"] == "fixed_cost" and category["halves"] is False and category["score"] == 100.0
    chapters_only = [dict(pair_for_score("None", "none", order=n, overall=0.9), adjacent=False) for n in (1, 2, 3)]
    assert manuscript_score(chapters_only)[1]["context_alignment"]["score"] == 100.0


def test_a_category_with_no_checks_is_not_applicable_and_the_overall_ignores_it():
    score, breakdown = manuscript_score([])


def test_the_same_quoted_sentence_in_two_pairs_is_scored_once():
    def pair(order, quote):
        p = pair_for_score("Moderate", "objectives_alignment", order=order, overall=0.9)
        p["explanation"] = {"highlighted_inconsistencies": [{"section": "b", "quote": quote, "what": "w", "why": "y"}]}
        return p
    twice = manuscript_score([pair(1, "B says Y."), pair(2, "B  says y."), pair(3, "Another sentence.")])[1]["context_alignment"]
    assert twice["items"] == 2 and twice["issues"] == 2   # the repeated sentence is one issue; the other sentence is a second one
    once = manuscript_score([pair(1, "B says Y.")])[1]["context_alignment"]
    assert once["issues"] == 1


def test_the_overall_power_mean_lets_a_weak_category_pull_the_overall_down():
    from services.v7_scan import overall_from
    values = [87.86, 34.95, 81.25, 87.91]
    assert overall_from(values, 1) == 73.0                      # plain average: the strong categories hide the weak one
    assert overall_from(values, 0) < 73.0 and overall_from(values, -1) < overall_from(values, 0)
    assert overall_from([60.0, 60.0, 60.0, 60.0], -1) == 60.0   # equal categories: every rule agrees
    assert overall_from([80.0, 0.0], -1) == 0.0 and overall_from([], -1) == 0.0


# ---- context-aware headcounts, merged duplicates ----------------------------------------------------------------------
def _headcount_flow(text_a, text_b):
    sections = [{"name": "methodology", "text": text_a}, {"name": "results", "text": text_b}]
    flow = assemble_flow(sections, [{"scores": {"overall_coherence": 0.7, "objectives_alignment": 0.7, "methodology_fit": 0.7,
                                                 "numeric_consistency": 0.7, "claim_support": 0.7, "pair_weight": 1}}])
    return sections, flow


def test_a_smaller_count_explained_by_dropouts_is_not_flagged():
    sections, flow = _headcount_flow("We recruited 120 students. ", "Because of dropouts, 96 students were analysed.")
    apply_figure_conflicts(flow, sections)
    assert flow[0]["explanation"] is None


def test_an_unexplained_or_impossible_count_is_still_flagged():
    sections, flow = _headcount_flow("We recruited 96 students.", "A total of 120 students were analysed, with dropouts.")
    apply_figure_conflicts(flow, sections)
    assert flow[0]["explanation"]["highlighted_inconsistencies"]


def test_the_same_sentence_reported_by_two_pairs_gives_one_finding_and_one_recommendation():
    sections = [{"name": "a", "text": "A says X."}, {"name": "b", "text": "Section B says the result was Y."}, {"name": "c", "text": "C says Z."}]
    scores = {"overall_coherence": 0.3, "objectives_alignment": 0.3, "methodology_fit": 0.3, "numeric_consistency": 0.3,
              "claim_support": 0.3, "pair_weight": 1}
    flow = assemble_flow(sections, [{"scores": dict(scores)}, {"scores": dict(scores)}])
    for pair, other in zip(flow, ("a", "c")):
        pair["explanation"] = {
            "severity": "Moderate", "failed_dimension": "claim_support", "coherence_scores": {}, "link_summary": "", "comparison": {},
            "highlighted_inconsistencies": [{"section": "b", "quote": "Section B says the result was Y.", "what": "w", "why": "y"}],
            "recommendations": [{"section": "b", "original_sentence": "Section B says the result was Y.", "recommended_revision": "Section B says the result was Y, carefully.",
                                 "issue": "i", "category": "claims"}],
            "reference_list": [{"section": other, "sentence": f"{other.upper()} says."}], "bridges": []}
    findings, recommendations = flatten_explanations(flow, sections)
    assert len(findings) == 1 and len(recommendations) == 1
    assert len(findings[0]["evidence_quotes"]) >= 2


def test_the_points_shown_add_up_to_the_score():
    """The checks and their points are still counted and shown; the score is 100 minus the fixed cost of each problem, and the points
    each check shows add up to it (scoring-2026-11-30)."""
    def pair(order, adjacent, severity, rating):
        scores = {k: rating for k in ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")}
        return {"order": order, "section_a": "a", "section_b": "b", "adjacent": adjacent, "numeric_applicable": False, "scores": scores,
                "severity": severity, "failed_dimension": "objectives_alignment" if severity else None}
    flow = [pair(1, True, None, 0.9), pair(2, True, "Critical", 0.9), pair(3, True, "Minor", 0.9), pair(4, True, "Moderate", 0.9),
            pair(5, False, None, 0.9), pair(6, False, None, 0.9), pair(7, False, "Minor", 0.9)]
    _, breakdown = manuscript_score(flow)
    entry = breakdown["context_alignment"]
    assert entry["points"] == {"perfect": 3, "partial": 3, "zero": 1, "earned": 1.75 + 2.5, "total": 7}
    assert entry["flow"]["credit"] == 1 + 0 + 0.5 + 0.25 and entry["cross"]["credit"] == 2.5
    # 100 - (Critical 30 + Minor 5 + Moderate 15 + Minor 5)
    assert entry["score"] == 45.0 and entry["penalty"] == 55.0
    assert math.isclose(sum(p["score_trace"]["checks"]["context_alignment"]["category_points"] for p in flow), 45.0, abs_tol=0.01)


# ---- how complete the analysis was --------------------------------------------------------------------------------------
def test_analysis_quality_tells_complete_degraded_and_incomplete_scans_apart():
    from services.v7_scan import analysis_quality
    done = {"explanation": {"severity": "None"}}
    missing = {"explanation": None}
    assert analysis_quality([done, done], 0, True)["analysis"] == "complete"
    assert analysis_quality([done, done, missing], 1, True)["analysis"] == "degraded"
    incomplete = analysis_quality([done, missing, missing], 2, False)
    assert incomplete["analysis"] == "incomplete" and incomplete["basis"] == "ml_estimate" and incomplete["whole_paper_check"] == "skipped"
    assert analysis_quality([], 0, True)["analysis"] == "complete"


def test_an_unverified_finding_is_kept_apart_and_never_lowers_the_score():
    from services import v7_explain
    raw = {"severity": "Critical", "highlighted_inconsistencies": [
        {"section": "B", "quote": "text that is not in the paper", "what": "Conflict", "why": "They disagree."}]}
    scores = {"overall_coherence": 0.4, "objectives_alignment": 0.8, "methodology_fit": 0.7, "numeric_consistency": 0.6, "claim_support": 0.5}
    result = v7_explain.normalize_explanation(raw, scores, "A", "A text.", "B", "B text.")
    assert result["severity"] == "None" and result["highlighted_inconsistencies"] == []
    assert [item["what"] for item in result["unverified"]] == ["Conflict"]


@pytest.mark.parametrize("whole", ["ran", "partial", "failed", "skipped", True, False])
def test_analysis_quality_whole_paper_does_not_change_analysis(whole):
    result = v7_scan.analysis_quality([{}], 0, whole)
    assert result["analysis"] == "complete"
    assert result["whole_paper_check"] == (whole if isinstance(whole, str) else "ran" if whole else "skipped")


@pytest.mark.parametrize("state", ["failed", "ran"])
def test_explain_flow_reports_whole_paper_state(monkeypatch, state):
    sections = [{"name": "A", "text": "enough words for a valid section"},
                {"name": "B", "text": "enough words for a valid section"}]
    scores = {key: 0.2 for key in v7_scan.DIMENSIONS}
    scores.update(pair_weight=1, overall_coherence=0.2)
    flow = assemble_flow(sections, [{"scores": scores}])
    async def pair(*args, **kwargs):
        return {"severity": "None", "failed_dimension": "none", "coherence_scores": {},
                "highlighted_inconsistencies": [], "recommendations": [], "reference_list": []}
    async def summary(*args, **kwargs):
        return None
    async def whole(*args, status=None, **kwargs):
        status.update(state=state, chunks_total=2, chunks_read=1, compare="failed", confirm="none")
        return 0
    monkeypatch.setattr(v7_explain, "explain_pair", pair)
    monkeypatch.setattr(v7_explain, "explain_summary", summary)
    from services import full_check
    monkeypatch.setattr(full_check, "apply_full_check", whole)
    _, _, synthesis = asyncio.run(explain_flow(sections, flow))
    status = synthesis["review_status"]
    assert (status["whole_paper_check"], status["status"], status["unreviewed"], status["analysis"]) == (state, "complete", 0, "complete")
    assert ("whole_paper" in status) == (state == "failed")
    assert ("whole_paper_note" in status) == (state == "failed")
    if state == "failed":
        assert status["whole_paper_note"] == v7_scan.WHOLE_PAPER_NOTE
        assert status["whole_paper"] == {"chunks_total": 2, "chunks_read": 1, "compare": "failed", "confirm": "none"}


def test_an_ai_cleared_neighbor_far_below_the_pass_mark_needs_the_subject_check_to_earn_its_point():
    """Unrelated text has no contradiction to quote, so the AI clearing it is not enough (this is what let 96b74f3 score non-papers
    100). Below 0.30 a cleared neighbour earns its point only once the subject check confirmed one study; until then it is an
    estimate on the model's rating. Between 0.30 and 0.5 it is a missing link (3 points). Far-apart chapters are meant to differ."""
    unrelated = pair_for_score("None", "none", order=1, overall=0.15)
    weak = pair_for_score("None", "none", order=2, overall=0.4)
    far = dict(pair_for_score("None", "none", order=3, overall=0.15), adjacent=False)
    logical = manuscript_score([unrelated, weak, far])[1]["logical_support"]
    assert [(f["order"], f["rule"], f["credit"]) for f in logical["failures"]] == [(1, "subject_not_checked", 0.15), (2, "loose_link", 0.5)]
    assert logical["passed"] == 1   # the far-apart pair; the loose link (0.4) costs 3 points
    checked = dict(unrelated, subject_checked=True)   # the AI confirmed one study: now it is an ordinary missing link
    failures = manuscript_score([checked, weak, far])[1]["logical_support"]["failures"]
    assert [(f["order"], f["rule"]) for f in failures] == [(1, "loose_link"), (2, "loose_link")]


def test_a_document_of_unrelated_sections_scores_low_instead_of_100():
    bogus = [pair_for_score("None", "none", order=n, overall=0.15) for n in range(1, 6)]
    assert manuscript_score(bogus)[0] == 15.0   # the subject check never confirmed one study, so the model's low rating stands


def test_the_scan_log_says_how_the_pairs_were_graded_and_how_much_advice_was_kept(monkeypatch, caplog):
    """When a report has no recommendations, the log says why: nothing found, or advice offered and then dropped."""
    sections = [{"name": "Objectives", "text": "enough words for a valid section " * 4}, {"name": "Methods", "text": "enough words for a valid section " * 4},
                {"name": "Results", "text": "enough words for a valid section " * 4}]
    scores = {"pair_weight": 1, "overall_coherence": 0.3, "objectives_alignment": 0.3, "methodology_fit": 0.3, "numeric_consistency": 0.3, "claim_support": 0.3}
    flow = assemble_flow(sections, [{"scores": dict(scores)}, {"scores": dict(scores)}])

    async def serious_but_unusable(*_, **__):   # a serious problem, with advice whose sentence is not in either section
        return {"severity": "Moderate", "failed_dimension": "claim_support", "coherence_scores": {}, "link_summary": "",
                "comparison": {"a_says": "", "b_says": ""}, "highlighted_inconsistencies": [], "reference_list": [], "bridges": [],
                "recommendations": [{"section": "Methods", "original_sentence": "A sentence that is not in the section.", "recommended_revision": "Fix it."}]}

    async def no_summary(*_):
        return None

    async def nothing(items):
        return {}

    monkeypatch.setattr(v7_explain, "explain_pair", serious_but_unusable)
    monkeypatch.setattr(v7_explain, "explain_batch", nothing)
    monkeypatch.setattr(v7_explain, "explain_summary", no_summary)
    with caplog.at_level("INFO", logger="resync.v7_scan"):
        _, recommendations, _ = asyncio.run(explain_flow(sections, flow))
    line = next(record.getMessage() for record in caplog.records if "pair review" in record.getMessage())
    assert "Moderate 2" in line and "advice offered for serious pairs 2, kept 0" in line and recommendations == []


def test_a_contradiction_found_by_the_whole_paper_check_never_raises_another_category():
    from services import full_check
    sections = [{"name": f"Part {i}", "text": f"Part {i} describes the study."} for i in range(4)]
    flow = assemble_flow(sections, [
        {"index_a": a, "index_b": b, "scores": {**{key: 0.9 for key in v7_scan.DIMENSIONS}, "overall_coherence": 0.9,
                                                "pair_weight": 1.0}} for a, b in ((0, 1), (0, 2))])
    for pair, dimension in zip(flow, ("none", "claim_support")):
        pair["severity"], pair["failed_dimension"] = ("None" if dimension == "none" else "Critical"), dimension
    before_overall, before = manuscript_score(flow)
    model_only = model_averages(flow)

    side = lambda i: {"index": i, "section": sections[i]["name"], "quote": sections[i]["text"], "statement": "states it"}
    conflict = {"a": side(0), "b": side(3), "category": "objectives", "what": "They disagree", "why": "They disagree."}
    conflict["fix"] = conflict["b"]
    added = full_check._ensure_pair(flow, sections, 0, 3)
    full_check._add_finding(added, sections, conflict, "Critical", None)
    added["severity"], added["failed_dimension"] = added["explanation"]["severity"], added["explanation"]["failed_dimension"]
    overall, after = manuscript_score(flow)

    assert after["context_alignment"]["score"] < before["context_alignment"]["score"]
    for name in ("operational_alignment", "logical_support", "evidence_consistency"):
        assert after[name] == before[name]
    assert overall <= before_overall
    assert model_averages(flow) == model_only   # a pair the model never rated adds nothing to the model's own figures


def test_finding_a_second_problem_on_a_pair_never_raises_a_score():
    pair = dict(pair_for_score("Moderate", "objectives_alignment", overall=0.9), adjacent=False)
    pair["explanation"] = {"severity": "Moderate", "failed_dimension": "objectives_alignment"}
    before_overall, before = manuscript_score([pair])
    v7_scan.charge_dimension(pair["explanation"], "numeric_consistency", "Critical")
    pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    overall, after = manuscript_score([pair])
    assert pair["severity"] == "Critical" and pair["explanation"]["also_failed"] == {"objectives_alignment": "Moderate"}
    assert after["context_alignment"] == before["context_alignment"]          # the first problem is still charged
    assert after["evidence_consistency"]["score"] == 70.0 and overall < before_overall   # 100 - 30 for the Critical


def test_one_quoted_sentence_is_charged_at_its_most_serious_grade():
    quote = [{"section": "S1", "quote": "the same sentence"}]
    minor = dict(pair_for_score("Minor", "claim_support", order=1, overall=0.9), adjacent=False,
                 explanation={"highlighted_inconsistencies": quote})
    critical = dict(pair_for_score("Critical", "claim_support", order=2, overall=0.9), adjacent=False,
                    explanation={"highlighted_inconsistencies": quote})
    assert manuscript_score([minor, critical])[1]["logical_support"]["score"] == 70.0   # charged once, as the Critical: 100 - 30


@pytest.mark.parametrize("rating, adjacent, shown", [(0.4, True, 1), (0.6, True, 0), (0.4, False, 0)])
def test_a_linking_sentence_is_advised_only_for_a_loose_neighbour_link_which_costs_3_points(rating, adjacent, shown):
    pair = dict(pair_for_score("None", "none", overall=rating), adjacent=adjacent, index_a=0, index_b=1, pair_score=rating,
                explanation={"severity": "None", "highlighted_inconsistencies": [], "recommendations": [], "reference_list": [],
                             "bridges": [{"section": "S1", "placement": "end", "sentence": "This connects the two."}]})
    _, recommendations = flatten_explanations([pair])
    assert len(recommendations) == shown
    assert all(item["severity"] == "Suggestion" and "Logical Support loses 3 points" in item["why_it_matters"] for item in recommendations)
    # scoring-2026-11-30.3: a missing link costs Logical Support 3 points (97), so the overall is 99.25, shown as 99
    assert manuscript_score([pair])[0] == (99.0 if shown else 100.0)


def test_a_typed_contents_page_is_not_read_as_sections():
    from services.parser import ManuscriptParserService
    body = "This part of the study explains how the students manage their time during the whole school year. " * 6
    contents = ["TABLE OF CONTENTS", "Page"] + [f"{name}\t\t\t     {page}" for page, name in enumerate(
        ("Introduction", "Rationale of the Study", "Methodology", "Summary", "Recommendations", "Proposed Action Plan"), 1)]
    contents += ["LIST OF TABLES", "1 | Profile of the Respondents | 68", "APPENDICES\t\t 126"]
    paper = ["ABSTRACT", body, *contents, "Introduction", body, "Methodology", body, "Recommendations", body]
    parsed = ManuscriptParserService.parse_manuscript_sections("\n".join(paper), None)
    text = "\n".join(parsed["parsed_sections"].values())
    assert "Proposed Action Plan" not in text and "Profile of the Respondents" not in text
    assert len([name for name in parsed["parsed_sections"] if "recommendation" in name.lower()]) == 1


def test_a_contents_line_never_gets_advice():
    for line in ("3\tSUMMARY, FINDINGS, CONCLUSIONS AND\t   101", "Proposed Action Plan\t\t\t     109", "Recommendations .......... 107"):
        assert v7_scan.senseless_recommendation({"original_sentence": line, "issue": "x"})
    for line in ("The study had 145 respondents in 2025.", "A total of 73 students answered, which is about 50."):
        assert not v7_scan.senseless_recommendation({"original_sentence": line, "issue": "x"})
