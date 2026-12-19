"""Pure assembly helpers for the v7 manuscript flow."""

import logging
import math
import os
import re
import asyncio
import collections
import uuid
import json

log = logging.getLogger("resync.v7_scan")


DIMENSIONS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")
SCORE_KEYS = (*DIMENSIONS, "overall_coherence")
NUMERIC_RULE = "both"
# The model rarely rates anything above ~0.85 and scores ordinary good writing around 0.65, so raw averages read
# as failing grades. Each pair rating is mapped through these (raw, scaled) anchors before averaging; calibrated on
# real thesis-length manuscripts (best pairs ~0.82, typical ~0.65, weak ~0.45, unrelated text ~0.15).
CALIBRATION = ((0.15, 0.0), (0.45, 0.60), (0.65, 0.86), (0.82, 1.0))
# Gemini decides whether a pair holds a REAL inconsistency ("None" is a false alarm); the model's rating then grades it
# for display: below 0.40 Critical, 0.40 to 0.65 Moderate, 0.65 to 0.85 Minor. Grades do not change the score.
REBATCH_SIZE = 4   # pairs per request when a larger batch failed (design choice)
MIN_HALF_CHECKS = 3  # a kind of check with fewer than this is still weighed as half, but the category is marked limited: one miss swings it a lot
OVERALL_POWER = float(os.getenv("OVERALL_POWER", "1"))  # 1 = plain average of the four categories (see overall_from for lower values)
# A failed check still earns part of a point so the four categories do not all drop by the same step when one pair is weak:
# a contradiction keeps this share of the point by severity.
CONTRADICTION_CREDIT = {"Critical": 0.0, "Moderate": 0.25, "Minor": 0.5}
# scoring-2026-12-01.2 (owner decision 2026-12-01): each area is points earned / checks counted again (scoring-2026-11-29.6), because
# with a fixed cost per quoted problem an area with nothing quoted always showed 100. The fixed cost (scoring-2026-11-30 to
# 12-01.1) is kept on branch scoring/fixed-cost-2026-12-01.
# (The weak-link rule that charged a neighbouring pair rated below CHECK_PASS_AT was removed with the neighbour checks, 2026-12-09.)
# scoring-2026-12-02.4 (owner decision 2026-12-02): every check earns 1.0, 0.5, 0.25 or 0.0, never a credit in between.
CREDIT_LEVELS = (0.0, 0.25, 0.5)   # what a check that is not perfect and not graded can earn
# Profile penalty_v1: points each verified finding takes off its area. Minor 1 and Moderate 5 follow Freitag et al. (2021, TACL
# 9:1460-1474; translation quality, not theses). Critical 15 is the owner's decision (2026-12-13), not from that source.
PENALTY_POINTS = {"Critical": 15.0, "Moderate": 5.0, "Minor": 1.0}
CHECK_PASS_AT = 0.5  # when the AI review did not finish, a pair rated at or above this passes the category on its rating alone
# Internal score keys (as the model and Gemini name them) -> the names the API and UI show.
DIMENSION_NAMES = {"objectives_alignment": "context_alignment", "methodology_fit": "operational_alignment",
                   "numeric_consistency": "evidence_consistency", "claim_support": "logical_support"}
RECOMMENDATION_THRESHOLD = 0.95   # pairs the model rates below this get an AI review (owner decision 2026-11-29; was 0.85)
EXPLAIN_LIMIT = int(os.getenv("EXPLAIN_LIMIT", "0")) or None  # a cap on reviewed pairs (weakest first); 0 or unset: every weak pair
EXPLAIN_CONCURRENCY = int(os.getenv("EXPLAIN_CONCURRENCY", "8"))  # single-pair fallback reviews running at the same time
EXPLAIN_TIMEOUT = 240  # seconds one pair may take (waiting for a rate-limit slot and all retries included)
# Advice covers every graded pair again (restored 2026-11-26; d0d15a9 of Nov 18 had limited it to Critical and Moderate): a Minor
# difference gets its advice. What d0d15a9 added to keep
# bad advice out stays: nothing about reference entries, table rows, captions or sentences that are not in the section.
SERIOUS = ("Critical", "Moderate")
ADVISED = ("Critical", "Moderate", "Minor")   # the grades whose own recommendations are shown
SUBJECT_CHECK_BELOW = 0.30   # a pair rated below this that the review cleared gets one cheap check: are the two sections about the same subject?
WHOLE_PAPER_NOTE = ("Part of the check across the whole paper could not finish because the AI was busy, so contradictions between "
                    "sections that are far apart may be missing from this report. Scan again to retry.")
MIN_SECTION_WORDS = 5  # a heading with no text under it cannot be rated
# Only the parts a research paper is made of are compared (scoring-2026-11-30.5): a scrap left by a table ("Variables r-value p-value
# interpretation", 11 words) or a funding, consent or data statement says nothing another part must agree with, and its findings were
# noise. A main part needs MIN_PART_WORDS; any other part needs MIN_OTHER_PART_WORDS.
MAIN_PART_ROLES = {"abstract", "introduction", "objectives", "literature", "methodology", "results", "discussion", "conclusion",
                   "recommendations", "limitations"}
MIN_PART_WORDS = 15
MIN_OTHER_PART_WORDS = 40
# A part that only continues another one is joined to the part before it (scoring-2026-11-30.6): a continued table ("Comparative Matrix
# Summary Cont'd", "Report page (continued)") or a database table description from a data dictionary ("The Recommendation table stores
# suggested improvements ...", a list of columns with their keys and types). Their headings ("Recommendation", "Summary") gave them a
# Conclusion role, so the AI compared a database table with the Results and flagged it.
_CONTINUED_RE = re.compile(r"(?i)\bcont\W?d\b|\bcontinu(?:ed|ation)\b|\(cont\.?\)")
_TABLE_STORES_RE = re.compile(r"(?i)\b(?:the\s+)?[\w-]+\s+table\s+(?:stores|contains|holds|records|keeps|lists)\b")
_SCHEMA_WORDS_RE = re.compile(r"(?i)\b(?:primary key|foreign key|varchar|data type|field name|not null|auto[_ ]increment)\b")


def continues_previous_part(section):
    """A continued part or a data-dictionary entry: it belongs to the part before it, not a part of the argument of its own."""
    text = section["text"] or ""
    return bool(_CONTINUED_RE.search(section["name"]) or _TABLE_STORES_RE.search(text[:400]) or len(_SCHEMA_WORDS_RE.findall(text[:1500])) >= 2)


def has_figures(text):
    text = re.sub(r"https?://\S+|\bdoi\s*:\s*\S+|\b10\.\d{4,9}/\S+", " ", text, flags=re.I)
    text = re.sub(r"\([^()]*\b(?:19|20)\d{2}[a-z]?\s*\)", " ", text)
    text = re.sub(r"\b(?:[A-Z][A-Za-z-]+(?:\s+et\s+al\.)?|et\s+al\.),\s*(?:19|20)\d{2}[a-z]?\b", " ", text)
    text = re.sub(r"\b(?:figure|fig\.?|table|chapter|section|page|pp?\.)\s*\d+(?:\.\d+)*\b", " ", text, flags=re.I)
    text = re.sub(r"(?m)^\s*(?:\d+(?:\.\d+)*[.)]\s+|\d+\s*$)", " ", text)
    # citation years and numbered references such as [12] are not data
    text = re.sub(r"\b(?:19|20)\d{2}[a-z]?\b|\[\d+(?:\s*[,–-]\s*\d+)*\]", " ", text)
    # a figure is a percentage, a decimal, a number of two or more digits, or "n = 5": a lone digit is usually a list number
    return bool(re.search(r"\d+(?:[.,]\d+)?\s*%|(?<![\w.])\d+\.\d+\b|(?<![\w.])\d{2,}\b|\bn\s*=\s*\d+", text, flags=re.I))


FIGURE_WINDOW_CHARS = 1800   # a little more than the 170 words the model reads at the edge of a section


def figure_windows(sections, index_a, index_b):
    """The text the model really compares for a pair, which is where figures must be for the numbers to be rated: the starts of both
    sections (every pair is a cross-section pair since scoring-2026-12-09)."""
    first, second = sections[index_a]["text"] or "", sections[index_b]["text"] or ""
    return first[:FIGURE_WINDOW_CHARS], second[:FIGURE_WINDOW_CHARS]


def numeric_applicable(text_a, text_b, rule=None):
    present = (has_figures(text_a), has_figures(text_b))
    return all(present) if (rule or NUMERIC_RULE) == "both" else any(present)


def calibrate(raw):
    if raw <= CALIBRATION[0][0]:
        return 0.0
    for (x0, y0), (x1, y1) in zip(CALIBRATION, CALIBRATION[1:]):
        if raw <= x1:
            return y0 + (y1 - y0) * (raw - x0) / (x1 - x0)
    return 1.0


def model_averages(pairs):
    """The model's own average rating per category, calibrated: ({category: average}, {category: weight}). It only fills the
    legacy `score_breakdown.dimensions` field for old clients; the score itself is manuscript_score."""
    scored = [p for p in pairs if p["scores"]["overall_coherence"] is not None and not p.get("found_by_full_check")]
    values = {key: [calibrate(p["scores"][key]) for p in scored
                    if key != "numeric_consistency" or p["numeric_applicable"]] for key in DIMENSIONS}
    applicable = sum(bool(items) for items in values.values())
    averages = {key: round(sum(items) / len(items), 4) if items else None for key, items in values.items()}
    weights = {key: 1 / applicable if items else 0.0 for key, items in values.items()}
    return averages, weights


def _norm_quote(value):
    return " ".join((value or "").lower().split())


def duplicate_issue_orders(scored):
    """Orders of the pairs whose contradiction is the same underlying issue as one an earlier pair already counted.

    An issue is identified by the sentence the review quoted for it. Several pairs quoting the same sentence are one problem
    seen from several sides, so only the first of them is scored; the others are left out of the checks (neither passed nor
    failed), which keeps a single bad sentence from being charged once per section it is quoted in."""
    seen, duplicate = set(), set()
    weight = {"Critical": 0, "Moderate": 1, "Minor": 2}     # one sentence quoted by several pairs is charged at its most serious
    for p in sorted(scored, key=lambda item: (weight.get(item.get("severity"), 3), item.get("order") or 0)):
        explanation = p.get("explanation") or {}
        if p.get("severity") not in ("Critical", "Moderate", "Minor"):
            continue
        keys = {(item.get("section"), _norm_quote(item.get("quote"))) for item in explanation.get("highlighted_inconsistencies") or []
                if item.get("quote")}
        if not keys:
            continue
        if keys <= seen:
            duplicate.add(p.get("order"))
        seen |= keys
    return duplicate


def _provisional(pair):
    from services import evidence
    roles = pair.get("roles") or {}
    return evidence.is_provisional(roles.get("section_a"), roles.get("section_b"))


def same_evidence_orders(scored):
    """Profile evidence_v1: orders of the pairs whose problem rests on the same sentences an earlier pair already counted, whichever of
    the two was highlighted and which was the reference, and however much of the sentence was quoted."""
    def same(a, b):
        return a in b or b in a

    weight = {"Critical": 0, "Moderate": 1, "Minor": 2}
    seen, duplicate = [], set()
    for p in sorted(scored, key=lambda item: (weight.get(item.get("severity"), 3), item.get("order") or 0)):
        explanation = p.get("explanation") or {}
        if p.get("severity") not in weight:
            continue
        quotes = {_norm_quote(i.get("quote")) for i in explanation.get("highlighted_inconsistencies") or [] if i.get("quote")}
        quotes |= {_norm_quote(r.get("sentence")) for r in explanation.get("reference_list") or [] if r.get("sentence")}
        if not quotes:
            continue
        if any(all(any(same(q, other) for other in earlier) for q in quotes) for earlier in seen):
            duplicate.add(p.get("order"))
        else:
            seen.append(quotes)
    return duplicate


def overall_from(values, power=None):
    """The overall score from the category percentages: a power mean, M_p = (sum(v^p) / n) ^ (1 / p).

    p = 1 is the plain average (every category counts the same and a strong category can hide a weak one). A lower p lets a weak
    category pull the overall down: p = 0 is the geometric mean and p = -1 the harmonic mean. Equal categories give the same result
    for every p. A category at 0 gives 0 for any p <= 0."""
    power = OVERALL_POWER if power is None else power
    if not values:
        return 0.0
    if power == 1:
        mean = sum(values) / len(values)
    elif power == 0:
        mean = 0.0 if min(values) <= 0 else math.exp(sum(math.log(v) for v in values) / len(values))
    elif power < 0 and min(values) <= 0:
        mean = 0.0
    else:
        mean = (sum(v ** power for v in values) / len(values)) ** (1 / power)
    score = float(math.ceil(round(mean, 6)))
    # Rounding up must never turn a paper that lost points into a perfect one: 100 is kept for papers where every area is 100.
    return min(score, PERFECT_SHOWN_BELOW) if score >= 100 and round(min(values), 4) < 100 else score   # 99.999999 is float noise, not a lost point


PERFECT_SHOWN_BELOW = 99.0   # the highest overall score a paper with any lost point can get (scoring-2026-11-29.6)


def whole_percent(value):
    """An area score as a whole number (scoring-2026-12-01.3, owner decision): rounded half up, but an area that lost any point is at
    most PERFECT_SHOWN_BELOW, never 100. The overall is then worked out from these whole numbers, so what is shown adds up."""
    exact = round(value, 6)   # 94.99999999 is float noise
    whole = float(math.floor(exact + 0.5))
    return min(whole, PERFECT_SHOWN_BELOW) if whole >= 100 and exact < 100 else whole
SCORING_VERSION = "scoring-2026-12-18.2"   # one Overall Score from the evaluated pairings; the four categories no longer have scores. Bump on every rule change.
# History: scoring-2026-11-28 (statuses, rulebook, caps), scoring-2026-11-29 (review below 0.95, missing transition 0.5,
# area = average of the neighbour rate and the far-apart rate), scoring-2026-11-29.2 (area = points / checks),
# scoring-2026-11-29.3 (missing link = whole pair rated below 0.5, costs 0.5 in Context, Operational and Logical only),
# scoring-2026-11-29.4 (no missing link when either part has fewer than 40 words),
# scoring-2026-11-29.5 (a pair with a part under 40 words the AI cleared keeps its point: the low-rating safety net does not apply),
# scoring-2026-11-29.6 (overall 100 only when every area is 100, else at most 99; a test statistic reported two ways is a Minor issue),
# scoring-2026-11-29.7 (a missing link costs half a point in Logical Support only, not in Context and Operational too),
# scoring-2026-11-29.8 (a missing link is a writing tip with a linking sentence and costs no point: the score is about agreement),
# scoring-2026-11-29.9 (a number whose words and digits differ is Minor; an effect claimed in a correlational study is Moderate),
# scoring-2026-11-30 (area = 100 minus a fixed cost per verified problem: Critical 30, Moderate 15, Minor 5; a result called
# significant with p above 0.05 is Moderate; effect claims are also read in the abstract and conclusion without "this study"),
# scoring-2026-11-30.2 (an objective the paper never answers is Moderate; an AI finding is charged to the area the AI named; a finding
# the second review misses is lowered one grade instead of dropped; a near-exact quote stands),
# scoring-2026-11-30.3 (a missing link costs Logical Support 3 points, at most 3 charged; never after a standalone abstract; a
# structured abstract's Background / Methods / Results / Conclusion stay in the abstract),
# scoring-2026-11-30.4 (results reported with no Methodology, or with no Discussion or Conclusion, are Moderate; a heading joined to the
# other column's text by a tab is found),
# scoring-2026-11-30.5 (only main parts are compared: a part needs 15 words, any other part 40; every neighbour pair is rated; the AI
# reports a real, quotable Minor difference even when the text flows (prompt 12); a result above p = 0.05 read as a link is Minor),
# scoring-2026-11-30.6 (a continued table or a database table description is joined to the part before it, not compared on its own),
# scoring-2026-11-30.7 (no missing link where two parts meet in a list, a table, a caption or a table description; advice that only
# rewrites a table description or a figure introduction is dropped; the AI is told tables and figures are supporting context, prompt 13),
# scoring-2026-11-30.8 (30.7 skipped whole neighbour checks at a list, table or caption and dropped any advice on a "Table N ..."
# sentence; now data-dictionary entries, figure and diagram descriptions and bare captions are taken out of the text that is read,
# a line with research figures is always kept, and every neighbour pair is checked on what is left),
# scoring-2026-11-30.9 (no missing link is asked of a part that describes a design artefact by its heading: user interface, use case,
# ERD, data dictionary, database or network design, architecture, flowcharts; the pair is still reviewed for contradictions),
# scoring-2026-12-02.3 (other wording is read for the objective or purpose, methodology, results, discussion and conclusion when
# the paper has no usual heading for that part, so those parts are paired too; services/parser.OTHER_WORDING),
# scoring-2026-12-02.4 (a weak link, an unfinished AI review and an unconfirmed subject earn the nearest of 0.5, 0.25 and 0.0 instead of
# the model's rating, so every check earns 1.0, 0.5, 0.25 or 0.0; rating_credit),
# scoring-2026-12-02.5 (no advice, and no linking sentence, under a part headed as a description, table, diagram, figure, chart, matrix or
# screenshot, or on a "Description:" entry; under_supporting_part),
# scoring-2026-12-15 (adviser decision: no score per category; one Overall Score = 100 minus the points of every distinct confirmed problem,
# a pairing charged once at its worst grade; every pairing is listed in a ledger with the category that validates it),
# scoring-2026-12-09 (owner decision 2026-12-09: ONLY cross-section pairs are compared; two sections that merely follow each other are not
# rated, reviewed, scored or recommended on. Every category is the points of its cross-section checks over their number; the flow part,
# the loose-link and subject-not-checked rules and the linking sentences are gone. Scores change on purpose).
GRADED = ("Critical", "Moderate", "Minor")

# What each grade means. A grade is decided by what the AI can QUOTE from the paper, never by the model's rating band.
SEVERITY_RULEBOOK = {
    "Critical": ("Both sections are quoted and the two statements cannot both be true about the same study (for example a different "
                 "sample size, design or answer to an objective), or the two sections are about different studies. Loses the check's whole share of the area."),
    "Moderate": ("A specific claim, method, aim or figure is quoted from one section and is clearly inconsistent with, or unsupported by, "
                 "what the other section says or promises. Loses three quarters of the check's share."),
    "Minor": "A small but real difference in a quoted figure, term or name between the two sections. Loses half of the check's share.",
    "None": "No quotable inconsistency. A low model rating alone is not an inconsistency.",
}

# How one check (one pair judged for one category) earns its point.
CHECK_RULES = {
    "contradiction": "An inconsistency was quoted in this category; the check loses part of its share by grade (Critical all of it, Moderate three quarters, Minor half).",
    "pass_reviewed": "The AI reviewed the pair and found nothing it could quote in this category: no points lost.",
    "pass_model": "The model rated the pair 95% or more, so it counts as consistent without an AI review: no points lost.",
    "no_figure_conflict": ("Both sections hold figures, but not where the model reads. The headcount comparison, the AI review and the "
                           "whole-paper check found no conflicting figures: no points lost."),
    "ai_failed": ("The AI review did not finish, so the check rests on the model's rating alone: no points lost at 50% or more, "
                  "otherwise it keeps its rating's share. Marked as an estimate."),
    "no_figures": "Not applicable: one or both sections hold no numerical data.",
    "whole_paper_other_category": "Not applicable: this pair was found by the whole-paper check and counts only in the category it contradicts.",
    "no_rating": "Insufficient evidence: the model could not rate this part, and there is no AI verdict to fall back on.",
    "not_rated": "Insufficient evidence: one of the sections has too little text to rate.",
    "same_issue": "Not counted: the same quoted sentence is already counted for another pair.",
    "advice_filtered": ("The AI graded a problem here, but every sentence it quoted is supporting text (a label, a caption, a table, "
                        "diagram or screen description, or a sentence that is not in the part), so there is nothing to fix in the "
                        "argument. No recommendation is shown and it costs nothing: full point."),
}
# Added to the report only while a profile that needs it is on (the default report is unchanged).
PROFILE_CHECK_RULES = {
    "penalty_v1": {
        "contradiction": ("An inconsistency was quoted in this category; it takes points off the area by grade (Critical 15, Moderate 5, "
                          "Minor 1)."),
    },
    "proof_v1": {
        "not_selected": ("Not reviewed (profile proof_v1): this pair was not among the pairs sent for AI review. It is not counted, so "
                         "it is neither a pass nor a failure."),
    },
    "applicability_v1": {
        "not_applicable_for_pair": ("Not applicable (profile applicability_v1): for this pair of sections the part does not apply (design choice, "
                                    "pending expert validation). It is not counted, so it is neither a pass nor a failure."),
    },
    "evidence_v1": {
        "ai_unavailable": ("Not reviewed (profile evidence_v1): the AI did not answer for this pair. It is not counted, so it is "
                           "neither a pass nor a failure."),
        "provisional_pair": ("Held (profile evidence_v1): the reason for comparing these two parts has not been accepted yet. It is not "
                             "counted, so it is neither a pass nor a failure, and no advice is given on it."),
    },
    "numbers_v2": {
        "unverified_numbers": ("Unverified (profile numbers_v2): no quantity (a figure with the same unit and meaning) appears in both sections, so "
                               "no number could be checked. It earns no pass and does not count as a check."),
        "matched_quantity": ("Matched (profile numbers_v2): the same quantity appears in both sections with the same value. The check takes "
                             "the stricter of that and the model's rating: a full point only when the rating also passes."),
    },
}


