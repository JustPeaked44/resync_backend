"""Owner decisions 2026-12-09: there are no neighbour pairs, only cross-section pairs, and every section is paired with every other
section (the chosen sections, or every comparable section when none were chosen). A pair of sections that sit next to each other is a
cross-section pair like any other; nothing is typed, listed, scored or shown as a neighbour pair."""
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


def test_every_section_is_paired_with_every_other_as_a_cross_section_pair(monkeypatch):
    flow, _ = rated_flow(monkeypatch)
    n = len(SECTIONS)
    assert {(p["index_a"], p["index_b"]) for p in flow} == {(i, j) for i in range(n) for j in range(i + 1, n)}
    pairing.annotate_flow(flow, SECTIONS, ROLES, [], 0.95)
    assert {p["pair_type"] for p in flow} == {"cross_section"}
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
    assert v7_scan.SCORING_VERSION == "scoring-2026-12-18.2" and pairing.RULES_VERSION == "pairing-2026-12-09.2"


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
    assert select_pairs_to_explain(flow, SECTIONS, ROLES)
    summary = pairing.pairing_summary(flow, SECTIONS, ROLES, [], choices)
    assert "neighbour_rule" not in summary and "neighbour_pairs" not in summary
    assert summary["pairs_by_type"].get("neighbour") is None and all(p["pair_type"] != "neighbour" for p in flow)
    _, recommendations = v7_scan.flatten_explanations(flow, SECTIONS)
    assert all(item.get("kind") != "add" for item in recommendations)


def test_the_pair_with_the_objective_is_looked_at_first():
    sections = [{"name": n, "text": BODY * 3, "role": n} for n in ["abstract", "introduction", "objectives", "methodology", "results", "conclusion"]]
    flow = [{"order": k, "roles": {"section_a": a, "section_b": b}, "pair_score": 0.5, "scores": {"overall_coherence": 0.5}}
            for k, (a, b) in enumerate([("abstract", "introduction"), ("introduction", "results"), ("methodology", "results"),
                                        ("objectives", "conclusion"), ("objectives", "methodology")])]
    ranked = sorted(flow, key=v7_scan.pair_importance)
    assert [(p["roles"]["section_a"], p["roles"]["section_b"]) for p in ranked[:2]] == [("objectives", "methodology"), ("objectives", "conclusion")]
    assert ranked[2]["roles"] == {"section_a": "methodology", "section_b": "results"}     # a fixed role pair before the rest
    assert ranked[-1]["roles"]["section_a"] in ("abstract", "introduction")


def test_every_pair_is_paired_even_with_no_roles():
    parts = [{"name": f"Part {n}", "text": BODY * 3} for n in range(4)]
    assert pairing.rule_pairs(parts, {}) == [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    assert pairing.pairable_sections(parts[:2], {}) == 2


def test_the_worker_selection_keeps_every_pair():
    v7_logic = pytest.importorskip("services.v7_logic")
    items = [((i, j), {"overall_coherence": 0.5}) for i in range(len(SECTIONS)) for j in range(i + 1, len(SECTIONS))]
    assert {pair for pair, _ in v7_logic._select_pairs(items, SECTIONS)} == {pair for pair, _ in items}
    two = [{"name": "a", "role": None}, {"name": "b", "role": None}]
    assert [p for p, _ in v7_logic._select_pairs([((0, 1), {"overall_coherence": 0.5})], two)] == [(0, 1)]


def test_a_paper_with_many_sections_compares_only_the_important_pairs(monkeypatch):
    monkeypatch.setattr(pairing, "ALL_PAIRS_LIMIT", 10)
    names = ["abstract", "introduction", "objectives", "literature", "methodology", "results", "discussion", "conclusion"]
    sections = [{"name": n, "text": BODY * 3, "role": n} for n in names]
    roles = {n: n for n in names}
    kept = pairing.rule_pairs(sections, roles)
    assert 0 < len(kept) < 28                                      # 28 = every pair of 8 sections
    assert all(pairing.basis_for(names[i], names[j])["basis"] == "literature" for i, j in kept)   # a published checklist asks for each
    assert (0, 7) not in kept                                      # abstract with conclusion: a design decision, left out when many
    assert {(2, 4), (2, 7)} <= set(kept)                           # objectives with methodology and with conclusion
    assert (1, 3) not in kept                                      # introduction with the literature review: not important
    monkeypatch.setattr(pairing, "ALL_PAIRS_LIMIT", 60)
    assert len(pairing.rule_pairs(sections, roles)) == 28           # at or below the limit every pair is compared
    parts = [{"name": f"Part {n}", "text": BODY * 3} for n in range(6)]
    monkeypatch.setattr(pairing, "ALL_PAIRS_LIMIT", 3)
    assert len(pairing.rule_pairs(parts, {})) == 15                # no roles: nothing is important, so every pair stays
