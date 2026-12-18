"""What became of each earlier finding after a rescan (2026-12-18): resolved, partially resolved, unresolved, unable to verify; and the new ones."""
import pytest

from services import carry_over, overall_score, v7_scan
from tests.test_rescan_score import PROBLEMS, conflict, paper, remembered, report

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


def statuses(outcomes):
    return sorted(carry_over.PUBLIC_STATUS[o["status"]] for o in outcomes)


def test_fixing_exactly_one_of_five_resolves_it_and_leaves_four_unresolved_with_no_new_issue():
    first = paper()
    score, rows, _ = report(first, {t for t, _ in PROBLEMS})
    memory = remembered(rows, first)
    revised = paper(edited={"C1"})
    flow_score, rows_after, outcomes = report(revised, {"M1"}, previous=memory)   # the AI happens to report one of the four again
    assert statuses(outcomes) == ["resolved"] + ["unresolved"] * 4
    assert flow_score == score + 15.0 == 60.0 and len(rows_after) == 4                # no duplicate: the reported one is counted once
    assert len({r["charged"] and (r["section_a"], r["section_b"]) for r in rows_after}) == 4


def test_a_finding_quoting_three_places_with_only_some_edited_is_partially_resolved_not_carried():
    first = paper()
    _, rows, _ = report(first, {"C1", "C2"})
    memory = remembered(rows, first)
    three = [{"severity": "Critical", "part": "claims", "label": "three places",
              "anchors": [a for item in memory[:2] for a in item["anchors"]][:3]}]
    three = carry_over.clean(three)
    assert len(three[0]["anchors"]) == 3
    _, rows_after, outcomes = report(paper(edited={"C1"}), set(), previous=three)   # one of the three sentences is edited, two are not
    assert statuses(outcomes) == ["partially_resolved"] and rows_after == []        # the new review decides; nothing is carried or invented


def test_a_finding_of_two_sentences_with_one_edited_is_resolved():
    first = paper()
    _, rows, _ = report(first, {"C1"})
    memory = remembered(rows, first)
    assert len(memory[0]["anchors"]) == 2
    _, _, outcomes = report(paper(edited={"C1"}), set(), previous=memory)
    assert statuses(outcomes) == ["resolved"]


def test_a_finding_in_a_section_that_is_gone_is_unable_to_verify_and_costs_nothing():
    first = paper()
    _, rows, _ = report(first, {"C1"})
    memory = remembered(rows, first)
    without = [s for s in paper() if s["name"] != "part C1"]
    _, rows_after, outcomes = report(without, set(), previous=memory)
    assert statuses(outcomes) == ["unable_to_verify"] and rows_after == []


def test_the_summary_counts_a_new_problem_that_quotes_no_earlier_sentence():
    first = paper()
    _, rows, _ = report(first, {"C1", "M1"})
    memory = remembered(rows, first)
    revised = paper(edited={"C1"})
    flow, secs = [], revised
    from services.full_check import _add_finding, _ensure_pair
    _add_finding(_ensure_pair(flow, secs, 0, 4), secs, conflict(secs, "M1"), "Moderate", None)   # still there, found again
    _add_finding(_ensure_pair(flow, secs, 0, 5), secs, conflict(secs, "M2"), "Moderate", None)   # a different problem, never reported before
    outcomes = carry_over.apply(flow, secs, memory)
    for pair in flow:
        pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    v7_scan.manuscript_score(flow)
    summary = carry_over.summary(outcomes, flow, secs, memory)
    assert (summary["resolved"], summary["unresolved"], summary["new_issues"]) == (1, 1, 1)
    assert [f["status"] for f in summary["findings"]] == ["resolved", "unresolved"] or sorted(f["status"] for f in summary["findings"]) == ["resolved", "unresolved"]
