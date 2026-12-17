"""One Overall Score from the evaluated pairings (scoring-2026-12-15): the four categories label pairings and have no score."""
from services import overall_score, pairing_framework

ROLES = {"section_a": "abstract", "section_b": "conclusion"}


def pair(order, rules=None, severity=None, rated=True, **extra):
    """rules: {category name: (rule, severity, points)}."""
    checks = {name: {"status": "evaluated", "rule": rule, "severity": grade, "counted": bool(points),
                     "category_points_lost": points} for name, (rule, grade, points) in (rules or {}).items()}
    return {"order": order, "section_a": f"A{order}", "section_b": f"B{order}", "roles": ROLES,
            "scores": {"overall_coherence": 0.5 if rated else None}, "severity": severity, "score_trace": {"checks": checks},
            "explanation": {"highlighted_inconsistencies": [{"section": f"A{order}", "quote": "the quoted sentence"}]}, **extra}


def test_a_pairing_found_under_two_categories_is_charged_once_at_its_worst_grade():
    both = pair(1, {"logical_support": ("contradiction", "Moderate", 5.0), "context_alignment": ("contradiction", "Critical", 15.0)})
    assert overall_score.points_lost([both]) == 15.0
    row = overall_score.ledger([both])[0]
    assert (row["result"], row["severity"], row["points"], row["charged"]) == ("problem", "Critical", 15.0, "Context")
    assert set(row["categories"]) >= {"Context", "Logical"}   # still listed under both: the categories only label it


def test_only_a_confirmed_problem_costs_points():
    flow = [pair(1, {"context_alignment": ("pass_reviewed", None, 0)}),                     # aligned
            pair(2, {"context_alignment": ("same_issue", None, 0)}),                         # already charged elsewhere
            pair(3, {"context_alignment": ("not_selected", None, 0)}),                       # left out by the review limit
            pair(4, rated=False),                                                            # could not be rated
            pair(5, {"context_alignment": ("not_applicable_for_pair", None, 0)}),            # not on any list
            pair(6, {"logical_support": ("contradiction", "Minor", 1.0)})]             # a real problem
    rows = {r["order"]: r["result"] for r in overall_score.ledger(flow)}
    assert rows == {1: "aligned", 2: "duplicate", 3: "not_selected", 4: "not_evaluated", 5: "outside_lists", 6: "problem"}
    assert overall_score.points_lost(flow) == 1.0


def test_more_aligned_pairings_never_lower_the_score():
    problem = pair(1, {"context_alignment": ("contradiction", "Moderate", 5.0)})
    aligned = [pair(n, {"context_alignment": ("pass_reviewed", None, 0)}) for n in range(2, 30)]
    assert overall_score.points_lost([problem]) == overall_score.points_lost([problem, *aligned]) == 5.0


def test_coverage_says_what_was_not_evaluated_and_never_hides_it_as_a_problem():
    flow = [pair(1, {"context_alignment": ("pass_reviewed", None, 0)}), pair(2, rated=False),
            pair(3, {"context_alignment": ("not_selected", None, 0)})]
    cov = overall_score.summary(flow)["coverage"]
    assert (cov["state"], cov["evaluated"], cov["eligible"], cov["not_evaluated"], cov["not_selected"], cov["problems"]) == ("incomplete", 1, 3, 1, 1, 0)
    assert any("no score" in note for note in cov["notes"])
    assert overall_score.summary([])["coverage"]["state"] == "none"


def test_every_row_says_why_it_is_valid_and_design_choices_are_not_called_sourced():
    row = overall_score.ledger([pair(1, {"logical_support": ("pass_reviewed", None, 0)})])[0]
    assert row["basis"]["kind"] in ("literature", "design-decision")
    assert pairing_framework.basis_for("numeric_consistency", "methodology", "conclusion")["kind"] == "design-decision"   # a repeated figure: no source
    assert pairing_framework.basis_for("claim_support", "results", "conclusion")["strength"] == "direct"
    report = pairing_framework.framework_report()
    assert report["scored"] is False and "design choices" in report["validation"] and set(report["categories"]) == {"Context", "Operational", "Logical", "Evidence"}


def test_a_listed_design_rule_pairing_counts_and_is_labelled_as_one():
    # results vs recommendations is on a list but its only named source (Gottardi et al.) could not be verified: a Resync design rule that counts
    design = {**pair(1, {"logical_support": ("contradiction", "Critical", 15.0)}), "roles": {"section_a": "results", "section_b": "recommendations"}}
    assert overall_score._published(design) == set() and overall_score._on_a_list(design)
    row = overall_score.ledger([design])[0]
    assert (row["result"], row["points"], row["basis"]["kind"]) == ("problem", 15.0, "design-decision")
    assert overall_score.points_lost([design]) == 15.0


def test_a_cross_check_with_only_one_side_quoted_costs_nothing():
    unlisted = {**pair(1, {"logical_support": ("contradiction", "Critical", 15.0)}), "roles": {"section_a": "introduction", "section_b": "methodology"}}
    row = overall_score.ledger([unlisted])[0]
    assert (row["result"], row["points"]) == ("held", 0.0) and row["evidence"]
    assert overall_score.points_lost([unlisted]) == 0.0
    assert row["cross_check"] and any("one section only" in note for note in overall_score.coverage([row])["notes"])


def cross_check(order, **extra):
    return {**pair(order, {"logical_support": ("contradiction", "Critical", 15.0)}),
            "roles": {"section_a": "introduction", "section_b": "methodology"}, **extra}


