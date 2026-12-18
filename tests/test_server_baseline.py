"""The rescan baseline comes from the person's own saved report on the server, never from the browser (2026-12-18)."""
import asyncio

import pytest

from services import carry_over, overall_score, proof_gate, v7_scan
from services.db_service import RUN_CREATED, RUN_ID, RUN_RESULT, RUN_STATUS
from tests.test_rescan_score import PROBLEMS, paper, report

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)


class Query:
    def __init__(self, rows):
        self.rows, self.columns = rows, None

    def select(self, columns): self.columns = columns; return self
    def eq(self, column, value): self.rows = [r for r in self.rows if r.get(column) == value]; return self
    def order(self, column, desc=False): self.rows = sorted(self.rows, key=lambda r: r[column], reverse=desc); return self
    def limit(self, count): self.rows = self.rows[:count]; return self

    def execute(self):
        keep = [c.strip() for c in self.columns.split(",")]
        return type("Response", (), {"data": [{c: r.get(c) for c in keep} for r in self.rows]})()


class Client:
    """A stand-in for Supabase holding the saved reports of every person."""
    def __init__(self, rows): self.rows, self.calls = rows, 0
    def table(self, name): self.calls += 1; return Query(list(self.rows))


def saved(run, user, when, secs, rows, status="completed"):
    return {RUN_ID: run, "user_id": user, RUN_CREATED: when, RUN_STATUS: status,
            RUN_RESULT: {"manuscript_sections": secs, "scoring": {"ledger": rows}, "manuscript_flow": []}}


def first_report():
    secs = paper()
    score, rows, _ = report(secs, {t for t, _ in PROBLEMS})
    return secs, rows, score


def rescan(client, user, secs_after, ai_reports=frozenset(), run="new"):
    baseline = asyncio.run(carry_over.server_baseline(client, user, run, secs_after))
    findings = baseline["findings"] if baseline else None
    carry_over.BASELINE.set(baseline)
    score, rows, outcomes = report(secs_after, set(ai_reports), previous=findings)
    return baseline, score, rows, outcomes


def test_two_devices_get_the_same_baseline_and_the_same_result():
    secs, rows, score = first_report()
    client = Client([saved("r1", "u1", "2026-12-18T09:00:00", secs, rows)])
    revised = paper(edited={"C1"})
    laptop = rescan(client, "u1", revised, {"M1"})
    phone = rescan(client, "u1", revised, {"M1"})                    # nothing but the saved report is used: no browser state exists
    assert laptop[1] == phone[1] == score + 15.0 == 60.0
    assert [(r["section_a"], r["section_b"], r["points"]) for r in laptop[2]] == [(r["section_a"], r["section_b"], r["points"]) for r in phone[2]]
    assert laptop[0]["run_id"] == phone[0]["run_id"] == "r1"


def test_an_unedited_sentence_keeps_its_problem_and_an_edited_one_is_read_fresh():
    secs, rows, _ = first_report()
    client = Client([saved("r1", "u1", "2026-12-18T09:00:00", secs, rows)])
    _, score, rows_after, outcomes = rescan(client, "u1", paper(edited={"C1"}))
    assert sorted(carry_over.PUBLIC_STATUS[o["status"]] for o in outcomes) == ["resolved"] + ["unresolved"] * 4
    assert len(rows_after) == 4 and score == 60.0
    _, score_none, rows_none, _ = rescan(client, "u1", paper(edited={t for t, _ in PROBLEMS}))
    assert rows_none == [] and score_none == 100.0                    # every quoted sentence edited: nothing is kept


def test_another_paper_is_never_used_as_the_baseline():
    secs, rows, _ = first_report()
    other = [{"name": "intro", "text": "A completely different paper about rivers. " * 8}, {"name": "part X", "text": "It talks about water and rocks only. " * 8}]
    # the unrelated paper was scanned LAST, so "the latest report" would be wrong; the same person's other report is the right one
    client = Client([saved("r1", "u1", "2026-12-18T09:00:00", secs, rows), saved("r2", "u1", "2026-12-18T10:00:00", other, [])])
    baseline, score, _, _ = rescan(client, "u1", paper(edited={"C1"}))
    assert baseline["run_id"] == "r1" and score == 60.0
    only_other = Client([saved("r2", "u1", "2026-12-18T10:00:00", other, [])])
    assert rescan(only_other, "u1", paper())[0] is None


def test_another_persons_report_of_the_same_text_is_never_read():
    secs, rows, _ = first_report()
    client = Client([saved("r1", "someone-else", "2026-12-18T09:00:00", secs, rows)])
    baseline, score, rows_after, _ = rescan(client, "u1", paper())
    assert baseline is None and rows_after == [] and score == 100.0   # u1 has no earlier report: a normal scan, nothing carried


