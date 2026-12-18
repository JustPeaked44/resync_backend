"""One recommendation worth 15 points is fixed and the paper is scanned again (2026-12-18): the score must move by exactly 15, no more.

The score is 100 minus the points of every distinct confirmed problem (Critical 15, Moderate 5, Minor 1). A report that lists problems
worth 55 points scores 45. Editing the sentence of ONE Critical problem removes 15 points: 45 -> 60, not 90. A score of 90 would mean
50 points of problems vanished, i.e. unedited problems were dropped because the AI review did not report them again. services/carry_over.py
keeps those; this test replays that story with the real scoring code: the AI's findings are added with the same function the whole-paper check uses."""
import pytest

from services import carry_over, overall_score, v7_scan
from services.full_check import _add_finding, _ensure_pair

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


# five problems: three Critical (15 each) and two Moderate (5 each) = 55 points, score 45
PROBLEMS = [("C1", "Critical"), ("C2", "Critical"), ("C3", "Critical"), ("M1", "Moderate"), ("M2", "Moderate")]


def paper(edited=()):
    # one sentence of the introduction per problem: a sentence quoted by two problems is charged once (the existing rule), so each has its own
    secs = [{"name": "intro", "text": " ".join(f"Aim {tag} is stated here." for tag, _ in PROBLEMS)}]
    for tag, _ in PROBLEMS:
        word = "changed" if tag in edited else "original"
        secs.append({"name": f"part {tag}", "text": f"Claim {tag} is {word} here. Other text."})
    return secs


def conflict(secs, tag):
    sentence = next(s for s in secs if s["name"] == f"part {tag}")["text"].split(". ")[0] + "."
    a = {"section": "intro", "quote": f"Aim {tag} is stated here.", "statement": f"aim {tag}"}
    b = {"section": f"part {tag}", "quote": sentence, "statement": sentence}
    return {"a": a, "b": b, "fix": b, "what": f"Problem {tag}", "why": f"{tag} contradicts the aim.", "category": "claims"}


def report(secs, ai_reports, previous=None):
    """Score and ledger of a paper when the AI review reports the problems whose tags are in `ai_reports`."""
    flow = []
    for index, (tag, grade) in enumerate(PROBLEMS, 1):
        if tag in ai_reports:
            _add_finding(_ensure_pair(flow, secs, 0, index), secs, conflict(secs, tag), grade, None)
    outcomes = carry_over.apply(flow, secs, previous) if previous else []
    for pair in flow:
        if pair["explanation"]:
            pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    v7_scan.manuscript_score(flow)
    rows = [r for r in overall_score.ledger(flow) if r["result"] == "problem"]
    return 100.0 - overall_score.points_lost(flow), rows, outcomes


def remembered(rows, secs):
    out = []
    for row in rows:
        anchors = []
        for item in row["evidence"]:
            section = next(s for s in secs if s["name"] == item["section"])
            hit = next(s for s in carry_over.sentences(section["text"]) if carry_over.squash(item["quote"]) in carry_over.squash(s))
            anchors.append({"section": section["name"], "hash": carry_over.hash_text(hit)})
        out.append({"severity": row["severity"], "part": row["charged"] or "", "anchors": anchors, "label": f'{row["section_a"]} / {row["section_b"]}'})
    return carry_over.clean(out)


def test_the_initial_scan_scores_45_from_55_points_of_problems():
    score, rows, _ = report(paper(), {t for t, _ in PROBLEMS})
    assert score == 45.0 and len(rows) == 5 and sum(r["points"] for r in rows) == 55.0


def test_fixing_one_15_point_problem_gives_60_even_when_the_rescan_reports_only_some_of_the_rest():
    first = paper()
    score_before, rows, _ = report(first, {t for t, _ in PROBLEMS})
    memory = remembered(rows, first)
    revised = paper(edited={"C1"})                         # exactly one recommendation (a 15-point one) is applied
    # the AI review of the revised paper happens to report only M1 again (it varies from one reading to the next)
    score, rows_after, outcomes = report(revised, {"M1"}, previous=memory)
    assert score == score_before + 15.0 == 60.0
    assert len(rows_after) == 4 and sum(r["points"] for r in rows_after) == 40.0
    by_label = {o["label"]: o["status"] for o in outcomes}
    assert [o["status"] for o in outcomes].count("addressed") == 1                  # only the edited problem
    assert [o["status"] for o in outcomes].count("carried") == 3 and [o["status"] for o in outcomes].count("still_found") == 1


def test_without_the_carry_over_the_same_rescan_would_score_far_too_high_and_this_is_the_arithmetic():
    first = paper()
    _, rows, _ = report(first, {t for t, _ in PROBLEMS})
    score_without, rows_without, _ = report(paper(edited={"C1"}), {"M1"})          # no earlier list: only what the AI happened to report
    assert score_without == 95.0                                                    # 100 - 5: 50 points of untouched problems vanished (the 45 -> 90 jump)
    score_with, _, _ = report(paper(edited={"C1"}), {"M1"}, previous=remembered(rows, first))
    assert score_with - score_without == -35.0                                      # the 35 points of unedited problems that were wrongly forgotten


def test_editing_nothing_changes_nothing():
    first = paper()
    score, rows, _ = report(first, {t for t, _ in PROBLEMS})
    again, rows_again, _ = report(first, set(), previous=remembered(rows, first))   # even if the AI reports nothing this time
    assert again == score == 45.0 and len(rows_again) == 5


def test_the_score_the_report_shows_is_the_score_the_formula_gives():
    """main.py returns, saves and notifies with one `overall_score` (manuscript_score): it equals 100 minus the ledger's points."""
    for reported in ({t for t, _ in PROBLEMS}, {"M1"}):
        secs, flow = paper(), []
        for index, (tag, grade) in enumerate(PROBLEMS, 1):
            pair = _ensure_pair(flow, secs, 0, index)
            if tag in reported:
                _add_finding(pair, secs, conflict(secs, tag), grade, None)
        for pair in flow:
            if pair["explanation"]:
                pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
        shown, _ = v7_scan.manuscript_score(flow)
        assert shown == 100.0 - overall_score.points_lost(flow)
