import pytest

from services.v7_scan import calibrate, model_averages


def pair(overall):
    return {"scores": {"overall_coherence": overall, "objectives_alignment": overall, "methodology_fit": overall,
                       "numeric_consistency": overall, "claim_support": overall}, "numeric_applicable": True}


def test_calibration_curve_anchors_and_monotonic():
    assert calibrate(0.0) == 0.0 and calibrate(0.15) == 0.0 and calibrate(0.9) == 1.0
    assert calibrate(0.45) == pytest.approx(0.60) and calibrate(0.65) == pytest.approx(0.86)
    values = [calibrate(x / 100) for x in range(0, 101)]
    assert values == sorted(values)


def test_typical_writing_scores_well_and_unrelated_text_does_not():
    # the legacy `dimensions` field: the model's calibrated average per category (the score itself is manuscript_score)
    assert model_averages([pair(0.65)] * 5)[0]["claim_support"] == pytest.approx(0.86)
    assert model_averages([pair(0.84)] * 5)[0]["claim_support"] == 1.0
    assert model_averages([pair(0.1)] * 5)[0]["claim_support"] == 0.0
