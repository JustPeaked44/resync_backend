"""How far a running scan really is, for the progress bar (2026-11-30).

The bar used to be a curve over time only: it crawled towards 95% over about five minutes, so a scan that finished in two minutes
stood near 30% and then jumped to 100%. Each step of the scan now reports where it is, and the AI review, which takes most of the
time, moves the bar with every request it sends to Google. Kept in memory: a progress figure is only useful while the scan runs.
"""
import math
import time

from services import gemini

# Where each step starts, in percent. The AI review fills AI_START..AI_END as its requests go out.
STAGES = {"reading": 3, "parsing": 8, "rating": 15, "ai": 35, "scoring": 92, "saving": 97}
AI_START, AI_END = STAGES["ai"], STAGES["scoring"] - 2
FORGET_AFTER = 3600   # seconds: a finished or crashed scan's entry is dropped after this

_progress = {}   # scan id -> {"stage", "percent", "expected", "at"}


def mark(scan_id, stage, expected_requests=None):
    """Records that the scan reached `stage`. The percentage never goes back."""
    if not scan_id:
        return
    _forget_old()
    entry = _progress.setdefault(scan_id, {"percent": 0, "expected": None})
    entry.update(stage=stage, at=time.monotonic(), percent=max(entry["percent"], STAGES[stage]))
    if expected_requests:
        entry["expected"] = expected_requests


def expected_ai_requests(pair_count, section_count):
    """About how many AI requests a scan sends: pair reviews in batches of 10, the whole-paper check (about one per two sections) and a
    few single requests (linking sentences, subject check, summary). Only paces the bar; the real number can differ."""
    return math.ceil(pair_count / 10) + max(2, math.ceil(section_count / 2)) + 4


def percent(scan_id):
    """The scan's progress in percent, or None when this server knows nothing about it (another worker, or a restart)."""
    entry = _progress.get(scan_id)
    if not entry:
        return None
    value = entry["percent"]
    if entry["stage"] == "ai":
        sent = gemini.scan_requests(scan_id)
        expected = max(1, entry["expected"] or 1)
        share = min(1.0, sent / max(expected, sent + 3))   # more requests than guessed: the bar keeps edging forward and never sits at the cap
        value = max(value, round(AI_START + (AI_END - AI_START) * share))
        entry["percent"] = value
    return min(value, 99)


def clear(scan_id):
    _progress.pop(scan_id, None)


def _forget_old():
    now = time.monotonic()
    for scan_id in [key for key, entry in _progress.items() if now - entry.get("at", now) > FORGET_AFTER]:
        _progress.pop(scan_id, None)
