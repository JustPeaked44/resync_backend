"""A rescan reconciles the earlier findings with the new reading by IDENTITY (the relationship and the kind of problem), not by the
exact sentence (2026-12-19). Points: Critical 15, Moderate 5, Minor 1; score = 100 - points lost.

  edited and the new reading no longer reports that relationship + kind  -> Resolved, its points come back once
  edited and the new reading still reports it (only reworded)            -> Unresolved, one finding, nothing recovered, never a "new" one
  not edited                                                             -> Unresolved (carried), exact points kept
  a problem of a relationship the earlier report did not have            -> New, deducted once
"""
import asyncio

import pytest

from services import carry_over, overall_score, proof_gate, v7_scan
from services.full_check import _add_finding, _ensure_pair

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"
# 3 Critical + 2 Moderate + 5 Minor = 45 + 10 + 5 = 60 points: score 40
PROBLEMS = [("C1", "Critical"), ("C2", "Critical"), ("C3", "Critical"), ("M1", "Moderate"), ("M2", "Moderate"),
            ("L1", "Minor"), ("L2", "Minor"), ("L3", "Minor"), ("L4", "Minor"), ("L5", "Minor")]
GRADE = dict(PROBLEMS, N1="Moderate")


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


def paper(edited=(), extra=(), drop=()):
    tags = [t for t, _ in PROBLEMS] + list(extra)
    secs = [{"name": "intro", "text": " ".join(f"Aim {t} is stated here." for t in tags)}]
    for t in tags:
        if t not in drop:
            secs.append({"name": f"part {t}", "text": f"Claim {t} is {'reworded' if t in edited else 'original'} here. Other text."})
    return secs


def conflict(secs, tag):
    sentence = next(s for s in secs if s["name"] == f"part {tag}")["text"].split(". ")[0] + "."
    return {"a": {"section": "intro", "quote": f"Aim {tag} is stated here.", "statement": f"aim {tag}"},
            "b": {"section": f"part {tag}", "quote": sentence, "statement": sentence}, "fix": {"section": f"part {tag}", "quote": sentence,
            "statement": sentence}, "what": f"Problem {tag}", "why": f"{tag} contradicts the aim.", "category": "claims"}


def scan(secs, reads=(), previous=None, grades=None):
    """One scan: `reads` are the problems the new AI reading reports (with the grade in `grades` when it differs)."""
    flow = []
    for tag in reads:
        index = next(i for i, s in enumerate(secs) if s["name"] == f"part {tag}")
        _add_finding(_ensure_pair(flow, secs, 0, index), secs, conflict(secs, tag), (grades or {}).get(tag, GRADE[tag]), None)
    outcomes = carry_over.apply(flow, secs, previous) if previous else []
    for pair in flow:
        if pair["explanation"]:
            pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    held = proof_gate.apply(flow, secs, {})
    v7_scan.manuscript_score(flow)
    rows = [r for r in overall_score.ledger(flow) if r["result"] == "problem"]
    carry_over.BASELINE.set(None)
    summary = carry_over.summary(outcomes, flow, secs, previous or [])
    return {"score": 100.0 - overall_score.points_lost(flow), "rows": rows, "outcomes": outcomes, "summary": summary, "held": held}


def saved(secs, result):
    return carry_over.findings_from_report({"manuscript_sections": secs, "scoring": {"ledger": result["rows"]}, "manuscript_flow": []})


def first_scan():
    secs = paper()
    result = scan(secs, [t for t, _ in PROBLEMS])
    assert result["score"] == 40.0
    return secs, result


@pytest.mark.parametrize("tag,expected", [("L1", 41.0), ("M1", 45.0), ("C1", 55.0)])
def test_resolving_one_finding_recovers_exactly_its_points(tag, expected):
    secs, first = first_scan()
    again = scan(paper(edited={tag}), [], previous=saved(secs, first))          # the new reading reports nothing: edited ones are settled
    assert again["score"] == expected
    assert again["summary"]["resolved"] == 1 and again["summary"]["unresolved"] == 9 and again["summary"]["new_issues"] == 0
    assert again["summary"]["points"] == {"before": 60.0, "recovered": GRADE_POINTS[GRADE[tag]], "new": 0.0, "now": 60.0 - GRADE_POINTS[GRADE[tag]], "adjusted": 0.0}


GRADE_POINTS = {"Critical": 15.0, "Moderate": 5.0, "Minor": 1.0}


def test_a_fix_and_a_new_verified_problem_net_to_50():
    secs, first = first_scan()
    again = scan(paper(edited={"C1"}, extra=["N1"]), ["N1"], previous=saved(secs, first))
    assert again["score"] == 50.0                                                  # 40 + 15 recovered - 5 new
    assert again["summary"]["new_issues"] == 1 and again["summary"]["resolved"] == 1
    assert again["summary"]["points"] == {"before": 60.0, "recovered": 15.0, "new": 5.0, "now": 50.0, "adjusted": 0.0}
    assert [r["severity"] for r in again["summary"]["newly_detected"]] == ["Moderate"]


