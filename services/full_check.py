"""A check that reads the WHOLE manuscript, not just where sections meet.

The pair review (v7_scan.explain_flow) looks at the end of one section and the start of the next, so a statement buried in
the middle of a long section can disagree with another part without the AI ever seeing both. This step covers the rest:

1. Every section is read in full, a piece at a time, and the statements other parts could contradict are listed with the
   sentence they came from (objectives, methods, numbers, claims, key terms). A sentence the AI "quotes" that is not really
   in the text is thrown away.
2. All those statements are compared against each other in one go, across the whole paper, for mismatches.
3. Each suspected mismatch is put to a second review that sees the full paragraphs around both sentences, and only
   confirmed ones are kept, together with a minimal corrected sentence.

Confirmed findings join the normal report: they are added to the pair of sections they concern (a pair is created when the
local model had not kept it) with quotes the student can find, so they are highlighted and scored like any other.
Every Gemini answer is remembered by a fingerprint of what it was shown, so the same paper gives the same findings. The
step never fails a scan: any problem leaves the report exactly as the pair review made it.
"""

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import random
import re
import time
from typing import Any, Dict, List, Optional

from services import gemini, scoring_profiles, v7_explain
from services.verdict_cache import VerdictCache

logger = logging.getLogger("resync.full_check")

VERSION = "1"                      # bump when the prompts below change, so remembered answers are not reused
CHUNK_CHARS = int(os.getenv("FULL_CHECK_CHUNK_CHARS", "12000"))
MAX_CHUNK_CALLS = int(os.getenv("FULL_CHECK_MAX_CALLS", "10"))   # reading requests for a whole paper; pieces are packed to fit (see pack_jobs)
PACK_MAX_CHARS = 80_000            # the most text one reading request may carry
ASK_ATTEMPTS = int(os.getenv("FULL_CHECK_ATTEMPTS", "3"))   # tries per request; the transport already retried each one, so more only hammers a busy model
GIVE_UP_AFTER = 3                  # reads that fail for a reason that is not the text (busy model, network) before the check stops asking
CONCURRENCY = int(os.getenv("FULL_CHECK_CONCURRENCY", "6"))
MAX_FACTS_PER_CHUNK = 30
LEDGER_SPLIT_CHARS = 120_000       # a longer list of statements is compared in two calls
MAX_CONFLICTS = 12
MIN_SECTION_WORDS = 15
KINDS = ("objective", "method", "number", "claim", "term")
SEVERITIES = ("Critical", "Moderate", "Minor")
CATEGORY_DIMENSION = {"objectives": "objectives_alignment", "methodology": "methodology_fit", "claims": "claim_support",
                      "numeric": "numeric_consistency"}
RANK = {None: -1, "None": 0, "Minor": 1, "Moderate": 2, "Critical": 3}
META_PHRASE = v7_explain.META_PHRASE

FACT_PROMPT = """You are reading ONE part of a student's thesis, called "{section}", to list the statements that other parts of the paper could contradict.
List up to 30 statements of these kinds:
- objective: aims, research questions, hypotheses, scope and limits
- method: design, sampling, instruments, tools, techniques, frameworks, datasets, procedure steps
- number: counts, sizes, percentages, scores, dates, durations, versions
- claim: findings, conclusions, recommendations, causal or comparative claims
- term: the name or definition given to a key concept, system or component
Rules: copy "quote" EXACTLY, word for word, from the text below (one whole sentence, never edited or joined). "statement" is a short plain restatement of at most 25 words. Skip background, citations and general knowledge, and skip anything vague. If the text has none, return an empty list.
Return JSON: {{"facts":[{{"kind":"objective|method|number|claim|term","statement":"...","quote":"..."}}]}}
TEXT:
{text}"""

_SINGLE_OPEN = 'ONE part of a student\'s thesis, called "{section}"'
assert _SINGLE_OPEN in FACT_PROMPT and "List up to 30 statements" in FACT_PROMPT
FACT_PROMPT_MULTI = FACT_PROMPT.replace(
    _SINGLE_OPEN, "SEVERAL parts of a student's thesis. Each part starts with a line [PART: name] and ends where the next one starts").replace(
    "List up to 30 statements", "For EACH part, list up to 30 statements")

