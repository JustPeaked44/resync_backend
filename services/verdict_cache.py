"""The AI's verdict on a pair of sections, remembered, so the same text always gets the same answer.

Gemini can word things differently, or judge a borderline pair differently, from one run to the next. Scores must not
depend on that. A pair's verdict is saved under a fingerprint of exactly what the AI was shown (the two text windows, the
section names, the model's ratings and the prompt version). Scanning an unchanged paper again, or a paper where only other
sections changed, reuses the saved verdict instead of asking again, so the score cannot drift and no AI call is spent.
Saved verdicts are shared by all accounts (owner's decision, 2026-12-18): the same paper gets the same result whoever scans
it. A key is a fingerprint of the exact text shown to the AI, so only someone who already has that text can reach it.

Best effort, like the section cache: a missing table or a slow database only means the AI is asked again.
"""

import asyncio
import copy
import hashlib
import json
import logging
import os
from collections import OrderedDict
from typing import Any, Dict, Iterable, List

from services.db_service import DatabasePersistenceService
from services.gemini import scan_user

logger = logging.getLogger("resync.verdict_cache")

TABLE = "pair_verdict_cache"
# Bump this whenever the pair prompts, the rules or how answers are read change: verdicts saved before no longer match.
PROMPT_VERSION = "15"   # 2026-12-10: the four-area category rulebook. 14: 2026-12-01: a short name, acronym or full title of the same name is not an issue (rule 9). 13: 2026-11-30: tables, figures, captions, data dictionaries and lists are supporting context (rule 12). 12: 2026-11-30: a Minor needs only a real, quotable difference, not an "undeniable contradiction" (rule 10). 11: 2026-11-30: the AI's own area is kept, near-exact quotes stand, a finding the recheck misses is lowered. 10: 2026-11-29: every pair review is told the paper's general objective. 9: 2026-11-29: whole sections up to 20,000 characters. 8: whole sections up to 9,000. 7: 2026-11-29: review threshold 0.95. 6: 2026-11-29: stricter review (look for at least one Minor issue, term differences are Minor, a clean verdict must be justified). Version 5 was bumped because answers saved under 4 came from the over-cautious prompt of 96b74f3 and kept returning "no problem" (so reports with no recommendations, and scans that never needed Gemini). 4 was the numeric context and strict-quote rules
# Old unscoped keys no longer match; existing rows are left untouched.
KEY_VERSION = "2"   # 2: shared by all accounts
MEMORY_LIMIT = 4000
CHUNK = 100   # keys per database lookup

_memory: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()   # verdicts seen by this server, used when the database is not reachable


class VerdictCache:
    @staticmethod
    def enabled() -> bool:
        return os.getenv("VERDICT_CACHE", "on").strip().lower() not in ("off", "false", "0", "no")

    @staticmethod
    def fingerprint(*parts: Any) -> str:
        """The same input always gives the same key; any change to what the AI was shown gives a different one."""
        return hashlib.sha256(json.dumps([KEY_VERSION, PROMPT_VERSION, *parts], sort_keys=True, default=str).encode("utf-8")).hexdigest()

    @classmethod
    async def get_many(cls, keys: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """{key: saved explanation} for every key that has one."""
        wanted = list(dict.fromkeys(keys))
        if scan_user.get() is None or not cls.enabled() or not wanted:
            return {}
        found = {key: copy.deepcopy(_memory[key]) for key in wanted if key in _memory}
        missing = [key for key in wanted if key not in found]
        if missing:
            try:
                client = DatabasePersistenceService.get_client()
                for start in range(0, len(missing), CHUNK):
                    chunk = missing[start:start + CHUNK]
                    response = await asyncio.to_thread(lambda: client.table(TABLE).select("pair_verdict_cache_key,pair_verdict_cache_explanation")
                                                       .in_("pair_verdict_cache_key", chunk).execute())
                    for row in response.data if isinstance(response.data, list) else []:
                        if isinstance(row.get("pair_verdict_cache_explanation"), dict) and "severity" in row["pair_verdict_cache_explanation"]:
                            found[row["pair_verdict_cache_key"]] = row["pair_verdict_cache_explanation"]
                            cls._remember(row["pair_verdict_cache_key"], row["pair_verdict_cache_explanation"])
            except Exception as error:   # a missing table or a slow database only means the AI is asked again
                logger.warning("Verdict cache lookup skipped: %s", error)
        return found

    @classmethod
    async def save_many(cls, verdicts: Dict[str, Dict[str, Any]]) -> None:
        """Only complete verdicts are kept: a pair the AI could not judge (severity None) is never remembered."""
        keep = {key: value for key, value in verdicts.items() if isinstance(value, dict) and value.get("severity") is not None}
        if scan_user.get() is None or not cls.enabled() or not keep:
            return
        for key, value in keep.items():
            cls._remember(key, value)
        try:
            client = DatabasePersistenceService.get_client()
            rows = [{"pair_verdict_cache_key": key, "pair_verdict_cache_prompt_version": PROMPT_VERSION,
                     "pair_verdict_cache_explanation": value} for key, value in keep.items()]
            await asyncio.to_thread(lambda: client.table(TABLE).upsert(rows, on_conflict="pair_verdict_cache_key").execute())
        except Exception as error:
            logger.warning("Verdict cache save skipped: %s", error)

    @staticmethod
    def _remember(key: str, value: Dict[str, Any]) -> None:
        _memory[key] = copy.deepcopy(value)
        _memory.move_to_end(key)
        while len(_memory) > MEMORY_LIMIT:
            _memory.popitem(last=False)

    @staticmethod
    def forget_everything_in_memory() -> None:
        _memory.clear()