def severity_rulebook():
    """SEVERITY_RULEBOOK as the report words it: under penalty_v1 each grade says what it costs in points, not in shares."""
    from services import scoring_profiles
    if not scoring_profiles.enabled("penalty_v1"):
        return SEVERITY_RULEBOOK
    return {grade: rule.split(" Loses ")[0] + (f" Takes {int(PENALTY_POINTS[grade])} {'point' if PENALTY_POINTS[grade] == 1 else 'points'} off the area."
                                               if grade in PENALTY_POINTS else "")
            for grade, rule in SEVERITY_RULEBOOK.items()}


def check_rules_for_report():
    from services import scoring_profiles
    extra = {}
    for name in scoring_profiles.active():
        extra.update(PROFILE_CHECK_RULES.get(name, {}))
    return {**CHECK_RULES, **extra} if extra else CHECK_RULES


CHECK_STATUSES = {
    "evaluated": "Judged and counted in the score.",
    "ai_failed": "Counted, but on the model's rating alone because the AI review did not finish.",
    "not_applicable": "This category does not apply to this pair. Not counted, so it neither lowers nor raises the score.",
    "insufficient_evidence": "There was not enough to judge. Not counted.",
    "same_issue": "Already counted for another pair. Not counted again.",
}


def rating_credit(rating):
    """The credit a check earns when it rests on the model's rating (a weak link, a check the AI did not finish, a pair not confirmed to
    be about the same study): the nearest of 0.5, 0.25 and 0.0, so a check only ever earns 1.0, 0.5, 0.25 or 0.0 (scoring-2026-12-02.4).
    Under 0.125 is 0.0, from 0.125 to under 0.375 is 0.25, from 0.375 up is 0.5. A rating of 0.5 or more passes and never comes here."""
    return 0.0 if rating < 0.125 else 0.25 if rating < 0.375 else 0.5


def _quoted_in(pair, key):
    """Was a problem quoted for this pair in this category (by the AI review or a fixed rule)?"""
    if pair.get("severity") not in GRADED:
        return False
    also = (pair.get("explanation") or {}).get("also_failed") or {}
    return pair.get("failed_dimension") == key or key in also


def _profile_not_applicable(pair, key):
    """Profile applicability_v1 (OFF by default, services/applicability.py): is this part not applicable for this pair?
    Never when a problem was quoted in the part, and never for a whole-paper pair (it keeps its own rule below)."""
    from services import scoring_profiles
    if not scoring_profiles.enabled("applicability_v1") or pair.get("found_by_full_check") or _quoted_in(pair, key):
        return False
    from services import applicability
    return not applicability.part_counts(pair, key)


def _profile_numbers_unverified(pair):
    """Profile numbers_v2 (OFF by default, services/numbers_v2.py): no quantity matched between the two sections, so the numbers are
    unverified and the model's numeric head is ignored. A problem quoted in the part, and a whole-paper pair, keep their own rules."""
    from services import scoring_profiles
    result = pair.get("numbers_v2")
    return bool(scoring_profiles.enabled("numbers_v2") and result and result["state"] == "unverified"
                and not pair.get("found_by_full_check") and not _quoted_in(pair, "numeric_consistency"))


def _profile_numbers_matched(pair):
    """Profile numbers_v2 (OFF by default): a quantity was matched between the two sections with the same value. The numeric check then
    takes the STRICTER of the rule result (a pass) and the model head's result. A quoted problem in the part and a whole-paper pair keep
    their own rules."""
    from services import scoring_profiles
    result = pair.get("numbers_v2")
    return bool(scoring_profiles.enabled("numbers_v2") and result and result["state"] == "matched"
                and not pair.get("found_by_full_check") and not _quoted_in(pair, "numeric_consistency"))


def _proven_charge(pair, key):
    """Profile proof_v1: this pair holds a shown problem in this category, so no pairing list may drop its cost."""
    from services import scoring_profiles
    if not scoring_profiles.enabled("proof_v1") or pair.get("severity") not in GRADED:
        return False
    return pair.get("failed_dimension") == key or key in ((pair.get("explanation") or {}).get("also_failed") or {})


def _check(pair, key):
    """(status, rule, credit, severity charged) for one pair judged for one category."""
    if pair.get("not_selected") and pair.get("severity") is None and not _profile_not_applicable(pair, key):
        return "insufficient_evidence", "not_selected", None, None   # left out by the review limit, not an AI failure
    if _profile_not_applicable(pair, key) and not _proven_charge(pair, key):
        return "not_applicable", "not_applicable_for_pair", None, None
    if key == "numeric_consistency" and _profile_numbers_unverified(pair):
        return "insufficient_evidence", "unverified_numbers", None, None
    if pair.get("advice_filtered"):
        return "evaluated", "advice_filtered", 1.0, None
    severity = pair.get("severity")
    explanation = pair.get("explanation") or {}
    also = explanation.get("also_failed") or {}
    if pair.get("found_by_full_check") and pair.get("failed_dimension") != key and key not in also:
        return "not_applicable", "whole_paper_other_category", None, None
    figures = pair.get("figures_in_sections", pair.get("numeric_applicable", True)) or pair.get("numeric_applicable")
    if key == "numeric_consistency" and not figures:
        return "not_applicable", "no_figures", None, None
    graded = severity in GRADED
    charge = severity if graded and pair.get("failed_dimension") == key else (also.get(key) if graded else None)
    if charge:
        return "evaluated", "contradiction", CONTRADICTION_CREDIT.get(charge, 0.0), charge
    if key == "numeric_consistency" and _profile_numbers_matched(pair):
        head = pair["scores"].get(key)   # the rule passes, so the stricter result is the head's; no head: the rule alone
        return "evaluated", "matched_quantity", 1.0 if head is None or head >= CHECK_PASS_AT else rating_credit(head), None
    rating = pair["scores"].get(key)
    model_rated = rating is not None and (key != "numeric_consistency" or pair.get("numeric_applicable", True))
    if severity is None:   # no AI verdict: only the model's rating is left
        if not model_rated:
            return "insufficient_evidence", "no_rating", None, None
        from services import scoring_profiles
        if scoring_profiles.enabled("evidence_v1") or scoring_profiles.enabled("proof_v1"):   # no review, no points either way
            return "insufficient_evidence", "ai_unavailable", None, None
        return "ai_failed", "ai_failed", 1.0 if rating >= CHECK_PASS_AT else rating_credit(rating), None
    if not model_rated:
        return "evaluated", "no_figure_conflict", 1.0, None
    if not pair.get("explanation"):
        return "evaluated", "pass_model", 1.0, None
    return "evaluated", "pass_reviewed", 1.0, None


def manuscript_score(pairs, transitions=None):
    """(overall score, category breakdown), counted as points earned over checks. docs/SCORING.md explains it with an example.

    A check is one pair of sections judged for one of the four categories; every check is worth 1 point and earns what
    CHECK_RULES allows. Only checks with status "evaluated" or "ai_failed" count (CHECK_STATUSES): a category that does not
    apply to a pair, or that could not be judged, neither lowers nor raises the score.

    Points are lost to an inconsistency the AI could quote, graded by SEVERITY_RULEBOOK, and only in the category it was
    charged to: a Critical contradiction never spills over into the pair's other categories. A pair the AI could not review falls back to the
    model's rating and is counted in `estimated`.

    Every pair is a cross-section pair (owner decision 2026-12-09: two sections that merely follow each other are not compared).
    Pairs are grouped by their two roles (pairing.group_key): every methodology subsection against every results subsection is
    ONE check, scored at the lowest score in the group, so a paper split into many subsections does not inflate the count.
    The category is the points earned over the checks counted: cross points / cross groups x 100 (docs/SCORING.md, section 39). "N/A" when a category has no
    counted checks, with `na_reason`. The overall score is `overall_from` of the
    applicable categories, rounded up. Every pair gets a `score_trace` with each check's status, rule, points and its cost.
    `transitions` is accepted for older callers and not used."""
    from services.pairing import group_key, group_label
    from services import applicability, scoring_profiles
    scored = [p for p in pairs if p["scores"]["overall_coherence"] is not None]
    duplicates = duplicate_issue_orders(scored) | {p.get("order") for p in scored if p.get("issue_shown_elsewhere")}
    if scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default
        from services import evidence
        duplicates |= same_evidence_orders(scored)
    traces = {id(p): {} for p in pairs}
    for p in pairs:
        if p["scores"]["overall_coherence"] is None:
            traces[id(p)] = {name: {"status": "insufficient_evidence", "rule": "not_rated", "credit": None, "counted": False}
                             for name in DIMENSION_NAMES.values()}
    breakdown = {}
    penalised = scoring_profiles.enabled("penalty_v1")   # candidate profile, OFF by default
    for key, name in DIMENSION_NAMES.items():
        groups = {}
        for p in scored:
            if scoring_profiles.enabled("evidence_v1") and _provisional(p) and not _proven_charge(p, key):   # held for review
                status, rule, credit, charge = "not_applicable", "provisional_pair", None, None
            elif p.get("order") is not None and p.get("order") in duplicates:
                status, rule, credit, charge = "same_issue", "same_issue", None, None
            else:
                status, rule, credit, charge = _check(p, key)
            rating = p["scores"].get(key)
            entry = {"status": status, "rule": rule, "credit": None if credit is None else round(credit, 4),
                     "severity": charge, "rating": None if rating is None else round(rating, 4),
                     "kind": "cross", "counted": credit is not None}
            traces[id(p)][name] = entry
            if credit is None:
                continue
            groups.setdefault(group_key(p), []).append((p, entry))
        cross_checks = []
        for gkey, members in groups.items():
            members.sort(key=lambda item: (item[1]["credit"], item[0].get("order") or 0))
            first, entry = members[0]
            entry.update(group=group_label(gkey), group_size=len(members))
            for other, other_entry in members[1:]:   # represented by the lowest-scoring pair of its group
                other_entry.update(counted=False, group=group_label(gkey), represented_by=f"P{first.get('order')}")
            cross_checks.append((first, entry))
        floored = scoring_profiles.enabled("evidence_v1")   # candidate profile, OFF by default
        total = len(cross_checks)
        passed = sum(e["credit"] >= 1 for _, e in cross_checks)
        earned = sum(e["credit"] for _, e in cross_checks)
        failures = [{"order": p.get("order"), "section_a": p.get("section_a", ""), "section_b": p.get("section_b", ""),
                     # contradiction: a quoted finding; estimate: the AI could not finish, model rating used
                     "reason": "contradiction" if e["rule"] == "contradiction" else "estimate", "rule": e["rule"],
                     "severity": e["severity"], "rating": e["rating"], "credit": e["credit"], "kind": e["kind"]}
                    for p, e in cross_checks if e["credit"] < 1]
        cross_pairs = sum(len(members) for members in groups.values())
        if not total:
            breakdown[name] = {"score": "N/A",
                               "na_reason": "Not applicable: no numerical data" if key == "numeric_consistency"
                               else "Not applicable: no pair could be judged in this category",
                               "halves": False, "items": 0, "passed": 0, "issues": 0, "pairs": 0, "failures": [],
                               "cross": {"items": 0, "passed": 0, "pairs": 0, "groups": 0},
                               "basis": None, "limited": False, "estimated": 0, "baseline": None, "penalty": 0, "deductions": []}
            continue
        found = [(p, e) for members in groups.values() for p, e in members if e["rule"] == "contradiction"] if penalised else []
        score = earned / total   # points earned / checks counted: every counted check weighs the same (scoring-2026-11-29.6)
        share = 100 / total      # what one check is worth in this category
        for _, entry in cross_checks:
            lost_share = share
            if floored:   # a lost point is never worth more than in an area with MIN_HALF_CHECKS checks, whatever the grade
                lost_share = 100 / max(total, MIN_HALF_CHECKS)
            entry["category_points_lost"] = round((1 - entry["credit"]) * lost_share, 4)
            entry["category_points"] = round(share - entry["category_points_lost"], 4)
        if floored:
            score = 1 - sum(e["category_points_lost"] for _, e in cross_checks) / 100
            score = min(1.0, max(0.0, round(score, 6)))
            earned = score * total
        if penalised:   # every verified finding takes its own points, also one in a pair its group's representative stands for
            for _, entry in [item for members in groups.values() for item in members]:
                entry.pop("category_points", None)
                entry["category_points_lost"] = PENALTY_POINTS.get(entry["severity"], 0.0) if entry["rule"] == "contradiction" else 0.0
                if entry["category_points_lost"]:
                    entry["counted"] = True
                    entry.pop("represented_by", None)
            score = max(0.0, 1 - sum(e["category_points_lost"] for _, e in found) / 100)
            failures = [{"order": p.get("order"), "section_a": p.get("section_a", ""), "section_b": p.get("section_b", ""),
                         "reason": "contradiction", "rule": e["rule"], "severity": e["severity"], "rating": e["rating"],
                         "credit": e["credit"], "kind": e["kind"]} for p, e in found]
        # Where the points went, for "Where points were lost": a quoted problem (its grade).
        deductions = [{"order": p.get("order"), "section_a": p.get("section_a", ""), "section_b": p.get("section_b", ""),
                       "severity": entry["severity"], "points": entry["category_points_lost"],
                       **({"within": p["within_section"]} if p.get("within_section") else {})}
                      for p, entry in (found if penalised else cross_checks)
                      if entry["rule"] == "contradiction" and entry["category_points_lost"] > 0]
        estimated = sum(e["status"] == "ai_failed" for _, e in cross_checks)
        breakdown[name] = {"score": whole_percent(score * 100), "exact": round(score * 100, 2), "halves": False, "items": total,
                           "passed": passed,
                           "issues": sum(f["reason"] == "contradiction" for f in failures), "pairs": total,
                           "failures": failures,
                           "cross": {"items": total, "passed": passed, "credit": round(earned, 2),
                                     "pairs": cross_pairs, "groups": len(cross_checks)},
                           "points": {"perfect": passed,
                                      "partial": sum(f["credit"] > 0 for f in failures),
                                      "zero": sum(f["credit"] == 0 for f in failures),
                                      "earned": round(earned, 2), "total": total},
                           "basis": "points_over_checks",
                           "limited": total < MIN_HALF_CHECKS, "estimated": estimated,
                           "baseline": None, "penalty": round(sum(d["points"] for d in deductions), 2), "deductions": deductions}
        if penalised:
            breakdown[name]["basis"] = "severity_penalty"
            # nothing found and no check the AI actually reviewed: that is not a perfect area
            if not found and estimated == total:
                breakdown[name].update(score="N/A", exact=None, na_reason="Not enough evidence: the AI review did not finish")
    applicable = [name for name, entry in breakdown.items() if entry["score"] != "N/A"]
    if scoring_profiles.enabled("applicability_v1"):   # the check count beside each area score (only when the profile is on)
        for name in DIMENSION_NAMES.values():
            not_applicable = sum(traces[id(p)][name].get("rule") == "not_applicable_for_pair" for p in scored)
            breakdown[name]["applicability"] = {"checks_counted": breakdown[name].get("items", 0), "pairs_not_applicable": not_applicable}
    for p in pairs:
        checks = traces[id(p)]
        for entry in checks.values():
            if entry.get("category_points_lost") is not None and applicable:
                entry["overall_points_lost"] = round(entry["category_points_lost"] / len(applicable), 4)
        p["score_trace"] = {"checks": checks,
                            "points_lost": round(sum(e.get("overall_points_lost") or 0 for e in checks.values()), 4)}
        if scoring_profiles.enabled("applicability_v1"):   # only when the profile is on, so the default report is unchanged
            p["score_trace"]["applicability"] = applicability.pair_report(p)
    values = [breakdown[name]["score"] for name in applicable]
    overall = overall_from(values)
    return score_cap(pairs, overall)["score"], breakdown


# The worst verified grade sets a ceiling on the overall score (owner decision, 2026-11-29). The per-check and per-category maths
# are untouched: the ceiling is applied last, so one serious contradiction can never hide behind many passing checks.
# No ceilings since scoring-2026-12-02.2 (owner decision 2026-12-02): a Critical finding capped the overall at 69 even when the four
# areas averaged 95, which read as a contradiction. A finding now lowers only its own check and area. The old rule was
# (("Critical", 69.0, "Needs Revision"), ("Moderate", 84.0, "Solid")).
SCORE_CAPS = ()


def score_cap(pairs, overall):
    """{"score", "uncapped", "applied", "grade", "ceiling", "pairs", "note"}: the overall score after the ceiling set by the worst
    verified finding. A finding counts when its grade survived the severity rulebook (enforce_severity) on a rated pair."""
    rated = [p for p in pairs if p["scores"].get("overall_coherence") is not None]
    for grade, ceiling, band_name in SCORE_CAPS:
        found = sorted((p for p in rated if p.get("severity") == grade), key=lambda p: p.get("order") or 0)
        if not found:
            continue
        ids = [f"P{p.get('order')}" for p in found]
        where = ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}"
        finding = f"{grade} finding{'s' if len(ids) > 1 else ''} in {where}"
        if overall > ceiling:
            return {"score": ceiling, "uncapped": overall, "applied": True, "grade": grade, "ceiling": ceiling, "band": band_name,
                    "pairs": ids, "note": f"Overall Score: {ceiling:g}% (Capped from {overall:g}% due to {finding})"}
        return {"score": overall, "uncapped": overall, "applied": False, "grade": grade, "ceiling": ceiling, "band": band_name,
                "pairs": ids, "note": f"Overall Score: {overall:g}% (already at or below the {ceiling:g}% ceiling set by the {finding})"}
    return {"score": overall, "uncapped": overall, "applied": False, "grade": None, "ceiling": None, "band": None, "pairs": [],
            "note": f"Overall Score: {overall:g}% (the average of the areas, rounded up)"}


def enforce_severity(explanation, names):
    """Applies SEVERITY_RULEBOOK to one AI verdict: a grade needs a verified quote, and Critical needs both sections quoted.
    The rule that decided the grade is kept in `severity_rule`, so a report can say why a problem is Critical."""
    grade = explanation.get("severity")
    if grade not in GRADED:
        if grade == "None":
            explanation.setdefault("severity_rule", "None: " + severity_rulebook()["None"])
        return
    issues = explanation.get("highlighted_inconsistencies") or []
    edits = [item for item in explanation.get("recommendations") or [] if item.get("original_sentence")]
    if not issues and not edits:
        explanation.update(severity="None", failed_dimension="none", also_failed={}, recommendations=[], reference_list=[],
                           severity_rule="None (the AI gave a grade but quoted nothing from the paper). " + severity_rulebook()["None"])
        return
    quoted = {item.get("section") for item in issues} | {item.get("section") for item in explanation.get("reference_list") or []}
    if grade == "Critical" and not set(names) <= quoted:
        explanation["severity"] = "Moderate"
        explanation["severity_rule"] = "Moderate (lowered from Critical: only one section was quoted). " + severity_rulebook()["Moderate"]
        return
    explanation["severity_rule"] = f"{grade}: " + severity_rulebook()[grade]