CROSS_PROMPT = """Below are statements taken from every part of one student's thesis. Each has an id, the section it came from and its kind.
Find statements from DIFFERENT sections that contradict each other or do not match, so that a reader would not know which is true. Examples: two different numbers for the same thing (people, items, dates, percentages, versions); a method, tool, design or framework named differently in two places; an objective or research question that changed between sections; a conclusion that claims more than the findings support (for example a causal claim from correlational results); the same term used for two different things.
Do NOT report: different wording of the same idea, one statement being more detailed than another, a statement with no counterpart, or statements about different things. Also do NOT report a difference in numbers that legitimate research reasons can explain (attrition or dropouts, missing responses, exclusion criteria, a smaller group analysed than recruited); report numbers only when they are physically impossible (for example more people analysed than recruited, or parts larger than their total).
Be strict: report a pair only when you can explain the mismatch in one clear sentence that names both. At most {max} pairs, most serious first. For each pair also name the ONE statement that should be corrected ("fix_id").
Severity: Critical = the sections directly contradict each other; Moderate = a claim, method, goal or number does not match; Minor = a small term, figure or name differs.
In this answer the field is called category, not failed_dimension.
""" + v7_explain.CATEGORY_RULES + """
Return JSON: {{"conflicts":[{{"fact_a":"F1","fact_b":"F2","severity":"Critical|Moderate|Minor","category":"context_alignment|methodology_fit|numeric_consistency|claim_support","what":"short title","why":"one or two plain sentences","fix_id":"F2"}}]}}
STATEMENTS:
{ledger}"""

CONFIRM_PROMPT = """A tool suspects that the pairs of statements below, taken from one student's thesis, contradict each other. For each pair you see the sentence and the paragraph around it.
Decide whether a thesis adviser reading both paragraphs would agree they conflict. Answer genuine=false when it is only different wording, one being more detailed, two statements about different things, or a difference in numbers that attrition, dropouts, missing responses or exclusion criteria can explain (only physically impossible numbers are genuine).
For a genuine pair, also rewrite the sentence marked CORRECT so it agrees with the other one: copy that sentence and change only what is needed, in the same style, at most 60 words, without mentioning sections or the other statement.
Return JSON: {{"results":[{{"id":1,"genuine":true,"severity":"Critical|Moderate|Minor","fixed_sentence":"..."}}]}}
{items}"""


def enabled() -> bool:
    return os.getenv("FULL_CHECK", "on").strip().lower() not in ("off", "false", "0", "no")


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").translate(gemini._QUOTES)).strip().lower()


def chunk_text(text: str, size: int = CHUNK_CHARS) -> List[str]:
    """Whole paragraphs, up to `size` characters each; a paragraph longer than that is cut at sentence ends."""
    pieces: List[str] = []
    for paragraph in (text or "").split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= size:
            pieces.append(paragraph)
        else:
            pieces.extend(sentence for sentence in re.split(r"(?<=[.!?])\s+", paragraph) if sentence)
    chunks: List[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) + 1 > size:
            chunks.append(current)
            current = ""
        current = f"{current}\n{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks


def pack_jobs(jobs: List[tuple], max_groups: int) -> List[List[tuple]]:
    """Packs consecutive (section index, text) pieces into reading requests of up to a size that grows from CHUNK_CHARS until the
    paper fits in max_groups requests (or PACK_MAX_CHARS is reached; what still does not fit is not read and is reported as such).
    Small sections share a request, so a paper with many short sections costs few requests."""
    size = CHUNK_CHARS
    while True:
        groups: List[List[tuple]] = []
        used = 0
        for job in jobs:
            weight = len(job[1]) + 40   # the [PART: name] line
            if groups and used + weight <= size:
                groups[-1].append(job)
                used += weight
            else:
                groups.append([job])
                used = weight
        if len(groups) <= max_groups or size >= PACK_MAX_CHARS:
            return groups
        size = min(PACK_MAX_CHARS, max(size + 1, int(size * 1.25)))


ASK_PAUSES = (2.0, 5.0, 12.0, 25.0)
ASK_WAIT_CAP = 45.0
_jitter = random.Random()
_failure_kind = contextvars.ContextVar("full_check_failure_kind", default=None)