def test_rewording_a_sentence_without_fixing_it_keeps_the_issue_and_recovers_nothing():
    secs, first = first_scan()
    again = scan(paper(edited={"C1"}), ["C1"], previous=saved(secs, first))        # reworded; the new reading reports the same relationship again
    assert again["score"] == 40.0 and len(again["rows"]) == 10                     # one finding, charged once: no duplicate, no extra
    assert again["summary"]["resolved"] == 0 and again["summary"]["new_issues"] == 0
    assert again["summary"]["points"]["recovered"] == 0.0 and again["summary"]["points"]["adjusted"] == 0.0
    reworded = [f for f in again["summary"]["findings"] if f["reworded"]]
    assert len(reworded) == 1 and reworded[0]["status"] == "unresolved"


def test_a_reworded_finding_graded_differently_by_the_new_reading_is_charged_once_with_the_new_grade():
    secs, first = first_scan()
    again = scan(paper(edited={"C1"}), ["C1"], previous=saved(secs, first), grades={"C1": "Moderate"})
    assert len(again["rows"]) == 10 and again["score"] == 50.0                     # 15 became 5: one charge, the new reading's grade
    assert again["summary"]["new_issues"] == 0 and again["summary"]["points"]["adjusted"] == -10.0   # the difference is accounted for, not lost


def test_fixing_one_leaves_the_other_findings_exactly_as_they_were():
    secs, first = first_scan()
    again = scan(paper(edited={"C2"}), [], previous=saved(secs, first))
    kept = sorted((r["section_b"], r["severity"], r["points"]) for r in again["rows"])
    assert kept == sorted((r["section_b"], r["severity"], r["points"]) for r in first["rows"] if r["section_b"] != "part C2")
    assert again["score"] == 55.0


def test_rescanning_again_never_recovers_the_same_points_twice():
    secs, first = first_scan()
    revised = paper(edited={"C1"})
    second = scan(revised, [], previous=saved(secs, first))
    third = scan(revised, [], previous=saved(revised, second))                     # the saved report of the second scan is the baseline now
    fourth = scan(revised, [], previous=saved(revised, third))
    assert [second["score"], third["score"], fourth["score"]] == [55.0, 55.0, 55.0]
    assert third["summary"]["points"]["recovered"] == fourth["summary"]["points"]["recovered"] == 0.0
    assert third["summary"]["resolved"] == 0 and third["summary"]["new_issues"] == 0


def test_a_resolved_issue_does_not_reappear_and_the_ai_repeating_an_unedited_one_merges_into_it():
    secs, first = first_scan()
    revised = paper(edited={"C1"})
    second = scan(revised, [], previous=saved(secs, first))
    third = scan(revised, ["C2", "L1"], previous=saved(revised, second))           # the AI reports two that are still there, again
    assert third["score"] == 55.0 and len(third["rows"]) == 9
    assert "part C1" not in [r["section_b"] for r in third["rows"]]
    assert third["summary"]["new_issues"] == 0


def test_a_new_independent_problem_is_deducted_once_even_across_rescans():
    secs, first = first_scan()
    revised = paper(extra=["N1"])
    second = scan(revised, ["N1"], previous=saved(secs, first))
    third = scan(revised, ["N1"], previous=saved(revised, second))                 # reported again, and now also in the baseline
    assert second["score"] == third["score"] == 35.0                               # 40 - 5, once
    assert second["summary"]["new_issues"] == 1 and third["summary"]["new_issues"] == 0


def test_a_missing_section_is_unable_to_verify_and_no_points_are_counted_as_recovered():
    secs, first = first_scan()
    again = scan(paper(drop={"C1"}), [], previous=saved(secs, first))
    assert again["summary"]["unable_to_verify"] == 1 and again["summary"]["resolved"] == 0
    assert again["summary"]["points"]["recovered"] == 0.0


def test_the_score_is_capped_at_100_and_floored_at_0():
    secs, first = first_scan()
    everything = paper(edited={t for t, _ in PROBLEMS})
    assert scan(everything, [], previous=saved(secs, first))["score"] == 100.0
    assert 0.0 <= first["score"] <= 100.0


def test_findings_are_matched_by_identity_so_the_text_of_another_manuscript_is_never_used():
    secs, first = first_scan()
    other = [{"name": "intro", "text": "Rivers carry water to the sea."}, {"name": "part Z", "text": "Rocks do not move quickly."}]
    again = scan(other, [], previous=saved(secs, first))
    assert again["rows"] == [] and again["summary"]["unable_to_verify"] == 10 and again["summary"]["resolved"] == 0
