import asyncio
import json

from services import gemini, verdict_cache
from services.verdict_cache import VerdictCache


def test_identical_requests_get_one_answer_across_accounts(monkeypatch):
    sent = []

    async def ask(payload):
        sent.append(payload)
        await asyncio.sleep(0.05)
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps({"n": len(sent)})}]}}]}
        return gemini.httpx.Response(200, json=body, request=gemini.httpx.Request("POST", gemini.GEMINI_URL))

    def no_database():
        raise RuntimeError("none in tests")

    monkeypatch.setattr(gemini, "_ask_gemini", ask)
    monkeypatch.setattr(verdict_cache.DatabasePersistenceService, "get_client", no_database)
    monkeypatch.setattr(VerdictCache, "enabled", staticmethod(lambda: True))
    verdict_cache._memory.clear()

    async def scan(user, name):
        gemini.scan_user.set(user)
        gemini.scan_context.set(name)
        return (await gemini.post_gemini_with_retry({"q": "same"})).json()

    async def run():
        together = await asyncio.gather(scan("one", "s1"), scan("two", "s2"))
        later = await scan("three", "s3")
        return [*together, later]

    answers = asyncio.run(run())
    assert len(sent) == 1 and answers[0] == answers[1] == answers[2]

    async def twice():
        await scan("one", "s4")
        return await scan("one", "s4")   # the same scan asking again could not use the first answer

    asyncio.run(twice())
    assert len(sent) == 2
    verdict_cache._memory.clear()