# What happened in the current whole-paper run. _prepare sets it; the steps below mark what failed. A plain dict shared
# through the context, so the steps keep their signatures.
_run = contextvars.ContextVar("full_check_run", default=None)


def _failed(step: str) -> None:
    run = _run.get()
    if run is not None:
        run["failed"].add(step)


class Prepared(tuple):
    """(candidates, confirmed) as _prepare always returned them, plus .stats: how much of the paper was really checked."""
    stats: Dict[str, Any]


def _snippet(error: Exception) -> str:
    """The first 200 characters of what Gemini answered with an error (never the request, so never the key)."""
    return " ".join(str(getattr(getattr(error, "response", None), "text", "") or "").split())[:200]


async def _ask(prompt: str, label: str) -> Optional[Dict[str, Any]]:
    """Ask up to five times, keeping malformed answers distinct from transient failures."""
    _failure_kind.set(None)
    waited = 0.0
    tries = min(len(ASK_PAUSES) + 1, ASK_ATTEMPTS)
    for attempt in range(1, tries + 1):
        try:
            with gemini.purpose("whole-paper"):
                raw = await v7_explain._generate(prompt, max_tokens=32768)
            if not isinstance(raw, dict):
                _failure_kind.set("malformed")
                return None
            return raw
        except gemini.GeminiBudgetReached:
            _failure_kind.set("transient")
            logger.warning("Full check (%s) skipped: this scan used its request budget", label)
            return None
        except gemini.GeminiQuotaExhausted:
            _failure_kind.set("transient")
            logger.warning("Full check (%s) skipped: the AI's limit was reached", label)
            return None
        except Exception as error:
            malformed = isinstance(error, (ValueError, KeyError, IndexError, TypeError))
            _failure_kind.set("malformed" if malformed else "transient")
            response = getattr(error, "response", None)
            retry_after = getattr(response, "headers", {}).get("Retry-After") if response is not None else None
            logger.warning("Full check (%s) failed (attempt %s of %s) %s%s", label, attempt, tries,
                           _snippet(error), f" Retry-After: {retry_after}" if retry_after is not None else "")
            if malformed or attempt == tries:
                break
            delay = ASK_PAUSES[attempt - 1] * _jitter.uniform(0.75, 1.25)
            try:
                delay = max(delay, float(retry_after)) if retry_after is not None else delay
            except (ValueError, TypeError):
                pass
            if waited + delay > ASK_WAIT_CAP:
                break
            await asyncio.sleep(delay)
            waited += delay
    return None


# Without this the reading step skips "background" text, and a literature section that says which model the study itself uses was
# never compared with the methodology (audit of 2026-12-11).
OWN_SYSTEM_NOTE = ("Always list every statement about what THIS study's own system or method uses (model names, tools, versions, "
                   "platforms, minimum requirements), even inside background or literature text or beside a citation.")


def _own_system_note() -> str:
    return OWN_SYSTEM_NOTE if scoring_profiles.enabled("proof_v1") else ""   # candidate profile, OFF by default


def _fact_prompt(template: str) -> str:
    note = _own_system_note()
    return template.replace("Return JSON:", note + "\nReturn JSON:", 1) if note else template


def _reused() -> None:
    """Counts an answer taken from an earlier scan of the same text, so the report can say so."""
    run = _run.get()
    if run is not None:
        run["reused"] = run.get("reused", 0) + 1


async def _extract(section: str, chunk: str) -> Optional[List[Dict[str, str]]]:
    """The checkable statements of one piece of one section, each with a sentence that really is in the text."""
    _failure_kind.set(None)
    key = VerdictCache.fingerprint("full-check-facts", VERSION, section, chunk, *([_own_system_note()] if _own_system_note() else []))
    saved = (await VerdictCache.get_many([key])).get(key)
    if saved is not None and isinstance(saved.get("facts"), list):
        _reused()
        return saved["facts"]
    raw = await _ask(_fact_prompt(FACT_PROMPT).format(section=section, text=chunk), f"read {section}")
    if raw is None:
        return None
    if not isinstance(raw.get("facts"), list):
        _failure_kind.set("malformed")
        return None
    facts = []
    for item in raw["facts"][:MAX_FACTS_PER_CHUNK]:
        if not isinstance(item, dict):
            continue
        quote, statement = item.get("quote"), item.get("statement")
        if not (isinstance(quote, str) and isinstance(statement, str) and quote.strip() and statement.strip()):
            continue
        quote = " ".join(quote.split())
        if len(quote) > 500 or not gemini.verify_quote(quote, chunk)[1]:   # an invented or altered "quote" is dropped
            logger.info("Whole-paper check rejected a quote (not in the text): %.300s", quote)
            continue
        kind = item.get("kind") if item.get("kind") in KINDS else "claim"
        facts.append({"kind": kind, "statement": " ".join(statement.split())[:240], "quote": quote})
    await VerdictCache.save_many({key: {"severity": "None", "facts": facts}})
    return facts


