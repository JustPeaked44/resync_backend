"""Profile penalty_v1: points off per verified finding (Minor 1, Moderate 5, Critical 15)."""
from services import v7_scan

NAMES = v7_scan.DIMENSION_NAMES


def pair(order, part=None, severity="None", roles=("objectives", "findings")):
    return {"order": order, "section_a": f"A{order}", "section_b": f"B{order}",
            "roles": {"section_a": roles[0], "section_b": roles[1]}, "severity": severity,
            "failed_dimension": part or "none", "numeric_applicable": True,
            "scores": {"overall_coherence": 0.6, "objectives_alignment": 0.6, "methodology_fit": 0.6,
                       "numeric_consistency": 0.6, "claim_support": 0.6},
            "explanation": {"severity": severity, "failed_dimension": part or "none"}}


def score(monkeypatch, pairs, profile="penalty_v1"):
    monkeypatch.setenv("SCORING_PROFILES", profile)
    return v7_scan.manuscript_score(pairs)


def test_each_grade_takes_its_own_points(monkeypatch):
    for severity, area in (("Minor", 99.0), ("Moderate", 95.0), ("Critical", 85.0)):
        _, breakdown = score(monkeypatch, [pair(1, "objectives_alignment", severity)])
        entry = breakdown[NAMES["objectives_alignment"]]
        assert entry["score"] == area and entry["basis"] == "severity_penalty" and entry["penalty"] == 100 - area


def test_every_finding_counts_even_when_pairs_share_a_check(monkeypatch):
    pairs = [pair(1, "claim_support", "Moderate"), pair(2, "claim_support", "Minor"), pair(3)]
    _, breakdown = score(monkeypatch, pairs)
    entry = breakdown[NAMES["claim_support"]]
    assert entry["score"] == 94.0 and sorted(d["points"] for d in entry["deductions"]) == [1.0, 5.0]
    assert len(entry["failures"]) == 2


def test_the_overall_is_the_average_of_the_areas_rounded_up(monkeypatch):
    pairs = [pair(1, "objectives_alignment", "Minor"), pair(2, "methodology_fit", "Moderate", ("literature", "methodology")),
             pair(3, "numeric_consistency", "Moderate", ("methodology", "results"))]
    overall, breakdown = score(monkeypatch, pairs)
    assert [breakdown[NAMES[k]]["score"] for k in ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")] == [99, 95, 95, 100]
    assert overall == 98


def test_a_low_rating_with_no_review_is_not_a_perfect_area(monkeypatch):
    unreviewed = pair(1)
    unreviewed.update(severity=None, explanation=None)
    _, breakdown = score(monkeypatch, [unreviewed])
    assert breakdown[NAMES["claim_support"]]["score"] == "N/A"


def test_off_by_default(monkeypatch):
    _, breakdown = score(monkeypatch, [pair(1, "objectives_alignment", "Minor")], "")
    entry = breakdown[NAMES["objectives_alignment"]]
    assert entry["basis"] == "points_over_checks" and entry["score"] == 50.0
    assert "Loses half" in v7_scan.severity_rulebook()["Minor"]


def test_the_rulebook_says_the_points(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "penalty_v1")
    assert v7_scan.severity_rulebook()["Minor"].endswith("Takes 1 point off the area.")
    assert v7_scan.severity_rulebook()["Critical"].endswith("Takes 15 points off the area.")