def scoring_summary(flow, breakdown, review_status=None):
    """The scoring rules used, how many checks had each status, and what the score could not cover."""
    from services import scoring_profiles
    statuses = collections.Counter()
    grouped = 0
    for pair in flow:
        for entry in ((pair.get("score_trace") or {}).get("checks") or {}).values():
            statuses[entry["status"]] += 1
            grouped += bool(entry.get("represented_by"))
    limitations = []
    unreviewed = (review_status or {}).get("unreviewed") or 0
    if unreviewed:
        limitations.append(f"{unreviewed} section {'pair' if unreviewed == 1 else 'pairs'} could not be reviewed by the AI, so "
                           f"{'its checks rest' if unreviewed == 1 else 'their checks rest'} on the model's rating alone.")
    dropped = sum(pair.get("recommendations_dropped") or 0 for pair in flow)
    if dropped:
        limitations.append(f"{dropped} AI {'suggestion was' if dropped == 1 else 'suggestions were'} left out because "
                           f"{'it does not fit' if dropped == 1 else 'they do not fit'} the quoted text (the sentence is not in the "
                           "section, or the suggestion asks for something outside the text).")
    reused = (review_status or {}).get("reused_pair_answers")
    if reused:
        limitations.append(f"{reused} pair {'answer was' if reused == 1 else 'answers were'} reused from an earlier scan of the same text.")
    saved = (review_status or {}).get("reused_whole_paper_answers")
    if saved:
        limitations.append(f"The whole-paper check reused {saved} saved {'answer' if saved == 1 else 'answers'} from an earlier scan of the same text.")
    if (review_status or {}).get("objective_check") == "failed":
        limitations.append("The check that every objective is answered could not finish, so a missing answer may not be shown. Scan again.")
    unverified = (review_status or {}).get("unverified") or 0
    if unverified:
        limitations.append(f"{unverified} possible {'problem was' if unverified == 1 else 'problems were'} not counted because the AI "
                           "could not quote the exact words from the paper.")
    if (review_status or {}).get("whole_paper_check") in ("partial", "failed"):
        limitations.append(WHOLE_PAPER_NOTE)
    na = {name: entry.get("na_reason") for name, entry in breakdown.items() if entry.get("score") == "N/A"}
    # Nothing could be scored (no area had a countable check): the report shows "No score", never a 0 that looks like a result.
    no_score = bool(breakdown) and all(entry.get("score") == "N/A" for entry in breakdown.values())
    cap = score_cap(flow, overall_from([entry["score"] for entry in breakdown.values() if entry.get("score") != "N/A"]))
    if no_score:
        cap = dict(cap, note="No score: no part of the paper could be compared and scored.")
        limitations.append("No score: no part of the paper could be compared and scored, for example because every section was too short.")
    return {"scoring_version": SCORING_VERSION, "no_score": no_score, "severity_rulebook": severity_rulebook(), "check_rules": check_rules_for_report(),
            "check_statuses": CHECK_STATUSES, "status_counts": dict(statuses), "grouped_checks": grouped,
            "not_applicable_categories": na, "limitations": limitations,
            "score_cap": cap,
            "caps": [{"grade": grade, "ceiling": ceiling, "band": band_name} for grade, ceiling, band_name in SCORE_CAPS],
            "formula": ("Each category has 100 points, shared equally by its checks (far-apart pairs with the same two roles count as one "
                        "check, at their lowest score), shown as a whole number. Overall = average of the applicable categories, rounded up.")
            if not scoring_profiles.enabled("penalty_v1") else
            "Each category starts at 100 and loses the points of its problems (Critical 15, Moderate 5, Minor 1). Overall = 100 minus all of them."}


def merge_repeated_sections(parsed_sections, section_order):
    merged = {}
    for heading in section_order:
        if heading not in parsed_sections:
            continue
        base = re.sub(r" \(\d+\)$", "", heading)
        text = (parsed_sections[heading] or "").strip()
        if base in merged:
            if text:
                merged[base]["text"] = "\n".join(filter(None, (merged[base]["text"], text)))
        else:
            merged[base] = {"name": heading, "text": text}
    return list(merged.values())


def is_prose(text):
    """False for text that is mostly table rows or diagram labels: it has no argument to compare with the rest of the paper."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    words = sum(len(line.split()) for line in lines)
    if not words:
        return False
    table_words = sum(len(line.split()) for line in lines if " | " in line)
    label_words = sum(len(line.split()) for line in lines if len(line.split()) <= 4)
    return not (table_words / words >= 0.35 or (len(lines) >= 10 and label_words / words >= 0.6))


_CITATION_LINE = re.compile(r"(?i)(?:\bdoi\b|https?://|retrieved from|\bet al\.?,?\s*\(?\d{4}|^\s*\[?\d+\]\s|^[A-Z][A-Za-z'\-]+,\s+(?:[A-Z]\.\s*){1,3}[,&(])")
_CAPTION = re.compile(r"(?i)^\s*(?:table|figure|fig\.?|appendix)\s*[\dA-Z]+\s*[:.\-\u2013\u2014|]")
_CONTENTS_LINE = re.compile(r"(?i)(?:\t|\.{4,}|\s{4,})\s*(?:\d{1,3}|[ivxlc]{1,7})\s*$")   # "Summary ........ 101"
_ASKS_FOR_EXTRA = re.compile(r"(?i)\b(?:add|insert|include|create|provide|cite)\b[^.]{0,60}\b(?:tables?|figures?|diagrams?|citations?|references?|sources?)\b")


# ---- labels and headings are not sentences ------------------------------------------------------------------------------
# A recommendation must rewrite a sentence of the argument. A heading ("Statement of the Problem"), a table header or caption
# ("Profile of the Respondents by Age") or an isolated term is not one, so advice on it is rejected (owner decision 2026-11-29):
# fewer than LABEL_MIN_WORDS words, no verb, or a Title-Case line with no closing punctuation. The verb test is deterministic (no
# tagger model), so the API decides the same way locally and in production.
LABEL_MIN_WORDS = 5
_AUXILIARIES = set("""is are was were be been being am has have had having do does did can could will would shall should may might must
isn't aren't wasn't weren't hasn't haven't hadn't doesn't don't didn't can't cannot couldn't won't wouldn't shouldn't""".split())
_VERB_BASES = """show reveal indicate suggest find use conduct collect analyze analyse examine explore assess measure determine identify
describe explain present report include involve compare test aim seek focus provide improve increase decrease reduce affect influence
support demonstrate confirm establish develop design implement apply adopt employ utilize select choose administer distribute gather
record observe interview survey answer respond participate complete perform achieve obtain gain score rate rank need require lack
remain become seem appear help allow enable cause lead result follow occur exist differ vary depend relate correlate contribute
serve address discuss highlight emphasize note state claim argue propose recommend conclude summarize investigate evaluate
consider expect believe know think feel see make take give get go come say tell ask work learn teach study read write spend
create build encourage motivate engage enhance limit prevent ensure check verify validate compute calculate estimate predict
represent mean define refer consist contain cover range reach fall rise grow drop change continue begin start end stop""".split()
_VERB_FORMS = set()
for _base in _VERB_BASES:
    _VERB_FORMS |= {_base + "s", _base + "es", _base + "d", _base + "ed"}
    if _base.endswith("y"):
        _VERB_FORMS |= {_base[:-1] + "ies", _base[:-1] + "ied"}
_VERB_FORMS |= set("found made took gave got went came said told knew thought felt saw led began grew fell rose spent taught wrote built chose".split())
_VERB_BASE_SET = set(_VERB_BASES)
# after these words a base form ("the study", "of use", "a survey") is a noun, not a verb
_NOUN_CUES = set("""the a an of in on for to with by from at as and or this that these those its their our his her my your
each every some any no its""".split())


def _has_verb(sentence):
    words = re.findall(r"[a-z']+", sentence.lower())
    for at, word in enumerate(words):
        if word in _AUXILIARIES or word in _VERB_FORMS or (len(word) > 5 and word.endswith("ed")):
            return True
        if word in _VERB_BASE_SET and at > 0 and words[at - 1] not in _NOUN_CUES:
            return True   # "the results show", "students use": a base form after a subject
    return False


def looks_like_label(sentence):
    """True for a heading, a table header or caption, or an isolated term: not a sentence that advice can rewrite."""
    text = " ".join((sentence or "").split())
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", text)
    if len(words) < LABEL_MIN_WORDS or not _has_verb(text):
        return True
    long_words = [word for word in words if len(word) > 3 and word.isalpha()]
    title_case = long_words and sum(word[0].isupper() for word in long_words) / len(long_words) >= 0.75
    return bool(title_case and not re.search(r"[.!?:;\"')\]]$", text))


def senseless_recommendation(item):
    """A recommendation about a reference entry, a table row, a caption or a diagram label, or one that only asks for another
    citation, table or figure, does not fix an inconsistency in the argument."""
    sentence = (item.get("original_sentence") or "").strip()
    if sentence and looks_like_label(sentence):   # a heading, caption, table header or isolated term is not a sentence to rewrite
        return True
    if sentence and (" | " in sentence or _CITATION_LINE.search(sentence) or _CAPTION.match(sentence) or _CONTENTS_LINE.search(sentence)
                     or sentence.startswith(("\u25cf", "\u2022", "\u25aa"))):
        return True
    # A data-dictionary entry, a figure or diagram description or a caption title is supporting text, not the argument: rewriting it
    # fixes nothing about whether the parts agree. A sentence that reports research figures about a table is not one (descriptive_line).
    if sentence and descriptive_line(sentence):
        return True
    return bool(_ASKS_FOR_EXTRA.search(item.get("issue") or "")) and not sentence


def removes_shared_wording(item, other_text):
    """True when the advice only DELETES words and the other section of the pair states those same words ("the Framework says
    Cebu-based, remove it" when the Introduction says Cebu-based too). Following it would take away something both sections say, so
    it cannot make them agree. Only a named or hyphenated term counts, and every longer word removed must be in the other section."""
    def words(text):
        return re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", text or "")
    before = words(item.get("original_sentence"))
    after = [word.lower() for word in words(item.get("recommended_revision"))]
    if not after or len(after) >= len(before) or not other_text:
        return False
    removed, at = [], 0
    for index, word in enumerate(before):
        if at < len(after) and word.lower() == after[at]:
            at += 1
        else:
            removed.append((index, word))
    if at != len(after):   # something was reworded or added, not only deleted
        return False
    named = [word for index, word in removed if "-" in word or (index and word[0].isupper())]
    other = {word.lower() for word in words(other_text)}
    return bool(named) and all(word.lower() in other for _, word in removed if len(word) > 3)


# Parts of a paper that carry no argument to check against the rest: front matter, lists and back matter.
_NON_ARGUMENT = re.compile(r"(?i)^(?:chapter\s+\w+\s*[:.\-]?\s*)?(?:acknowledg\w*|dedication|approval sheet|certificat\w*(?:\s+.*)?|declaration|table of contents|contents|"
                           r"list of\s+.+|appendix\b.*|appendices|curriculum vitae|glossary|abbreviations?|team composition|title page|preface|biograph\w+)\s*$")


def is_argument_section(name):
    return not _NON_ARGUMENT.match(re.sub(r"\s*\(\d+\)$", "", (name or "").strip()))


# Lines that are not body text: page numbers ("12", "iv", "- 25 -", "Page 4 of 10"), "continued" captions and table rows.
_ROMAN = r"(?=[ivxlcdm])m{0,4}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
_PAGE_NUMBER = re.compile(rf"(?i)^\s*(?:page\s*)?[-\u2013\u2014]?\s*(?:\d{{1,4}}|{_ROMAN})\s*(?:(?:of|/)\s*\d{{1,4}})?\s*[-\u2013\u2014]?\s*$")
_CONTINUED = re.compile(r"(?i)^.{0,90}\b(?:cont(?:inued|['\u2019]d)|continuation)\.?\s*$")


def _line_key(line):
    return re.sub(r"\s+", " ", line.strip().lower())


# Supporting text that states no research claim (scoring-2026-11-30.8): a data-dictionary entry ("The User table stores account and
# profile information ..."; a line of columns with keys and types), a sentence that describes a figure, diagram, illustration or screen
# ("Figure 42 presents the Entity Relationship Diagram ...", "The following figures presented here are the User Interface Design ..."),
# and a bare caption title ("Table 1. Characteristics of studies ..."). A line is only treated so when it is a whole line that ends a
# sentence (a PDF line cut mid-sentence is never removed) and it carries no research figure: "Table 2 shows that 45% of the respondents
# ..." is a result and is always kept, and so is any "Table N shows ..." sentence of the Results.
_DESCRIBED_VISUAL_RE = re.compile(r"(?i)^\s*(?:(?:figure|fig\.|diagram|illustration|plate|screen(?:shot)?)\s*\d+|the\s+(?:following\s+)?"
                                  r"(?:figures?|diagrams?|screens?|screenshots?|illustrations?)\b(?:\s+(?:above|below|presented\s+here))?)")
_CAPTION_VERB_RE = re.compile(r"(?i)\b(?:shows?|presents?|reveals?|indicates?|summari[sz]es?|depicts?|illustrates?|displays?)\b")
_VISUAL_LABEL_RE = re.compile(r"(?i)^\s*(?:table|figure|fig\.|chart|diagram|illustration|plate|screen|appendix)\s*[\dA-Z.]+")


def descriptive_line(line, ends_paragraph=False):
    """'dictionary', 'figure' or 'caption' when the line is supporting text with no research claim of its own; None otherwise.
    `ends_paragraph`: the line is the last of its paragraph (a blank line or the end of the part follows), so it is a whole sentence
    even without a full stop ("The NOTIFICATION table stores the in-app notifications sent to users")."""
    text = (line or "").strip()
    if not text or len(text.split()) > 60:
        return None
    whole = ends_paragraph or bool(re.search(r"[.!?:]\s*$", text))
    if (_TABLE_STORES_RE.search(text) and whole) or len(_SCHEMA_WORDS_RE.findall(text)) >= 2:
        kind = "dictionary"
    elif _DESCRIBED_VISUAL_RE.match(text) and whole:
        kind = "figure"
    elif _CAPTION.match(text) and not _CAPTION_VERB_RE.search(text):
        kind = "caption"
    else:
        return None
    return None if has_figures(_VISUAL_LABEL_RE.sub("", text)) else kind


def clean_analysis_text(sections):
    """Only real body paragraphs are read by the model and the AI. Page numbers, "continued" captions, table rows, running
    headers or footers (a short line repeated through the paper), and supporting text with no research claim (descriptive_line:
    data-dictionary entries, figure and diagram descriptions, bare caption titles) are removed from every section's text. `sections` is a list of
    {name, text}; the same list is returned with cleaned text."""
    repeats = {}
    for section in sections:
        for line in section["text"].splitlines():
            key = _line_key(line)
            if key and len(key.split()) >= 2 and len(key) <= 90 and not re.search(r"[.!?:;]$", key) and not re.match(r"[\u2022\u25cf*\-]\s", key):
                repeats[key] = repeats.get(key, 0) + 1
    running = {key for key, count in repeats.items() if count >= 4}
    cleaned = []
    for section in sections:
        lines = section["text"].splitlines()
        ends = [index + 1 == len(lines) or not lines[index + 1].strip() for index in range(len(lines))]
        kept = [line for line, last in zip(lines, ends)
                if not (_PAGE_NUMBER.match(line) or _CONTINUED.match(line) or " | " in line or _line_key(line) in running
                        or descriptive_line(line, ends_paragraph=last))]
        cleaned.append(dict(section, text="\n".join(kept).strip()))
    return cleaned


HEADING_ONLY = "Heading only: it has no text of its own, and the parts under it are scanned."
CHAPTER = "Chapter heading"
NO_HOST = "No part of the paper was long enough to read it with."


def comparable_sections_report(parsed_sections, section_order, section_roles):
    """(sections compared, sections left out with the reason for each). See comparable_sections."""
    kept, excluded = [], []
    for section in merge_repeated_sections(parsed_sections, section_order):
        if section_roles.get(section["name"]) == "references":
            excluded.append({"name": section["name"], "reason": "Reference list: its entries are checked in the citation audit, not compared with other sections."})
        elif not is_argument_section(section["name"]):
            excluded.append({"name": section["name"], "reason": "Front or back matter (for example acknowledgements, contents, lists or appendices), which makes no argument to compare."})
        else:
            kept.append(section)
    compared, waiting = [], []   # waiting: short parts met before any part they could join
    cleaned = {section["name"]: section["text"] for section in clean_analysis_text(kept)}
    for section in kept:
        name, text = section["name"], cleaned.get(section["name"], "")
        words = len(text.split())
        raw = section["text"].strip()
        if not raw:   # a heading with no text at all: nothing to read, but the parts under it are named
            under = []
            for later in kept[kept.index(section) + 1:] if section_roles.get(name) else []:
                if section_roles.get(later["name"]) != section_roles.get(name):
                    break
                under.append(later["name"])
            excluded.append({"name": name, "reason": f'{CHAPTER}: scanned through {", ".join(under)}.' if under else HEADING_ONLY})
            continue
        main = section_roles.get(name) in MAIN_PART_ROLES
        short = words < MIN_PART_WORDS or (not main and words < MIN_OTHER_PART_WORDS) or not is_prose(text)
        if short or (compared and continues_previous_part({**section, "text": text})):
            # no part is left out: a short, table or continued part is read whole with the part before it (owner decision
            # 2026-12-17), not compared on its own
            if compared:
                compared[-1] = {**compared[-1], "text": compared[-1]["text"] + "\n" + raw}
                excluded.append({"name": name, "reason": f'Joined to "{compared[-1]["name"]}": its text is read as part of it.'})
            else:
                waiting.append((name, raw))
            continue
        part = {**section, "text": text}
        for waited, early in waiting:
            part["text"] = early + "\n" + part["text"]
            excluded.append({"name": waited, "reason": f'Joined to "{name}": its text is read as part of it.'})
        waiting = []
        compared.append(part)
    excluded += [{"name": name, "reason": NO_HOST} for name, _ in waiting]
    return compared, excluded


def comparable_sections(parsed_sections, section_order, section_roles):
    """The sections a scan compares, in reading order: repeated headings merged; reference lists, front and back matter, empty
    headings and sections that are only table rows or diagram labels left out, and every section reduced to its body paragraphs."""
    return comparable_sections_report(parsed_sections, section_order, section_roles)[0]


def manuscript_preview_sections(sections, parse_result):
    """Add bounded display-only blocks after scoring; legacy text remains authoritative."""
    names = parse_result.get("display_names") or {}
    source_blocks = parse_result.get("section_blocks") or {}
    source_text = parse_result.get("parsed_sections") or {}
    order = parse_result.get("section_order") or list(source_text)
    result, total_bytes, budget_exhausted = [], 2 + 5 * len(sections), False
    # The scan reads cleaned text (no table rows, page numbers or running headers), but the report shows the document as it was
    # written. The display text is the same merge of the uncleaned sections, so it matches the blocks and the Word file again.
    # Cleaning only drops whole lines, so every sentence a recommendation quotes is still in it.
    shown = {item["name"]: item["text"] for item in merge_repeated_sections(source_text, order)} if source_text else {}
    for section in sections:
        name = section["name"]
        base = re.sub(r" \(\d+\)$", "", name)
        parts = [key for key in order if re.sub(r" \(\d+\)$", "", key) == base]
        preview = {**section, "text": shown.get(name) or section["text"], "display_name": names.get(name), "blocks": None}
        if not budget_exhausted and any(source_blocks.get(key) for key in parts):
            blocks, table_count, drop_tables = [], 0, False
            for key in parts:
                for block in source_blocks.get(key) or ([{"type": "paragraph", "text": source_text[key]}] if source_text.get(key) else []):
                    if block["type"] == "paragraph":
                        blocks.append({"type": "paragraph", "text": block["text"]})
                    elif not drop_tables:
                        if table_count >= 40:
                            drop_tables = True
                            continue
                        rows = block["rows"]
                        limited = [[cell if len(cell) <= 500 else cell[:499] + "…" for cell in row[:20]] for row in rows[:200]]
                        blocks.append({"type": "table", "rows": limited})
                        table_count += 1
                        if len(rows) > 200 or any(len(row) > 20 or any(len(cell) > 500 for cell in row) for row in rows):
                            drop_tables = True
            size = len(json.dumps(blocks).encode("utf-8")) + 1
            if total_bytes + size <= 400 * 1024:
                preview["blocks"] = blocks
                total_bytes += size
            else:
                budget_exhausted = True
        result.append(preview)
    return result