async def _extract_group(members: List[tuple], sections: List[Dict[str, Any]]) -> Optional[List[Dict[str, str]]]:
    """Like _extract, for several pieces of different sections in one request. Each fact carries "index", the section whose piece
    contains its quote; a quote that is in none of the pieces is dropped, as in _extract."""
    names = [sections[index]["name"] for index, _ in members]
    key = VerdictCache.fingerprint("full-check-facts-multi", VERSION, names, [chunk for _, chunk in members],
                                   *([_own_system_note()] if _own_system_note() else []))
    saved = (await VerdictCache.get_many([key])).get(key)
    if saved is not None and isinstance(saved.get("facts"), list):
        _reused()
        return saved["facts"]
    text = "\n\n".join(f"[PART: {name}]\n{chunk}" for name, (_, chunk) in zip(names, members))
    raw = await _ask(_fact_prompt(FACT_PROMPT_MULTI).format(text=text), f"read {len(members)} parts")
    if raw is None:
        return None
    if not isinstance(raw.get("facts"), list):
        _failure_kind.set("malformed")
        return None
    facts = []
    for item in raw["facts"][:MAX_FACTS_PER_CHUNK * min(len(members), 4)]:
        if not isinstance(item, dict):
            continue
        quote, statement = item.get("quote"), item.get("statement")
        if not (isinstance(quote, str) and isinstance(statement, str) and quote.strip() and statement.strip()):
            continue
        quote = " ".join(quote.split())
        if len(quote) > 500:
            continue
        owner = next((index for index, chunk in members if gemini.verify_quote(quote, chunk)[1]), None)
        if owner is None:
            logger.info("Whole-paper check rejected a quote (not in the text): %.300s", quote)
            continue
        kind = item.get("kind") if item.get("kind") in KINDS else "claim"
        facts.append({"kind": kind, "statement": " ".join(statement.split())[:240], "quote": quote, "index": owner})
    await VerdictCache.save_many({key: {"severity": "None", "facts": facts}})
    return facts


def _paragraph_around(text: str, quote: str) -> str:
    target = _norm(quote)
    for paragraph in (text or "").split("\n"):
        if target in _norm(paragraph):
            return paragraph.strip()[:900]
    return quote


def _exact(text: str, quote: str) -> str:
    """The quote as it is written in the paper (spacing and curly quotes as the student typed them)."""
    pattern = re.sub(r"(?:\\ )+", lambda _: r"\s+", re.escape(" ".join(quote.split())))
    pattern = pattern.replace("'", "['‘’]").replace('"', '["“”]')
    match = re.search(pattern, text or "", flags=re.I)
    return match.group() if match else quote


