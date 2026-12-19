"""A paper is scanned, revised and scanned again, through the whole pipeline (2026-12-19).

Real .docx revisions go through main._execute_scan_pipeline against a fake analysis_run table, so the answer, the saved row and the
rescan record can be checked against one another. No AI is asked: the review is stubbed as "aligned", so every problem here comes from the
fixed rules (a minimum Android version stated two ways is a Moderate problem, 5 points; a number written two ways is Minor, 1 point).

What the replay found: the rescan record was built before the pairings were scored, so it showed "now 0" and could never count a new
issue, while the score itself was right. The record is now built from the same verdicts as the score."""
import asyncio
import io
import json
from types import SimpleNamespace

import httpx
import pytest

import main
from services import gemini, objectives, pairing, v7_explain
from services.db_service import RUN_CREATED, RUN_ID, RUN_RESULT, RUN_STATUS, RUN_TABLE

PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"
FILL = (" The study describes its setting, its respondents and its procedure in ordinary sentences, so that this part is long enough to be a"
        " real part of the paper and not a label, and every statement in it is meant to be read together with the parts around it.")
NEW_MINOR = " The pilot questionnaire was answered by twelve (13) respondents."


def manuscript(methods_version="7.0 (Nougat)", results_version="8.0 (Oreo)", extra=""):
    from docx import Document
    doc = Document()
    parts = [
        ("Abstract", "This study builds a mobile application for a school and tests it with its users." + FILL),
        ("Introduction", "Schools keep records by hand and the application is meant to replace that work." + FILL),
        ("Objectives of the Study", "The general objective is to build a records application. The specific objectives are to design it, to build it and to test it." + FILL),
        ("Methodology", f"The device must run Android {methods_version} or later." + FILL + extra),
        ("Results and Discussion", f"The testers used devices that run Android {results_version} or later." + FILL),
        ("Conclusion", "The application was built and tested with its users as planned." + FILL),
    ]
    for title, body in parts:
        doc.add_heading(title, level=1)
        doc.add_paragraph(body)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


class Table:
    def __init__(self, rows, name):
        self.rows, self.name, self.filters, self.mode, self.payload, self.sort, self.cap, self.one = rows, name, [], "select", None, None, None, False

    def select(self, *_):
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def order(self, column, desc=False):
        self.sort = (column, desc)
        return self

    def limit(self, count):
        self.cap = count
        return self

    def update(self, payload):
        self.mode, self.payload = "update", payload
        return self

    def single(self):
        self.one = True
        return self

    def execute(self):
        if self.name != RUN_TABLE:
            return SimpleNamespace(data={} if self.one else [])
        hit = [row for row in self.rows if all(row.get(c) == v for c, v in self.filters)]
        if self.mode == "update":
            for row in hit:
                row.update(self.payload)
            return SimpleNamespace(data=[dict(row) for row in hit])
        if self.sort:
            hit.sort(key=lambda row: row.get(self.sort[0]) or "", reverse=self.sort[1])
        hit = hit[:self.cap] if self.cap else hit
        return SimpleNamespace(data=(dict(hit[0]) if hit else {}) if self.one else [dict(row) for row in hit])


class Workflow:
    """One person's runs, saved the way the server saves them."""

    def __init__(self):
        self.rows, self.count = [], 0

    def client(self):
        rows = self.rows
        return SimpleNamespace(table=lambda name: Table(rows, name))

    def scan(self, content):
        self.count += 1
        run = f"run{self.count}"
        self.rows.append({RUN_ID: run, "user_id": "u1", RUN_STATUS: "processing", RUN_CREATED: f"2026-12-19T10:{self.count:02d}:00", RUN_RESULT: None})
        request = main.ScanRequest(user_id="u1", manuscript_title="Records app", filename="paper.docx")
        response = asyncio.run(main._execute_scan_pipeline(request, run, "ms", None, content, "paper.docx")).model_dump(mode="json")
        saved = next(row for row in self.rows if row[RUN_ID] == run)
        return Result(response, saved)


class Result:
    def __init__(self, response, saved):
        self.response, self.saved = response, saved
        self.score = response["overall_coherence_score"]
        self.rescan = ((response.get("ai_synthesis") or {}).get("review_status") or {}).get("rescan") or {}
        self.problems = [(r["severity"], r["points"]) for r in (response["scoring"] or {}).get("ledger", []) if r["result"] == "problem"]
        self.advice = [r["original_sentence"] for r in response["recommendations"]]

    def consistent(self):
        """The saved row, the response and the points account tell one story."""
        stored = self.saved[RUN_RESULT]
        assert self.saved[RUN_STATUS] == "completed"
        assert stored["overall_coherence_score"] == self.score
        assert (stored["ai_synthesis"]["review_status"].get("rescan") or {}) == self.rescan
        assert self.score == 100.0 - sum(points for _, points in self.problems)
        assert "_carry_outcomes" not in json.dumps(stored)
        if self.rescan:
            points = self.rescan["points"]
            assert points["now"] == 100.0 - self.score
            assert points["adjusted"] == 0.0
            assert points["now"] == round(points["before"] - points["recovered"] + points["new"], 2)