def select_worst_pairs(pairs, limit=12):   # limit=None keeps every pair
    return sorted((p for p in pairs if p["pair_score"] is not None),
                  key=lambda p: (p["pair_score"], p["order"]))[:limit]


# The far-apart sections that matter most, in the order they are looked at. Each is reviewed on its own, because a
# contradiction between two sections on the same topic is found far more reliably one pair at a time than in a batch.
FAR_REVIEW_LIMIT = int(os.getenv("FAR_REVIEW_LIMIT", "8"))
FAR_REVIEW_ORDER = (("objectives", "conclusion"), ("objectives", "results"), ("methodology", "results"),
                    ("methodology", "conclusion"), ("objectives", "methodology"), ("introduction", "conclusion"),
                    ("abstract", "conclusion"), ("abstract", "results"), ("objectives", "discussion"), ("methodology", "discussion"))


def main_far_pairs(pairs, sections, roles=None):
    """The pairs joining the sections that must agree however far apart they sit: for each kind (objectives with
    conclusion, methodology with results, ...) the pair made of the section that carries that role's name, or else the
    first section with that role."""
    if sections is None:
        return []
    role_of = lambda index: (roles or {}).get(sections[index]["name"]) or sections[index].get("role")

    def pick(role):
        indexes = [i for i in range(len(sections)) if role_of(i) == role]
        named = [i for i in indexes if role in sections[i]["name"].lower() or sections[i]["name"].lower() in role]
        return (named or indexes or [None])[0]

    by_indexes = {(p["index_a"], p["index_b"]): p for p in pairs if p["scores"]["overall_coherence"] is not None}
    chosen = []
    for first, second in FAR_REVIEW_ORDER:
        i, j = pick(first), pick(second)
        if i is None or j is None or i == j:
            continue
        pair = by_indexes.get((min(i, j), max(i, j)))
        if pair is not None and not pair.get("adjacent") and pair not in chosen:
            chosen.append(pair)
    return chosen[:FAR_REVIEW_LIMIT]


def pair_importance(pair):
    """How early a pair is looked at: pairs with the objective first, then the fixed role pairs, then every other pair."""
    roles = pair.get("roles") or {}
    from services.pairing import importance_rank
    return importance_rank(roles.get("section_a"), roles.get("section_b"))


def select_pairs_to_explain(pairs, sections=None, roles=None):
    """Every pair that is below the recommendation threshold gets a real explanation, weakest first, so
    advice is equally specific across the whole manuscript. A cap applies only if EXPLAIN_LIMIT is set.

    The main far-apart pairs that must agree (objectives and conclusion, methodology and results) are always reviewed,
    even when the model rates them as similar: two sections on one topic look alike to the model while saying opposite
    things, and those contradictions are exactly what a reviewer needs to hear about."""
    always = {id(p) for p in main_far_pairs(pairs, sections, roles)} | {id(p) for p in pairs if p.get("user_included")}   # a pair the user added is always reviewed
    weak = [p for p in pairs if p["scores"]["overall_coherence"] is not None
            and (p["scores"]["overall_coherence"] < RECOMMENDATION_THRESHOLD or id(p) in always)]
    ranked = sorted(weak, key=lambda p: (pair_importance(p), p["pair_score"] if p.get("pair_score") is not None else 1, p["order"]))
    return ranked if EXPLAIN_LIMIT is None else ranked[:EXPLAIN_LIMIT]


# The model's rating of a weak pair sets its group: Gemini is asked about every pair of a group in ONE call.
CRITICAL_BELOW = 0.40
MODERATE_BELOW = 0.65     # Minor runs from here up to RECOMMENDATION_THRESHOLD
BATCH_MAX = 10            # a group larger than this is split; 10 whole-section pairs keep a scan near its request budget
MAX_FAR_SINGLES = 3       # extra one-pair reviews of the main far-apart pairs, at most this many per scan
REVIEW_PAIR_LIMIT = int(os.getenv("REVIEW_PAIR_LIMIT", "150"))   # profile proof_v1: every pair is reviewed, important first, up to this cap (design choice)


def limit_reviews(pairs, key_pairs=(), roles=None):
    """Profile proof_v1: pairs the person added and the main far-apart pairs keep their places; the other places go to the rest in
    the order given (rule_order). No model rating is used. The rest are marked not selected."""
    keep = {id(p) for p in key_pairs} | {id(p) for p in pairs if p.get("user_included")}
    ranked = sorted(pairs, key=lambda p: id(p) not in keep)   # stable: the given order is kept
    if roles is not None:
        ranked = _shared_out(ranked, keep, roles)
    for pair in ranked[REVIEW_PAIR_LIMIT:]:
        pair["not_selected"] = True
    return ranked[:REVIEW_PAIR_LIMIT]


def _shared_out(ranked, keep, roles):
    """The review places are shared between the four categories: after the kept pairs, the category holding the fewest places gets
    its lowest-rated pair next. Taking the lowest-rated pairs overall could leave a category with nothing evaluated."""
    from services import applicability

    def parts(p):
        found = set(applicability.parts_for(roles.get(p["section_a"]), roles.get(p["section_b"])))
        if not p.get("figures_in_sections", p.get("numeric_applicable", True)):
            found.discard("numeric_consistency")
        return found

    chosen = [p for p in ranked if id(p) in keep]
    waiting = [p for p in ranked if id(p) not in keep]
    while waiting and len(chosen) < REVIEW_PAIR_LIMIT:
        held = {part: sum(part in parts(p) for p in chosen) for part in applicability.PARTS}
        open_parts = [part for part in applicability.PARTS if any(part in parts(p) for p in waiting)]
        part = min(open_parts, key=held.get) if open_parts else None
        pick = next((p for p in waiting if part is None or part in parts(p)), waiting[0])
        chosen.append(pick)
        waiting = [p for p in waiting if p is not pick]
    return chosen + waiting


_BACKING_ORDER = {"A": 0, "B": 1, "C": 2}   # a source names the link, supports it in part, or it is Resync's own rule


def rule_order(pairs, sections, roles):
    """Profile proof_v1: every pair that is on a category's list, in the order the rules ask for them: each kind of relationship
    once before any kind repeats, the better-sourced first, then the sections headed by their role and the longest. A model
    rating never decides which pairs are compared (the required sequence: pairs are established before anything is scored)."""
    from services import applicability
    roles = roles or {}

    def kind(p):
        return frozenset((roles.get(p["section_a"]), roles.get(p["section_b"])))

    def key(p):
        a, b = roles.get(p["section_a"]), roles.get(p["section_b"])
        grades = [applicability.BACKING.get(part, {}).get(kind(p), (None, None))[0] for part in applicability.parts_for(a, b)]
        named = sum((p[side] or "").strip().lower() == roles.get(p[side]) for side in ("section_a", "section_b"))
        length = sum(len((sections[p[i]].get("text") or "").split()) for i in ("index_a", "index_b"))
        return (min((_BACKING_ORDER[g] for g in grades if g), default=3), -named, -length, p["order"])

    # every pair with enough text is reviewed (owner decision 2026-12-13): the listed, important ones first, then the rest
    wanted = [p for p in pairs if p.get("user_included") or p["scores"]["overall_coherence"] is not None]
    unlisted = lambda p: not applicability.parts_for(roles.get(p["section_a"]), roles.get(p["section_b"]))
    seen, ranked = {}, []
    for p in sorted(wanted, key=key):
        seen[kind(p)] = seen.get(kind(p), 0) + 1
        ranked.append(((unlisted(p), seen[kind(p)], key(p)), p))
    return [p for _, p in sorted(ranked, key=lambda item: item[0])]


def rule_selection(flow, sections, roles):
    """The pairs the AI reviews under profile proof_v1; the others are marked not selected."""
    ordered = countable(rule_order(flow, sections, roles), roles)
    key_pairs = main_far_pairs(flow, sections, roles) + support_pairs(flow, sections, roles)
    return limit_reviews(ordered, key_pairs, roles or {})


# what a conclusion or a recommendation rests on: always reviewed under the limit (design choice, pending expert validation)
CORE_SUPPORT = (("results", "conclusion"), ("results", "recommendations"), ("conclusion", "recommendations"))


def support_pairs(pairs, sections, roles):
    """For each CORE_SUPPORT relationship the paper has, one pair: sections headed exactly by their role come first (many headings,
    such as a project summary, are read as a conclusion), then the longest sections."""
    roles, found = roles or {}, []
    for wanted in CORE_SUPPORT:
        matches = [p for p in pairs if p["scores"]["overall_coherence"] is not None and
                   {roles.get(p["section_a"]), roles.get(p["section_b"])} == set(wanted)]
        if matches:
            found.append(max(matches, key=lambda p: (
                sum((p[side] or "").strip().lower() == roles.get(p[side]) for side in ("section_a", "section_b")),
                len(sections[p["index_a"]]["text"]) + len(sections[p["index_b"]]["text"]))))
    return found


def countable(pairs, roles):
    """Leaves out the pairs whose result is held whatever the AI says (profile evidence_v1, provisional pairings), so they do not
    take places under the review limit. A pair the person added stays."""
    from services import evidence, scoring_profiles
    if not scoring_profiles.enabled("evidence_v1"):
        return pairs
    roles = roles or {}
    return [p for p in pairs if p.get("user_included")
            or not evidence.is_provisional(roles.get(p["section_a"]), roles.get(p["section_b"]))]


def severity_batches(pairs, size=None):
    """[(tier, pairs)] for the pairs to review: Critical (< 0.40), Moderate (0.40 to 0.65) and Minor (0.65 to 0.85), weakest
    first. One Gemini call per group, or per BATCH_MAX pairs when a group is large."""
    tiers = (("Critical", lambda o: o < CRITICAL_BELOW), ("Moderate", lambda o: CRITICAL_BELOW <= o < MODERATE_BELOW),
             ("Minor", lambda o: o >= MODERATE_BELOW))
    size = size or BATCH_MAX
    batches = []
    for name, belongs in tiers:
        group = sorted((p for p in pairs if belongs(p["scores"]["overall_coherence"])),
                       key=lambda p: (pair_importance(p), p["scores"]["overall_coherence"]))
        batches.extend((name, group[start:start + size]) for start in range(0, len(group), size))
    return batches


def request_batches(pairs, size):
    """The review requests under small batches: pairs on a category's list (the only ones that can cost points) go `size` to a
    request, first. Pairs on no list are read but never scored, so they go BATCH_MAX to a request: fewer requests, a shorter wait."""
    from services import overall_score
    listed = [p for p in pairs if overall_score._on_a_list(p)]
    unlisted = [p for p in pairs if not overall_score._on_a_list(p)]
    return severity_batches(listed, size) + severity_batches(unlisted, BATCH_MAX)


def band(score):
    return "Strong" if score >= 85 else "Solid" if score >= 70 else "Needs Revision"


def assemble_flow(sections, ml_pairs):
    """One flow entry per pair the local model kept. A pair is any two sections (index_a < index_b); older callers pass
    older workers left the indexes out: a missing index means "the section at this position and the next"."""
    flow = []
    for position, raw in enumerate(ml_pairs):
        index_a = raw.get("index_a", position)
        index_b = raw.get("index_b", index_a + 1)
        scores = raw.get("scores")
        if scores:   # the model's ratings to 4 places: the same rounding the saved-verdict key uses, so a rating that differs from one run to the next only in its last digits shows the AI the same words and finds the same saved verdict (2026-12-19)
            scores = {key: round(value, 4) if isinstance(value, float) else value for key, value in scores.items()}
        applicable = numeric_applicable(*figure_windows(sections, index_a, index_b)) if scores else False
        # Numbers & data applies when both WHOLE sections hold figures; `numeric_applicable` says whether the model saw them.
        figures = numeric_applicable(sections[index_a]["text"] or "", sections[index_b]["text"] or "") if scores else False
        pair_dimensions = DIMENSIONS if applicable else tuple(key for key in DIMENSIONS if key != "numeric_consistency")
        flow.append({
            "order": position + 1,
            "index_a": index_a,
            "index_b": index_b,
            "adjacent": False,   # no pair is judged as a transition between neighbours any more (2026-12-09); kept for readers of saved reports
            "section_a": sections[index_a]["name"],
            "section_b": sections[index_b]["name"],
            "pair_weight": scores["pair_weight"] if scores else None,
            "pair_score": sum(scores[key] for key in pair_dimensions) / len(pair_dimensions) if scores else None,
            "numeric_applicable": applicable,
            "figures_in_sections": figures or applicable,
            "words_a": len((sections[index_a]["text"] or "").split()),
            "words_b": len((sections[index_b]["text"] or "").split()),
            "scores": {key: scores[key] if scores else None for key in SCORE_KEYS},
            "skipped_reason": raw.get("skipped") if not scores else None,
            "culprit_sentences": {"section_a": raw.get("culprits_a", []), "section_b": raw.get("culprits_b", [])},
            "severity": None,
            "failed_dimension": None,
            "explanation": None,
        })
    return flow


def pair_pointer(pair):
    if pair is None:
        return None
    overall = pair["scores"]["overall_coherence"]
    return {"order": pair["order"], "section_a": pair["section_a"], "section_b": pair["section_b"],
            "overall_coherence": overall, "score": round(pair["pair_score"] * 100, 2)}


# ---- Counts that two sections report differently --------------------------------------------------------------------
# The AI compares the end of one section with the start of the next, so a figure buried in the middle of a long section
# (how many people answered a survey) can be contradicted elsewhere without the model ever seeing both. Headcounts are
# simple enough to compare directly over the whole text of both sections.
_COUNT_GROUPS = {"respondent": "respondents", "participant": "respondents", "subject": "respondents", "student": "respondents",
                 "sample": "respondents", "user": "users", "expert": "experts", "panelist": "experts", "teacher": "teachers",
                 "employee": "employees", "patient": "patients", "people": "people", "person": "people"}
_COUNT_RE = re.compile(r"(?<![\w.,/-])(\d{1,3}(?:,\d{3})+|\d{2,5})(?!\s*%|\d|[.,]\d)\s+(?:[A-Za-z-]+\s+){0,2}?(respondent|participant|subject|student|"
                       r"sample|user|expert|panelist|teacher|employee|patient|people|person)s?\b", re.I)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
_EXPLAINED_RE = re.compile(r"\b(attrition|drop(?:ped)?[- ]?outs?|withdr(?:ew|awn|awal)|excluded|exclusion|did not complete|incomplete|"
                           r"missing (?:data|responses|answers)|non-?respon\w+|unusable|invalid|discarded|lost to follow|declined|"
                           r"valid (?:responses|questionnaires|cases))\b", re.I)
_SIDE_GROUP_RE = re.compile(r"\b(pilot|preliminary|pre-?test|pre-?survey|trial|focus group|initial)\b", re.I)


def _counts_in(text):
    """{group: {number: first sentence stating it}} for the headcounts a section states."""
    found = {}
    for sentence in _SENTENCE_RE.split(text or ""):
        if _SIDE_GROUP_RE.search(sentence):   # a pilot or a focus group is a different group of people, not the main sample
            continue
        for match in _COUNT_RE.finditer(sentence):
            number = int(match.group(1).replace(",", ""))
            if number < 10 or ("," not in match.group(1) and 1900 <= number <= 2100):   # small numbers and years
                continue
            found.setdefault(_COUNT_GROUPS[match.group(2).lower()], {}).setdefault(number, sentence.strip())
    return found


def figure_conflict(text_a, text_b):
    """(group, number_a, sentence_a, number_b, sentence_b) when each section gives ONE headcount for the same kind of
    people and the two differ; None otherwise. A section that mentions several different counts is left alone."""
    counts_a, counts_b = _counts_in(text_a), _counts_in(text_b)
    for group in counts_a.keys() & counts_b.keys():
        if len(counts_a[group]) == 1 and len(counts_b[group]) == 1:
            (number_a, sentence_a), = counts_a[group].items()
            (number_b, sentence_b), = counts_b[group].items()
            if number_a != number_b:
                return group, number_a, sentence_a, number_b, sentence_b
    return None


def charge_dimension(explanation, dimension, severity):
    """Records one more problem on a pair without forgiving an earlier one: the most serious stays the pair's grade and
    category, every other category it contradicts is kept in also_failed."""
    rank = {None: -1, "None": 0, "Minor": 1, "Moderate": 2, "Critical": 3}
    grade, main = explanation.get("severity"), explanation.get("failed_dimension")
    others = dict(explanation.get("also_failed") or {})
    if rank.get(grade, 0) <= 0 or main in (None, "none"):
        explanation["severity"] = severity if rank[severity] > rank.get(grade, 0) else grade
        explanation["failed_dimension"] = dimension
    elif main == dimension:
        explanation["severity"] = severity if rank[severity] > rank[grade] else grade
    elif rank[severity] > rank[grade]:
        others[main] = grade
        explanation["severity"], explanation["failed_dimension"] = severity, dimension
    elif rank[severity] > rank.get(others.get(dimension), 0):
        others[dimension] = severity
    others.pop(explanation.get("failed_dimension"), None)
    if others:
        explanation["also_failed"] = others


def apply_figure_conflicts(flow, sections):
    """Adds a quoted finding and a one-sentence fix for every pair whose sections report different headcounts."""
    rank = {None: -1, "None": 0, "Minor": 1, "Moderate": 2, "Critical": 3}
    for pair in flow:
        if pair["scores"]["overall_coherence"] is None:
            continue
        a, b = sections[pair["index_a"]], sections[pair["index_b"]]
        conflict = figure_conflict(a["text"], b["text"])
        if not conflict:
            continue
        group, number_a, sentence_a, number_b, sentence_b = conflict
        if sentence_a not in a["text"] or sentence_b not in b["text"]:
            continue
        # A smaller later count is normal when the paper explains it (dropouts, missing answers, exclusions). Only a count
        # that cannot be explained, such as more people analysed than recruited, or a drop nobody mentions, is flagged.
        if number_b < number_a and (_EXPLAINED_RE.search(a["text"]) or _EXPLAINED_RE.search(b["text"])):
            continue
        written_b = f"{number_b:,}" if f"{number_b:,}" in sentence_b else str(number_b)
        written_a = f"{number_a:,}" if "," in written_b else str(number_a)
        fixed = sentence_b.replace(written_b, written_a, 1)
        explanation = pair["explanation"] or {
            "severity": "None", "failed_dimension": "none", "coherence_scores": {}, "link_summary": "",
            "comparison": {"a_says": "", "b_says": ""}, "highlighted_inconsistencies": [], "recommendations": [],
            "reference_list": [], "bridges": []}
        explanation["highlighted_inconsistencies"].append({
            "section": b["name"], "quote": sentence_b, "what": f"Different number of {group}",
            "why": f"{a['name'].title()} says {number_a:,} {group}, but {b['name'].title()} says {number_b:,}."})
        explanation["reference_list"].append({"section": a["name"], "sentence": sentence_a})
        explanation["recommendations"].append({
            "section": b["name"], "original_sentence": sentence_b, "recommended_revision": fixed, "kind": "edit",
            "issue": f"{number_b:,} {group} here, but {number_a:,} in {a['name']}. Use the correct number in both places.",
            "category": "numeric",
            "source": "Headcount check: the number of participants is compared across the two parts (fixed rule)"})
        charge_dimension(explanation, "numeric_consistency", "Moderate")
        pair["numeric_applicable"] = True
        pair["explanation"] = explanation


# ---- Reported statistics that two sections give differently ------------------------------------------------------------
# The AI misses small figure differences in long results sections (2026-11-29: the abstract said "F(6, 88.04) = 8.054" and the
# results said "F(6, 86.87) = 8.054"). The same test with the same value but other degrees of freedom is the same result reported
# two ways, so it is compared directly over the whole text of both sections, like headcounts.
_STAT_RE = re.compile(r"(?<![\w])(F|t|r|H|U|z|χ²|χ2|chi-square)\s*\(\s*(\d+(?:\.\d+)?(?:\s*,\s*\d+(?:\.\d+)?)?)\s*\)\s*=\s*(-?\d*\.\d{2,})")


def _stats_in(text):
    """{(test, value): {degrees of freedom: first sentence stating it}} for the test statistics a section reports."""
    found = {}
    for sentence in _SENTENCE_RE.split(text or ""):
        for match in _STAT_RE.finditer(sentence):
            test, df, value = match.group(1), re.sub(r"\s+", "", match.group(2)), match.group(3)
            found.setdefault((test.lower(), value.lstrip("0") or "0"), {}).setdefault(df, sentence.strip())
    return found


