"""A busy Gemini (503 on nearly half of the requests, as in a recorded real scan) must not make the scan wait for request slots it never used.
The clock is simulated; nothing is sent."""
import asyncio

import httpx
import pytest

from services import gemini
from tests.test_gemini_rate import FakeClock, REQUEST, ok_response


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.delenv("GEMINI_RPM", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-primary")
    monkeypatch.delenv("GEMINI_API_KEY_FALLBACK", raising=False)
    fake = FakeClock()
    limiter = gemini.CallLimiter()
    limiter.clock, limiter.sleep = fake.now, fake.sleep
    monkeypatch.setattr(gemini, "LIMITER", limiter)
    return fake


def simulate(monkeypatch, clock, calls=28, fail_first=1):
    """`calls` requests at once; each is answered 503 `fail_first` time(s) and then 200. Returns (simulated seconds, requests sent)."""
    sent = []
    seen = {}

    async def fake_send(payload, key):
        sent.append(clock.t)
        n = payload["n"]
        seen[n] = seen.get(n, 0) + 1
        return httpx.Response(503, text='{"error":"model overloaded"}', request=REQUEST) if seen[n] <= fail_first else ok_response()

    monkeypatch.setattr(gemini, "_send", fake_send)

    async def run():
        return await asyncio.gather(*(gemini.post_gemini_with_retry({"n": i}) for i in range(calls)))

    results = asyncio.run(run())
    assert all(r.status_code == 200 for r in results)
    return clock.t, len(sent)


def test_a_server_error_does_not_use_up_a_request_slot(monkeypatch, clock):
    seconds, sent = simulate(monkeypatch, clock)
    print(f"busy: {sent} requests sent, {seconds:.0f} simulated seconds")
    assert sent == 56
    assert seconds < 120   # before: every 503 took a slot, so 56 sends needed 4 windows (180 s and more)


def test_a_quota_error_still_uses_its_slot(monkeypatch, clock):
    sent_at = []

    async def fake_send(payload, key):
        sent_at.append(clock.t)
        return httpx.Response(429, headers={"Retry-After": "1"}, request=REQUEST) if len(sent_at) <= 14 else ok_response()

    monkeypatch.setattr(gemini, "_send", fake_send)
    async def run():
        await asyncio.gather(*(gemini.post_gemini_with_retry({}) for _ in range(14)))

    asyncio.run(run())
    assert len(sent_at) > 14   # the 429s were retried
    assert all(sum(t <= other < t + 60 for other in sent_at) <= 14 for t in sent_at)   # the 14-a-minute limit still holds for 429s
