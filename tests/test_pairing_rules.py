import asyncio

import pytest

from services import pairing
from services.v7_scan import assemble_flow, comparable_sections_report, select_pairs_to_explain

BODY = "This study explains why practice matters for learners. It follows them over one semester in two schools. "


def section(name, text=None, role=None):
    return {"name": name, "text": text if text is not None else BODY * 3, "role": role}


SECTIONS = [section("abstract", role="abstract"), section("introduction", role="introduction"),
            section("methodology", role="methodology"), section("results", role="results"), section("conclusion", role="conclusion")]
ROLES = {item["name"]: item["role"] for item in SECTIONS}
SCORES = {"pair_weight": 1, "overall_coherence": 0.9, "objectives_alignment": 0.9, "methodology_fit": 0.9,
          "numeric_consistency": 0.9, "claim_support": 0.9}


def test_the_rules_match_the_model_worker():
    v7_logic = pytest.importorskip("services.v7_logic")   # the worker needs torch; skipped where it is not installed
    assert pairing.WORKER_CROSS_ROLE_PAIRS == v7_logic.CROSS_ROLE_PAIRS   # the API rates API_CROSS_ROLE_PAIRS itself
    assert pairing.WINDOW_WORDS == v7_logic.WINDOW_WORDS
    long_text = " ".join(f"Sentence number {n} talks about the study design." for n in range(80))
    assert pairing.head_window(long_text) == v7_logic.head_window(long_text)
    assert pairing.tail_window(long_text) == v7_logic.tail_window(long_text)


def test_every_pair_says_why_it_exists_and_what_it_checks():
    # methodology and results follow each other, but they are chosen by their roles: a cross-section pair, never a "neighbour" pair
    next_to = pairing.describe_pair(SECTIONS, ROLES, 2, 3, any_roles=True)
    assert next_to["pair_type"] == "cross_section" and "must agree" in next_to["pair_reason"]
    assert next_to["relationship_checked"].startswith("The results come from the methods described")
    cross = pairing.describe_pair(SECTIONS, ROLES, 2, 4, any_roles=True)
    assert cross["pair_type"] == "cross_section" and "must agree" in cross["pair_reason"]
    assert cross["relationship_checked"] == "The conclusions are supported by the methods that were used."
    user = pairing.describe_pair(SECTIONS, ROLES, 0, 2, any_roles=True, user_added=True)
    assert user["pair_type"] == "user" and user["pair_reason"].startswith("You added this pair")
    whole = pairing.describe_pair(SECTIONS, ROLES, 1, 3, any_roles=True, whole_paper=True)
    assert whole["pair_type"] == "whole_paper" and "whole paper" in whole["pair_reason"]
    no_roles = pairing.describe_pair([section("part 1"), section("part 2"), section("part 3")], {}, 0, 2, any_roles=False)
    assert "No section role was recognised" in no_roles["pair_reason"]
    assert "neighbour" not in {pairing.describe_pair(SECTIONS, ROLES, i, j, any_roles=True)["pair_type"]
                               for i in range(5) for j in range(i + 1, 5)}


def test_the_compared_text_is_the_real_text_with_its_location():
    first = "Opening paragraph about the aims.\n" + "The second paragraph explains the method in detail. " * 40
    sections = [section("methodology", first), section("results", "Results begin here. They report the scores.\nA second paragraph.")]
    passages = pairing.compared_passages(sections, 0, 1)
    a, b = passages["section_a"], passages["section_b"]
    assert a["part"] == "start" and b["part"] == "start"              # every pair is compared on the start of both sections
    assert " ".join(first[a["char_start"]:a["char_end"]].split()) == " ".join(a["text"].split())
    assert a["paragraph_start"] == 1 and a["char_start"] == 0
    assert b["paragraph_start"] == 1 and b["char_start"] == 0
    far = pairing.compared_passages(SECTIONS, 0, 4)
    assert far["section_a"]["part"] == "start" and far["section_a"]["char_start"] == 0