def two_sides(order, first="the quoted sentence"):
    return [{"section": f"A{order}", "quote": first}, {"section": f"B{order}", "quote": "the other sentence"}]


def test_a_cross_check_quoted_from_both_sections_costs_its_severity_points():
    found = cross_check(1, two_sided=two_sides(1))
    row = overall_score.ledger([found])[0]
    assert (row["result"], row["points"], row["cross_check"]) == ("problem", 15.0, True)
    assert {e["section"] for e in row["evidence"]} == {"A1", "B1"} and overall_score.points_lost([found]) == 15.0


def test_a_cross_check_repeating_a_validated_pairing_is_charged_once_to_the_pairing():
    listed = pair(2, {"logical_support": ("contradiction", "Critical", 15.0)})
    rows = overall_score.ledger([cross_check(1, two_sided=two_sides(1)), listed])
    assert [r["result"] for r in rows] == ["duplicate", "problem"]


def test_a_cross_check_with_no_conflict_costs_nothing_and_is_still_complete():
    clean = {**pair(1, {"logical_support": ("pass_reviewed", None, 0)}), "roles": {"section_a": "introduction", "section_b": "methodology"}}
    listed = pair(2, {"context_alignment": ("pass_reviewed", None, 0)})
    rows = overall_score.ledger([clean, listed])
    assert overall_score.points_lost([clean, listed]) == 0.0 and overall_score.coverage(rows)["state"] == "complete"


def test_the_category_a_finding_is_labelled_with_does_not_decide_whether_the_pair_counts():
    # methodology vs conclusion is backed under Logical; a finding the AI labelled Evidence still counts, once
    labelled = {**pair(1, {"evidence_consistency": ("contradiction", "Critical", 15.0)}), "roles": {"section_a": "methodology", "section_b": "conclusion"}}
    assert overall_score.points_lost([labelled]) == 15.0
    assert overall_score.ledger([labelled])[0]["basis"]["kind"] == "literature"


def test_a_source_that_could_not_be_verified_never_makes_a_pairing_count():
    assert pairing_framework.basis_for("claim_support", "discussion", "recommendations")["kind"] == "design-decision"   # Pangket et al. (2023): not found
    assert "could not be verified" in pairing_framework.basis_for("claim_support", "discussion", "recommendations")["note"]
    direct = pairing_framework.basis_for("claim_support", "results", "conclusion")
    assert direct["kind"] == "literature" and any("10.1" in ref or "jbi.global" in ref for ref in direct["sources"])


def test_two_problems_quoting_the_same_sentence_are_one_inconsistency_charged_once():
    def with_quote(order, grade, points, quote):
        item = pair(order, {"logical_support": ("contradiction", grade, points)})
        item["explanation"] = {"highlighted_inconsistencies": [{"section": "conclusion", "quote": quote}]}
        return item
    flow = [with_quote(1, "Moderate", 5.0, "The app raised scores in every subject."), with_quote(2, "Critical", 15.0, "the app raised scores in every subject"),
            with_quote(3, "Minor", 1.0, "A different sentence.")]
    results = [row["result"] for row in overall_score.ledger(flow)]
    assert results == ["duplicate", "problem", "problem"]       # the Critical one is charged, the Moderate one is the same sentence
    assert overall_score.points_lost(flow) == 16.0


def test_every_kept_recommendation_says_what_it_did_to_the_score_and_a_repeat_is_dropped():
    problem = pair(1, {"logical_support": ("contradiction", "Critical", 15.0)})
    repeat = pair(2, {"logical_support": ("contradiction", "Moderate", 5.0)})
    repeat["explanation"] = problem["explanation"] = {"highlighted_inconsistencies": [{"section": "conclusion", "quote": "Same sentence."}]}
    problem["explanation"] = dict(problem["explanation"])
    rows = overall_score.ledger([problem, repeat])
    recs = [{"pair_order": 1, "kind": "edit"}, {"pair_order": 2, "kind": "edit"}, {"pair_order": 2, "kind": "add"}]
    kept = overall_score.tie_recommendations(recs, rows)
    assert [(r["pair_order"], r["kind"]) for r in kept] == [(1, "edit"), (2, "add")]
    assert kept[0]["score_effect"] == "Critical: -15 points." and kept[1]["score_effect"] == "Writing tip: no points."


def test_a_critical_issue_is_counted_beside_the_score_and_the_grades_say_what_they_rest_on():
    flow = [pair(1, {"logical_support": ("contradiction", "Critical", 15.0)}), pair(2, {"logical_support": ("contradiction", "Minor", 1.0)})]
    flow[1]["roles"] = {"section_a": "abstract", "section_b": "results"}
    assert overall_score.summary(flow)["coverage"]["critical_issues"] == 1
    basis = overall_score.summary(flow)["framework"]["severity_basis"]
    assert "NO published study gives point weights" in basis["points"] and "design choice" in basis["grades"]


def test_pairs_on_no_list_share_bigger_requests_so_a_scan_asks_less(monkeypatch):
    from services import overall_score, v7_scan
    monkeypatch.setattr(overall_score, "_on_a_list", lambda pair: pair["listed"])
    pairs = [{"order": i, "listed": i < 8, "scores": {"overall_coherence": 0.9}, "index_a": 0, "index_b": 1} for i in range(28)]
    monkeypatch.setattr(v7_scan, "pair_importance", lambda pair: 0)
    batches = v7_scan.request_batches(pairs, 4)
    assert sorted(p["order"] for _, group in batches for p in group) == list(range(28))   # every pair is still reviewed
    assert [len(group) for _, group in batches] == [4, 4, 10, 10]   # listed first, four at a time; the rest ten at a time
