import asyncio

from services import v7_scan


def test_time_spent_waiting_for_a_turn_does_not_count_towards_the_time_limit(monkeypatch):
    monkeypatch.setattr(v7_scan, "EXPLAIN_TIMEOUT", 0.3)

    async def run():
        turns = asyncio.Semaphore(1)

        async def request():
            await asyncio.sleep(0.1)
            return "answered"

        return await asyncio.gather(*(v7_scan.in_turn(turns, request) for _ in range(5)))   # the last one queues 0.4s

    assert asyncio.run(run()) == ["answered"] * 5
