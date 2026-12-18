"""A scan busy with the shared worker threads must not make the page's status poll time out ("I lost the server", 2026-12-18)."""
import asyncio
import threading
from types import SimpleNamespace

import pytest

import main


async def _saturate(release):
    loop = asyncio.get_running_loop()
    blockers = [loop.run_in_executor(None, release.wait) for _ in range(4)]   # the shared pool has 4 threads: all are now taken
    await asyncio.sleep(0.1)
    return blockers


@pytest.mark.asyncio
async def test_the_sign_in_check_and_the_status_read_do_not_wait_behind_a_busy_scan(monkeypatch):
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 3600)
    class Auth:
        def get_user(self, token):
            return SimpleNamespace(user=SimpleNamespace(id="user-1"))
    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", staticmethod(lambda: SimpleNamespace(auth=Auth())))
    release = threading.Event()
    async with main.application_lifespan(main.app):
        blockers = await _saturate(release)
        try:
            with pytest.raises(asyncio.TimeoutError):                       # the ordinary route is stuck, as the poll used to be
                await asyncio.wait_for(asyncio.to_thread(lambda: 1), 0.5)
            assert await asyncio.wait_for(main._on_status_thread(lambda: 7), 2) == 7
            assert await asyncio.wait_for(main.get_authenticated_user_id("Bearer token"), 2) == "user-1"
        finally:
            release.set()
            await asyncio.gather(*blockers)
