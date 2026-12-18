"""Shared Gemini transport, rate limiting and source-quote verification for v7 explanations."""

import asyncio
import collections
import contextlib
import contextvars
import hashlib
import json
import math
import os
import re
import logging
import time
import httpx

from services import scoring_profiles

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
RATE_WINDOW_SECONDS = 60.0
# A single Gemini call never waits longer than this in total across limiter waits and retry delays.
RETRY_CAP_SECONDS = 180.0
BUSY_MESSAGE = "The AI is busy right now, so your scan may take a little longer than usual."
QUOTA_RECHECK_SECONDS = 600
TRANSPORT_ATTEMPTS = 3  # a dropped connection or timeout is retried this many times in all
SERVER_ATTEMPTS = 4   # a 500, 502, 503 or 504 is tried this many times in all (design choice)
SERVER_ERRORS = (500, 502, 503, 504)
SERVER_BACKOFF = 2.0   # seconds before the first retry of a server error, doubled each time (design choice)


class GeminiQuotaExhausted(Exception):
    """A confirmed per-day provider quota cannot be fixed by retrying now."""


_quota_blocked_until = {}


# Tried in this order; each next one is used only when every one before it is out of daily quota. Keys from different Google
# projects have separate quotas, so each fallback should come from its own project.
FALLBACK_KEY_NAMES = ("GEMINI_API_KEY_FALLBACK", "GEMINI_API_KEY_FALLBACK_2", "GEMINI_API_KEY_FALLBACK_3", "GEMINI_API_KEY_FALLBACK_4")
KEY_ORDINALS = ("first", "second", "third", "fourth", "fifth")


def _configured_keys():
    first = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    extras = [os.getenv(name) for name in FALLBACK_KEY_NAMES]
    keys = [first] if first or not any(extras) else []
    for extra in extras:
        if extra and extra not in keys:
            keys.append(extra)
    return keys


def _key_id(key):
    return hashlib.sha256(key.encode()).digest() if key else None


def _available_key():
    now = time.monotonic()
    return next(((index, key) for index, key in enumerate(_configured_keys())
                 if now >= _quota_blocked_until.get(_key_id(key), 0.0)), None)


def quota_blocked():
    return _available_key() is None


# Shown to the person as written. It must never say why (the AI quota), only that the scan did not finish and can be retried.
AI_LIMIT_MESSAGE = "We could not finish your scan right now. Please try again later."


class AIQuotaReached(Exception):
    """The AI's quota ran out, so the review cannot finish. A scan must stop then and be reported as not finished, never
    completed with a provisional score. Carries the message the person sees, which does not name the quota."""

    def __init__(self, message: str = AI_LIMIT_MESSAGE) -> None:
        super().__init__(message)


SCAN_REQUEST_BUDGET = int(os.getenv("GEMINI_SCAN_BUDGET", "30"))   # what one manuscript should cost in requests to Google
_requests = collections.defaultdict(collections.Counter)   # scan id -> what the request was for -> requests sent
_reused = collections.Counter()   # scan id -> requests its saved answers took when first asked
_in_flight = {}                   # answer key -> future of the identical request being sent right now
_asked = collections.defaultdict(set)   # scan id -> answer keys it has already asked for
request_purpose = contextvars.ContextVar("gemini_request_purpose", default="other")


class GeminiBudgetReached(Exception):
    """The scan has used its request budget. Only the optional whole-paper check is stopped by it; the reviews the report
    needs are never refused, so the budget can lower the cost of a scan but never make it fail."""


@contextlib.contextmanager
def purpose(name):
    """Marks the requests made inside the block, so the log can say what a scan spent its requests on."""
    token = request_purpose.set(name)
    try:
        yield
    finally:
        request_purpose.reset(token)


def scan_requests(scan_id=None):
    return sum(_requests.get(scan_id or scan_context.get(), {}).values())


def answer_counts():
    """What this scan asked the AI and what it took from saved answers, for the saved report: two scans of one paper that differ can be
    told apart by how many answers were asked fresh (a fresh answer is the one place a result can change)."""
    return {"asked": scan_requests(), "reused": _reused[scan_context.get()]}


def budget_left():
    return SCAN_REQUEST_BUDGET - scan_requests() - _reused[scan_context.get()]   # a saved answer costs the budget what it first cost


def log_scan_requests():
    """Writes how many requests the current scan sent to Google and what for, then forgets them."""
    scan_id = scan_context.get()
    counts = _requests.pop(scan_id, None)
    _reused.pop(scan_id, None)
    _asked.pop(scan_id, None)
    if counts:
        logging.getLogger("resync.gemini").info("Scan %s made %d Gemini requests (budget %d): %s", str(scan_id)[:8], sum(counts.values()),
                                                SCAN_REQUEST_BUDGET, ", ".join(f"{name} {count}" for name, count in sorted(counts.items())))


