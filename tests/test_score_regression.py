"""The scores of a recorded paper, so a change to the scoring rules can never go unnoticed (scoring-2026-12-09).

The golden file was recorded on purpose when the neighbour checks were removed (owner decision 2026-12-09). It keeps the result of the
rules before that change (paper 11 with its neighbour pairs, scoring-2026-12-02.5, recorded from the code before this change) so the
difference is visible. Re-record it only when the scoring rules are changed on purpose, with a new SCORING_VERSION."""
import copy
import json
from pathlib import Path

from services.v7_scan import SCORING_VERSION, manuscript_score

FIXTURES = Path(__file__).parent / "fixtures"


def paper11_cross_pairs():
    pairs = json.loads((FIXTURES / "paper11_pairs.json").read_text(encoding="utf-8"))["pairs"]
    return copy.deepcopy([p for p in pairs if p.get("adjacent") is False])


def compute():
    pairs = paper11_cross_pairs()
    score, breakdown = manuscript_score(pairs)
    return {"scoring_version": SCORING_VERSION, "paper11_cross_pairs": {
        "pairs": len(pairs), "score": score, "areas": {k: v.get("exact", v.get("score")) for k, v in breakdown.items()},
        "checks": {f"P{p['order']}:{cat}": [e["status"], e["rule"], e["credit"], e.get("severity"), e["counted"]]
                   for p in pairs for cat, e in p["score_trace"]["checks"].items()}}}


def test_paper_11_scores_as_recorded():
    golden = json.loads((FIXTURES / "score_regression_golden.json").read_text(encoding="utf-8"))
    recorded = {key: golden[key] for key in ("scoring_version", "paper11_cross_pairs")}
    assert json.loads(json.dumps(compute())) == recorded


def test_the_result_before_the_neighbour_checks_were_removed_is_kept_for_comparison():
    golden = json.loads((FIXTURES / "score_regression_golden.json").read_text(encoding="utf-8"))
    before = golden["before_neighbour_removal"]
    assert before["scoring_version"] == "scoring-2026-12-02.5" and before["pairs"] == 13 and before["score"] == 95.0
    assert golden["paper11_cross_pairs"]["score"] == 97.0
