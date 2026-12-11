"""Characterization of what the pipeline does TODAY on a fixed paper, so that "all scoring profiles OFF = identical" can be checked
(scoring-profiles work, Step 0.5). It records, for tests/fixtures/characterization_paper.json:
  1. the pairs the rules select, in order;
  2. the text window of each side of each pair (the 170-word start window the model reads, from services.pairing AND
     services.v7_logic, which must agree) and the text the figure check looks at (figure_windows);
  3. the numeric path for each pair: the model's numeric head, whether figures were found in the model window and in the whole
     sections, every fixed-rule finding (headcount, statistics, number-as-words, significance wording), and what the numeric check
     earned, with its rule (including `no_figure_conflict`);
  4. the overall score and the four areas.
No model and no AI are run: the model scores are written into the fixture, and a pair no rule flagged counts as "reviewed, clean"
(except one pair left unreviewed, to keep the estimated path in the snapshot).

Re-record only on purpose: RECORD_CHARACTERIZATION=1 python -m pytest tests/test_characterization.py"""
import copy
import json
import os
from pathlib import Path

from services import numbers_v2, pairing, scoring_profiles, v7_logic, v7_scan
from services.v7_scan import assemble_flow, manuscript_score

FIXTURES = Path(__file__).parent / "fixtures"
UNREVIEWED = (0, 4)   # abstract | methodology: no AI verdict, so the model rating decides (rule `ai_failed`)


def load():
    return json.loads((FIXTURES / "characterization_paper.json").read_text(encoding="utf-8"))


def run_current_pipeline(paper=None, rules=None):
    """The scoring path with the model scores taken from the fixture. `rules` can add a transformation of the flow (used by later tests)."""
    paper = paper or load()
    sections = copy.deepcopy(paper["sections"])
    roles = {s["name"]: s["role"] for s in sections}
    selected = pairing.rule_pairs(sections, roles)
    ml_pairs = [{"index_a": i, "index_b": j, "scores": dict(paper["model_scores"][f"{i}|{j}"])} for i, j in selected]
    flow = assemble_flow(sections, ml_pairs)
    v7_scan.apply_figure_conflicts(flow, sections)
    v7_scan.apply_stat_conflicts(flow, sections)
    v7_scan.apply_words_digits_conflicts(flow, sections)
    v7_scan.apply_significance_conflicts(flow, sections)
    v7_scan.apply_nonsignificant_claim_conflicts(flow, sections)
    if scoring_profiles.enabled("numbers_v2"):   # a candidate profile: never runs unless switched on
        numbers_v2.apply_numbers_v2(flow, sections, roles)
    for pair in flow:   # a pair no rule flagged was reviewed and found clean, except the one left unreviewed
        if pair["explanation"] is None and (pair["index_a"], pair["index_b"]) != UNREVIEWED:
            pair["severity"], pair["failed_dimension"] = "None", "none"
        elif pair["explanation"]:
            pair["severity"] = pair["explanation"]["severity"]
            pair["failed_dimension"] = pair["explanation"]["failed_dimension"]
    score, breakdown = manuscript_score(flow)
    return sections, roles, selected, flow, score, breakdown


def snapshot(paper=None):
    sections, roles, selected, flow, score, breakdown = run_current_pipeline(paper)
    pairs = []
    for pair in flow:
        i, j = pair["index_a"], pair["index_b"]
        a, b = sections[i]["text"], sections[j]["text"]
        fa, fb = v7_scan.figure_windows(sections, i, j)
        explanation = pair["explanation"] or {}
        numeric = pair["score_trace"]["checks"]["evidence_consistency"]
        pairs.append({
            "pair": [sections[i]["name"], sections[j]["name"]],
            "windows": {"a": pairing.head_window(a), "b": pairing.head_window(b),
                        "worker_a": v7_logic.head_window(a), "worker_b": v7_logic.head_window(b),
                        "figure_a": fa, "figure_b": fb},
            "numeric": {"model_head": pair["scores"]["numeric_consistency"], "numeric_applicable": pair["numeric_applicable"],
                        "figures_in_sections": pair["figures_in_sections"],
                        "rule_findings": [f"{f['what']} | {f['quote']}" for f in explanation.get("highlighted_inconsistencies", [])],
                        "severity": pair["severity"], "failed_dimension": pair["failed_dimension"],
                        "check": [numeric["status"], numeric["rule"], numeric["credit"], numeric["counted"]]},
        })
    return {"scoring_version": v7_scan.SCORING_VERSION, "rules_version": pairing.RULES_VERSION,
            "selected_pairs": [[sections[i]["name"], sections[j]["name"]] for i, j in selected],
            "pairs": pairs, "score": score,
            "areas": {k: [v.get("score"), v.get("exact"), v.get("items"), v.get("passed")] for k, v in breakdown.items()}}


GOLDEN = FIXTURES / "characterization_golden.json"


def test_current_behaviour_is_unchanged():
    now = json.loads(json.dumps(snapshot()))
    if os.environ.get("RECORD_CHARACTERIZATION") == "1":
        GOLDEN.write_text(json.dumps(now, indent=1, ensure_ascii=False), encoding="utf-8")
    assert now == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_snapshot_exercises_each_numeric_path():
    """The fixture must keep covering the paths the profiles will change, or the comparison above proves nothing."""
    pairs = json.loads(GOLDEN.read_text(encoding="utf-8"))["pairs"]
    rules = {p["numeric"]["check"][1] for p in pairs}
    assert {"no_figure_conflict", "contradiction", "no_figures", "ai_failed"} <= rules
    assert any("respondents" in " ".join(p["numeric"]["rule_findings"]) for p in pairs)   # the 120 / 150 headcount
    assert len(pairs) == 28
    assert all(p["windows"]["a"] == p["windows"]["worker_a"] and p["windows"]["b"] == p["windows"]["worker_b"] for p in pairs)
