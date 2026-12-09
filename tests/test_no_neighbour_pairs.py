"""Owner decision 2026-12-09: only cross-section pairs are compared. Two sections that merely follow each other are not rated, kept,
reviewed, scored or recommended on; a role pair that sits next to another one is still a cross-section pair (the roles choose it)."""
import asyncio

import pytest

import main
from services import pairing, v7_scan
from services.v7_scan import assemble_flow, manuscript_score, select_pairs_to_explain

BODY = "This study explains why practice matters for learners. It follows them over one semester in two schools. "
NAMES = ["abstract", "introduction", "literature", "methodology", "results", "discussion", "conclusion"]
SECTIONS = [{"name": n, "text": BODY * 3, "role": n} for n in NAMES]
ROLES = {n: n for n in NAMES}
SCORES = {"pair_weight": 1, "overall_coherence": 0.5, "objectives_alignment": 0.5, "methodology_fit": 0.5,
          "numeric_consistency": 0.5, "claim_support": 0.5}


def rated_flow(monkeypatch):
    def fake_analyze(items):   # rates the one pair the API asks about
        return {"pairs": [{"index_a": 0, "index_b": 1, "scores": dict(SCORES)}]}

    monkeypatch.setattr(main.ml_client, "analyze_v7", fake_analyze)
    # the deployed worker still returns every pair of neighbouring sections
    worker = [{"index_a": i, "index_b": i + 1, "adjacent": True, "scores": dict(SCORES)} for i in range(len(SECTIONS) - 1)]
    choices = pairing.resolve_overrides(None, SECTIONS)
    pairs = asyncio.run(main._apply_pair_overrides(worker, SECTIONS, choices, ROLES))
    return assemble_flow(SECTIONS, pairs), choices


def is_role_pair(pair):
    return frozenset((NAMES[pair["index_a"]], NAMES[pair["index_b"]])) in pairing.CROSS_ROLE_PAIRS


def test_the_flow_holds_only_cross_section_pairs(monkeypatch):
    flow, _ = rated_flow(monkeypatch)
    assert flow and all(is_role_pair(p) for p in flow)
    # introduction/literature, literature/methodology and results/discussion follow each other but are not role pairs
    assert not {(1, 2), (2, 3), (4, 5)} & {(p["index_a"], p["index_b"]) for p in flow}
    # discussion/conclusion and results/conclusion... sit next to or far from each other: chosen by roles, so kept
    assert (5, 6) in {(p["index_a"], p["index_b"]) for p in flow}
    assert all(p["adjacent"] is False for p in flow)


def test_scores_come_from_cross_checks_only(monkeypatch):
    flow, _ = rated_flow(monkeypatch)
    score, breakdown = manuscript_score(flow)
    for entry in breakdown.values():
        assert "flow" not in entry and "flow_score" not in entry
    kinds = {c["kind"] for p in flow for c in p["score_trace"]["checks"].values()}
    rules = {c["rule"] for p in flow for c in p["score_trace"]["checks"].values()}
    assert kinds == {"cross"} and not {"loose_link", "subject_not_checked"} & rules
    assert not {"loose_link", "subject_not_checked"} & set(v7_scan.CHECK_RULES)
    assert v7_scan.SCORING_VERSION == "scoring-2026-12-09" and pairing.RULES_VERSION == "pairing-2026-12-09"


def test_a_weakly_linked_pair_next_to_another_costs_nothing_unless_the_review_quotes_a_problem():
    # two sections rated 0.1 that the review cleared: the old neighbour rule charged a weak link, a cross pair is judged by the review
    pair = {"order": 1, "index_a": 0, "index_b": 1, "adjacent": False, "section_a": "a", "section_b": "b", "severity": "None",
            "failed_dimension": "none", "numeric_applicable": False, "scores": {k: 0.1 for k in SCORES if k != "pair_weight"},
            "explanation": {"severity": "None"}}
    score, breakdown = manuscript_score([pair])
    assert score == 100.0 and breakdown["context_alignment"]["score"] == 100.0


def test_no_neighbour_pair_reaches_the_ai_review_or_the_report(monkeypatch):
    flow, choices = rated_flow(monkeypatch)
    pairing.annotate_flow(flow, SECTIONS, ROLES, [], 0.95)
    reviewed = select_pairs_to_explain(flow, SECTIONS, ROLES)
    assert reviewed and all(is_role_pair(p) for p in reviewed)
    summary = pairing.pairing_summary(flow, SECTIONS, ROLES, [], choices)
    assert "neighbour_rule" not in summary and "neighbour_pairs" not in summary
    assert summary["pairs_by_type"].get("neighbour") is None and all(p["pair_type"] != "neighbour" for p in flow)
    _, recommendations = v7_scan.flatten_explanations(flow, SECTIONS)
    assert all(item.get("kind") != "add" for item in recommendations)


def test_no_roles_compares_only_pairs_that_do_not_follow_each_other():
    parts = [{"name": f"Part {n}", "text": BODY * 3} for n in range(4)]
    assert pairing.rule_pairs(parts, {}) == [(0, 2), (0, 3), (1, 3)]
    assert pairing.pairable_sections(parts[:2], {}) == 0    # two unrecognised sections that follow each other: nothing to compare


def test_the_worker_selection_keeps_cross_pairs_and_answers_a_single_pair_request():
    v7_logic = pytest.importorskip("services.v7_logic")
    items = [((i, j), {"overall_coherence": 0.5}) for i in range(len(SECTIONS)) for j in range(i + 1, len(SECTIONS))]
    kept = {pair for pair, _ in v7_logic._select_pairs(items, SECTIONS)}
    assert kept == {(i, j) for i, j in pairing.rule_pairs(SECTIONS, ROLES) if frozenset((NAMES[i], NAMES[j])) in pairing.WORKER_CROSS_ROLE_PAIRS}
    two = [{"name": "a", "role": None}, {"name": "b", "role": None}]
    assert [p for p, _ in v7_logic._select_pairs([((0, 1), {"overall_coherence": 0.5})], two)] == [(0, 1)]