def stat_conflict(text_a, text_b):
    """(test, value, df_a, sentence_a, df_b, sentence_b) when both sections report the same test with the same value (at least two
    decimals, so a match is no coincidence) but with different degrees of freedom; None otherwise."""
    stats_a, stats_b = _stats_in(text_a), _stats_in(text_b)
    for key in sorted(stats_a.keys() & stats_b.keys()):
        if len(stats_a[key]) == 1 and len(stats_b[key]) == 1:
            (df_a, sentence_a), = stats_a[key].items()
            (df_b, sentence_b), = stats_b[key].items()
            if df_a != df_b:
                return key[0], key[1], df_a, sentence_a, df_b, sentence_b
    return None


def apply_stat_conflicts(flow, sections):
    """Adds a quoted Minor finding and a one-sentence fix for every pair whose sections report one test result two ways. The fix
    goes in the shorter section (usually the abstract or a summary), which repeats what the longer one reports in full."""
    for pair in flow:
        if pair["scores"]["overall_coherence"] is None:
            continue
        a, b = sections[pair["index_a"]], sections[pair["index_b"]]
        conflict = stat_conflict(a["text"], b["text"])
        if not conflict:
            continue
        test, value, df_a, sentence_a, df_b, sentence_b = conflict
        if sentence_a not in a["text"] or sentence_b not in b["text"]:
            continue
        shown = {"χ2": "χ²", "chi-square": "χ²"}.get(test, test if test in ("r", "t", "z") else test.upper())
        say = lambda df: f"{shown}({df.replace(',', ', ')})"
        short_is_a = len(a["text"].split()) <= len(b["text"].split())
        (fix_section, fix_sentence, wrong, right), (ref_section, ref_sentence) = (
            ((a, sentence_a, df_a, df_b), (b, sentence_b)) if short_is_a else ((b, sentence_b, df_b, df_a), (a, sentence_a)))
        match = next((m for m in _STAT_RE.finditer(fix_sentence) if re.sub(r"\s+", "", m.group(2)) == wrong), None)
        if match is None:
            continue
        fixed = fix_sentence[:match.start(2)] + right.replace(",", ", ") + fix_sentence[match.end(2):]
        explanation = pair["explanation"] or {
            "severity": "None", "failed_dimension": "none", "coherence_scores": {}, "link_summary": "",
            "comparison": {"a_says": "", "b_says": ""}, "highlighted_inconsistencies": [], "recommendations": [],
            "reference_list": [], "bridges": []}
        explanation["highlighted_inconsistencies"].append({
            "section": fix_section["name"], "quote": fix_sentence, "what": f"The same result is reported two ways",
            "why": f"{a['name'].title()} reports {say(df_a)} = {value}, but {b['name'].title()} reports {say(df_b)} = {value}."})
        explanation["reference_list"].append({"section": ref_section["name"], "sentence": ref_sentence})
        explanation["recommendations"].append({
            "section": fix_section["name"], "original_sentence": fix_sentence, "recommended_revision": fixed, "kind": "edit",
            "issue": (f"This sentence reports {say(wrong)} = {value}; {ref_section['name'].title()} reports {say(right)} = {value}. "
                      f"Use the correct one in both places."),
            "category": "numeric",
            "source": "Statistics check: the same test result is compared across the two parts (fixed rule)"})
        charge_dimension(explanation, "numeric_consistency", "Minor")
        pair["numeric_applicable"] = True
        pair["explanation"] = explanation