def test_a_problem_the_ai_reports_again_is_counted_once_and_a_carried_one_is_not_labelled_on_the_page():
    secs, rows, _ = first_report()
    client = Client([saved("r1", "u1", "2026-12-18T09:00:00", secs, rows)])
    baseline, score, rows_after, outcomes = rescan(client, "u1", paper(), {"C1", "C2", "M1"})   # nothing edited, the AI finds three again
    assert score == 45.0 and len(rows_after) == 5                     # five problems, 55 points: no duplicate and no extra deduction
    assert sorted(o["status"] for o in outcomes) == ["carried", "carried", "still_found", "still_found", "still_found"]


def test_nothing_on_the_page_says_a_finding_was_carried_but_the_saved_report_records_it():
    secs, rows, _ = first_report()
    findings = carry_over.findings_from_report({"manuscript_sections": secs, "scoring": {"ledger": rows}, "manuscript_flow": []})
    flow, sections = [], paper()
    from services.full_check import _ensure_pair
    pair = _ensure_pair(flow, sections, 0, 1)
    outcomes = carry_over.apply(flow, sections, findings[:1])
    carried = flow[0]["explanation"]
    text = repr(carried["highlighted_inconsistencies"]) + repr(carried["recommendations"])
    assert "previous scan" not in text.lower() and "carried over" not in text.lower() and all("source" not in r for r in carried["recommendations"])
    assert all(h["carried_over"] is True for h in carried["highlighted_inconsistencies"])   # the backend can still tell
    summary = carry_over.summary(outcomes, flow, sections, findings[:1])
    assert summary["findings"][0]["origin"] == "carried_over" and summary["findings"][0]["quotes"]   # exact quotes kept for the record


def test_a_carried_finding_survives_the_proof_gate():
    secs, rows, _ = first_report()
    findings = carry_over.findings_from_report({"manuscript_sections": secs, "scoring": {"ledger": rows}, "manuscript_flow": []})
    flow, sections = [], paper()
    from services.full_check import _ensure_pair
    _ensure_pair(flow, sections, 0, 1)
    carry_over.apply(flow, sections, findings[:1])
    flow[0]["severity"], flow[0]["failed_dimension"] = flow[0]["explanation"]["severity"], flow[0]["explanation"]["failed_dimension"]
    held = proof_gate.apply(flow, sections, {})
    assert flow[0]["severity"] == "Critical" and not held["to_check"]


def test_no_report_no_database_and_a_failed_read_all_fall_back_to_a_normal_scan():
    secs = paper()
    assert asyncio.run(carry_over.server_baseline(Client([]), "u1", "new", secs)) is None            # a first scan
    assert asyncio.run(carry_over.server_baseline(Client([]), "", "new", secs)) is None              # no signed-in person
    class Broken:
        def table(self, name): raise RuntimeError("database down")
    assert asyncio.run(carry_over.server_baseline(Broken(), "u1", "new", secs)) is None              # a read that fails never fails the scan
    failed = Client([saved("r1", "u1", "2026-12-18T09:00:00", secs, first_report()[1], status="failed")])
    assert asyncio.run(carry_over.server_baseline(failed, "u1", "new", secs)) is None                # only completed reports count
    no_score = saved("r1", "u1", "2026-12-18T09:00:00", secs, first_report()[1])
    no_score[RUN_RESULT]["scoring"]["no_score"] = True
    assert asyncio.run(carry_over.server_baseline(Client([no_score]), "u1", "new", secs)) is None    # a report with no score is no baseline


def test_the_whole_rescan_through_the_proof_gate_scores_60_not_95():
    """In production the proof gate runs after the baseline is applied (profile proof_v1). It once held every carried finding back as
    'from an earlier version and not re-checked', so a rescan lost them all: 45 -> 95 instead of 45 -> 60 (found 2026-12-18)."""
    from services.full_check import _add_finding, _ensure_pair
    from tests.test_rescan_score import conflict
    secs, rows, score = first_report()
    findings = carry_over.findings_from_report({"manuscript_sections": secs, "scoring": {"ledger": rows}, "manuscript_flow": []})
    revised = paper(edited={"C1"})
    flow = []
    _add_finding(_ensure_pair(flow, revised, 0, 4), revised, conflict(revised, "M1"), "Moderate", None)   # the new reading finds one again
    outcomes = carry_over.apply(flow, revised, findings)
    for pair in flow:
        pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    held = proof_gate.apply(flow, revised, {})
    v7_scan.manuscript_score(flow)
    problems = [r for r in overall_score.ledger(flow) if r["result"] == "problem"]
    assert not held["to_check"]
    assert len(problems) == 4 and 100.0 - overall_score.points_lost(flow) == score + 15.0 == 60.0
    assert sorted(o["status"] for o in outcomes) == ["addressed", "carried", "carried", "carried", "still_found"]
