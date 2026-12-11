"""Profile revisions_v1 (services/revision.py): the seven revision scenarios. The AI is faked, so these show what the code does with
an answer, not how well a real model judges a correction."""
import asyncio

import pytest

from services import objective_check, revision, scan_access
from services.v7_scan import manuscript_score

OS_NEED = "The device must run Android 7.0 or later."
OS_DESIGN = "The researchers chose Android version 8.0 and above for the app."
AIM = "The study aims to gather the common problems met by student researchers."
FILLER = ("The team built the mobile reviewer over two semesters with help from advisers. Users tried it in their own classes and "
          "wrote comments about speed, layout and wording that the team collected.")
BASE = {"objectives": f"{AIM} {FILLER}", "network design": f"{OS_DESIGN} The app syncs over the school network.",
        "finding sheet": f"{OS_NEED} It also needs a working camera.", "findings": f"Most users rated the app highly. {FILLER}"}
ROLES = {"objectives": "objectives", "network design": "methodology", "finding sheet": "methodology", "findings": "results"}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "revisions_v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")   # the AI itself is faked


def sections(**changes):
    texts = {**BASE, **{k.replace("_", " "): v for k, v in changes.items()}}
    return [{"name": name, "text": text, "role": ROLES[name]} for name, text in texts.items()]