# ---- A number written in words and in digits that disagree ----------------------------------------------------------------
# Theses often write a number twice: "two hundred ninety-two (292) respondents". When the words and the digits differ, one of them
# is wrong (2026-11-29: "one thousand ninety-three (1,081) students"; Slovin's formula gives the 292 sample only from 1,081). The
# section-pair checks cannot see it, because both numbers sit in one sentence of one section, so every section is read for it.
_UNITS = {word: value for value, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {word: (index + 2) * 10 for index, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
_NUMBER_WORD = "|".join(sorted([*_UNITS, *_TENS, *_SCALES], key=len, reverse=True))
_WORDS_DIGITS_RE = re.compile(rf"\b((?:(?:{_NUMBER_WORD})(?:[\s-]+(?:and[\s-]+)?))*(?:{_NUMBER_WORD}))\s*\(\s*(\d{{1,3}}(?:,\d{{3}})+|\d+)\s*\)",
                              re.IGNORECASE)


def words_to_number(words):
    """The number a run of English number words means ("one thousand ninety-three" -> 1093), or None when the words are not one
    well-formed number ("four three" is two numbers, not one)."""
    total = current = 0
    last = None   # the kind of the previous word: unit, tens or scale
    for word in re.split(r"[\s-]+", words.lower().strip()):
        if word == "and" or not word:
            continue
        if word in _UNITS:
            if last == "unit" or (last == "tens" and current % 10):
                return None
            current += _UNITS[word]
            last = "unit"
        elif word in _TENS:
            if last in ("unit", "tens"):
                return None
            current += _TENS[word]
            last = "tens"
        elif word == "hundred":
            if last not in ("unit",) or current >= 100:
                return None
            current *= 100
            last = "scale"
        elif word in _SCALES:
            if last is None:
                return None
            total += current * _SCALES[word]
            current = 0
            last = "scale"
        else:
            return None
    return total + current if last else None


def number_to_words(number):
    """1081 -> "one thousand eighty-one", the way theses write it (no "and")."""
    if number == 0:
        return "zero"
    names = {value: word for word, value in _UNITS.items()} | {value: word for word, value in _TENS.items()}

    def below_thousand(n):
        parts = []
        if n >= 100:
            parts.append(f"{names[n // 100]} hundred")
            n %= 100
        if n >= 20:
            parts.append(names[n // 10 * 10] + (f"-{names[n % 10]}" if n % 10 else ""))
        elif n:
            parts.append(names[n])
        return " ".join(parts)

    parts = []
    for scale, word in ((1_000_000, "million"), (1000, "thousand"), (1, "")):
        if number >= scale:
            parts.append((below_thousand(number // scale) + (f" {word}" if word else "")).strip())
            number %= scale
    return " ".join(parts)


def words_digits_mismatches(text):
    """[(sentence, words, words_value, digits, digits_value)] for every number written in words and in digits that disagree."""
    found = []
    for line in (text or "").splitlines():
        for sentence in _SENTENCE_RE.split(line):
            for match in _WORDS_DIGITS_RE.finditer(sentence):
                words = re.sub(r"^(?:and[\s-]+)+", "", match.group(1), flags=re.IGNORECASE)
                value, digits = words_to_number(words), match.group(2)
                if value is not None and value != int(digits.replace(",", "")):
                    found.append((sentence.strip(), words, value, digits, int(digits.replace(",", ""))))
    return found


def _empty_explanation():
    return {"severity": "None", "failed_dimension": "none", "coherence_scores": {}, "link_summary": "",
            "comparison": {"a_says": "", "b_says": ""}, "highlighted_inconsistencies": [], "recommendations": [],
            "reference_list": [], "bridges": []}


def _has_finding(pair):
    return bool(pair.get("explanation") and pair["explanation"].get("highlighted_inconsistencies"))


def _pair_with(flow, index, other=None):
    """The rated pair a finding about section `index` (and section `other`, when given) is recorded on. A pair that already holds
    another finding comes last: two unrelated findings on one pair were shown as one card, with the heading of one and the quotes of
    the other (2026-11-29). A finding inside one section goes on a pair that section belongs to; a section that is in no cross-section pair has none."""
    held = [pair for pair in flow if pair["scores"]["overall_coherence"] is not None
            and index in (pair["index_a"], pair["index_b"]) and (other is None or other in (pair["index_a"], pair["index_b"]))]
    held.sort(key=lambda pair: (_has_finding(pair), pair.get("order") or 0))
    return held[0] if held else None


def apply_words_digits_conflicts(flow, sections):
    """Adds a quoted Minor finding in Numbers & data for every number whose words and digits disagree. The digits are kept as the
    likely correct value (they are what the calculations use) and the fix rewrites the words to match; the student is asked to
    check which one is right."""
    for index, section in enumerate(sections):
        for sentence, words, value, digits, digits_value in words_digits_mismatches(section["text"]):
            pair = _pair_with(flow, index)
            if pair is None or sentence not in section["text"]:
                continue
            explanation = pair["explanation"] or _empty_explanation()
            if any(item.get("quote") == sentence for item in explanation["highlighted_inconsistencies"]):
                continue
            fixed = sentence.replace(words, number_to_words(digits_value), 1)
            if words[:1].isupper():
                fixed = sentence.replace(words, number_to_words(digits_value).capitalize(), 1)
            explanation["highlighted_inconsistencies"].append({
                "section": section["name"], "quote": sentence, "what": "A number is written two different ways", "within": True,
                "why": f'The words say {value:,} ("{words}") but the digits say {digits}.'})
            explanation["recommendations"].append({
                "section": section["name"], "original_sentence": sentence, "recommended_revision": fixed, "kind": "edit",
                "issue": f'"{words}" is {value:,}, but the digits say {digits}. Make them match.',
                "category": "numeric",
            "source": "Number check: the number in words is compared with its digits (fixed rule)"})
            charge_dimension(explanation, "numeric_consistency", "Minor")
            pair["numeric_applicable"] = True
            pair["explanation"] = explanation


# ---- A cause-and-effect claim in a correlational study ---------------------------------------------------------------------
# A correlational design shows that two things are related, not that one causes the other (2026-11-29: the title said "Leadership
# Styles ... and its Effects on the Learning Engagement" and the summary "how instructors' leadership styles affect students'
# engagement", while the conclusion said "the weak relationship did not establish causation"). The methods and the claim are
# usually in parts the AI reviews separately, so the wording is compared directly.
_CORRELATIONAL_RE = re.compile(r"\bcorrelational\b", re.IGNORECASE)
_CAUSAL_DESIGN_RE = re.compile(r"\b(?:quasi[- ]?experiment\w*|experiment(?:al|s)?|randomi[sz]ed|pre[- ]?test|post[- ]?test|intervention group|"
                               r"control group|treatment group)\b", re.IGNORECASE)
_CAUSAL_CLAIM_RE = re.compile(r"\b(?:effects?\s+(?:of|on)|impacts?\s+(?:of|on)|affects?|affected)\b", re.IGNORECASE)
_THIS_STUDY_RE = re.compile(r"\b(?:this|the present|our)\s+(?:study|research|paper|thesis|capstone)\b|\bthe researchers\b|\bthis\s+study\b",
                            re.IGNORECASE)
_NEGATED_RE = re.compile(r"\b(?:not|cannot|no|neither|nor|without)\b", re.IGNORECASE)
# A sentence about other work ("Smith et al. (2020) found...", "previous studies show...") or a hedged one ("may affect", "future studies
# should examine how...") is not this study's own claim.
_OTHER_WORK_RE = re.compile(r"\bet al\b|\([^()]*\b(?:19|20)\d{2}[a-z]?\)|\b(?:previous|prior|earlier|past|other|recent|existing)\s+"
                            r"(?:stud(?:y|ies)|research|literature|evidence)|\b(?:evidence|literature|research|studies)\s+"
                            r"(?:indicates?|shows?|suggests?|reveals?)", re.IGNORECASE)
_HEDGED_RE = re.compile(r"\b(?:may|might|could|should|would|future|recommend\w*|whether|how|if)\b", re.IGNORECASE)
_STUDY_START_RE = re.compile(r"\b(?:this|the present|our|the)\s+(?:study|research|paper|thesis)\b|\bobjective\b|\baims?\b|\bpurpose\b",
                             re.IGNORECASE)
# The abstract and the conclusion speak for the study even without "this study" (2026-11-30: "a graduate's score on the licensure exam
# has an impact on their success" and "BLEPT performance affects teaching performance", in a correlational study, were missed).
OWN_CLAIM_ROLES = ("abstract", "conclusion")
CLAIM_ROLES = ("abstract", "objectives", "conclusion", "introduction")   # where the study says what it set out to show, most visible first
MAX_CAUSAL_CLAIMS = 2


def _title_line(text):
    """The paper's title when the first section opens with one: a first line of 4 to 30 words, mostly in capitals, with no full stop."""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        letters = [c for c in line if c.isalpha()]
        if 4 <= len(line.split()) <= 30 and letters and sum(c.isupper() for c in letters) / len(letters) > 0.8 and not line.endswith("."):
            return line
        return None
    return None


def _relationship_wording(sentence):
    """The sentence reworded from cause and effect to relationship, or None when no safe rewording is known."""
    rules = [(r"\b(its|their)\s+effects?\s+on\b", r"\1 relationship with"),
             (r"\beffects?\s+of\s+(.+?)\s+on\b", r"relationship between \1 and"),
             (r"\bimpacts?\s+of\s+(.+?)\s+on\b", r"relationship between \1 and"),
             (r"\b(?:effects?|impacts?)\s+on\b", "relationship with"),
             (r"\baffects\b", "relates to"), (r"\baffect\b", "relate to"), (r"\baffected\b", "was related to")]
    fixed = sentence
    for pattern, replacement in rules:
        fixed = re.sub(pattern, replacement, fixed, flags=re.IGNORECASE)
    if fixed == sentence:
        return None
    return fixed.upper() if sentence.isupper() else fixed


def causal_claims(sections, roles):
    """(method_index, method_sentence, [(index, sentence)]) when the methods call the design correlational (and describe no
    experiment), and the title or a sentence about this study claims an effect; None otherwise."""
    methods = [(index, s) for index, s in enumerate(sections) if (roles.get(s["name"]) or s.get("role")) == "methodology"]
    method = next(((index, sentence.strip()) for index, s in methods for line in s["text"].splitlines()
                   for sentence in _SENTENCE_RE.split(line) if _CORRELATIONAL_RE.search(sentence)), None)
    if method is None and not methods:
        # No Methodology part was found (a heading merged into other text): a sentence anywhere that gives this study's own design
        # ("This study used a descriptive-correlational design"), never one about other work, stands in for it.
        method = next(((index, sentence.strip()) for index, s in enumerate(sections)
                       if (roles.get(s["name"]) or s.get("role")) not in ("references", "introduction", "literature")
                       for line in s["text"].replace("\t", "\n").splitlines() for sentence in _SENTENCE_RE.split(line)
                       if _CORRELATIONAL_RE.search(sentence) and re.search(r"(?i)\bdesign\b", sentence)
                       and not _OTHER_WORK_RE.search(sentence) and not _NEGATED_RE.search(sentence)),
                      None)
        if method is not None:
            methods = [(method[0], sections[method[0]])]
    if method is None or any(_CAUSAL_DESIGN_RE.search(s["text"]) for _, s in methods):
        return None
    claims = []
    # The most visible claims first (the title in the abstract, then the objectives, then the conclusion), and at most
    # MAX_CAUSAL_CLAIMS: one mistake repeated in every chapter is one thing to fix, not a list of the same finding.
    order = sorted(range(len(sections)), key=lambda i: (CLAIM_ROLES.index(roles.get(sections[i]["name"]) or sections[i].get("role") or "body")
                                                        if (roles.get(sections[i]["name"]) or sections[i].get("role")) in CLAIM_ROLES else 9, i))
    for index in order:
        section = sections[index]
        role = roles.get(section["name"]) or section.get("role") or "body"
        if role not in CLAIM_ROLES or len(claims) >= MAX_CAUSAL_CLAIMS:
            continue
        title = _title_line(section["text"]) if index == 0 else None
        sentences = [sentence.strip() for line in section["text"].splitlines() for sentence in _SENTENCE_RE.split(line) if sentence.strip()]
        candidates = ([title] if title else []) + [sentence for sentence in sentences if _THIS_STUDY_RE.search(sentence)]
        if role in OWN_CLAIM_ROLES:
            # The abstract's opening sentences are background; its own claims start where it names the study or its aim.
            start = next((i for i, sentence in enumerate(sentences) if _STUDY_START_RE.search(sentence)), 0) if role == "abstract" else 0
            candidates += [sentence for sentence in sentences[start:]
                           if not _OTHER_WORK_RE.search(sentence) and not _HEDGED_RE.search(sentence)]
        for sentence in candidates:
            if _CAUSAL_CLAIM_RE.search(sentence) and not _NEGATED_RE.search(sentence) and sentence in section["text"]:
                claims.append((index, sentence))
                break   # one claim per section is enough to show the problem
    return (method[0], method[1], claims) if claims else None


def apply_causal_claim_conflicts(flow, sections, roles):
    """Adds a quoted Moderate finding in Logical Support when a correlational study claims an effect: the claim is quoted from its
    part, the design from the methods, and the fix rewords the claim as a relationship."""
    found = causal_claims(sections, roles or {})
    if not found:
        return
    method_index, method_sentence, claims = found
    for index, sentence in claims:
        pair = _pair_with(flow, index, method_index)
        if pair is None:
            continue
        explanation = pair["explanation"] or _empty_explanation()
        if any(item.get("quote") == sentence for item in explanation["highlighted_inconsistencies"]):
            continue
        name, method_name = sections[index]["name"], sections[method_index]["name"]
        explanation["highlighted_inconsistencies"].append({
            "section": name, "quote": sentence, "what": "An effect is claimed, but the design can only show a relationship",
            "why": (f"{name.title()} says the study shows an effect, but {method_name.title()} describes a correlational design, which "
                    f"can only show that two things are related.")})
        explanation["reference_list"].append({"section": method_name, "sentence": method_sentence})
        fixed = _relationship_wording(sentence)
        if fixed:
            explanation["recommendations"].append({
                "section": name, "original_sentence": sentence, "recommended_revision": fixed, "kind": "edit",
                "issue": "A correlational study shows a relationship, not an effect. Describe it as a relationship.",
                "category": "claims",
            "source": "Design check: an effect claimed in a correlational study (fixed rule)"})
        charge_dimension(explanation, "claim_support", "Moderate")
        pair["explanation"] = explanation


# ---- A result called significant although its p-value is above 0.05 -------------------------------------------------------
# 2026-11-30: "Self-awareness was significantly correlated with ... working status (t = 2.66, p = 0.088)". The sentence sits in one
# section, so no pair check sees it. A sentence that calls results significant, lists a p-value above 0.05 and says nothing that
# sets that result apart ("not", "but", "except"...) reports a non-significant result as significant.
_SIGNIFICANT_RE = re.compile(r"\bsignificant(?:ly)?\b", re.IGNORECASE)
_NOT_SIGNIFICANT_RE = re.compile(r"\b(?:not|no|non|in|un)[\s-]*significant|\b(?:nonsignificant|insignificant)\b|\b(?:not|no|except|but|"
                                 r"however|whereas|while|although|though|neither|nor|only)\b|\bfailed\b|\bapproach\w*\b|\bmarginal\w*\b|"
                                 r"\btrend\w*\b", re.IGNORECASE)
_P_VALUE_RE = re.compile(r"\bp\s*(=|>|≥)\s*(0?\.\d+|1(?:\.0+)?)(?![\d.])", re.IGNORECASE)
SIGNIFICANCE_LEVEL = 0.05
# The item a p-value belongs to in a list: "working status (t = 2.66, p = 0.088)".
_LIST_ITEM_RE = re.compile(r"(,\s*(?:and\s+)?|\bwith\s+)([^,();]+?)\s*\(([^()]*\bp\s*(?:=|>|≥)\s*[^()]*)\)")


def significance_mismatches(text):
    """[(sentence, p_text, revision or None)] for each sentence calling a result significant while one of its p-values is above 0.05."""
    found = []
    for line in (text or "").splitlines():
        for sentence in _SENTENCE_RE.split(line):
            sentence = sentence.strip()
            if not _SIGNIFICANT_RE.search(sentence) or _NOT_SIGNIFICANT_RE.search(sentence):
                continue
            values = [(m.group(0), float(m.group(2))) for m in _P_VALUE_RE.finditer(sentence)]
            bad = [(text_p, value) for text_p, value in values if value > SIGNIFICANCE_LEVEL]
            if not bad:
                continue
            p_text = bad[0][0]
            revision = None
            item = next((m for m in _LIST_ITEM_RE.finditer(sentence) if p_text in m.group(3)), None)
            if item is not None and len(values) > 1:
                # Take the result out of the list of significant ones and report it on its own as not significant.
                name, stats = item.group(2).strip(), item.group(3).strip()
                joiner = "with " if item.group(1).strip() == "with" else ""
                rest = sentence[item.end():].lstrip()
                kept = sentence[:item.start()] + (" " + joiner if joiner else "") + (rest.lstrip(", ") if joiner else ", " + rest.lstrip(", "))
                kept = re.sub(r"\s+,", ",", re.sub(r",\s*,", ",", kept)).replace(", .", ".").strip()
                revision = f"{kept} {name[:1].upper()}{name[1:]} was not significant ({stats})."
            elif len(values) == 1:
                revision = _SIGNIFICANT_RE.sub(lambda m: "not " + m.group(0), sentence, count=1)
            found.append((sentence, p_text, revision))
    return found


# A result that is not significant read as a relationship anyway (scoring-2026-11-30.5): "a weak negative correlation (r = -0.221,
# p = 0.448), suggesting that study strategies had a small inverse link with academic performance". With p above 0.05 the data show no
# relationship, so the sentence must say the result was not significant instead of explaining it.
_READ_AS_LINK_RE = re.compile(r"\b(?:indicat\w*|suggest\w*|show\w*|reveal\w*|impl\w*|demonstrat\w*)\s+(?:that\s+)?[^.;]{0,80}?\b"
                              r"(?:linked|associated|related|influence[sd]?|affect\w*|tended|predict\w*|contribut\w*|improv\w*|link)\b",
                              re.IGNORECASE)
_NO_LINK_RE = re.compile(r"\b(?:not|no|insignificant|non-?significant|negligible|failed|cannot|lack\w*|neither|nor)\b", re.IGNORECASE)
MAX_NONSIGNIFICANT_CLAIMS = 2


def nonsignificant_claims(text):
    """Sentences that report only p-values above 0.05, do not call the result significant or say it is not, and still read it as a
    relationship ("suggesting ... linked to")."""
    found = []
    for line in (text or "").splitlines():
        for sentence in _SENTENCE_RE.split(line):
            sentence = sentence.strip()
            values = [float(m.group(2)) for m in _P_VALUE_RE.finditer(sentence) if m.group(1) == "="]
            if (values and all(value > SIGNIFICANCE_LEVEL for value in values) and _READ_AS_LINK_RE.search(sentence)
                    and not _NO_LINK_RE.search(sentence) and not _SIGNIFICANT_RE.search(sentence)):
                found.append(sentence)
    return found


def apply_nonsignificant_claim_conflicts(flow, sections):
    """Adds a quoted Minor finding in Numbers & data for a result above p = 0.05 that is still read as a relationship (at most
    MAX_NONSIGNIFICANT_CLAIMS: one habit repeated is one thing to fix)."""
    count = 0
    for index, section in enumerate(sections):
        for sentence in nonsignificant_claims(section["text"]):
            if count >= MAX_NONSIGNIFICANT_CLAIMS:
                return
            pair = _pair_with(flow, index)
            if pair is None or sentence not in section["text"]:
                continue
            explanation = pair["explanation"] or _empty_explanation()
            if any(item.get("quote") == sentence for item in explanation["highlighted_inconsistencies"]):
                continue
            p_text = _P_VALUE_RE.search(sentence).group(0)
            explanation["highlighted_inconsistencies"].append({
                "section": section["name"], "quote": sentence, "what": "A result that is not significant is read as a relationship",
                "within": True,
                "why": f"The result has {p_text}, above 0.05, so the data show no relationship, but the sentence explains it as one.",
                "source": "p-value check"})
            explanation["recommendations"].append({
                "section": section["name"], "original_sentence": sentence, "kind": "note",
                "recommended_revision": f"Say that this result was not statistically significant ({p_text}) and do not explain it as a link.",
                "issue": f"{p_text} is not significant. Do not call it a link or an influence.",
                "action": "Report it as not significant instead of explaining it.", "category": "numeric",
                "source": "p-value check: a result above p = 0.05 is not read as a relationship (fixed rule)"})
            charge_dimension(explanation, "numeric_consistency", "Minor")
            pair["explanation"] = explanation
            count += 1


_MIN_VERSION_RE = re.compile(r"\b(Android|iOS|Windows)(?:\s+OS)?,?(?:\s+version)?\s*(\d+(?:\.\d+)?)(?:\s*\([^)]*\))?"
                             r"(?:\s*\+|\s+(?:or|and)\s+(?:later|higher|newer|above))", re.IGNORECASE)
_OTHERS_WORK_RE = re.compile(r"literature|related|theoretical|review|stud(?:y|ies) background", re.IGNORECASE)   # other people's systems
VERSION_SEVERITY = "Moderate"   # design choice, pending expert validation


def minimum_versions(sections, roles=None):
    """{platform: {version: (section index, sentence)}}: where the study states the lowest version it runs on. Only wording that
    says "minimum" ("or later", "and above", "9+") counts; table rows, other people's work and "recommended" do not."""
    found = {}
    for index, section in enumerate(sections):
        if _OTHERS_WORK_RE.search(f'{section["name"]} {(roles or {}).get(section["name"]) or ""}'):
            continue
        for line in (section.get("text") or "").splitlines():
            if " | " in line:
                continue
            for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line.strip()):
                if "recommended" in sentence.lower():
                    continue
                for match in _MIN_VERSION_RE.finditer(sentence):
                    platform = {"android": "Android", "ios": "iOS", "windows": "Windows"}[match.group(1).lower()]
                    found.setdefault(platform, {}).setdefault(float(match.group(2)), (index, sentence.strip()))
    return found


def _version_in(sentence, platform):
    """The minimum version a sentence states for a platform, as it is written there ("8.0", "9"), or None."""
    for match in _MIN_VERSION_RE.finditer(sentence):
        if match.group(1).lower() == platform.lower():
            return match.group(2)
    return None


def _with_version(sentence, platform, version):
    """The sentence with the minimum version it states for the platform replaced by `version`; nothing else changes."""
    for match in _MIN_VERSION_RE.finditer(sentence):
        if match.group(1).lower() == platform.lower():
            tail = sentence[match.end(2):]
            codename = re.match(r"\s*\([^)]*\)", tail)   # "(Nougat)" names the old version: it would be wrong beside the new number
            return sentence[:match.start(2)] + version + (tail[codename.end():] if codename else tail)
    return None


def apply_version_conflicts(flow, sections, roles=None):
    """One quoted finding in Numbers & data for each platform whose lowest version is stated differently (profile proof_v1).
    A fixed rule, so it is the same on every scan: the AI found this on one run and lost it on the next (audit of 2026-12-11)."""
    from services.full_check import _ensure_pair
    for platform, versions in minimum_versions(sections, roles).items():
        if len(versions) < 2:
            continue
        ordered = sorted(versions.items())
        first = ordered[0][1]
        second = next((place for _, place in ordered[1:] if place[0] != first[0]), ordered[1][1])
        if first[1] == second[1]:
            continue   # one sentence naming both is a range or a comparison, not a clash
        sides = sorted((first, second), key=lambda place: place[0])
        pair = (_ensure_pair(flow, sections, sides[0][0], sides[1][0]) if sides[0][0] != sides[1][0]
                else _pair_with(flow, sides[0][0]))
        if pair is None:
            continue
        explanation = pair["explanation"] or _empty_explanation()
        listed = ", ".join(f'{value:g} in "{sections[place[0]]["name"]}"' for value, place in ordered)
        why = f"The minimum {platform} version differs: {listed}."
        what = f"Different minimum {platform} versions"
        for index, quote in sides:
            explanation["highlighted_inconsistencies"].append({
                "section": sections[index]["name"], "quote": quote, "what": what, "why": why, "source": "version check",
                **({"within": True} if sides[0][0] == sides[1][0] else {})})
        explanation["reference_list"].append({"section": sections[sides[0][0]]["name"], "sentence": sides[0][1]})
        fix = f"Use one minimum {platform} version everywhere."
        # Copy-ready (2026-12-18): the later sentence again, word for word, with only its version changed to the one the earlier sentence
        # states. Which of the two is right is the author's decision, so the reason says so; no number is made up.
        wanted = _version_in(sides[0][1], platform)
        # every statement that names another version gets its own replacement, so applying them all settles the problem
        targets, seen = [], set()
        for index, sentence in [sides[1]] + [place for value, place in ordered if wanted and value != float(wanted)]:
            if sentence not in seen and (index, sentence) != sides[0]:
                seen.add(sentence)
                targets.append((index, sentence))
        for index, sentence in targets:
            replaced = _with_version(sentence, platform, wanted) if wanted else None
            if replaced and replaced != sentence:
                explanation["recommendations"].append({
                    "section": sections[index]["name"], "original_sentence": sentence, "kind": "edit", "recommended_revision": replaced,
                    "action": fix, "issue": why, "category": "numeric",
                    "reason": f'It states the same minimum {platform} version, {wanted}, as "{sections[sides[0][0]]["name"]}". If {wanted} is not the version your system '
                              f'really supports, change the other sentences to the right one instead.',
                    "source": "Version check (fixed rule)"})
            elif index == sides[1][0] and sentence == sides[1][1]:
                explanation["recommendations"].append({
                    "section": sections[index]["name"], "original_sentence": sentence, "kind": "note", "recommended_revision": fix,
                    "action": fix, "issue": why, "category": "numeric",
                    "source": "Version check (fixed rule)"})
        explanation.setdefault("version_quotes", []).extend(place[1] for _, place in ordered)
        charge_dimension(explanation, "numeric_consistency", VERSION_SEVERITY)
        pair["numeric_applicable"] = True
        pair["explanation"] = explanation


def apply_significance_conflicts(flow, sections):
    """Adds a quoted Moderate finding in Numbers & data for each result called significant with a p-value above 0.05."""
    for index, section in enumerate(sections):
        for sentence, p_text, revision in significance_mismatches(section["text"]):
            pair = _pair_with(flow, index)
            if pair is None or sentence not in section["text"] or revision is None:
                continue
            explanation = pair["explanation"] or _empty_explanation()
            if any(item.get("quote") == sentence for item in explanation["highlighted_inconsistencies"]):
                continue
            explanation["highlighted_inconsistencies"].append({
                "section": section["name"], "quote": sentence, "what": "A result above p = 0.05 is called significant", "within": True,
                "why": f"The sentence calls the results significant, but it reports {p_text}, which is above the 0.05 level."})
            explanation["recommendations"].append({
                "section": section["name"], "original_sentence": sentence, "recommended_revision": revision, "kind": "edit",
                "issue": f"{p_text} is above 0.05: not statistically significant. Report it that way.",
                "category": "numeric",
            "source": "p-value check: a result called significant is compared with its p-value (fixed rule)"})
            charge_dimension(explanation, "numeric_consistency", "Moderate")
            pair["numeric_applicable"] = True
            pair["explanation"] = explanation


# ---- Objective-first: an aim the paper never answers (services/objective_trace.py) ----------------------------------------
def apply_objective_conflicts(flow, sections, roles, general):
    """Adds a quoted Moderate finding in Context Alignment for every stated aim (the general objective, the abstract's aim, each
    numbered objective and sub-item) whose key terms appear in none of the Results, Discussion and Conclusion. The finding quotes the
    aim, sits on a pair of the aim's part and a results part, and says what to report."""
    from services import objective_trace
    result = objective_trace.trace(sections, roles or {}, general)
    index_of = {section["name"]: index for index, section in enumerate(sections)}
    results_at = [index_of[name] for name in result["sections"]["results"] + result["sections"]["conclusion"] if name in index_of]
    for aim in objective_trace.unanswered(result):
        index = index_of.get(aim["section"])
        if index is None or aim["quote"] not in (sections[index]["text"] or ""):
            continue
        # a pair of the aim's part and a results or conclusion part, one that holds no other finding first (one card per problem)
        candidates = [p for other in results_at for p in [_pair_with(flow, index, other)] if p is not None]
        pair = next((p for p in candidates if not _has_finding(p)), None) or (candidates[0] if candidates else _pair_with(flow, index))
        if pair is None:
            continue
        explanation = pair["explanation"] or _empty_explanation()
        if any(item.get("quote") == aim["quote"] for item in explanation["highlighted_inconsistencies"]):
            continue
        label = {"general": "The general objective", "abstract": "The aim stated in the abstract"}.get(aim["kind"], f"Objective {aim['number']}")
        where = " and ".join(part for part, names in (("the Results", result["sections"]["results"]),
                                                       ("the Conclusion", result["sections"]["conclusion"])) if names)
        explanation["highlighted_inconsistencies"].append({
            "section": aim["section"], "quote": aim["quote"], "what": f"{label} is never answered",
            "why": f'{label} is about "{aim["text"]}", but {where} never report it.', "source": "objective trace"})
        from services import scoring_profiles
        if scoring_profiles.enabled("proof_v1"):   # candidate profile, OFF by default: for something missing, say where it was looked for
            explanation["highlighted_inconsistencies"][-1]["searched"] = result["sections"]["results"] + result["sections"]["conclusion"]
        explanation["recommendations"].append({
            "section": aim["section"], "original_sentence": aim["quote"], "kind": "note",
            "recommended_revision": f"Report the result for this objective in the Results and the Conclusion, or remove the objective.",
            "issue": f"{label} is not answered in the Results or the Conclusion.",
            "action": "Report the result for this objective in the Results and the Conclusion, or remove the objective.",
            "category": "objectives",
            "source": "Objective trace: each objective is looked for in the Results, Discussion and Conclusion (fixed rule)"})
        charge_dimension(explanation, "objectives_alignment", "Moderate")
        pair["explanation"] = explanation


HEADING_HINT = (" If your paper has this part, put its heading on a line of its own: a two-column PDF converted to Word often joins a "
                "heading to the text of the other column, and the part is then not found.")


# What a part that says how a study was done is made of. A paper with results but fewer than MIN_METHOD_WORDS of these anywhere has
# no account of its method, whatever its headings; one with more has a Methodology the headings did not show (a PDF read badly).
_METHOD_WORDS_RE = re.compile(r"\b(?:participants?|respondents?|sampl(?:e|ed|es|ing)|questionnaires?|instruments?|interviews?|"
                              r"procedures?|research design|study design|data (?:were|was) (?:collected|gathered|analy[sz]ed))\b", re.IGNORECASE)
MIN_METHOD_WORDS = 3
_CONCLUDING_RE = re.compile(r"\b(?:conclu\w+|in summary|to summari[sz]e|recommend\w*|implications?)\b", re.IGNORECASE)


def apply_missing_part_conflicts(flow, sections, roles):
    """A paper that reports results must say how they were obtained and what they answer (scoring-2026-11-30.4). Adds a Moderate
    finding when Results are reported but no Methodology part was found AND the paper hardly says how the study was done (fewer than
    MIN_METHOD_WORDS method words in all of it: Operational Alignment), or when Results are reported, no Discussion or Conclusion was
    found AND the last third of the paper never concludes or recommends (Context Alignment: the objectives are never answered). The
    content test keeps a badly read PDF, whose headings were not found, from losing points for parts it has. A proposal (Chapters 1
    to 3, no results yet) is never flagged. Before, a journal paper whose headings were merged into other text was read as three parts,
    checked on two pairs, and scored 100."""
    roles = roles or {}
    role_of = [roles.get(section["name"]) for section in sections]
    results = [i for i, role in enumerate(role_of) if role == "results"]
    if not results:
        return
    problems = []
    text = "\n".join(section["text"] or "" for section in sections)
    if "methodology" not in role_of and len(_METHOD_WORDS_RE.findall(text)) < MIN_METHOD_WORDS:
        first = results[0]
        problems.append((first, "methodology", "methodology_fit", "No Methodology section was found",
                         f'The paper reports results ("{sections[first]["name"]}") but no part says how the study was done, so the '
                         "results cannot be traced to a design, participants or instrument.",
                         "Add a Methodology section (design, participants, instrument, procedure, analysis) before the Results.",
                         "start"))
    if not {"discussion", "conclusion"} & set(role_of) and not _CONCLUDING_RE.search(text[len(text) * 2 // 3:]):
        last = results[-1]
        problems.append((last, "objectives", "objectives_alignment", "No Discussion or Conclusion was found",
                         "The paper reports results but no part discusses them or concludes, so its objectives are never answered.",
                         "Add a Conclusion that answers each objective from the results.", "end"))
    for index, category, dimension, what, why, fix, placement in problems:
        quote = anchor_sentence(sections[index]["text"], placement)
        pair = _pair_with(flow, index)
        if pair is None or not quote or quote not in (sections[index]["text"] or ""):
            continue
        explanation = pair["explanation"] or _empty_explanation()
        explanation["highlighted_inconsistencies"].append({"section": sections[index]["name"], "quote": quote, "what": what,
                                                           "why": why + HEADING_HINT, "source": "missing part",
                                                           "searched": [s["name"] for s in sections]})
        explanation["recommendations"].append({
            "section": sections[index]["name"], "original_sentence": quote, "kind": "note", "recommended_revision": fix,
            "issue": why, "action": fix, "category": category,
            "source": "Paper structure: a paper that reports results needs a Methodology and a Conclusion (fixed rule)"})
        charge_dimension(explanation, dimension, "Moderate")
        pair["explanation"] = explanation


# ---- "different studies": three independent checks must agree --------------------------------------------------------
# A "different studies" verdict is Critical and caps the score at 69, so one wrong AI answer must not decide it. It stands only
# when (1) the first AI answer says different, (2) one of the two sections shares almost none of its topic words with the rest of
# the paper, and (3) a second, stricter AI answer also says different. Calibrated on the 15 test papers (2026-11-29): every
# section of the unrelated-sections paper shared at most 13% of its topic words with the rest of its paper; every section of the
# other 14 papers shared at least 20%, including the three the first AI answer wrongly called different.
OFF_TOPIC_BELOW = 0.15     # a section sharing less than this share of its topic words with the rest of the paper is off-topic
TOPIC_WORDS = 30           # how many of a section's most frequent topic words are compared
MIN_TOPIC_WORDS = 8        # a section with fewer topic words than this is too short to judge, so the word check cannot confirm
_STOP_WORDS = set("""a about above after again against all also am an and any are as at be because been before being below between both
but by can could did do does doing down during each few for from further had has have having he her here hers him his how i if in into is
it its itself just more most no nor not now of off on once only or other our out over own same she should so some such than that the
their them then there these they this those through to too under until up very was we were what when where which while who whom why will
with would you your may might must shall within without upon among per via however therefore thus hence although though whereas""".split())
# Words every research paper uses whatever it is about: they say nothing about the topic.
_GENERIC_WORDS = set("""study studies research researcher researchers paper section chapter result results finding findings method methods
methodology analysis analyses data table figure significant significantly conclusion conclusions discussion introduction review
literature objective objectives purpose aim aims question questions hypothesis participant participants respondent respondents sample
survey questionnaire instrument design approach based using used use show shows showed shown found suggest suggests suggested present
presents presented provide provides provided include includes including related relevant effect effects level levels mean means total
number percent group groups also first second third one two three new well high higher low lower different similar important need needs
recommend recommendations recommendation limitation limitations future further current overall general given within whether""".split())


def topic_words(text, top=TOPIC_WORDS):
    """A section's most frequent topic words, cut to their first five letters so "spaced" and "spacing" match."""
    words = re.findall(r"[a-z]+", (text or "").lower())
    counts = collections.Counter(word[:5] for word in words if len(word) >= 4 and word not in _STOP_WORDS and word not in _GENERIC_WORDS)
    return {word for word, _ in counts.most_common(top)}


def fits_paper(index, sections):
    """The share of a section's topic words found anywhere else in the paper (None when the section is too short to judge)."""
    own = topic_words(sections[index]["text"])
    if len(own) < MIN_TOPIC_WORDS:
        return None
    rest = set()
    for other, section in enumerate(sections):
        if other != index:
            rest |= topic_words(section["text"])
    return round(len(own & rest) / len(own), 4)


async def apply_subject_check(flow, sections):
    """Sections about completely different subjects are a Critical mismatch even when no sentence contradicts another. The review often
    clears such a pair for lack of a contradiction, so every pair it cleared with a very low rating is asked once, in one call. A
    "different" answer only stands when the topic-word check and a second, stricter AI answer agree (see OFF_TOPIC_BELOW); every
    pair asked keeps how each check answered in `subject_check`."""
    from services import v7_explain
    candidates = [p for p in flow if p["explanation"] and p["explanation"].get("severity") == "None"
                  and p["scores"]["overall_coherence"] is not None and p["scores"]["overall_coherence"] < SUBJECT_CHECK_BELOW]
    if not candidates:
        return
    from services import gemini
    gemini.expect_calls(1)
    answered = set()
    try:
        with gemini.purpose("subject check"):
            different = await asyncio.wait_for(v7_explain.check_subjects_batch(
                [{"id": p["order"], "role_a": p["section_a"], "text_a": sections[p["index_a"]]["text"],
                  "role_b": p["section_b"], "text_b": sections[p["index_b"]]["text"]} for p in candidates], answered=answered), EXPLAIN_TIMEOUT)
    except asyncio.TimeoutError:
        log.warning("The subject check of %s pairs took over %ss; skipped", len(candidates), EXPLAIN_TIMEOUT)
        return
    for pair in candidates:
        pair["subject_checked"] = pair["order"] in answered or pair["order"] in different   # the AI really answered for it
    # (2) the topic-word check, on every pair the first answer called different
    flagged = []
    for pair in candidates:
        if pair["order"] not in different:
            continue
        fit = {"section_a": fits_paper(pair["index_a"], sections), "section_b": fits_paper(pair["index_b"], sections)}
        judged = [value for value in fit.values() if value is not None]
        # With proof_v1 shared words do not overrule: parts copied from one other study share words with each other, so the two
        # AI answers decide. The overlap is still recorded.
        from services import scoring_profiles
        off_topic = scoring_profiles.enabled("proof_v1") or (bool(judged) and min(judged) < OFF_TOPIC_BELOW)
        pair["subject_check"] = {"first_ai": "different", "topic_overlap": fit, "off_topic_below": OFF_TOPIC_BELOW,
                                 "words_agree": off_topic, "second_ai": None, "accepted": False}
        if off_topic:
            flagged.append(pair)
    # (3) a second, stricter AI answer, only for the pairs both earlier checks call different
    confirmed, second_answered = {}, set()
    if flagged and gemini.budget_left() >= 1:
        gemini.expect_calls(1)
        try:
            with gemini.purpose("subject check"):
                confirmed = await asyncio.wait_for(v7_explain.check_subjects_batch(
                    [{"id": p["order"], "role_a": p["section_a"], "text_a": sections[p["index_a"]]["text"],
                      "role_b": p["section_b"], "text_b": sections[p["index_b"]]["text"]} for p in flagged],
                    answered=second_answered, confirm=True), EXPLAIN_TIMEOUT)
        except asyncio.TimeoutError:
            log.warning("The second subject check of %s pairs took over %ss; the pairs stay cleared", len(flagged), EXPLAIN_TIMEOUT)
    for pair in candidates:
        check = pair.get("subject_check")
        if check is None:
            continue
        if check["words_agree"]:
            check["second_ai"] = ("different" if pair["order"] in confirmed else
                                  "same" if pair["order"] in second_answered else "no answer")
        check["accepted"] = check["words_agree"] and check["second_ai"] == "different"
        check["reason"] = ("All three checks agree the sections are about different studies." if check["accepted"] else
                           "Overruled: the sections share topic words with the rest of the paper." if not check["words_agree"] else
                           "Overruled: the second AI review found the same study." if check["second_ai"] == "same" else
                           "Not confirmed: the second AI review did not answer.")
        found = confirmed.get(pair["order"]) if check["accepted"] else None
        if not found:
            continue
        a, b = pair["section_a"], pair["section_b"]
        what = f'The "{a}" section is about {found["subject_a"]}, but the "{b}" section is about {found["subject_b"]}.'
        quote_b = found["quote_b"] if found["quote_b"] and found["quote_b"] in sections[pair["index_b"]]["text"] else None
        # Every point lost has a card (section 31): without one this Critical mismatch was withdrawn (audit 2026-12-02).
        advice = [{"section": b, "original_sentence": quote_b, "kind": "note", "source": "Same-study check (fixed rule)",
                   "issue": what, "category": "objectives",
                   "recommended_revision": f'Make "{b}" report on the same study as "{a}", or take it out of this paper.',
                   "action": f'Check that "{b}" belongs to this study.'}]
        pair["explanation"] = dict(pair["explanation"], severity="Critical", failed_dimension="objectives_alignment", link_summary=what,
                                   comparison={"a_says": found["subject_a"], "b_says": found["subject_b"]},
                                   highlighted_inconsistencies=[{"section": b, "quote": found["quote_b"], "what": what,
                                                                 "why": "The two sections do not belong to the same study."}],
                                   reference_list=[{"section": a, "sentence": found["quote_a"]}], recommendations=advice, bridges=[])


async def in_turn(turns, request):
    """Waits for a turn, then gives the request EXPLAIN_TIMEOUT seconds. Time spent queuing for the turn does not count."""
    async with turns:
        return await asyncio.wait_for(request(), EXPLAIN_TIMEOUT)


async def explain_flow(sections, flow, roles=None, full_check_task=None, whole_paper_scanned=True):
    """`whole_paper_scanned` is False when the person chose which sections to scan: a part they left out is then not "missing", so the
    rule that reports results with no Methodology or no Conclusion does not run."""
    from services import gemini
    from services.v7_explain import (explain_batch, explain_pair, explain_summary, pair_cache_key,
                                     valid_cached_explanation)
    from services.verdict_cache import VerdictCache

    from services import full_check
    # The whole-paper check does not depend on the pair reviews, so it reads and compares the paper while they run (the caller
    # may have started it even earlier, while the model was still rating). Its findings are added to the report below, in
    # the same place and order as before, so the result does not change, only the waiting.
    if full_check_task is None:
        full_check_task = full_check.start(sections)
    semaphore = asyncio.Semaphore(EXPLAIN_CONCURRENCY)
    log = logging.getLogger("resync.v7_scan")
    # Batch reviews take turns, and the time limit starts at a batch's turn. Without this every batch started its clock at once
    # and then queued for the per-minute limit, so the later ones timed out unsent and were asked again (more requests, longer scan).
    turns = asyncio.Semaphore(max(EXPLAIN_CONCURRENCY, gemini.rpm()))

    def scores_of(pair):
        return dict(pair["scores"], pair_weight=pair["pair_weight"], pair_score=pair["pair_score"],
                    numeric_applicable=pair["numeric_applicable"])

    async def explain(pair):
        async with semaphore:
            index_a, index_b = pair["index_a"], pair["index_b"]
            culprits = pair["culprit_sentences"]
            try:
                with gemini.purpose("single pairs"):
                    pair["explanation"] = await asyncio.wait_for(explain_pair(
                        pair["section_a"], sections[index_a]["text"], pair["section_b"], sections[index_b]["text"],
                        scores_of(pair), culprits["section_a"], culprits["section_b"], adjacent=pair["adjacent"]), EXPLAIN_TIMEOUT)
            except asyncio.TimeoutError:  # never let one slow pair hold the whole scan at 99%
                log.warning("Pair %s took over %ss; leaving it unreviewed", pair["order"], EXPLAIN_TIMEOUT)

    def batch_items(group):
        return [{"id": pair["order"], "role_a": pair["section_a"], "text_a": sections[pair["index_a"]]["text"],
                 "role_b": pair["section_b"], "text_b": sections[pair["index_b"]]["text"], "scores": scores_of(pair),
                 "culprits_a": pair["culprit_sentences"]["section_a"], "culprits_b": pair["culprit_sentences"]["section_b"],
                 "adjacent": pair["adjacent"]} for pair in group]

    async def review_batch(group):
        """One Gemini call for a whole severity group. Pairs it does not answer are reviewed one by one afterwards."""
        try:
            with gemini.purpose("pair batches"):
                answers = await in_turn(turns, lambda: explain_batch(batch_items(group)))
        except asyncio.TimeoutError:
            log.warning("A batch of %s pairs took over %ss; reviewing them one by one", len(group), EXPLAIN_TIMEOUT)
            return
        for pair in group:
            if pair["order"] in answers:
                pair["explanation"] = answers[pair["order"]]

    async def second_opinion(group):
        """Every contradiction is put to a second review of just these pairs. When the second review does not find it, the finding is
        lowered one grade instead of dropped (2026-11-30): a quoted problem that only one of two reviews saw is still worth fixing, but
        with less weight. A Minor that is not confirmed is dropped."""
        try:
            with gemini.purpose("rechecks"):
                answers = await asyncio.wait_for(explain_batch(batch_items(group)), EXPLAIN_TIMEOUT)
        except asyncio.TimeoutError:
            return   # not confirmed, not denied: the first verdict stands
        lower = {"Critical": "Moderate", "Moderate": "Minor", "Minor": "None"}
        for pair in group:
            second = answers.get(pair["order"])
            if second is None or second["severity"] != "None":
                continue
            first = pair["explanation"]
            if lower.get(first["severity"], "None") == "None":
                pair["explanation"] = second
            else:
                first["severity"] = lower[first["severity"]]
                first["rechecked"] = "lowered: the second review did not find it"

    from services import scoring_profiles
    strict = scoring_profiles.enabled("proof_v1")   # candidate profile, OFF by default: pairs chosen by rule, small batches, no fallbacks
    batch_size = REBATCH_SIZE if strict else BATCH_MAX
    to_explain = rule_selection(flow, sections, roles) if strict else select_pairs_to_explain(flow, sections, roles)
    # A pair whose text the AI has already judged keeps that verdict, so the same paper always gets the same score, and the
    # AI is only asked about pairs it has not seen (see verdict_cache).
    keys = {pair["order"]: pair_cache_key(pair["section_a"], sections[pair["index_a"]]["text"], pair["section_b"],
                                           sections[pair["index_b"]]["text"], scores_of(pair), pair["adjacent"]) for pair in to_explain}
    remembered = await VerdictCache.get_many(keys.values())
    for pair in to_explain:
        cached = remembered.get(keys[pair["order"]])
        if valid_cached_explanation(cached, (pair["section_a"], pair["section_b"])):
            pair["explanation"] = cached
    to_review = [pair for pair in to_explain if pair["explanation"] is None]
    batches = request_batches(to_review, batch_size) if strict else severity_batches(to_review, batch_size)
    gemini.expect_calls(len(batches) + 1)  # one call per severity group plus the summary, so scan polls can say when the AI is busy
    try:
        await asyncio.gather(*(review_batch(group) for _, group in batches), return_exceptions=True)  # one bad batch never cancels the rest
        # Pairs a batch left out (or whose batch failed) get a review of their own, so nothing is skipped silently.
        # With proof_v1 a batch that failed or timed out is not retried pair by pair: those pairs are reported as not verified.
        missing = [] if strict else [pair for pair in to_explain if pair["explanation"] is None]   # required reviews are never cut by the request budget
        if scoring_profiles.enabled("evidence_v1") and len(missing) > REBATCH_SIZE and not gemini.quota_blocked():   # smaller batches first: one request per pair is the last resort
            groups = [missing[start:start + REBATCH_SIZE] for start in range(0, len(missing), REBATCH_SIZE)]
            gemini.expect_calls(len(groups))
            await asyncio.gather(*(review_batch(group) for group in groups), return_exceptions=True)
            missing = [pair for pair in to_explain if pair["explanation"] is None]
        if missing:
            gemini.expect_calls(len(missing))
            await asyncio.gather(*(explain(pair) for pair in missing), return_exceptions=True)
        # The main far-apart pairs get a review of their own whatever the batch said, so a contradiction is not lost in a group.
        singles = [pair for pair in main_far_pairs(flow, sections, roles) if pair in to_review
                   and (pair["explanation"] or {}).get("severity") in (None, "None")][:MAX_FAR_SINGLES]
        if singles and not strict and gemini.budget_left() > len(singles) + 4:   # an extra review, so it waits for the budget the required ones need
            gemini.expect_calls(len(singles))
            await asyncio.gather(*(explain(pair) for pair in singles), return_exceptions=True)
        # Gemini fails more under load (429/503), so pairs it could not judge get one calmer, one-at-a-time second pass.
        for pair in to_explain:
            if pair["explanation"] and pair["explanation"]["severity"] is None:
                await explain(pair)
        # A one-off answer on a borderline pair must not move the score from one scan to the next, so every contradiction
        # found this time is put to a second review of just those pairs; if that one finds nothing, the pair is clear.
        flagged = [pair for pair in to_review if pair["explanation"] and pair["explanation"]["severity"] in ("Critical", "Moderate", "Minor")]
        if flagged and gemini.budget_left() >= 2:
            ordered = sorted(flagged, key=lambda p: p["scores"]["overall_coherence"])   # weakest first, in as few calls as BATCH_MAX allows
            rechecks = [("Recheck", ordered[start:start + batch_size]) for start in range(0, len(ordered), batch_size)]
            gemini.expect_calls(len(rechecks))
            await asyncio.gather(*(second_opinion(group) for _, group in rechecks), return_exceptions=True)
        # Remember what was just decided, linking sentences included, for the next scan of the same text.
        decided = [pair for pair in to_explain if pair["explanation"] and pair in to_review]
        await VerdictCache.save_many({keys[pair["order"]]: pair["explanation"] for pair in decided})
        from services import scoring_profiles
        if scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default: the AI's findings, before the fixed rules
            from services import evidence
            for pair in flow:
                await evidence.screen_review(pair, sections, roles or {})
        apply_figure_conflicts(flow, sections)
        apply_stat_conflicts(flow, sections)
        # The effect claim first: it needs the one pair that holds both the claim and the methods, while a number written two ways
        # can go on any pair of its section, so it takes one that holds no other finding.
        apply_causal_claim_conflicts(flow, sections, roles)   # "its effects on" in a correlational study
        apply_words_digits_conflicts(flow, sections)      # "one thousand ninety-three (1,081)": inside one section
        apply_significance_conflicts(flow, sections)      # "significantly correlated ... (p = 0.088)": inside one section
        apply_nonsignificant_claim_conflicts(flow, sections)   # "(p = 0.448), suggesting ... a small inverse link"
        from services import scoring_profiles
        if scoring_profiles.enabled("proof_v1"):   # candidate profile, OFF by default
            apply_version_conflicts(flow, sections, roles)
        if scoring_profiles.enabled("numbers_v2"):   # candidate profile, OFF by default
            from services import numbers_v2
            numbers_v2.apply_numbers_v2(flow, sections, roles)
        from services.v7_explain import PAPER_OBJECTIVE
        if not scoring_profiles.enabled("coverage_v1"):   # it uses the meaning-based objective check instead of matching words
            apply_objective_conflicts(flow, sections, roles, PAPER_OBJECTIVE.get())   # an objective the paper never answers
        objective_status = None
        if scoring_profiles.enabled("evidence_v1"):
            from services import objective_check
            objective_status = await objective_check.apply(flow, sections, roles or {})
        if scoring_profiles.enabled("proof_v1"):   # candidate profile, OFF by default: a copy-ready sentence, not only a note
            from services import fix_sentences
            await fix_sentences.write(flow, sections, roles)
        if whole_paper_scanned:
            apply_missing_part_conflicts(flow, sections, roles)   # results reported with no Methodology, or never concluded
        # Always run (one request): without it a pair rated very low that the AI cleared is scored from its rating alone and shows as
        # "estimated" (2026-11-29: skipped over budget, one pair lost about 0.7 of a point in three areas).
        await apply_subject_check(flow, sections)
        # The pair review sees where sections meet; this reads every section in full and compares all of it (full_check).
        whole_paper = {}   # filled with how much of the paper the whole-paper check really covered
        await full_check.apply_full_check(flow, sections, roles, prepared=full_check_task, status=whole_paper)
        full_check_task = None
        if scoring_profiles.enabled("evidence_v1"):
            evidence.hold_unjustified(flow, sections, roles or {})
        area_review = None
        if scoring_profiles.enabled("coverage_v1"):
            from services import coverage
            area_review = await coverage.review(flow, sections, roles or {})
        revision_outcome = None
        if scoring_profiles.enabled("revisions_v1"):
            from services import revision
            revision_outcome = await revision.reconcile(flow, sections)
        from services import carry_over   # a rescan: problems of the previous report whose sentences were not edited are kept, once
        carry_outcomes = carry_over.apply(flow, sections)
        for pair in flow:
            overall = pair["scores"]["overall_coherence"]
            if overall is None:
                continue
            explanation = pair["explanation"]
            if explanation:
                enforce_severity(explanation, (pair["section_a"], pair["section_b"]))
            # Strong pairs were never sent to Gemini and have no issue; a weak pair Gemini could not review stays unknown.
            # The AI review is the judge: its grade stands (strict rules: only a contradiction it can quote is an issue).
            pair["severity"] = explanation["severity"] if explanation else ("None" if overall >= RECOMMENDATION_THRESHOLD else None)
            pair["failed_dimension"] = explanation["failed_dimension"] if explanation else ("none" if overall >= RECOMMENDATION_THRESHOLD else None)
            if strict and not explanation:   # nobody reviewed it: not a pass, whatever the model's rating
                pair["severity"] = pair["failed_dimension"] = None
                if all(pair is not chosen for chosen in to_explain):
                    pair["not_selected"] = True
            if pair["failed_dimension"] == "numeric_consistency":   # the quoted lines hold figures (v7_explain), so the area applies
                pair["numeric_applicable"] = True
        held = None
        if scoring_profiles.enabled("proof_v1"):   # candidate profile, OFF by default: nothing is charged that cannot be shown
            from services import proof_gate
            held = proof_gate.apply(flow, sections, roles or {})
        findings, recommendations = flatten_explanations(flow, sections)
        scored = [p for p in flow if p["pair_score"] is not None and not p.get("found_by_full_check")]   # model-rated pairs only
        unreviewed = sum(1 for p in flow if p["scores"]["overall_coherence"] is not None and p["severity"] is None and not p.get("not_selected"))
        # Why a report has the recommendations it has: how the AI graded the pairs, and how many pieces of advice it offered against how
        # many were kept. A report with none then says whether the AI found nothing, found only small things, or offered advice that
        # was dropped because its sentence is not in the section.
        # the AI's own grades, before a problem with no recommendation left to show is withdrawn
        grades = collections.Counter(p.get("advice_filtered") or p["severity"] or "unreviewed" for p in flow if p["scores"]["overall_coherence"] is not None)
        offered = sum(len(((p["explanation"] or {}).get("recommendations")) or []) for p in flow
                      if (p.get("advice_filtered") or p["severity"]) in SERIOUS)
        log.info("Scan %s pair review: %s; AI advice offered for serious pairs %d, kept %d",
                 str(gemini.scan_context.get())[:8], ", ".join(f"{name} {count}" for name, count in sorted(grades.items())), offered, len(recommendations))
        answered = any(p["explanation"] for p in to_explain)   # with proof_v1 a partly reviewed scan is still reported
        if unreviewed and (gemini.quota_reached() or gemini.rate_limited()) and not (strict and answered):   # mandatory: a scan the AI limit cut short stops here
            raise gemini.AIQuotaReached()
        # Tell the report why pairs are missing, so "no recommendations" is never mistaken for "nothing wrong".
        review_status = {"status": "complete" if not unreviewed else "partial", "unreviewed": unreviewed}
        checked = full_check.enabled() and not gemini.quota_blocked()
        review_status.update(analysis_quality(to_explain, unreviewed, whole_paper.get("state", "ran" if checked else "skipped")))
        if review_status["whole_paper_check"] in ("partial", "failed"):   # said plainly, never as "complete"; the pair-review fields are untouched
            review_status.update(whole_paper={k: whole_paper[k] for k in ("chunks_total", "chunks_read", "compare", "confirm") if k in whole_paper},
                                 whole_paper_note=WHOLE_PAPER_NOTE)
        unverified = [{"pair_order": p["order"], "section_a": p["section_a"], "section_b": p["section_b"], **item}
                      for p in flow for item in ((p["explanation"] or {}).get("unverified") or [])]
        review_status["unverified"] = len(unverified)
        review_status["answers"] = gemini.answer_counts()
        if carry_outcomes:   # a rescan: main turns this into review_status["rescan"] once the pairings are scored (never changes the score)
            # The account of the points needs each pairing's final verdict, which exists only after manuscript_score has run. Built here it
            # saw every pairing as "not evaluated": no points lost, and no new issue could ever be counted (found by replaying real revisions).
            review_status["_carry_outcomes"] = carry_outcomes
        if strict:
            review_status["not_selected"] = sum(bool(p.get("not_selected")) for p in flow)
            review_status["rejected_quotes"] = [{"pair_order": p["order"], "section_a": p["section_a"], "section_b": p["section_b"], **item}
                                                for p in flow for item in ((p["explanation"] or {}).get("rejected_quotes") or [])][:50]
            for item in review_status["rejected_quotes"]:
                log.info("Rejected quote (%s) in %s: %.300s", item["kind"], item["section"], item["quote"])
        from services import scoring_profiles
        if scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default: say what was reused or never answered
            review_status.update(reused_pair_answers=len(to_explain) - len(to_review), objective_check=objective_status,
                                 reused_whole_paper_answers=whole_paper.get("reused", 0), unreviewed_left_out=True)
        if area_review is not None:
            review_status["area_review"] = area_review
        if held is not None:
            review_status.update(held)
        if strict and area_review is not None:
            from services import coverage
            disputed = [(part, c) for part, area in area_review.items() for c in area.pop("disputed", [])]
            if disputed:
                review_status["to_check"] = (review_status.get("to_check") or []) + coverage.disputed_to_check(disputed, flow, sections)
        if revision_outcome is not None:
            review_status["revision"] = revision_outcome
        if unreviewed and gemini.rate_limited():
            review_status.update(reason="rate_limited", message="Some AI reviews could not finish. This score is provisional; try scanning again later.")
        with gemini.purpose("summary"):
            summary = await explain_summary(flow, findings)
        synthesis = {"summary": summary,
                     "strongest_pair": pair_pointer(max(scored, key=lambda p: p["pair_score"])) if scored else None,
                     "weakest_pair": pair_pointer(min(scored, key=lambda p: p["pair_score"])) if scored else None,
                     "review_status": review_status, "unverified_findings": unverified[:20]}
    finally:
        if full_check_task is not None:   # the scan stopped early: do not leave the paper check running
            full_check_task.cancel()
        gemini.expect_calls(0)
        gemini.log_scan_requests()   # how many requests this scan sent to Google, and what for
    return findings, recommendations, synthesis


def analysis_quality(to_explain, unreviewed, whole_paper_check_ran):
    """How much of the score rests on a real AI review. complete: every weak pair was reviewed. degraded: some were not, so their
    checks use the model's rating alone. incomplete: fewer than half were reviewed, so the score is an ML-only estimate and must not
    be shown as if it were AI-verified. `basis` names what the number is made of."""
    needs = len(to_explain)
    reviewed = sum(1 for p in to_explain if p.get("explanation") and p["explanation"].get("severity") is not None)
    if not unreviewed:
        status = "complete"
    elif needs and reviewed * 2 < needs:
        status = "incomplete"
    else:
        status = "degraded"
    return {"analysis": status, "needs_review": needs, "reviewed": reviewed,
            "basis": {"complete": "ai_verified", "degraded": "mixed", "incomplete": "ml_estimate"}[status],
            "whole_paper_check": whole_paper_check_ran if isinstance(whole_paper_check_ran, str) else ("ran" if whole_paper_check_ran else "skipped")}


# A part that only describes or shows something: a description, a table, a diagram, a figure, a chart, a matrix or a screenshot, judged by
# its heading (scoring-2026-12-02.5, owner decision 2026-12-02). Its text is supporting material, not an argument to rewrite, so no advice is given
# under it and no linking sentence is asked for next to it. "Description of the Respondents" is not one: the word must end the heading.
SUPPORTING_PART = re.compile(r"(?i)^\s*(?:(?:table|figure|fig\.?|diagram|chart|graph|illustration|screenshot)\b.*|"
                             r".*\b(?:descriptions?|tables?|diagrams?|figures?|charts?|graphs?|matrix|matrices|illustrations?|screenshots?|"
                             r"wireframes?|mock-?ups?)\s*)$")
# A sentence that opens with a "Description:" label is a table or form entry, not a sentence of the argument.
_DESCRIPTION_LABEL = re.compile(r"(?i)^\s*(?:brief |short |detailed |general )?descriptions?\s*[:\u2013\u2014-]")


def under_supporting_part(name):
    """True when a section's heading says it is a description, table, diagram, figure, chart, matrix or screenshot."""
    base = re.sub(r"\s*\(\d+\)\s*$", "", name or "").strip()
    return bool(SUPPORTING_PART.match(base))



CAPTION = re.compile(r"^(table|figure|fig\.|chart|graph|appendix|source|note)\s*[\dIVXivx:.]", re.IGNORECASE)


def anchor_sentence(text, placement):
    """The real prose sentence a linking sentence goes next to: the last one of the section for "end", the first one for "start".
    Table rows, captions, labels and short lines are skipped, so "Show me where" lands on text the reader can see."""
    paragraphs = []
    for line in (text or "").splitlines():
        line = " ".join(line.split())
        if not line or " | " in line or line.count("|") >= 2 or CAPTION.match(line):
            continue
        if len(line.split()) < 6 or not re.search(r"[.!?][\"')\]]?$", line):
            continue   # a heading, label or list fragment, not a sentence of the argument
        paragraphs.append(line)
    if not paragraphs:
        return None
    paragraph = paragraphs[-1] if placement == "end" else paragraphs[0]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])", paragraph) if len(s.split()) >= 4]
    if not sentences:
        return paragraph
    return sentences[-1] if placement == "end" else sentences[0]


CATEGORY_TITLES = {"objectives": "The aims do not line up", "methodology": "The methods do not line up",
                   "claims": "A claim is not supported", "numeric": "The figures do not match"}
WHY_IT_MATTERS = {
    "objectives": "Readers and panelists check that every part of the paper serves the same aims; a mismatch makes the study look unfocused.",
    "methodology": "Results and conclusions are only credible when they come from the methods the paper describes.",
    "claims": "A claim the evidence does not support weakens the argument and is likely to be questioned at the defense.",
    "numeric": "Figures that disagree make readers doubt every number in the paper.",
    "add": "Adding what is missing helps the two sections agree.",
}


def _paragraph_at(text, start):
    """The paragraph number (1-based) of a character position, counting non-empty lines that are not table rows."""
    count = 0
    for line in text[:start].split("\n")[:-1]:
        if line.strip() and " | " not in line:
            count += 1
    return count + 1


def locate_recommendations(recommendations, shown_sections):
    """Adds to every quoted passage of a recommendation where it is in the text the reader sees: paragraph number and characters.
    A passage that cannot be found keeps `paragraph: null`, so the report never points to the wrong place."""
    text_of = {section["name"]: section.get("text") or "" for section in shown_sections}
    for recommendation in recommendations:
        for passage in recommendation.get("passages") or []:
            text = text_of.get(passage.get("section"), "")
            words = (passage.get("text") or "").split()
            match = re.search(r"\s+".join(re.escape(word) for word in words), text) if words else None
            passage.update(paragraph=_paragraph_at(text, match.start()) if match else None,
                           char_start=match.start() if match else None, char_end=match.end() if match else None)


def quoted_only_in_table(sentence, text):
    """True when the sentence is found in the section only inside table rows (lines written "a | b | c"), never in its prose."""
    wanted = " ".join((sentence or "").lower().split())
    if not wanted:
        return False
    lines = [" ".join(line.lower().split()) for line in (text or "").splitlines()]
    in_table = any(wanted in line for line in lines if " | " in line)
    return in_table and not any(wanted in line for line in lines if " | " not in line)


AIM_ROLES = ("objectives",)                                          # the research problem and objectives
ANSWER_ROLES = ("conclusion", "results", "discussion", "literature")  # the parts that answer to them


def _off_the_aim(item, pair, names, explanation, sections):
    """Profile proof_v1: advice to change the research problem so that it matches a later part is moved to the later part."""
    roles = pair.get("roles") or {}
    side = {names[0]: roles.get("section_a"), names[1]: roles.get("section_b")}
    other = names[1] if item.get("section") == names[0] else names[0]
    if item.get("kind") == "add" or side.get(item.get("section")) not in AIM_ROLES or side.get(other) not in ANSWER_ROLES:
        return item
    quote = next((r["sentence"] for r in explanation.get("reference_list") or [] if r.get("section") == other), None)
    quote = quote or next((i["quote"] for i in explanation["highlighted_inconsistencies"] if i.get("section") == other and i.get("quote")), None)
    if not quote and sections:
        from services.objective_check import _add_after
        quote = _add_after(sections[(pair["index_a"], pair["index_b"])[names.index(other)]]["text"], set())
    if not quote:
        return item
    aim = item.get("original_sentence") or ""
    fix = f'Fix "{other}" so that it answers the research problem: "{" ".join(aim.split())}" Keep the research problem as it is.'
    return dict(item, section=other, original_sentence=quote, evidence_sentence=aim, kind="note", recommended_revision=fix, action=fix,
                source=item.get("source"))


def flatten_explanations(flow, sections=None):
    from services.v7_explain import recommendation_category

    findings, recommendations = [], []
    highlighted = set()
    seen_findings = {}   # the same quoted sentence reported again by another pair is the same issue: merged, not repeated

    def norm(value):
        return " ".join((value or "").lower().split())

    for pair in flow:
        explanation = pair["explanation"]
        overall = pair["scores"]["overall_coherence"]
        if explanation is None and overall is None:
            continue
        names = (pair["section_a"], pair["section_b"])
        score = round(pair["pair_score"] * 100, 2)
        explanation = explanation or {"highlighted_inconsistencies": [], "recommendations": [], "reference_list": []}
        fallback_category = recommendation_category(
            None, dict(pair["scores"], numeric_applicable=pair["numeric_applicable"]))
        pair_recommendations = sorted(explanation["recommendations"],
                                      key=lambda r: (names.index(r["section"]),
                                                     sections[(pair["index_a"], pair["index_b"])[names.index(r["section"])]]["text"].find(r["original_sentence"] or "")
                                                     if sections else r["original_sentence"] or ""))
        findings_before = len(findings)   # this pair's own findings start here
        for item in explanation["highlighted_inconsistencies"]:
            quotes = [{"section": item["section"], "text": item["quote"]}] if item["quote"] else []
            quotes.extend({"section": ref["section"], "text": ref["sentence"]}
                          for ref in explanation["reference_list"] if ref["section"] in names and
                          (ref["section"], ref["sentence"]) != (item["section"], item["quote"]))
            matching_revision = next((r["recommended_revision"] for r in pair_recommendations
                                      if r["section"] == item["section"]), "")
            first = seen_findings.get((item["section"], norm(item["quote"])))
            if first is None:
                evidence = {(q["section"], norm(q["text"])) for q in quotes}
                topic = "same study" in (item.get("why") or "").lower()   # two sections about different subjects: one finding, both sides quoted
                first = next((f for f in findings if f["pair_order"] == pair["order"]
                              and (bool(evidence) and {(q["section"], norm(q["text"])) for q in f["evidence_quotes"]} <= evidence or bool(evidence) and evidence <= {(q["section"], norm(q["text"])) for q in f["evidence_quotes"]}
                                   or (topic and "same study" in f["explanation_why"].lower()))), None)
            if first is not None:   # same sentence already reported: keep one finding, add any new evidence to it
                known = {(q["section"], norm(q["text"])) for q in first["evidence_quotes"]}
                first["evidence_quotes"].extend(q for q in quotes if (q["section"], norm(q["text"])) not in known)
                continue
            findings.append({"section_a": names[0], "section_b": names[1], "pair_order": pair["order"],
                             "coherence_score": score, "explanation_what": item["what"],
                             "explanation_why": item["why"], "suggested_fix": matching_revision,
                             "inconsistency_id": str(uuid.uuid4()),
                             "evidence_a": next((q["text"] for q in quotes if q["section"] == names[0]), ""),
                             "evidence_b": next((q["text"] for q in quotes if q["section"] == names[1]), ""),
                             "evidence_quotes": quotes, "evidence_verified": bool(quotes),
                             "finding_status": "material_issue"})
            seen_findings[(item["section"], norm(item["quote"]))] = findings[-1]
        number = 0
        shown_edits = repeated = 0
        # Advice is only for serious inconsistencies: a pair graded Minor or a clear pair gets none.
        serious = (pair.get("severity") or explanation.get("severity")) in SERIOUS
        # A recommendation fixes a quoted sentence and says why. Both sections of a clashing pair cannot be rewritten toward each other,
        # so the fix goes on one side only: the later section when it has one. Linking sentences go on their own ends of the two sections.
        def in_section(item):
            if not sections or item.get("original_sentence") is None:
                return True
            text = sections[(pair["index_a"], pair["index_b"])[names.index(item["section"])]]["text"]
            return norm(item["original_sentence"]) in norm(text)

        offered = pair_recommendations if (pair.get("severity") or explanation.get("severity")) in ADVISED else []
        # A fixed rule quotes exactly what it checked (a numbered objective such as "1.3. marital status; and" looks like a label),
        # so only the AI's advice goes through the label filter.
        def in_table_only(item):
            # The report never shows advice on a sentence that exists only inside a table row ("a | b | c"); it is dropped here
            # too, so its problem is withdrawn instead of costing points with no card (audit 2026-12-02).
            if not sections or item.get("original_sentence") is None:
                return False
            return quoted_only_in_table(item["original_sentence"],
                                        sections[(pair["index_a"], pair["index_b"])[names.index(item["section"])]]["text"])

        def under_supporting(item):
            # no advice under a description, a table, a diagram or a figure, or on a "Description:" entry (scoring-2026-12-02.5)
            return under_supporting_part(item.get("section")) or bool(_DESCRIPTION_LABEL.match(item.get("original_sentence") or ""))

        def contradicts_the_other_side(item):
            if not sections or item.get("source") or item.get("section") not in names:
                return False
            return removes_shared_wording(item, sections[(pair["index_a"], pair["index_b"])[1 - names.index(item["section"])]]["text"])

        advice = [item for item in offered if (item.get("source") or not senseless_recommendation(item)) and in_section(item)
                  and not in_table_only(item) and not under_supporting(item) and not contradicts_the_other_side(item)]
        pair["recommendations_dropped"] = len(offered) - len(advice)   # unsupported advice is left out, and the report says so
        sides = {item["section"] for item in advice}
        if len(sides) > 1:
            keep = names[1] if names[1] in sides else advice[0]["section"]
            advice = [item for item in advice if item["section"] == keep]
        from services import scoring_profiles
        if not advice and pair.get("severity") in GRADED and scoring_profiles.enabled("proof_v1"):
            # Strict scoring: a shown problem is not forgiven because the AI wrote no advice for it. The card comes from the finding
            # itself, so the points are still lost (a Critical mismatch scored 100 on 2026-12-11).
            from services.v7_explain import SHORT_CATEGORY
            for inc in explanation["highlighted_inconsistencies"]:
                if inc.get("section") not in names or not inc.get("quote"):
                    continue
                other = names[1] if inc["section"] == names[0] else names[0]
                fix = f'Revise this passage so that "{inc["section"]}" agrees with "{other}".'
                card = {"section": inc["section"], "original_sentence": inc["quote"], "kind": "note", "recommended_revision": fix,
                        "action": fix, "issue": inc.get("why") or inc.get("what") or "",
                        "category": SHORT_CATEGORY.get(pair.get("failed_dimension"), fallback_category)}
                if in_section(card) and not in_table_only(card) and not under_supporting(card):
                    advice = [card]
                    break
        if scoring_profiles.enabled("proof_v1"):
            advice = [_off_the_aim(item, pair, names, explanation, sections) for item in advice]
        why = {inc["section"]: inc.get("why") or inc.get("what") or "" for inc in explanation["highlighted_inconsistencies"] if inc.get("section")}
        what = {inc["section"]: inc.get("what") or "" for inc in explanation["highlighted_inconsistencies"] if inc.get("section")}
        # The other side of the problem: the sentence quoted from the section that is NOT being changed.
        evidence = {name: next((ref["sentence"] for ref in explanation.get("reference_list") or [] if ref.get("section") == name),
                               next((inc["quote"] for inc in explanation["highlighted_inconsistencies"] if inc.get("section") == name), None))
                    for name in names}
        for item in advice:
            item = dict(item, issue=(item.get("issue") or "").strip() or why.get(item["section"], "") or next((w for w in why.values() if w), ""))
            if not item["issue"] and item.get("kind") != "add":
                continue   # an edit without a reason is not shown; a linking sentence is its own reason
            key = (item["section"], norm(item["original_sentence"]))
            if item["original_sentence"] is not None:  # the default advice has no sentence to dedupe on
                if key in highlighted:   # one recommendation per sentence, however many pairs raise it
                    repeated += 1
                    continue
                highlighted.add(key)
            revision = item["recommended_revision"]
            number += 1
            shown_edits += not item.get("kind") == "add"
            category = item.get("category") if item.get("category") in ("objectives", "methodology", "claims", "numeric") else fallback_category
            add = item.get("kind") == "add"
            other = names[1] if item["section"] == names[0] else names[0]
            note = item.get("kind") == "note"
            if add:
                passages = [{"role": "anchor", "section": item["section"], "text": item.get("anchor_sentence")}] if item.get("anchor_sentence") else []
                action = (f'Add the suggested sentence {"after the last" if item.get("placement") == "end" else "before the first"} '
                          f'sentence of "{item["section"]}".')
            else:
                passages = [{"role": "to_change", "section": item["section"], "text": item["original_sentence"]}]
                said = item.get("evidence_sentence") or evidence.get(other)   # a card may name its own other side
                if said:
                    passages.append({"role": "evidence", "section": other, "text": said})
                action = (item.get("action") if note else None) or f'Replace the highlighted sentence in "{item["section"]}" with the suggested revision.'
                if not note and category == "numeric" and pair.get("found_by_full_check") and scoring_profiles.enabled("proof_v1"):
                    action = (f'First check which value is correct. If the one in "{other}" is right, replace the highlighted sentence '
                              f'with the suggested revision; if not, correct "{other}" instead.')   # the paper cannot say which is right
            recommendations.append({"recommendation_id": str(uuid.uuid4()),
                                    "id": f"r-{pair['order']}-{number}",
                                    "section_a": names[0], "section_b": names[1], "pair_order": pair["order"],
                                    "original_sentence": item["original_sentence"],
                                    "issue": item.get("issue", ""),
                                    "kind": item.get("kind") if item.get("kind") in ("edit", "add", "note") else "edit",
                                    # Where the finding came from, shown on its card: a fixed rule names itself; the rest is the AI review.
                                    "found_by": item.get("source") or ("AI review: a linking sentence between the two parts" if add
                                                                       else "AI review of the two parts, quoting the paper"),
                                    **({"placement": item["placement"]} if item.get("placement") in ("start", "end") else {}),
                                    **({"anchor_sentence": item["anchor_sentence"]} if item.get("anchor_sentence") else {}),
                                    "section": item["section"],
                                    "category": category,
                                    "title": (f'Link "{names[0]}" to "{names[1]}"' if add
                                              else (what.get(item["section"]) or what.get(other) or CATEGORY_TITLES[category])),
                                    "severity": "Suggestion" if add else (pair.get("severity") or explanation.get("severity")),
                                    "sections": list(names),
                                    "problem": item.get("issue", ""),
                                    "why_it_matters": WHY_IT_MATTERS["add" if add else category],
                                    "action": action,
                                    **({"reason": item["reason"]} if item.get("reason") else {}),   # how the copy-ready text settles the problem
                                    "passages": passages,
                                    "recommended_revision": revision, "recommendation_text": revision,
                                    "recommendation_priority": "High" if score < 50 else "Medium" if score < 70 else "Low",
                                    "target_section_name": item["section"]})
        # Every point lost must have a card in "To fix" (2026-12-01): a graded problem whose advice was all left out (it quoted a label,
        # a caption, a diagram or data-dictionary description, or a sentence not in the part) is not a problem in the argument, so its
        # grade is withdrawn and it costs nothing; one whose sentence is already shown for another pair is that same issue.
        grade = pair.get("severity")
        if grade in GRADED and not shown_edits:
            if repeated:
                pair["issue_shown_elsewhere"] = True
            else:
                pair["advice_filtered"] = grade
                pair["severity"] = "None"
                pair["failed_dimension"] = "none"
                dropped = {id(f) for f in findings[findings_before:]}
                del findings[findings_before:]
                for quoted in [k for k, f in seen_findings.items() if id(f) in dropped]:
                    del seen_findings[quoted]
    return findings, recommendations