async def _cross_check(facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Mismatches between statements of different sections, as asked of the AI. Facts carry id, section, kind, statement."""
    def lines(group):
        return "\n".join(f'{f["id"]} | {f["section"]} | {f["kind"]} | {f["statement"]}' for f in group)

    ledger = lines(facts)
    groups = [facts] if len(ledger) <= LEDGER_SPLIT_CHARS else [
        [f for f in facts if f["kind"] in ("number", "method")], [f for f in facts if f["kind"] not in ("number", "method")]]
    found: List[Dict[str, Any]] = []
    for group in groups:
        if len({f["section"] for f in group}) < 2:
            continue
        run = _run.get()
        if run is not None:
            run["compared"] = True
        text = lines(group)
        key = VerdictCache.fingerprint("full-check-cross", VERSION, text)
        saved = (await VerdictCache.get_many([key])).get(key)
        if saved is not None and isinstance(saved.get("conflicts"), list):
            _reused()
            found.extend(saved["conflicts"])
            continue
        raw = await _ask(CROSS_PROMPT.format(max=MAX_CONFLICTS, ledger=text), "compare")
        if raw is None or not isinstance(raw.get("conflicts"), list):
            _failed("compare")
            continue
        conflicts = [c for c in raw["conflicts"] if isinstance(c, dict)][:MAX_CONFLICTS]
        await VerdictCache.save_many({key: {"severity": "None", "conflicts": conflicts}})
        found.extend(conflicts)
    return found


def _sane_fix(fixed: Any, original: str) -> Optional[str]:
    if not isinstance(fixed, str) or not fixed.strip():
        return None
    fixed = " ".join(fixed.split())
    if _norm(fixed) == _norm(original) or len(fixed.split()) > 70 or META_PHRASE.search(fixed):
        return None
    return fixed


async def _confirm(candidates: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """{candidate number: {"severity", "fixed_sentence"}} for the candidates a second look with full context agrees with."""
    if not candidates:
        return {}
    blocks = []
    for number, c in enumerate(candidates, 1):
        blocks.append(
            f'=== PAIR {number} ===\nSuspected problem: {c["what"]}. {c["why"]}\n'
            f'Statement 1 (section "{c["a"]["section"]}"){" - CORRECT THIS ONE" if c["fix"] is c["a"] else ""}:\n  Sentence: {c["a"]["quote"]}\n  Paragraph: {c["a"]["context"]}\n'
            f'Statement 2 (section "{c["b"]["section"]}"){" - CORRECT THIS ONE" if c["fix"] is c["b"] else ""}:\n  Sentence: {c["b"]["quote"]}\n  Paragraph: {c["b"]["context"]}\n')
    prompt = CONFIRM_PROMPT.format(items="\n".join(blocks))
    key = VerdictCache.fingerprint("full-check-confirm", VERSION, prompt)
    saved = (await VerdictCache.get_many([key])).get(key)
    raw = saved if saved is not None and isinstance(saved.get("results"), list) else await _ask(prompt, "confirm")
    if raw is None or not isinstance(raw.get("results"), list):
        _failed("confirm")
        return {}
    if saved is None:
        await VerdictCache.save_many({key: {"severity": "None", "results": raw["results"]}})
    confirmed: Dict[int, Dict[str, Any]] = {}
    for item in raw["results"]:
        if not isinstance(item, dict) or item.get("genuine") is not True:
            continue
        try:
            number = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if 1 <= number <= len(candidates):
            c = candidates[number - 1]
            confirmed[number] = {"severity": item.get("severity") if item.get("severity") in SEVERITIES else c["severity"],
                                 "fixed_sentence": _sane_fix(item.get("fixed_sentence"), c["fix"]["quote"])}
    return confirmed


def _ensure_pair(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], i: int, j: int) -> Dict[str, Any]:
    """The flow entry for sections i and j, made when the local model had not kept that pair."""
    from services.v7_scan import DIMENSIONS, assemble_flow
    for pair in flow:
        if pair["index_a"] == i and pair["index_b"] == j:
            return pair
    ratings = {key: 0.8 for key in DIMENSIONS}
    raw = {"index_a": i, "index_b": j, "scores": {**ratings, "overall_coherence": 0.8, "pair_weight": 1.0},
           "culprits_a": [], "culprits_b": []}
    pair = assemble_flow(sections, [raw])[0]
    # The model never rated this pair and nobody checked it in the other categories (the ratings above are placeholders),
    # so only the category its contradiction is charged to counts it: see manuscript_score.
    pair["found_by_full_check"] = True
    pair["order"] = max((p["order"] for p in flow), default=0) + 1
    flow.append(pair)
    return pair


def _add_finding(pair: Dict[str, Any], sections: List[Dict[str, Any]], conflict: Dict[str, Any], severity: str, fixed: Optional[str]) -> None:
    a, b, fix = conflict["a"], conflict["b"], conflict["fix"]
    explanation = pair["explanation"] or {
        "severity": "None", "failed_dimension": "none", "coherence_scores": {}, "link_summary": "",
        "comparison": {"a_says": "", "b_says": ""}, "highlighted_inconsistencies": [], "recommendations": [],
        "reference_list": [], "bridges": []}
    known = {item.get("quote") for item in explanation["highlighted_inconsistencies"]}
    for side in (a, b):
        if side["quote"] not in known:
            explanation["highlighted_inconsistencies"].append(
                {"section": side["section"], "quote": side["quote"], "what": conflict["what"], "why": conflict["why"]})
    explanation["reference_list"].append({"section": (b if fix is a else a)["section"], "sentence": (b if fix is a else a)["quote"]})
    if fixed and not any(r.get("original_sentence") == fix["quote"] for r in explanation["recommendations"]):
        explanation["recommendations"].append({
            "section": fix["section"], "original_sentence": fix["quote"], "recommended_revision": fixed, "kind": "edit",
            "issue": conflict["why"], "category": conflict["category"]})
    elif not fixed and not any(r.get("original_sentence") == fix["quote"] for r in explanation["recommendations"]):
        # A confirmed conflict with no rewritten sentence still gets a card (a note), so it is shown and counted: without one,
        # "every point lost has a card" withdrew it (audit 2026-12-02).
        other = b if fix is a else a
        explanation["recommendations"].append({
            "section": fix["section"], "original_sentence": fix["quote"], "kind": "note", "source": "Whole-paper check",
            "recommended_revision": f'Make this sentence agree with what "{other["section"]}" says: "{other["quote"]}", or explain the difference.',
            "action": "Make the two parts agree.", "issue": conflict["why"], "category": conflict["category"]})
    if not explanation.get("link_summary"):
        explanation["link_summary"] = conflict["why"]
    if not (explanation["comparison"].get("a_says") or explanation["comparison"].get("b_says")):
        explanation["comparison"] = {"a_says": a["statement"], "b_says": b["statement"]}
    from services.v7_scan import charge_dimension
    charge_dimension(explanation, CATEGORY_DIMENSION.get(conflict["category"], "claim_support"), severity)
    if conflict["category"] == "numeric":
        pair["numeric_applicable"] = True
    pair["explanation"] = explanation


def start(sections: List[Dict[str, Any]]) -> Optional["asyncio.Future"]:
    """Begins reading and comparing the whole paper now, so it runs while the pair reviews and the model are still working.
    The finished work is handed to apply_full_check(prepared=...). None when the check is off or not possible."""
    if not enabled() or len(sections) < 2 or gemini.quota_blocked():
        return None
    return asyncio.ensure_future(_prepare(sections))


EXTRA_PASS_PAUSES = (15.0, 20.0)
EXTRA_TIME_BUDGET = 90.0


async def apply_full_check(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], roles: Optional[Dict[str, str]] = None,
                           prepared: Optional["asyncio.Future"] = None, status: Optional[Dict[str, Any]] = None) -> int:
    """Reads every section in full, compares all of it, and adds the confirmed mismatches to the flow. Returns how many.
    When `status` is given it is filled with how much of the paper was really checked (see _outcome); it stays empty when the
    check was off or not possible."""
    if not enabled() or len(sections) < 2 or gemini.quota_blocked():
        if prepared is not None:
            prepared.cancel()
        return 0
    try:
        found = await (prepared if prepared is not None else _prepare(sections))
        stats = getattr(found, "stats", None)
        deadline = time.monotonic() + EXTRA_TIME_BUDGET
        for pause in EXTRA_PASS_PAUSES:
            if not stats or stats["state"] == "ran" or getattr(found, "gave_up", False):
                break
            remaining = deadline - time.monotonic()
            if remaining <= pause:
                break
            try:
                async def retry_pass():
                    await asyncio.sleep(pause)
                    return await _prepare(sections, announce=False)
                again = await asyncio.wait_for(retry_pass(), timeout=remaining)
                found, stats = again, again.stats
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                break
            except Exception:
                logger.exception("Full check extra pass failed; keeping the previous pass")
        if status is not None and stats:
            status.update(stats)
        return _commit(flow, sections, found)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Full check failed; the report keeps the pair review's findings")
        if status is not None:
            status.update(state="failed")
        return 0


def _outcome(run: Dict[str, Any], candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the run really did. state: ran (every piece read, the comparison and the confirmation answered or not needed),
    partial (some pieces could not be read), failed (the comparison or the confirmation got no answer, or errors left too
    little to compare)."""
    total, lost = run["chunks_total"], run["chunks_failed"]
    compare = "failed" if "compare" in run["failed"] else ("ok" if run["compared"] else "skipped")
    confirm = "failed" if "confirm" in run["failed"] else ("ok" if candidates else "none")
    if "failed" in (compare, confirm):
        state = "failed"
    elif lost:
        state = "failed" if compare == "skipped" else "partial"
    else:
        state = "ran"
    result = {"state": state, "chunks_total": total, "chunks_read": total - lost, "compare": compare, "confirm": confirm}
    if scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default
        result["reused"] = run.get("reused", 0)
    return result


async def _prepare(sections: List[Dict[str, Any]], announce: bool = True):
    """Everything that needs the AI: (candidates, confirmed) plus .stats on what was really checked. It does not touch the report,
    so it can run early."""
    run = {"failed": set(), "chunks_total": 0, "chunks_failed": 0, "compared": False, "transient_reads": 0, "gave_up": False}
    token = _run.set(run)
    try:
        candidates, confirmed = await _read_and_compare(sections, announce, run)
    finally:
        _run.reset(token)
    result = Prepared((candidates, confirmed))
    result.stats = _outcome(run, candidates)
    result.gave_up = run["gave_up"]   # the AI kept failing: another pass would only repeat it
    return result


async def _read_and_compare(sections: List[Dict[str, Any]], announce: bool, run: Dict[str, Any]):
    jobs = [(index, chunk) for index, section in enumerate(sections) if len((section["text"] or "").split()) >= MIN_SECTION_WORDS
            for chunk in chunk_text(section["text"])]
    run["chunks_total"] = len(jobs)
    groups = pack_jobs(jobs, MAX_CHUNK_CALLS)
    run["chunks_failed"] = sum(len(group) for group in groups[MAX_CHUNK_CALLS:])
    groups = groups[:MAX_CHUNK_CALLS]
    if not groups:
        return [], {}
    if announce:
        gemini.expect_calls(len(groups) + 2)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def read_single(job):
        name, chunk = sections[job[0]]["name"], job[1]
        found = await _extract(name, chunk)
        lost = found is None
        if found is None and _failure_kind.get() == "malformed" and len(chunk) > 2500:   # an answer that came back broken: read the same piece again in two halves
            halves = chunk_text(chunk, size=len(chunk) // 2 + 1)
            parts = [await _extract(name, half) for half in halves]
            found = [fact for part in parts for fact in (part or [])] if any(part is not None for part in parts) else None
            lost = any(part is None for part in parts)
        return found, lost

    async def read(group):
        async with gate:
            if run["gave_up"]:   # the model keeps failing: the rest is not asked, and is reported as not read
                run["chunks_failed"] += len(group)
                return None
            if len(group) == 1:
                found, lost = await read_single(group[0])
            else:
                found = await _extract_group(group, sections)
                lost = found is None
                if lost and _failure_kind.get() == "malformed" and gemini.budget_left() > 4:   # a broken answer: read the pieces one by one
                    singles = [await read_single(job) for job in group]
                    # Each fact keeps the section it was read from. Without that they were all filed under the group's first
                    # section, nothing could be compared across sections, and the check was skipped while reported as run.
                    found = ([dict(fact, index=job[0]) for job, (part, _) in zip(group, singles) for fact in (part or [])]
                             if any(part is not None for part, _ in singles) else None)
                    lost = any(failed for _, failed in singles)
            run["chunks_failed"] += len(group) if lost else 0
            if lost and _failure_kind.get() == "transient":
                run["transient_reads"] += 1
                if run["transient_reads"] >= GIVE_UP_AFTER and not run["gave_up"]:
                    run["gave_up"] = True
                    logger.warning("Full check stopped asking: %s reads in a row failed because the AI could not answer", run["transient_reads"])
            elif not lost:
                run["transient_reads"] = 0
            return found

    results = await asyncio.gather(*(read(group) for group in groups), return_exceptions=True)
    facts: List[Dict[str, Any]] = []
    for group, found in zip(groups, results):
        if isinstance(found, asyncio.CancelledError):
            raise found
        run["chunks_failed"] += len(group) if isinstance(found, BaseException) else 0
        for fact in found if isinstance(found, list) else []:
            index = fact.get("index", group[0][0])
            facts.append({**{k: v for k, v in fact.items() if k != "index"}, "id": f"F{len(facts) + 1}", "index": index, "section": sections[index]["name"]})
    if len({fact["index"] for fact in facts}) < 2:
        return [], {}
    by_id = {fact["id"]: fact for fact in facts}

    candidates: List[Dict[str, Any]] = []
    seen = set()
    for item in await _cross_check(facts):
        a, b = by_id.get(str(item.get("fact_a"))), by_id.get(str(item.get("fact_b")))
        if not (a and b and a["index"] != b["index"]):
            continue
        # The AI sometimes names a field wrongly ("claims" instead of "what") or leaves one out. The two statements are what
        # matter, and the confirm step re-checks them with the real quotes, so a missing title or reason is filled in.
        spare = [v for k, v in item.items() if k not in ("fact_a", "fact_b", "severity", "category", "fix_id", "what", "why")
                 and isinstance(v, str) and v.strip()]
        what = item.get("what") if isinstance(item.get("what"), str) and item["what"].strip() else (spare[0] if spare else "Statements disagree")
        why = item.get("why") if isinstance(item.get("why"), str) and item["why"].strip() else (
            spare[-1] if len(spare) > 1 else f"The {a['section']} and {b['section']} sections do not agree.")
        if (a["index"], b["index"]) > (b["index"], a["index"]):
            a, b = b, a
        if (a["id"], b["id"]) in seen:
            continue
        seen.add((a["id"], b["id"]))
        # The AI names statements by id ("Statement F3"); the student sees section names instead.
        def plain(text, a=a, b=b):
            for fact in (a, b):
                text = re.sub(rf"\b(?:(?:the\s+)?(?:statement|fact)\s+|the\s+)?{fact['id']}\b", f"the {fact['section']} section", text, flags=re.I)
            return re.sub(r"\bthe the\b", "the", re.sub(r"\s+", " ", text)).strip()
        what, why = plain(what), plain(why)
        fix = by_id.get(str(item.get("fix_id")))
        fix = fix if fix in (a, b) else b
        severity = item.get("severity") if item.get("severity") in SEVERITIES else "Moderate"
        category = v7_explain.SHORT_CATEGORY.get(v7_explain.dimension_key(item.get("category")))
        if category is None:   # no usable area: the kind of the sentence to correct says more than a fixed default (design choice)
            category = {"number": "numeric", "objective": "objectives", "method": "methodology"}.get(fix.get("kind"), "claims")
            logger.warning("Whole-paper check named no usable area (%r); using %s", item.get("category"), category)
        sides = []
        for fact in (a, b):
            text = sections[fact["index"]]["text"]
            sides.append({"section": fact["section"], "index": fact["index"], "statement": fact["statement"], "id": fact["id"],
                          "quote": _exact(text, fact["quote"]), "context": _paragraph_around(text, fact["quote"])})
        candidates.append({"a": sides[0], "b": sides[1], "fix": sides[0] if fix is a else sides[1], "what": what.strip(), "why": why.strip(),
                           "severity": severity, "category": category})
    return candidates, await _confirm(candidates)


def _commit(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], found) -> int:
    """Adds the confirmed mismatches to the report. Returns how many."""
    candidates, confirmed = found
    added = 0
    counted = [q for p in flow for q in (p.get("explanation") or {}).get("version_quotes") or []]   # fixed rule, already charged
    for number, verdict in confirmed.items():
        c = candidates[number - 1]
        if any(side["quote"] in q or q in side["quote"] for side in (c["a"], c["b"]) for q in counted):
            continue
        pair = _ensure_pair(flow, sections, c["a"]["index"], c["b"]["index"])
        _add_finding(pair, sections, c, verdict["severity"], verdict["fixed_sentence"])
        added += 1
    if added:   # keep the report in reading order: new pairs slot in where their sections are
        flow.sort(key=lambda p: (p["index_a"], p["index_b"]))
        for position, pair in enumerate(flow, 1):
            pair["order"] = position
    return added
