"""The progress bar follows the scan's real steps (services/scan_progress.py, 2026-11-30)."""
from services import gemini, scan_progress


def test_progress_follows_the_steps_and_the_ai_requests_and_never_goes_back(monkeypatch):
    sent = {"n": 0}
    monkeypatch.setattr(gemini, "scan_requests", lambda scan_id=None: sent["n"])
    scan_progress.mark("s1", "reading")
    assert scan_progress.percent("s1") == 3
    scan_progress.mark("s1", "ai", expected_requests=10)
    assert scan_progress.percent("s1") == 35
    sent["n"] = 5
    assert scan_progress.percent("s1") == 62                 # half the AI requests: 35 + (90 - 35) / 2 = 62.5, rounded
    sent["n"] = 0                                             # the scan's request counts are forgotten once logged
    assert scan_progress.percent("s1") == 62                 # ...but the bar never goes back
    sent["n"] = 50
    assert 85 < scan_progress.percent("s1") <= 90          # more requests than expected: the AI part is nearly full but still edging forward
    sent["n"] = 80
    assert scan_progress.percent("s1") > 85
    scan_progress.mark("s1", "saving")
    assert scan_progress.percent("s1") == 97
    scan_progress.clear("s1")
    assert scan_progress.percent("s1") is None and scan_progress.percent("unknown") is None


def test_the_expected_number_of_ai_requests_grows_with_the_paper():
    assert scan_progress.expected_ai_requests(14, 6) == 2 + 3 + 4
    assert scan_progress.expected_ai_requests(91, 17) > scan_progress.expected_ai_requests(14, 6)
