"""One planted recommendation is fixed and the paper is scanned again (2026-12-18), with the real fixed version rule.

The Resync thesis states its lowest Android version three ways ("Android 7.0" in the Finding Sheet, "8.0 and above" and "Android 9+" in the
Network Design). The version rule (a fixed rule, no AI) charges that as one Moderate problem. Here it sits among four problems found by the AI
review: five recommendations. The author makes the three statements agree, the paper is scanned again, and the AI review happens to report only
one of its four problems again. Expected, from the real scoring formula: the version recommendation is gone, the four others stay, and the score
rises by exactly the points of the version problem (5), not more."""
import pytest

from services import carry_over, overall_score, v7_scan
from services.full_check import _add_finding, _ensure_pair

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


AI_PROBLEMS = [("A1", "Critical"), ("A2", "Moderate"), ("A3", "Moderate"), ("A4", "Minor")]   # 15 + 5 + 5 + 1 = 26 points


def paper(fixed=False):
    secs = [{"name": "intro", "text": " ".join(f"Aim {tag} is stated here." for tag, _ in AI_PROBLEMS)}]
    secs += [{"name": f"part {tag}", "text": f"Claim {tag} is made here. Other text."} for tag, _ in AI_PROBLEMS]
    secs.append({"name": "network design", "text": (
        "The researchers chose Windows and Android OS, version 8.0 and above, for compatibility with the devices used by the target users. "
        f"Standard desktop configurations are sufficient, and mobile devices (Android {'8.0+' if fixed else '9+'} or iOS 13+, 2GB RAM) running updated web browsers are sufficient.")})
    secs.append({"name": "finding sheet", "text": f"The device must run Android {'8.0 (Oreo)' if fixed else '7.0 (Nougat)'} or later."})
    return secs


def conflict(tag):
    return {"a": {"section": "intro", "quote": f"Aim {tag} is stated here.", "statement": f"aim {tag}"},
            "b": {"section": f"part {tag}", "quote": f"Claim {tag} is made here.", "statement": f"claim {tag}"},
            "fix": {"section": f"part {tag}", "quote": f"Claim {tag} is made here.", "statement": f"claim {tag}"},
            "what": f"Problem {tag}", "why": f"{tag} contradicts the aim.", "category": "claims"}


def scan(secs, ai_reports, previous=None):
    flow = []
    for index, (tag, grade) in enumerate(AI_PROBLEMS, 1):
        if tag in ai_reports:
            _add_finding(_ensure_pair(flow, secs, 0, index), secs, conflict(tag), grade, None)
    v7_scan.apply_version_conflicts(flow, secs)                       # the real fixed rule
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


def test_five_recommendations_fix_the_version_one_rescan_leaves_four_and_adds_exactly_its_points():
    first = paper()
    score, rows, _ = scan(first, {t for t, _ in AI_PROBLEMS})
    assert len(rows) == 5 and sum(r["points"] for r in rows) == 31.0 and score == 69.0
    version = [r for r in rows if "Android" in " ".join(item.get("what", "") for item in r["evidence"]) or {"network design", "finding sheet"} == {r["section_a"], r["section_b"]}]
    assert len(version) == 1 and version[0]["points"] == 5.0 and version[0]["severity"] == "Moderate"

    memory = remembered(rows, first)
    revised = paper(fixed=True)                                       # only the three Android statements change
    score_after, rows_after, outcomes = scan(revised, {"A2"}, previous=memory)   # the AI reports one of its four again
    assert len(rows_after) == 4 and sum(r["points"] for r in rows_after) == 26.0
    assert not any({"network design", "finding sheet"} == {r["section_a"], r["section_b"]} for r in rows_after)   # the version problem is gone
    assert score_after == score + 5.0 == 74.0
    assert sorted(o["status"] for o in outcomes) == ["addressed", "carried", "carried", "carried", "still_found"]


def test_the_version_problem_stays_when_only_one_of_the_three_statements_is_changed():
    first = paper()
    _, rows, _ = scan(first, {t for t, _ in AI_PROBLEMS})
    half = paper(fixed=True)
    half[-1] = paper()[-1]                                            # the Finding Sheet keeps "Android 7.0"
    score, rows_after, _ = scan(half, {t for t, _ in AI_PROBLEMS}, previous=remembered(rows, first))
    assert len(rows_after) == 5 and score == 69.0                     # 7.0 against 8.0 is still one version problem: nothing is credited


def _version_recommendations(secs):
    flow = []
    v7_scan.apply_version_conflicts(flow, secs)
    return [rec for pair in flow for rec in (pair["explanation"] or {}).get("recommendations", [])]


def test_every_version_recommendation_is_copy_ready_and_applying_them_all_settles_the_problem():
    secs = paper()
    recs = _version_recommendations(secs)
    assert len(recs) == 2 and all(r["kind"] == "edit" for r in recs)            # the 7.0 sentence and the "9+" sentence
    for rec in recs:
        text = next(s for s in secs if s["name"] == rec["section"])["text"]
        assert rec["original_sentence"] in text                                 # location: the exact sentence, in its section
        revised = rec["recommended_revision"]
        assert revised != rec["original_sentence"] and "8.0" in revised         # only the number the paper itself already states
        assert "Nougat" not in revised                                          # the old version's codename is not left beside the new number
        assert rec["reason"] and rec["reason"] not in revised                   # the explanation is kept apart from the text to copy
        secs = [dict(s, text=s["text"].replace(rec["original_sentence"], revised)) if s["name"] == rec["section"] else s for s in secs]
    assert _version_recommendations(secs) == []                                 # pasted in, the version problem is gone
    assert scan(secs, {t for t, _ in AI_PROBLEMS})[0] == 74.0                   # the score gains exactly the 5 points of that problem


def test_a_renamed_copy_with_other_sections_changed_still_carries_and_clears_the_same_problems():
    """The file name is never used: only the quoted sentences are compared. The author saves the paper under another name, adds a front
    section the first paper did not have and moves the sections around; the kept problems are still found by their sentences."""
    first = paper()
    _, rows, _ = scan(first, {t for t, _ in AI_PROBLEMS})
    memory = remembered(rows, first)
    other = paper(fixed=True)
    other = [{"name": "value proposition", "text": "A new front section. It states no problem."}] + list(reversed(other))   # new section, new order
    score, rows_after, outcomes = scan(other, set(), previous=memory)
    assert sorted(o["status"] for o in outcomes) == ["addressed", "carried", "carried", "carried", "carried"]
    assert len(rows_after) == 4 and score == 74.0