@pytest.fixture
def flow(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", PROFILES)
    monkeypatch.setenv("GEMINI_API_KEY", "stub-not-a-key")
    monkeypatch.setenv("FULL_CHECK", "off")
    monkeypatch.setenv("VERDICT_CACHE", "off")
    monkeypatch.setenv("GEMINI_RPM", "600000")
    workflow = Workflow()
    quiet = {"summary": "", "coherence_scores": {"overall": 1}, "highlighted_inconsistencies": [], "recommendations": [], "reference_list": [],
             "pairs": [], "comparisons": [], "objectives": [], "items": []}

    async def send(payload, key):
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(quiet)}]}}]}, request=httpx.Request("POST", "http://x"))

    async def aligned(items):
        found = {}
        for item in items:
            explanation = v7_explain.normalize_explanation({"severity": "None"}, item["scores"], item["role_a"], item["text_a"], item["role_b"],
                                                           item["text_b"], item["adjacent"])
            found[item["id"]] = v7_explain._finish_explanation(explanation, item["role_a"], item["text_a"], item["role_b"], item["text_b"])
        return found

    async def nothing(*_, **__):
        return {}

    def ml(items):
        roles = {section["name"]: section.get("role") for section in items}
        rating = {key: 0.4 for key in ("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")}
        return {"pairs": [{"index_a": a, "index_b": b, "scores": {**rating, "pair_weight": 1.0}, "culprits_a": [], "culprits_b": []}
                          for a, b in pairing.rule_pairs(items, roles)]}

    async def citations(*_, **__):
        return {"citations": [], "crossmatch": {}}

    async def save(**_):
        return {"status": "success"}

    async def notify(**_):
        return True

    monkeypatch.setattr(gemini, "_send", send)
    monkeypatch.setattr(v7_explain, "explain_batch", aligned)
    monkeypatch.setattr(v7_explain, "suggest_bridges_batch", nothing)
    monkeypatch.setattr(objectives, "scan_gate", lambda *_, **__: None)
    monkeypatch.setattr(main, "check_research_paper", lambda *_, **__: {"ok": True, "reason": ""})
    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", staticmethod(workflow.client))
    monkeypatch.setattr(main.DatabasePersistenceService, "save_scan_transaction", save)
    monkeypatch.setattr(main.ml_client, "analyze_v7", ml)
    monkeypatch.setattr(main.ml_client, "analyze_ai_text", lambda *_: {"overall_score": None, "section_scores": {}, "flagged_sections": [], "disclaimer": ""})
    monkeypatch.setattr(main.CitationAuditService, "audit_citations", citations)
    monkeypatch.setattr(main.NotificationDeliveryService, "send_scan_completion_alert", notify)
    monkeypatch.setattr(main.SectionCache, "find", lambda *_: nothing())
    monkeypatch.setattr(main.SectionCache, "save_in_background", lambda *_: None)
    return workflow


def test_the_first_scan_charges_the_version_problem_once(flow):
    first = flow.scan(manuscript())
    assert first.score == 95.0 and first.problems == [("Moderate", 5.0)]
    assert len(first.advice) == 1 and "Android" in first.advice[0]
    assert first.rescan == {}
    first.consistent()


def test_fixing_it_raises_the_score_by_its_points_and_removes_the_advice(flow):
    flow.scan(manuscript())
    fixed = flow.scan(manuscript(methods_version="8.0 (Oreo)"))
    assert fixed.score == 100.0 and fixed.problems == [] and fixed.advice == []
    assert (fixed.rescan["resolved"], fixed.rescan["unresolved"], fixed.rescan["new_issues"]) == (1, 0, 0)
    assert fixed.rescan["points"] == {"before": 5.0, "recovered": 5.0, "new": 0, "now": 0.0, "adjusted": 0.0}
    fixed.consistent()


def test_scanning_the_fixed_paper_again_awards_nothing_more(flow):
    flow.scan(manuscript())
    flow.scan(manuscript(methods_version="8.0 (Oreo)"))
    again = flow.scan(manuscript(methods_version="8.0 (Oreo)"))
    assert again.score == 100.0 and again.rescan == {}
    again.consistent()


def test_an_unchanged_problem_keeps_its_deduction_on_every_rescan(flow):
    flow.scan(manuscript())
    for _ in range(3):
        again = flow.scan(manuscript())
        assert again.score == 95.0 and again.problems == [("Moderate", 5.0)]
        assert (again.rescan["unresolved"], again.rescan["resolved"]) == (1, 0)
        assert again.rescan["points"]["recovered"] == 0 and again.rescan["points"]["now"] == 5.0
        again.consistent()


def test_a_fix_that_brings_a_new_problem_recovers_five_and_charges_one_once(flow):
    flow.scan(manuscript())
    revised = flow.scan(manuscript(methods_version="8.0 (Oreo)", extra=NEW_MINOR))
    assert revised.score == 99.0 and revised.problems == [("Minor", 1.0)]
    assert (revised.rescan["resolved"], revised.rescan["new_issues"]) == (1, 1)
    assert revised.rescan["points"] == {"before": 5.0, "recovered": 5.0, "new": 1.0, "now": 1.0, "adjusted": 0.0}
    revised.consistent()
    again = flow.scan(manuscript(methods_version="8.0 (Oreo)", extra=NEW_MINOR))   # the new one is now an earlier finding: no second charge
    assert again.score == 99.0 and again.rescan["new_issues"] == 0 and again.rescan["unresolved"] == 1
    again.consistent()
    one_point_fix = flow.scan(manuscript(methods_version="8.0 (Oreo)"))   # and fixing the 1-point one raises the score by exactly 1
    assert one_point_fix.score == 100.0 and one_point_fix.rescan["points"]["recovered"] == 1.0
    one_point_fix.consistent()


def test_a_fix_that_changes_another_version_leaves_the_problem_standing(flow):
    flow.scan(manuscript())
    partly = flow.scan(manuscript(results_version="9.0 (Pie)"))   # edited, still two different minimum versions
    assert partly.score == 95.0 and partly.problems == [("Moderate", 5.0)]
    assert partly.rescan["points"]["recovered"] == 0
    partly.consistent()
