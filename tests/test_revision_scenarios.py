"""A revised paper is scored from its own text (2026-12-18). The fixed rules (version check, p-value check) need no AI, so every revision
scenario can be run for real: the findings, their points and the Overall Score of the version before and after a correction."""
import os

import pytest

from services import overall_score, scoring_profiles, v7_scan
from services.full_check import _ensure_pair

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"
ABSTRACT = "Resync checks whether the parts of a research manuscript agree with one another."


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


def paper(network, abstract=ABSTRACT, extra=()):
    return [{"name": "abstract", "text": abstract}, {"name": "network design", "text": network}, *({"name": n, "text": t} for n, t in extra)]


def scan(sections):
    """(findings as (section, quote) tuples, points lost, Overall Score) of a paper, from its own text only."""
    flow = []
    _ensure_pair(flow, sections, 0, 1)
    v7_scan.apply_version_conflicts(flow, sections, {})
    for pair in flow:
        explanation = pair["explanation"]
        if explanation:
            pair["severity"], pair["failed_dimension"] = explanation["severity"], explanation["failed_dimension"]
    v7_scan.manuscript_score(flow)   # builds each pair's score trace, which the ledger reads
    found = [(h["section"], h["quote"]) for pair in flow for h in (pair["explanation"] or {}).get("highlighted_inconsistencies", [])]
    points = overall_score.points_lost(flow)
    return found, points, 100.0 - points   # the Overall Score of a paper whose listed pairings were all evaluated: 100 minus its points


BEFORE = "The researchers chose Android OS, version 8.0 and above. Mobile devices (Android 9+ or iOS 13+) are sufficient."
FIXED = "The researchers chose Android OS, version 8.0 and above. Mobile devices (Android 8.0+ or iOS 13+) are sufficient."


def test_1_a_correctly_implemented_recommendation_removes_the_finding_and_its_points():
    found, points, score = scan(paper(BEFORE))
    assert len(found) == 2 and points == 5.0 and score == 95.0
    found, points, score = scan(paper(FIXED))
    assert found == [] and points == 0.0 and score == 100.0   # the deduction is gone: the score rose by exactly what it had cost


def test_2_a_partial_fix_keeps_only_what_is_still_wrong():
    three = "Android OS, version 7.0 and above is needed. Version 8.0 and above is chosen. Mobile devices need Android 9+."
    found, points, _ = scan(paper(three))
    assert points == 5.0   # three values are one finding, charged once
    partly = "Android OS, version 8.0 and above is needed. Version 8.0 and above is chosen. Mobile devices need Android 9+."
    found, points, score = scan(paper(partly))
    assert len(found) == 2 and points == 5.0 and "9+" in found[1][1]   # 7 is fixed, 8 and 9 still disagree: still a problem


def test_3_an_ignored_recommendation_changes_nothing():
    assert scan(paper(BEFORE)) == scan(paper(BEFORE))


def test_4_a_revision_that_adds_a_new_inconsistency_is_found():
    found, points, score = scan(paper(FIXED + " The app also runs on Android 10 or later."))
    assert points == 5.0 and score == 95.0 and any("Android 10" in quote for _, quote in found)


def test_5_a_consistent_abstract_is_never_part_of_a_finding_inside_another_section():
    found, _, _ = scan(paper(BEFORE))
    assert {section for section, _ in found} == {"network design"}   # the abstract states no version and is not quoted


def test_6_an_abstract_that_contradicts_the_paper_is_flagged_with_quotes_from_both():
    sections = paper("The researchers chose Android OS, version 8.0 and above.", abstract="The app runs on Android 5.0 and above.")
    found, points, score = scan(sections)
    assert {section for section, _ in found} == {"abstract", "network design"} and points == 5.0 and score == 95.0


def test_7_new_wording_with_the_same_inconsistency_is_still_a_problem():
    reworded = "The researchers chose Android OS, version 8.0 or later. Mobile devices running Android 9 and above are sufficient."
    found, points, _ = scan(paper(reworded))
    assert len(found) == 2 and points == 5.0


def test_8_nothing_is_carried_over_from_an_earlier_report_without_checking():
    # the revision profile that carries findings forward is not part of the server's profiles; a scan reads only the text it is given
    assert "revisions_v1" not in scoring_profiles.SERVER_PROFILES.split(",")
    assert scan(paper(FIXED))[0] == []


def test_9_a_clean_paper_scanned_twice_gives_the_same_result():
    assert scan(paper(FIXED)) == scan(paper(FIXED)) == ([], 0.0, 100.0)


def test_10_the_same_inconsistency_in_several_sections_is_charged_once():
    sections = paper(BEFORE, extra=[("hardware", "The phone needs Android 7.0 or later."), ("testing", "Testers used Android 9+ devices.")])
    found, points, _ = scan(sections)
    assert points == 5.0


# ---- several independent problems: fixing one changes only that one (2026-12-18) --------------------------------------------------

RESULTS_BAD = "Leadership was significantly correlated with engagement (r = -0.198, p = 0.088)."
RESULTS_OK = "Leadership was significantly correlated with engagement (r = -0.198, p = 0.001)."


def scan_two(network, results):
    """Two different rules on two different pairings: the Android versions (network design) and a p-value called significant (results)."""
    sections = paper(network, extra=[("results", results)])
    flow = []
    _ensure_pair(flow, sections, 0, 1)
    _ensure_pair(flow, sections, 0, 2)
    v7_scan.apply_version_conflicts(flow, sections, {})
    v7_scan.apply_significance_conflicts(flow, sections)
    for pair in flow:
        if pair["explanation"]:
            pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    v7_scan.manuscript_score(flow)
    rows = [(r["section_a"], r["section_b"]) for r in overall_score.ledger(flow) if r["result"] == "problem"]
    return rows, 100.0 - overall_score.points_lost(flow)


def test_11_fixing_one_of_two_problems_changes_only_that_problem_and_only_its_points():
    both, score_both = scan_two(BEFORE, RESULTS_BAD)
    assert len(both) == 2 and score_both == 90.0
    android_fixed, score = scan_two(FIXED, RESULTS_BAD)
    assert score == score_both + 5.0                   # exactly the points of the one problem that was fixed
    assert android_fixed == [r for r in both if "results" in r]   # the other problem is still listed, unchanged
    p_fixed, score = scan_two(BEFORE, RESULTS_OK)
    assert score == score_both + 5.0 and p_fixed == [r for r in both if "network design" in r]
    assert scan_two(FIXED, RESULTS_OK) == ([], 100.0)   # both fixed: no double counting, no leftovers