def pair(order, a, b, found=None, dimension="none", severity="None"):
    names = list(BASE)
    explanation = {"severity": severity, "failed_dimension": dimension, "highlighted_inconsistencies": [], "recommendations": [],
                   "reference_list": [], "link_summary": "", "comparison": {"a_says": "", "b_says": ""}, "bridges": [],
                   "coherence_scores": {}}
    for category, section, quote in found or []:
        explanation["highlighted_inconsistencies"].append({"section": section, "quote": quote, "what": "w", "why": "y"})
        explanation["recommendations"].append({"section": section, "original_sentence": quote, "category": category, "issue": "differs",
                                               "recommended_revision": "make them agree", "kind": "edit"})
    return {"order": order, "index_a": a, "index_b": b, "section_a": names[a], "section_b": names[b], "adjacent": False,
            "scores": {k: 0.9 for k in ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")},
            "severity": severity, "failed_dimension": dimension, "numeric_applicable": True, "figures_in_sections": True,
            "roles": {"section_a": ROLES[names[a]], "section_b": ROLES[names[b]]}, "explanation": explanation}


def flow(android=True, aim=True):
    """What a scan finds: the Android conflict (figures) and an unanswered aim (context), or neither."""
    return [pair(1, 1, 2, [("numeric", "finding sheet", OS_NEED)], "numeric_consistency", "Moderate") if android else pair(1, 1, 2),
            pair(2, 0, 3, [("objectives", "objectives", AIM)], "objectives_alignment", "Minor") if aim else pair(2, 0, 3)]


def report(items, texts, run="run-1", **extra):
    overall, breakdown = manuscript_score(items)
    recommendations = [{**r, "pair_order": p["order"], "section_a": p["section_a"], "section_b": p["section_b"]}
                       for p in items for r in p["explanation"]["recommendations"]]
    return {"analysis_run_id": run, "overall_coherence_score": overall, "dimension_breakdown": breakdown,
            "manuscript_sections": [{"name": s["name"], "text": s["text"]} for s in texts], "manuscript_flow": items,
            "recommendations": recommendations, **extra}


def finish(items):
    for p in items:
        p["severity"], p["failed_dimension"] = p["explanation"]["severity"], p["explanation"]["failed_dimension"]
    return items


def rescan(monkeypatch, new_flow, new_sections, previous=None, answer=None):
    previous = previous or report(flow(), sections())
    asked = []

    async def fake(prompt):
        asked.append(prompt)
        return answer(prompt) if callable(answer) else answer

    monkeypatch.setattr(objective_check, "_ask", fake)
    revision.PREVIOUS.set((previous, new_sections))
    outcome = asyncio.run(revision.reconcile(new_flow, new_sections))
    overall, breakdown = manuscript_score(finish(new_flow))
    return outcome, breakdown, revision.record(outcome, previous, overall, breakdown), asked, previous


def statuses(outcome, kind):
    return sorted(item["category"] for item in outcome[kind])


def verdict(*rows):
    return {"items": [{"number": n, "verdict": v, "evidence": e, "severity": s, "remaining": "still differs", "fix": "finish it"}
                      for n, v, e, s in rows]}


def quotes(items):
    return [r["original_sentence"] for p in items for r in p["explanation"]["recommendations"]]


FIXED_OS = "Phones need Android 8.0 or newer, the same version the design names."


def test_a_complete_fix_removes_the_finding_and_gives_the_points_back(monkeypatch):
    new = flow(android=False)
    outcome, breakdown, record, asked, before = rescan(monkeypatch, new, sections(finding_sheet=f"{FIXED_OS} It also needs a camera."),
                                                       answer=verdict((1, "resolved", FIXED_OS, "Minor")))
    assert statuses(outcome, "resolved") == ["numeric"] and statuses(outcome, "unresolved") == ["objectives"]
    assert quotes(new) == [AIM]
    assert before["dimension_breakdown"]["evidence_consistency"]["score"] < 100 == breakdown["evidence_consistency"]["score"]
    assert record["scores"]["after"]["overall"] > record["scores"]["before"]["overall"]
    assert len(asked) == 1 and record["previous_run_id"] == "run-1"


def test_a_partial_fix_keeps_the_finding_with_a_lower_severity_and_new_advice(monkeypatch):
    half = "Phones need Android 7.0 or later, although 8.0 is preferred by the design."
    new = flow(android=False)
    outcome, breakdown, record, _, before = rescan(monkeypatch, new, sections(finding_sheet=half), answer=verdict((1, "partial", half, "Minor")))
    assert statuses(outcome, "partial") == ["numeric"] and outcome["partial"][0]["severity_now"] == "Minor"
    card = next(r for p in new for r in p["explanation"]["recommendations"] if r["category"] == "numeric")
    assert card["original_sentence"] == half and card["recommended_revision"] == "finish it"
    score = lambda b: b["evidence_consistency"]["score"]
    assert score(before["dimension_breakdown"]) < score(breakdown) < 100


def test_unrelated_edits_leave_the_findings_as_they_were_and_ask_nothing(monkeypatch):
    new = flow(android=False, aim=False)                                   # this time the AI mentioned neither
    outcome, breakdown, record, asked, before = rescan(monkeypatch, new, sections(findings=f"Nearly all users liked the app. {FILLER}"),
                                                       answer=verdict((1, "unresolved", "", "Minor")))
    assert statuses(outcome, "unresolved") == ["numeric", "objectives"] and not outcome["resolved"]
    assert sorted(quotes(new)) == sorted([AIM, OS_NEED])
    listed = asked[0].split("<findings>\n")[1].split("</findings>")[0]       # only the unanswered aim is asked about:
    assert len(asked) == 1 and "[context_alignment]" in listed and "[evidence_consistency]" not in listed
    for name in ("context_alignment", "evidence_consistency"):
        assert breakdown[name]["score"] == before["dimension_breakdown"][name]["score"]


def test_a_correction_in_other_words_is_recognised(monkeypatch):
    reworded = "Any handset from the Oreo release onward is supported, as the design intends."
    new = flow(android=False)
    outcome, *_ = rescan(monkeypatch, new, sections(finding_sheet=reworded), answer=verdict((1, "resolved", reworded, "Minor")))
    assert statuses(outcome, "resolved") == ["numeric"]


def test_an_edited_sentence_is_not_taken_as_fixed(monkeypatch):
    edited = "The handset must run Android 7.0 or a later release."
    new = flow(android=False)
    outcome, breakdown, *_ = rescan(monkeypatch, new, sections(finding_sheet=edited), answer=verdict((1, "unresolved", edited, "Moderate")))
    assert statuses(outcome, "unresolved") == ["numeric", "objectives"] and edited in quotes(new)
    assert breakdown["evidence_consistency"]["score"] < 100


def test_resolved_needs_something_to_show_for_it(monkeypatch):
    new = flow(android=False)                                              # another section changed; the figures did not
    outcome, *_ = rescan(monkeypatch, new, sections(findings="Different."), answer=lambda p: verdict((1, "resolved", "", "Minor")))
    assert not outcome["resolved"]


@pytest.mark.parametrize("answer", [None, {"items": []}])
def test_a_failed_recheck_never_removes_a_finding(monkeypatch, answer):
    new = flow(android=False)
    outcome, breakdown, *_ = rescan(monkeypatch, new, sections(finding_sheet="The handset needs a recent Android release."), answer=answer)
    assert statuses(outcome, "not_verified") == ["numeric"] and breakdown["evidence_consistency"]["score"] < 100


def test_a_new_inconsistency_made_while_fixing_another_is_reported(monkeypatch):
    broken = "The app does not need any network connection to work."
    new = flow(android=False)
    new.append(pair(3, 1, 3, [("claims", "network design", broken)], "claim_support", "Moderate"))
    outcome, *_ = rescan(monkeypatch, new, sections(finding_sheet=FIXED_OS, network_design=f"{OS_DESIGN} {broken}"),
                         answer=verdict((1, "resolved", FIXED_OS, "Minor")))
    assert statuses(outcome, "resolved") == ["numeric"] and statuses(outcome, "introduced") == ["claims"]


def test_an_unchanged_paper_is_not_asked_about_and_nothing_is_doubled(monkeypatch):
    new = flow()
    outcome, breakdown, record, asked, before = rescan(monkeypatch, new, sections())
    assert asked == [] and sorted(quotes(new)) == sorted([AIM, OS_NEED])
    assert statuses(outcome, "unresolved") == ["numeric", "objectives"] and not outcome["introduced"] and not outcome["newly_found"]
    assert record["scores"]["before"] == record["scores"]["after"]


def test_fixes_in_two_areas_move_only_those_scores(monkeypatch):
    answered = "The team gathered the common problems: unclear wording and slow loading."
    new = flow(android=False, aim=False)
    outcome, breakdown, record, *_ = rescan(
        monkeypatch, new, sections(finding_sheet=FIXED_OS, findings=f"{answered} {FILLER}"),
        answer=verdict((1, "resolved", FIXED_OS, "Minor"), (2, "resolved", answered, "Minor")))
    assert statuses(outcome, "resolved") == ["numeric", "objectives"]
    before, after = record["scores"]["before"], record["scores"]["after"]
    assert {k for k in before if before[k] != after[k]} == {"overall", "context_alignment", "evidence_consistency"}


def test_no_list_of_older_versions_is_kept(monkeypatch):
    *_, first, _, _ = rescan(monkeypatch, flow(android=False), sections(finding_sheet=FIXED_OS),
                             answer=verdict((1, "resolved", FIXED_OS, "Minor")))
    assert "history" not in first and "version" not in first and first["previous_run_id"] == "run-1"


def test_only_a_version_of_the_same_paper_is_compared_with():
    assert revision.similarity(sections(), sections(finding_sheet=FIXED_OS)) > revision.SAME_PAPER
    other = [{"name": "x", "text": "An unrelated study of rice yields under different amounts of water in the dry season."}]
    assert revision.similarity(sections(), other) < revision.SAME_PAPER


def test_a_locked_report_shows_counts_and_scores_but_no_text(monkeypatch):
    _, _, record, *_ = rescan(monkeypatch, flow(android=False), sections(finding_sheet=FIXED_OS),
                              answer=verdict((1, "resolved", FIXED_OS, "Minor")))
    view = scan_access.locked_scan_view({"access": {"unlocked": False}, "analysis_run_id": "r", "revision": record,
                                         "manuscript_sections": [], "ai_synthesis": {"summary": None}})["revision"]
    assert view["counts"]["resolved"] == 1 and view["scores"] and "Android" not in str(view)


def test_the_whole_pipeline_accounts_for_the_previous_report(monkeypatch):
    """Two scans through the real pipeline (AI and database faked): the second is told the first was an earlier version."""
    import sys
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    import test_v7_pipeline as harness
    import main
    monkeypatch.setattr(main, "check_research_paper", lambda *a, **k: {"ok": True})   # the harness's tiny sample paper
    first, _, _ = harness.build_scan(monkeypatch)
    assert first["recommendations"] and "revision" not in first        # nothing earlier to compare with

    async def earlier(*_):
        return {**first, "created_at": "2026-01-01T00:00:00+00:00"}

    monkeypatch.setattr(revision, "find_previous", earlier)
    again, captured, _ = harness.build_scan(monkeypatch)
    record = again["revision"]
    assert len(again["recommendations"]) == len(first["recommendations"])          # not doubled
    assert len(record["unresolved"]) == len(first["recommendations"]) and not record["resolved"] and not record["introduced"]
    assert record["previous_run_id"] == "run"
    assert "revision" not in again["ai_synthesis"]["review_status"]
    assert captured["row"]["analysis_run_result_json"]["revision"] == record if "row" in captured and "analysis_run_result_json" in captured["row"] else True
