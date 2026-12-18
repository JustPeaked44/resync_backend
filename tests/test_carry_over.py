"""Editing one recommendation of several changes only that one (2026-12-18): the earlier problems whose sentences were not edited are kept
when the paper is scanned again, and the score changes by exactly the points of the one that was addressed. The fixed rules (version
check, p-value check) need no AI, so the whole story is run for real."""
import pytest

from services import carry_over, overall_score, v7_scan
from services.full_check import _ensure_pair

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"
ANDROID_BAD = "The researchers chose Android OS, version 8.0 and above. Mobile devices (Android 9+ or iOS 13+) are sufficient."
ANDROID_OK = "The researchers chose Android OS, version 8.0 and above. Mobile devices (Android 8.0+ or iOS 13+) are sufficient."
P_BAD = "Leadership was significantly correlated with engagement (r = -0.198, p = 0.088)."
P_OK = "Leadership was significantly correlated with engagement (r = -0.198, p = 0.001)."


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


def sections(android, results):
    return [{"name": "abstract", "text": "Resync checks manuscripts."}, {"name": "network design", "text": android},
            {"name": "results", "text": results}]


def scan(secs, ai_reads_everything=True, previous=None):
    """(ledger problem rows, Overall Score). `ai_reads_everything=False` is a rescan where the p-value rule did not report again."""
    flow = []
    _ensure_pair(flow, secs, 0, 1)
    _ensure_pair(flow, secs, 0, 2)
    v7_scan.apply_version_conflicts(flow, secs, {})
    if ai_reads_everything:
        v7_scan.apply_significance_conflicts(flow, secs)
    outcomes = carry_over.apply(flow, secs, previous)
    for pair in flow:
        if pair["explanation"]:
            pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    v7_scan.manuscript_score(flow)
    rows = [r for r in overall_score.ledger(flow) if r["result"] == "problem"]
    return rows, 100.0 - overall_score.points_lost(flow), outcomes


def remembered(rows, secs):
    """What the author's browser would send: per problem its sections, grade and the hash of each quoted sentence's whole sentence."""
    out = []
    for row in rows:
        anchors = []
        for item in row["evidence"]:
            for section in secs:
                hit = next((s for s in carry_over.sentences(section["text"]) if carry_over.squash(item["quote"]) in carry_over.squash(s)), None)
                if hit:
                    anchors.append({"section": section["name"], "hash": carry_over.hash_text(hit)})
                    break
        out.append({"severity": row["severity"], "part": row["charged"] or "", "anchors": anchors, "label": f'{row["section_a"]} / {row["section_b"]}'})
    return carry_over.clean(out)


def test_the_hash_is_the_same_value_the_website_computes():
    # values produced by hashText in src/lib/revisionLabels.ts
    assert carry_over.hash_text("Leadership was significantly correlated (r = \u22120.198, p = 0.088).") == "cpr56"
    assert carry_over.hash_text("R\u00e9sum\u00e9 of \u00c9TUDES 9+ and iOS 13+!") == "5xvf6u"
    assert carry_over.hash_text("Android OS, version 8.0 and above.") == "axbgoe"


def test_editing_one_of_two_problems_keeps_the_other_even_when_the_rescan_does_not_report_it_again():
    first = sections(ANDROID_BAD, P_BAD)
    rows, score, _ = scan(first)
    assert len(rows) == 2 and score == 90.0
    memory = remembered(rows, first)
    edited = sections(ANDROID_OK, P_BAD)                      # only the Android recommendation was applied
    rows2, score2, outcomes = scan(edited, ai_reads_everything=False, previous=memory)   # this reading missed the p-value problem
    assert score2 == 95.0                                      # +5: the points of the one problem that was addressed
    assert len(rows2) == 1 and "results" in (rows2[0]["section_a"], rows2[0]["section_b"])
    assert sorted(o["status"] for o in outcomes) == ["addressed", "carried"]


def test_a_problem_the_rescan_reports_again_is_counted_once():
    first = sections(ANDROID_BAD, P_BAD)
    rows, _, _ = scan(first)
    rows2, score2, outcomes = scan(first, previous=remembered(rows, first))
    assert score2 == 90.0 and len(rows2) == 2
    assert {o["status"] for o in outcomes} == {"still_found"}


def test_one_of_five_edited_leaves_four():
    base = [{"name": f"s{i}", "text": f"Section {i}. The sample was {10 + i} students."} for i in range(6)]
    previous = carry_over.clean([{"severity": "Moderate", "part": "Evidence Consistency", "label": f"problem {i}",
                                  "anchors": [{"section": "s0", "hash": carry_over.hash_text("Section 0.")},
                                              {"section": f"s{i}", "hash": carry_over.hash_text(f"The sample was {10 + i} students.")}]}
                                 for i in range(1, 6)])
    edited = [dict(s) for s in base]
    edited[3]["text"] = "Section 3. The sample was 13 respondents in total."   # the author edits one sentence
    flow = []
    outcomes = carry_over.apply(flow, edited, previous)
    status = {o["label"]: o["status"] for o in outcomes}
    assert status["problem 3"] == "addressed"
    assert [status[f"problem {i}"] for i in (1, 2, 4, 5)] == ["carried"] * 4
    assert sum(len(p["explanation"]["recommendations"]) for p in flow) == 4


def test_an_edited_or_missing_section_is_never_carried_and_nothing_unsafe_is_accepted():
    secs = sections(ANDROID_OK, P_OK)
    gone = carry_over.clean([{"severity": "Minor", "anchors": [{"section": "removed section", "hash": "abc"}], "label": "x"}])
    assert [o["status"] for o in carry_over.apply([], secs, gone)] == ["not_compared"]
    assert carry_over.clean([{"severity": "Huge", "anchors": [{"section": "a", "hash": "abc"}]}]) is None
    assert carry_over.clean([{"severity": "Minor", "anchors": [{"section": "a", "hash": "NOT A HASH!"}]}]) is None
    assert carry_over.clean("not json") is None and carry_over.clean(None) is None