def test_user_choices_are_matched_by_name_and_invalid_ones_are_explained():
    choices = pairing.resolve_overrides({"include": [["Abstract", "Methodology"], ["Abstract", "Nowhere"], ["Results", "results"]],
                                         "exclude": [["introduction", "methodology"]]}, SECTIONS)
    assert choices["include"] == {(0, 2)} and choices["exclude"] == {(1, 2)}
    assert any('no section called "Nowhere"' in note for note in choices["notes"])
    assert any("paired with itself" in note for note in choices["notes"])
    conflict = pairing.resolve_overrides({"include": [["abstract", "results"]], "exclude": [["results", "abstract"]]}, SECTIONS)
    assert conflict["include"] == set() and conflict["exclude"] == {(0, 3)}
    many = pairing.resolve_overrides({"include": [[a["name"], b["name"]] for a in SECTIONS for b in SECTIONS if a is not b]}, SECTIONS)
    assert len(many["include"]) == pairing.MAX_USER_PAIRS


def test_only_pairs_the_rules_would_not_compare_count_as_added():
    choices = pairing.resolve_overrides({"include": [["abstract", "methodology"], ["methodology", "results"], ["abstract", "introduction"]]}, SECTIONS)
    # abstract and methodology must agree and so must methodology and results: neither is "added"; two sections that merely follow
    # each other (abstract, introduction) are not compared by the rules any more, so choosing them is an added pair
    assert pairing.user_added_pairs(choices, SECTIONS, ROLES) == {(0, 1)}
    odd = pairing.resolve_overrides({"include": [["introduction", "results"]]}, SECTIONS)
    assert pairing.user_added_pairs(odd, SECTIONS, ROLES) == {(1, 3)}


def test_every_pair_not_compared_and_every_section_left_out_has_a_reason():
    flow = assemble_flow(SECTIONS, [{"index_a": i, "index_b": j, "scores": dict(SCORES)} for i, j in pairing.rule_pairs(SECTIONS, ROLES)])
    choices = pairing.resolve_overrides({"exclude": [["abstract", "methodology"]]}, SECTIONS)
    flow = [pair for pair in flow if (pair["index_a"], pair["index_b"]) not in choices["exclude"]]
    pairing.annotate_flow(flow, SECTIONS, ROLES, [], 0.85)
    summary = pairing.pairing_summary(flow, SECTIONS, ROLES, [{"name": "references", "reason": "Reference list"}], choices)
    reasons = {(item["section_a"], item["section_b"]): item["reason"] for item in summary["pairs_not_compared"]}
    assert reasons[("abstract", "methodology")] == "You removed this pair."
    assert "not roles that must agree" in reasons[("introduction", "results")]
    assert "not roles that must agree" in reasons[("abstract", "introduction")]    # next to each other, but not roles that must agree
    assert "neighbour_pairs" not in summary and "neighbour" not in summary["pairs_by_type"]
    assert summary["excluded_sections"][0]["name"] == "references"
    assert summary["rules_version"] == pairing.RULES_VERSION and summary["chosen_by"].startswith("fixed rules")
    assert summary["user_changes"]["removed"] == [["abstract", "methodology"]] and summary["user_changes"]["warnings"] == []
    assert len(reasons) + len(flow) == 10                       # every one of the 5 x 4 / 2 possible pairs is accounted for


def test_sections_left_out_are_listed_with_why():
    parsed = {"acknowledgement": BODY * 3, "introduction": BODY * 3, "references": "Smith, J. (2020). A book. Publisher.",
              "comparative matrix": "A | B | C\nD | E | F\nG | H | I", "methods": "12\niv\nToo short."}
    order = list(parsed)
    roles = {"introduction": "introduction", "references": "references", "methods": "methodology"}
    kept, excluded = comparable_sections_report(parsed, order, roles)
    assert [item["name"] for item in kept] == ["introduction"]
    why = {item["name"]: item["reason"] for item in excluded}
    assert "Front or back matter" in why["acknowledgement"] and "Reference list" in why["references"]
    assert "table rows" in why["comparative matrix"] or "Fewer than" in why["comparative matrix"]
    assert "Fewer than" in why["methods"]