def quota_reached():
    """True when keys are configured and every one of them is out of daily quota."""
    return bool(_configured_keys()) and quota_blocked()

# Set per scan job (see main._run_scan_job) so the limiter can report status to that scan's poller.
scan_context = contextvars.ContextVar("gemini_scan_id", default=None)
scan_user = contextvars.ContextVar("gemini_scan_user", default=None)

_WHITESPACE = re.compile(r"\s+")
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def verify_quote(quote, text):
    if not quote:
        return "", True
    if not text:
        return "", False
    normalized = lambda value: _WHITESPACE.sub(" ", value.translate(_QUOTES)).strip().lower()
    return (quote, True) if normalized(quote) in normalized(text) else ("", False)


def truncate_tail(text, max_chars=3500):
    """The END of a section, starting on a whole word: the part that connects to whatever follows."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[-max_chars:]
    return "[...] " + cut[cut.find(" ") + 1:]


SECTION_VIEW_CHARS = 80_000  # about 12,000 words, what one reading request already carries: sections are read whole (design choice)


def partly_read(sections):
    """What to tell the person when a section was too long to be read whole in the pair review."""
    return [f'The section "{s["name"]}" is very long ({len(s["text"].strip()):,} characters): the pair review read only its start, '
            "middle and end." for s in sections if len((s.get("text") or "").strip()) > SECTION_VIEW_CHARS]


def section_view(text, max_chars=SECTION_VIEW_CHARS):
    """A whole section for the AI to read. A longer one keeps its start, its middle and its end (a third each, cut on whole
    words), so a problem in the middle of a long section is still seen. Every quote is still checked against the full text."""
    cleaned = (text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    part = max_chars // 3
    middle = len(cleaned) // 2 - part // 2
    head = cleaned[:part].rsplit(" ", 1)[0]
    body = cleaned[middle:middle + part]
    body = body[body.find(" ") + 1:].rsplit(" ", 1)[0]
    tail = cleaned[-part:]
    tail = tail[tail.find(" ") + 1:]
    gap = " [... part of the section left out ...] "
    return head + gap + body + gap + tail


def truncate_text(text, max_chars=6000):
    cleaned = text.strip()
    return cleaned if len(cleaned) <= max_chars else cleaned[:max_chars] + "... [truncated]"


def rpm():
    """Gemini requests allowed per rolling minute (free tier default)."""
    try:
        return max(1, int(os.getenv("GEMINI_RPM", "14")))
    except ValueError:
        return 14


class CallLimiter:
    """Per-key rolling windows shared by all scans; retries also take a slot."""

    def __init__(self):
        self.clock = time.monotonic
        self.sleep = asyncio.sleep
        self.sent = {}  # hashed key -> rolling window
        self.lock = asyncio.Lock()  # FIFO: the oldest waiting request takes the next slot
        self.waits = {}          # scan id -> end times of the waits in progress
        self.over_budget = set()  # scan ids whose remaining calls cannot fit in one window
        self.retrying_429 = set()
        self.rate_limited = set()
        self.last_stamp = None   # (key id, time) of the slot the latest acquire took; read right after the await, with no pause in between

    def _prune(self, now):
        for window in self.sent.values():
            while window and now - window[0] >= RATE_WINDOW_SECONDS:
                window.popleft()

    def refund(self, stamp):
        """Gives back a slot whose request the server turned away with a 5xx: it did no work, so it must not delay the next request."""
        window = self.sent.get(stamp[0]) if stamp else None
        if window and stamp[1] in window:
            window.remove(stamp[1])

    def seconds_until_slot(self, key=None):
        now = self.clock()
        self._prune(now)
        window = self.sent.get(_key_id(key), ())
        return max(0.0, window[0] + RATE_WINDOW_SECONDS - now) if len(window) >= rpm() else 0.0

    async def pause(self, scan_id, seconds):
        end = self.clock() + seconds
        self.waits.setdefault(scan_id, []).append(end)
        try:
            await self.sleep(seconds)
        finally:
            self.waits[scan_id].remove(end)
            if not self.waits[scan_id]:
                del self.waits[scan_id]

    async def acquire(self, scan_id, spent, retry_key=None):
        """Reserve the earliest available key in FIFO request order, within the retry cap."""
        started = self.clock()
        try:
            async with asyncio.timeout(max(0.001, RETRY_CAP_SECONDS - spent)):
                await self.lock.acquire()
        except asyncio.TimeoutError:
            return None
        try:
            spent += self.clock() - started
            while spent <= RETRY_CAP_SECONDS:
                now = time.monotonic()
                keys = [key for key in _configured_keys() if now >= _quota_blocked_until.get(_key_id(key), 0.0)]
                if not keys:
                    raise GeminiQuotaExhausted("The AI's temporary limit was reached")
                if retry_key in keys:
                    keys = [retry_key]
                key = min(keys, key=self.seconds_until_slot)
                wait = self.seconds_until_slot(key)
                if not wait:
                    stamp = self.clock()
                    self.sent.setdefault(_key_id(key), collections.deque()).append(stamp)
                    self.last_stamp = (_key_id(key), stamp)
                    return spent, key
                if spent + wait > RETRY_CAP_SECONDS:
                    return None
                await self.pause(scan_id, wait)
                spent += wait
            return None
        finally:
            self.lock.release()

    def status(self, scan_id):
        now = self.clock()
        if scan_id in self.retrying_429:
            return "wait", BUSY_MESSAGE
        ends = [end for end in self.waits.get(scan_id, []) if end > now]
        if ends:
            seconds = math.ceil(max(ends) - now)
            return "wait", f"Waiting for the AI to be ready again (about {seconds} second{'' if seconds == 1 else 's'})."
        self._prune(now)
        active = [key for key in _configured_keys() if time.monotonic() >= _quota_blocked_until.get(_key_id(key), 0.0)]
        used = sum(len(self.sent.get(_key_id(key), ())) for key in active)
        if scan_id is not None and (scan_id in self.over_budget or (active and used >= 0.8 * rpm() * len(active))):
            return "info", BUSY_MESSAGE
        return None, None


LIMITER = CallLimiter()


def expect_calls(count):
    """Flags the current scan while it needs more Gemini calls than one rolling window allows. Zero clears it."""
    scan_id = scan_context.get()
    available = sum(time.monotonic() >= _quota_blocked_until.get(_key_id(key), 0.0) for key in _configured_keys())
    if count > rpm() * available:
        LIMITER.over_budget.add(scan_id)
    else:
        LIMITER.over_budget.discard(scan_id)
        if count == 0:
            LIMITER.rate_limited.discard(scan_id)


def rate_limited():
    return scan_context.get() in LIMITER.rate_limited


def scan_status_message(scan_id):
    """(status_message_level, status_message) for a scan, or (None, None) when the AI is back to normal."""
    return LIMITER.status(scan_id)


def _retry_delay(response):
    """Server-suggested wait in seconds from a RetryInfo detail or Retry-After header, else None."""
    try:
        for detail in response.json().get("error", {}).get("details", []):
            if str(detail.get("@type", "")).endswith("RetryInfo") and detail.get("retryDelay"):
                return float(str(detail["retryDelay"]).rstrip("s"))
    except (ValueError, AttributeError):
        pass
    try:
        return float(response.headers["Retry-After"])
    except (KeyError, TypeError, ValueError):
        return None


def _is_retryable(response):
    if scoring_profiles.enabled("evidence_v1") and response.status_code in (500, 502, 503, 504):   # candidate profile, OFF by default
        return True
    return response.status_code == 429 or (response.status_code == 503 and "overloaded" in response.text.lower())


def _is_daily_quota(response):
    try:
        details = response.json().get("error", {}).get("details", [])
        return any(
            str(detail.get("@type", "")).endswith("QuotaFailure")
            and any(re.search(r"per.?day|daily", " ".join(str(violation.get(field, ""))
                    for field in ("quotaId", "quotaMetric", "description")), re.I)
                    for violation in detail.get("violations", []))
            for detail in details
        )
    except (ValueError, AttributeError, TypeError):
        return False


async def _send(payload, key):
    async with httpx.AsyncClient(timeout=30.0) as client:
        return await client.post(GEMINI_URL, json=payload,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})


def _answered(response):
    """True when the response holds an answer that reads as JSON. Only those are saved."""
    try:
        json.loads(response.json()["candidates"][0]["content"]["parts"][0]["text"])
        return True
    except (ValueError, KeyError, IndexError, TypeError):
        return False


async def post_gemini_with_retry(payload):
    """The same request gets the same answer, from any account: a saved answer is reused, and an identical request already
    on its way is waited for. So one paper scanned twice, even at the same moment, is judged once. A scan that asks the same
    thing a second time could not use the first answer, so it gets a fresh one."""
    from services.verdict_cache import VerdictCache   # it imports this module
    scan_id = scan_context.get()
    if scan_user.get() is None or not VerdictCache.enabled():
        return await _ask_gemini(payload)
    key = VerdictCache.fingerprint("answer", GEMINI_URL, payload)
    if key in _asked[scan_id]:
        response = await _ask_gemini(payload)
        if _answered(response):
            await VerdictCache.save_many({key: {"severity": "answer", "body": response.json(), "cost": 1}})
        return response
    _asked[scan_id].add(key)
    while key in _in_flight:
        await asyncio.shield(_in_flight[key])
    pending = _in_flight[key] = asyncio.get_running_loop().create_future()
    try:
        saved = (await VerdictCache.get_many([key])).get(key)
        if saved and "body" in saved:
            if request_purpose.get() == "whole-paper" and budget_left() <= 0:
                raise GeminiBudgetReached()
            _reused[scan_id] += saved.get("cost", 1)
            return httpx.Response(200, json=saved["body"], request=httpx.Request("POST", GEMINI_URL))
        before = scan_requests()
        response = await _ask_gemini(payload)
        if _answered(response):
            await VerdictCache.save_many({key: {"severity": "answer", "body": response.json(), "cost": max(1, scan_requests() - before)}})
        return response
    finally:
        del _in_flight[key]
        pending.set_result(None)


async def _ask_gemini(payload):
    scan_id = scan_context.get()
    if quota_blocked():  # already known to be out of quota: fail at once instead of sending more doomed requests
        LIMITER.rate_limited.add(scan_id)
        raise GeminiQuotaExhausted("The AI's temporary limit was reached")
    spent = 0.0
    response = None
    transport_failures = 0
    server_failures = 0
    retry_key = None
    try:
        while True:
            try:
                slot = await LIMITER.acquire(scan_id, spent, retry_key)
            except GeminiQuotaExhausted:
                LIMITER.rate_limited.add(scan_id)
                raise
            if slot is None:
                break
            spent, key = slot
            stamp = LIMITER.last_stamp
            if request_purpose.get() == "whole-paper" and budget_left() <= 0:   # the optional check stops; the scan itself goes on
                raise GeminiBudgetReached()
            _requests[scan_context.get()][request_purpose.get()] += 1
            try:
                response = await _send(payload, key)
            except httpx.TransportError as problem:  # timeout or dropped connection
                transport_failures += 1
                logging.getLogger("resync.gemini").warning("Gemini request failed (%s), attempt %d, for %s",
                                                           type(problem).__name__, transport_failures, request_purpose.get())
                if transport_failures >= TRANSPORT_ATTEMPTS:
                    raise
                await LIMITER.pause(scan_id, 2.0 * transport_failures)
                spent += 2.0 * transport_failures
                continue
            if response.status_code == 429:
                if _is_daily_quota(response):
                    _quota_blocked_until[_key_id(key)] = time.monotonic() + QUOTA_RECHECK_SECONDS
                    retry_key = None
                    available = _available_key()
                    if available is not None:
                        logging.getLogger("resync.gemini").warning("Gemini switching to the %s key", KEY_ORDINALS[min(available[0], len(KEY_ORDINALS) - 1)])
                        continue
                    LIMITER.rate_limited.add(scan_id)
                    logging.getLogger("resync.gemini").warning("Gemini quota exhausted; pausing AI reviews for %ss", QUOTA_RECHECK_SECONDS)
                    raise GeminiQuotaExhausted("The AI's temporary limit was reached")
                retry_key = key
                LIMITER.rate_limited.add(scan_id)
                LIMITER.retrying_429.add(scan_id)
            if response.status_code in SERVER_ERRORS and os.getenv("GEMINI_COUNT_SERVER_ERRORS", "") != "1":
                LIMITER.refund(stamp)   # a busy server did no work: the slot is free again (set GEMINI_COUNT_SERVER_ERRORS=1 for the old way)
            if not _is_retryable(response):
                return response
            logging.getLogger("resync.gemini").warning("Gemini returned %s", response.status_code)
            delay = _retry_delay(response) or max(1.0, LIMITER.seconds_until_slot(key))
            if response.status_code >= 500 and scoring_profiles.enabled("evidence_v1"):   # a busy or failing server: a few attempts with growing pauses, then give the failure back
                server_failures += 1
                if server_failures >= SERVER_ATTEMPTS:
                    break
                delay = max(delay, SERVER_BACKOFF * 2 ** (server_failures - 1))
            if spent + delay > RETRY_CAP_SECONDS:
                break
            await LIMITER.pause(scan_id, delay)
            spent += delay
    finally:
        LIMITER.retrying_429.discard(scan_id)
    # Out of budget: hand back the last failure so callers fall back exactly as they do for any error.
    return response or httpx.Response(429, request=httpx.Request("POST", GEMINI_URL))