def test_why_the_ai_did_or_did_not_review_a_pair():
    flow = assemble_flow(SECTIONS, [{"index_a": 0, "index_b": 1, "scores": dict(SCORES, overall_coherence=0.95)},
                                    {"index_a": 1, "index_b": 2, "scores": dict(SCORES, overall_coherence=0.5)},
                                    {"index_a": 2, "index_b": 3, "scores": dict(SCORES, overall_coherence=0.5)}])
    flow[1]["explanation"] = {"severity": "None"}
    strong, reviewed, unfinished = (pairing.ai_review_reason(pair, set(), 0.85) for pair in flow)
    assert strong["reviewed"] is False and "0.95" in strong["reason"]
    assert reviewed["reviewed"] is True and "below 0.85" in reviewed["reason"]
    assert unfinished["reviewed"] is False and "did not finish" in unfinished["reason"]


def test_a_pair_the_user_added_is_always_reviewed_by_the_ai():
    flow = assemble_flow(SECTIONS, [{"index_a": 1, "index_b": 3, "scores": dict(SCORES, overall_coherence=0.97)}])
    assert select_pairs_to_explain(flow, SECTIONS, ROLES) == []
    flow[0]["user_included"] = True
    assert select_pairs_to_explain(flow, SECTIONS, ROLES) == flow


def test_added_pairs_are_rated_and_removed_pairs_dropped(monkeypatch):
    import main

    calls = []

    def fake_analyze(sections):
        calls.append([item["text"][:20] for item in sections])
        return {"pairs": [{"index_a": 0, "index_b": 1, "adjacent": True, "scores": dict(SCORES, overall_coherence=0.4),
                           "culprits_a": [], "culprits_b": []}]}

    monkeypatch.setattr(main.ml_client, "analyze_v7", fake_analyze)
    # the deployed worker still returns every pair of neighbouring sections: they are dropped, and the two that are role pairs
    # (methodology and results, results and conclusion) are rated again by the API on the start of both sections
    worker_pairs = [{"index_a": i, "index_b": i + 1, "adjacent": True, "scores": dict(SCORES)} for i in range(4)]
    worker_pairs.append({"index_a": 0, "index_b": 2, "adjacent": False, "scores": dict(SCORES)})
    choices = pairing.resolve_overrides({"include": [["introduction", "results"]], "exclude": [["abstract", "introduction"]]}, SECTIONS)
    pairs = asyncio.run(main._apply_pair_overrides(worker_pairs, SECTIONS, choices))
    assert [(p["index_a"], p["index_b"]) for p in pairs] == [(0, 2), (0, 3), (0, 4), (1, 3), (1, 4), (2, 3), (2, 4), (3, 4)]
    assert not any(p["index_b"] == p["index_a"] + 1 and (p["index_a"], p["index_b"]) not in {(2, 3), (3, 4)} for p in pairs)
    added = next(p for p in pairs if (p["index_a"], p["index_b"]) == (1, 3))
    assert added["adjacent"] is False and added["scores"]["overall_coherence"] == 0.4 and len(calls) == 7
    assert next(p for p in pairs if (p["index_a"], p["index_b"]) == (0, 2))["scores"]["overall_coherence"] == 0.9   # the worker's own far pair stays
    assert all(p["adjacent"] is False for p in pairs)


def test_a_locked_report_keeps_where_the_compared_text_is_but_not_the_text():
    from services.scan_access import locked_scan_view
    flow = assemble_flow(SECTIONS, [{"index_a": 0, "index_b": 1, "scores": dict(SCORES)}])
    pairing.annotate_flow(flow, SECTIONS, ROLES, [], 0.85)
    result = {"analysis_run_id": "x", "access": {"unlocked": False}, "manuscript_sections": [dict(s) for s in SECTIONS],
              "recommendations": [], "citations": [], "inconsistencies": [], "ai_synthesis": {"summary": "s"}, "manuscript_flow": flow}
    view = locked_scan_view(result)
    side = view["manuscript_flow"][0]["compared_passages"]["section_a"]
    assert side["text"] is None and side["paragraph_start"] is not None


def test_a_linking_sentence_is_placed_next_to_real_prose_not_a_table_row():
    from services.v7_scan import anchor_sentence
    text = ("Research Design\nThis study used a descriptive design. It surveyed 120 students in two schools.\n"
            "Table 1. Respondents by school\n1 | Never | 12 | 10%\n2 | Always | 30 | 25%\n")
    assert anchor_sentence(text, "end") == "It surveyed 120 students in two schools."
    assert anchor_sentence(text, "start") == "This study used a descriptive design."
    assert anchor_sentence("1 | 2 | 3\nShort label", "end") is None
