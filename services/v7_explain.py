"""Strict, torch-free Gemini explanations of v7-scored neighbor pairs."""

import asyncio
import contextvars
import difflib
import json
import logging
import re
from services import gemini
from services.verdict_cache import VerdictCache

logger = logging.getLogger("resync.v7_explain")


def plain_text(value):
    value = re.sub(r"(?m)^\s*(?:#{1,6}\s*|[-*•●○■☐☑☒]\s+|\d+[.)]\s+)+", "", value)
    return value.replace("*", "").replace("`", "").strip()


# The four score areas as Gemini is asked to name them. The definitions and the "You MUST select exactly ONE" instruction are the project
# owner's rulebook (2026-12-10); the order used to break ties is a design choice, pending expert validation. "context_alignment" is stored
# as "objectives_alignment" (the key of the model head, saved reports and the website's Context Alignment card), see dimension_key.
CATEGORY_RULES = """CATEGORY RULEBOOK for failed_dimension. You MUST select exactly ONE of the four permitted categories for every finding's `failed_dimension` field. Do not invent, rename, combine, or return alternative category keys. If a finding appears to involve multiple categories, select the single category that is most directly and severely affected by the inconsistency. Never leave the field empty or return null.
- "context_alignment": research goals, objectives, purpose or problem statements that do not align with the rest of the manuscript. This includes an objective the other section never addresses, and two sections that belong to different studies.
- "methodology_fit": research methods, tools, participants, procedures or research design that do not match what was originally proposed or promised.
- "numeric_consistency": contradictions or inconsistencies in numerical values, sample sizes, percentages, statistical results or other quantitative data.
- "claim_support": conclusions, interpretations, claims or recommendations that are not adequately supported by the research results or discussion.
Decide by what is actually wrong between the two sections, never by shared keywords, section names or headings. These definitions are the same for every manuscript, with or without a department template. If two seem to fit, take the first of these that is true:
1. Two quantities disagree, or a figure cannot be right: numeric_consistency. A method or claim that only mentions a number is not enough.
2. A conclusion, interpretation, claim or recommendation goes beyond, or is missing from, what the results or discussion show: claim_support.
3. How the study was done (who took part, tools, procedure, design) differs from what was proposed or described elsewhere: methodology_fit.
4. What the study sets out to do (aim, objective, problem, scope, subject) does not match the rest: context_alignment.
A different name for the same thing takes the category of the thing named: a participant, tool or procedure is methodology_fit; the aim or the studied system is context_alignment."""


STRICT_RULES = """STRICT RULES:
0. You are a strict academic auditor. A thesis is never perfectly aligned: always look carefully for at least one Minor issue, such as the same thing named with different terms, a figure or name that differs, or a claim that goes slightly beyond what the other section supports. Every issue you report must still be quoted word for word from the supplied text; never invent one. If you find nothing you can quote, you must justify why this pair is flawless (see link_summary).
1. Do not assume or mention research type.
2. Do not demand specific structural changes or missing chapters.
3. Do not use outside knowledge; use only supplied text and model scores.
4. Only assess whether Section B logically correlates with Section A.
5. Never change model scores; they come from the PyTorch model.
6. Numbers: if a difference in numbers can be explained by legitimate research reasons (for example attrition or dropouts, missing responses, exclusion criteria, or a smaller group analysed than recruited), do NOT flag it as a contradiction. Only flag numeric inconsistencies if they are physically impossible (for example more people analysed than were ever recruited, percentages that cannot add up, or a total smaller than one of its parts).
7. Evidence: every inconsistency and every recommendation MUST carry an exact quote copied word for word from the named section. If you cannot give the exact quote, do not report it.
8. Different subjects: if the two sections are about completely different subjects, so that the second one does not continue, apply or answer what the first one is about (for example one is about coastal erosion and the other about heart surgery), that IS a direct mismatch, not just a low score. Grade it "Critical" with failed_dimension "context_alignment", and quote ONE sentence from each section that shows its subject. In "what" say plainly what each section is about, and in "why" say that the two sections do not belong to the same study. Sections that only cover different parts of the same study (for example methods and results of one topic) are NOT a mismatch, and neither is different wording for the same thing.
9. Vocabulary: if Section A and Section B name the SAME thing with different terms (for example "students" in one and "participants" in the other, or two different names for the same instrument or variable), that IS a "Minor" issue: quote the term as used in each section. Different words for genuinely different things are not an issue. A shortened form, an acronym or the full title of the same name (for example "Resync: An AI-Powered Research Manuscript Correlation System" in one section and "Resync" in the other) is normal writing and is not an issue, and neither are different names for a figure, diagram or table (rule 12).
10. A "Critical" or "Moderate" issue needs a direct contradiction (for example Section A says 50 people and Section B says 100 people), a goal that is never addressed, or a completely missing logical step. A "Minor" issue needs only a real, quotable difference, even when the text flows well: the same thing named with different terms (rule 9), a figure, name or count that differs, a result described more strongly in one section than the other shows (for example "strongly" in one and a weak relationship in the other), or a claim that reaches beyond what the other section supports (for example a conclusion about all students when the other section describes one school).
11. Look hard, but do not stretch: a Critical or Moderate grade needs a direct contradiction or mismatch you can quote, and a Minor grade needs a real, quotable difference. A low model score is never a reason to report a problem, and you must never report one only because the score is low.
12. Relevance of tables, figures and other structured content (every kind of manuscript: research papers and theses, and capstone or system documents with data dictionaries, database tables, interface screens, diagrams, user guides, test cases and comparison matrices). Treat captions, labels, table and figure titles, the sentences that introduce, label or describe a table, figure, diagram, screen or data dictionary, step-by-step instructions and list items as supporting context, not as issues of their own. Never report an issue, and never write a recommendation or a linking sentence, only because such content is incomplete, fragmented, abbreviated, repetitive, formatted differently or poorly extracted from the document. Report it only when it takes part in a real contradiction, factual inconsistency or misinterpretation with the manuscript's argument (for example a table description that gives a different sample size from the Methodology). Skip stylistic, formatting-related or trivial observations: every issue must point to a meaningful change that makes the manuscript more coherent, accurate or complete; if it does not, leave it out."""
PAIR_PROMPT = """You are an objective logic auditor. Analyze Section A and Section B, two sections of the same manuscript.
If the provided Overall Coherence score is below 0.95, determine whether there is a REAL logical inconsistency between them. A low score alone is not an inconsistency.
{rules}
Write every user-facing sentence for an undergraduate student reading their own thesis: plain everyday words, short sentences, no technical or academic jargon. Always refer to the two sections by their real names, {a} and {b}, written like: the "{a}" section. Never write "Section A", "Section B", "A" or "B" in user-facing text, and say plainly what the student should look at or change.
In user-facing text, never mention the model, PyTorch, or how scores are produced. Express any score as a whole-number percentage (e.g. 80%), never a raw decimal.
{view_note}
Section A ({a}), {label_a}: {text_a}
Section B ({b}), {label_b}: {text_b}
Model scores (0 to 1): {scores}
Pair score for the Strong/Fair/Weak assessment (0 to 1): {pair_score}
Culprit sentences in A: {culprits_a}
Culprit sentences in B: {culprits_b}
Return JSON with exactly nine top-level keys: severity (exactly one of "Critical", "Moderate", "Minor", "None"), failed_dimension (exactly one of "context_alignment", "methodology_fit", "numeric_consistency", "claim_support"; "none" only when severity is "None"), coherence_scores (copy model scores), link_summary (a string), comparison (an object with string keys a_says and b_says),
highlighted_inconsistencies (array of objects with section, quote, what, why),
recommendations (array of objects with section, original_sentence, issue, recommended_revision, category),
reference_list (array of objects with section, sentence),
bridges (array of objects with section, placement, sentence).
severity: assign "None" only when you can quote no contradiction, no mismatch and no Minor difference (rule 10). Assign "Critical" or "Moderate" only for a direct contradiction or mismatch, and "Minor" for a real, quotable small difference; every graded issue MUST be quoted in highlighted_inconsistencies. "Critical" means the two sections directly contradict each other (quote both sides). "Moderate" means a specific claim, method, goal, or number in one section is clearly inconsistent with what the other section says or promises. "Minor" means a small but real discrepancy in a specific figure, term, or name between the two sections. The same thing named with different terms in the two sections IS "Minor" (rule 9). A missing transition is not graded: it is handled by bridges (linking sentences to add), so it never changes severity. A low score alone is never an inconsistency. The one exception is rule 8: when the two sections are about completely different subjects, that is a "Critical" mismatch.
""" + CATEGORY_RULES + """
STRICT TRIAGE RULES: If you cannot quote a contradiction, a mismatch or a Minor difference (two sections about completely different subjects ARE a mismatch, see rule 8), you MUST set severity to "None" and deduct nothing: return ["No major inconsistencies found."] for highlighted_inconsistencies and empty arrays for recommendations and reference_list (bridges follow their own rule below). A low score alone is not an issue: sections about different parts of the same study naturally score low. FALSE ALARM OVERRIDE: If the provided score is low, but the text actually aligns logically, you MUST return severity "None", output "No major inconsistencies found." in highlighted_inconsistencies, and set recommendations to []. Do not hallucinate issues just because the score is low. You are the ultimate judge of logic: text that makes sense can still hold a Minor difference (rule 10), so look for one before you pass it.
Do not generate generic advice. Only give a recommendation that directly fixes an exact quote you found, and use that exact quote as its original_sentence. The culprit sentences below are only hints: use one only if it is part of a real issue.
comparison is a quick side-by-side for the student: a_says is what the "{a}" section says about the point where the two sections disagree, and b_says is what the "{b}" section says about that same point. Each is ONE short phrase of at most 15 words, concrete (keep key terms and numbers from the text), with no advice. If one section says nothing about the point, write "does not mention it".
link_summary is the one-line problem: at most 20 words, naming the mismatch between the two sections (for example: the "{a}" section promises X, but the "{b}" section never covers X). If you set severity to "None", link_summary MUST justify why this pair is flawless: name the specific aims, terms and figures that match in both sections (at most 25 words); "they connect well" alone is not enough. No advice or rewrite in link_summary.
For each recommendation, issue is the most important field: in one short sentence, name the specific inconsistency or missing link that this sentence creates between the two sections. Say what the sentence claims and what the other section says or lacks (for example: Section A promises X, but Section B only covers Y), quoting or closely paraphrasing both sides from the supplied text. Never describe the rewrite in issue, and never use vague wording such as "could be clearer" or "does not flow".
Keep issue to ONE sentence of at most 20 words. recommended_revision must be ONE sentence of similar length to the original sentence (at most 40 words) that changes only what is needed to repair the issue; do not add new claims or extra clauses.
recommended_revision then only repairs that issue. Recommendations that merely rephrase a sentence without a named issue are not allowed.
For each recommendation, category is the same key you gave as failed_dimension.
Use exactly {a} or {b} as each section value. Quotes and original sentences must be copied verbatim from the named section.
Recommend only revisions justified by the supplied text.
Give one recommendation for each exact quote in highlighted_inconsistencies that you can fix, and do not combine passages.
bridges are NEW linking sentences the student can ADD, the fastest way to connect two sections. Return exactly TWO bridges when severity is not "None", and ALSO when the sections are neighbors and the model's overall score is below 0.65 even though severity is "None" (a missing transition is not an inconsistency, so it carries no penalty). Otherwise return an empty array. The two bridges are one on each side: first section is exactly {a} with placement "end" (added after its last sentence), then section is exactly {b} with placement "start" (added before its first sentence). Each sentence is ONE plain sentence of at most 30 words written as natural thesis prose that states the concrete content link between the two sections: name the specific things in one section that the other section depends on, builds on, or applies (for example: the tables defined here store the data entered through the screens for batches and listings). NEVER mention section names or write meta phrases such as "this section", "the next section", "the previous section", "as discussed above", or "building on". Use only topics, terms, and numbers that appear in the supplied text; never invent facts, results, or numbers, and never copy an existing sentence. The student may already have added linking sentences from an earlier suggestion: if the text already ends or starts with a sentence that links the two sections, do NOT repeat or reword it; write a NEW sentence that links a different idea from each section. {bridges_note}
A recommended revision must preserve the original sentence's meaning and repair only the inconsistency you quoted; never adopt the other section's topic."""
FAR_VIEW_NOTE = "These two sections are NOT neighbors in the manuscript. You see each one in full (a very long section has part of its middle left out). Judge whether they are consistent with each other, and whether the later section carries through the goals, methods, and claims the earlier one sets up (for example: whether the methodology, results, and conclusions match the stated objectives)."
BATCH_MAX_OUTPUT_TOKENS = 32768   # room for the answers of a whole batch


def _batch_words(text):
    """The single-pair rules name sections {a} and {b}; in a batch each pair has its own names, given at its top."""
    return (text.replace('"{a}"', '"<first section name>"').replace('"{b}"', '"<second section name>"')
            .replace("{a}", "<first section name>").replace("{b}", "<second section name>"))


_RULES_AT = PAIR_PROMPT.index("Return JSON with exactly nine top-level keys")
_STYLE_AT = PAIR_PROMPT.index("Write every user-facing")
# One request for several pairs: the same rules as a single pair, with an answer per pair keyed by its number.
BATCH_PROMPT = (
    "You are an objective logic auditor. Below are {count} numbered pairs of sections from the same manuscript. For EACH pair, "
    "analyze its two sections and decide, independently of the other pairs, whether there is a REAL logical inconsistency between "
    "them. A low score alone is not an inconsistency. The pairs were grouped only to save time; they do not affect each other.\n"
    "{rules}\n"
    + _batch_words(PAIR_PROMPT[_STYLE_AT:PAIR_PROMPT.index("{view_note}")])
    + "Where the rules below name a section, use the real names given at the top of the pair you are answering; the first section "
      "is Section A and the second is Section B.\n{pairs}\n"
    + _batch_words(PAIR_PROMPT[_RULES_AT:])
    .replace("Return JSON with exactly nine top-level keys:",
             "Return JSON with ONE top-level key, pairs: an array with one object per pair, in the same order. Each object has "
             "exactly ten keys: pair_id (the pair's number, copied exactly), ")
    .replace("{bridges_note}", "A pair whose block says its sections are not neighbors must have an empty bridges array.")
)
BRIDGE_BATCH_PROMPT = """You help a student connect neighboring sections of their thesis. Below are numbered pairs. For each pair you see the END of the first section and the START of the second section.
{pairs}
For EACH pair write exactly TWO new sentences the student can ADD: first one for the end of the first section, then one for the start of the second section. Each is ONE plain sentence of at most 30 words, written as natural thesis prose that states a concrete link between the two sections: name the specific things in one section that the other depends on, builds on, or applies. NEVER mention section names or write meta phrases such as "this section", "the next section", "the previous section", "as discussed above", or "building on". Use only topics, terms, and numbers that appear in the supplied text; never invent facts, results, or numbers, and never copy an existing sentence. The student may already have added linking sentences from an earlier suggestion: if the text already ends or starts with a sentence that links the two sections, do NOT repeat or reword it; write a NEW sentence that links a different idea from each section.
Return JSON with one key, pairs: an array with one object per pair, in the same order, each with pair_id (the pair's number, copied exactly) and bridges (an array of exactly two strings)."""
SUMMARY_PROMPT = """Summarize how consistent these pairs of manuscript sections are in one concise paragraph.
{rules}
Never mention the model, PyTorch, or how scores are produced. Express any score as a whole-number percentage (e.g. 80%), never a raw decimal.
Use only these scored pairs and verified findings: {data}
Return JSON with one string key, summary. Do not invent evidence or alter scores."""


def coherence_scores(scores):
    return {"overall": scores["overall_coherence"], "objectives": scores["objectives_alignment"],
            "methodology": scores["methodology_fit"], "numeric": scores["numeric_consistency"],
            "claims": scores["claim_support"]}


FLOW_SUGGESTION_BELOW = 0.65  # neighbors rated below this get linking-sentence suggestions even when the AI finds no contradiction
EXPLAIN_ATTEMPTS = 3
EXPLAIN_RETRY_PAUSE = 1.5
META_PHRASE = re.compile(r"\b(this section|the next section|the previous section|the following section|as discussed above|building on)\b", re.I)
SEVERITIES = ("Critical", "Moderate", "Minor", "None")
DIMENSION_KEYS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")
CATEGORY_SCORES = {"objectives": "objectives_alignment", "methodology": "methodology_fit",
                   "claims": "claim_support", "numeric": "numeric_consistency"}
CATEGORY_ALIASES = {"claim": "claims", "claim_support": "claims", "numbers": "numeric",
                    "numeric_consistency": "numeric", "objectives_alignment": "objectives", "context_alignment": "objectives",
                    "methodology_fit": "methodology"}
SHORT_CATEGORY = {dimension: category for category, dimension in CATEGORY_SCORES.items()}
# Every spelling of one area that is accepted for its stored key: the four rulebook keys, the stored keys and the names on the cards.
# Anything else (empty, null, two areas at once, a made-up name) is not an area.
DIMENSION_ALIASES = {alias: key for key, aliases in {
    "objectives_alignment": ("context_alignment", "objectives_alignment", "objectives"),
    "methodology_fit": ("methodology_fit", "operational_alignment", "methodology"),
    "numeric_consistency": ("numeric_consistency", "evidence_consistency", "numeric", "numbers"),
    "claim_support": ("claim_support", "logical_support", "claims", "claim")}.items() for alias in aliases}
_FIGURE = re.compile(r"\d|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
                     r"|hundred|thousand|million|percent|percentage|half|quarter|dozen)\b", re.I)
CATEGORY_PROMPT = """A reviewer found this problem between two sections of one manuscript. Name the one category it belongs to.
""" + CATEGORY_RULES + """
THE PROBLEM: {problem}
Return JSON with one string key, failed_dimension."""


def dimension_key(value):
    """The stored key of the area `value` names, or None when it names no single area."""
    if not isinstance(value, str):
        return None
    return DIMENSION_ALIASES.get(re.sub(r"[\s\-]+", "_", value.strip().lower()))


# An answer that fills the findings list with "None" or "No issue present." found nothing: it is neither a finding nor an
# unverified one (it used to be counted as a "possible problem the AI could not quote").
NO_ISSUE = re.compile(r"(?i)^(?:n/?a|none|nil|no(?:thing)?\b(?:\s+(?:major|real|significant|clear))?(?:\s+(?:issues?|inconsistenc\w*|problems?|contradictions?|mismatch\w*))?(?:\s+(?:is\s+)?(?:found|present|detected|identified))?)\W*$")


def _pair_id(value):
    """The pair number in an answer's pair_id. The AI often copies the block label ("PAIR 14") instead of the bare number ("14"),
    which used to match no pair at all, so a batch answer was silently lost."""
    digits = re.search(r"\d+", str(value or ""))
    return digits.group() if digits else str(value)


def _squash(text):
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", (text or "").lower())).strip()


def already_there(sentence, text, placement):
    """True when the student's section already holds this sentence, or one nearly the same, where it would be added.

    The AI is told never to repeat an existing sentence, but it does when a student has just added its earlier suggestion,
    so the check is made here: a suggestion that is already in the paper is never shown."""
    wanted = _squash(sentence)
    if not wanted:
        return True
    if wanted in _squash(text):
        return True
    edge = [piece for piece in re.split(r"(?<=[.!?])\s+|\n+", (text or "").strip()) if piece.strip()]
    edge = edge[:4] if placement == "start" else edge[-4:]
    return any(difflib.SequenceMatcher(None, wanted, _squash(piece)).ratio() >= 0.85 for piece in edge)


CLOSE_QUOTE = 0.85   # how alike a quote must be to a sentence of the section to stand for it


def closest_sentence(quote, text):
    """The section's own sentence that the AI quoted with small slips (a changed word, dropped punctuation), or None.

    A finding whose quote is not word for word in the paper used to be dropped. A quote at least CLOSE_QUOTE alike to one real
    sentence (or wholly inside it, when it is at least 8 words) now stands, shown with the paper's exact words, so the evidence is
    still the student's own text (2026-11-30)."""
    wanted = _squash(quote)
    if len(wanted.split()) < 5 or not text:
        return None
    best, best_ratio = None, 0.0
    for line in text.splitlines():
        for piece in re.split(r"(?<=[.!?])\s+", line):
            piece = piece.strip()
            have = _squash(piece)
            if not have:
                continue
            if len(wanted.split()) >= 8 and wanted in have:
                return piece
            ratio = difflib.SequenceMatcher(None, wanted, have).ratio()
            if ratio > best_ratio:
                best, best_ratio = piece, ratio
    return best if best_ratio >= CLOSE_QUOTE else None


def recommendation_category(value, scores):
    category = value.strip().lower() if isinstance(value, str) else ""
    category = CATEGORY_ALIASES.get(category, category)
    if category in CATEGORY_SCORES:
        return category
    applicable = (key for key in CATEGORY_SCORES if key != "numeric" or scores.get("numeric_applicable"))
    return min(applicable, key=lambda key: scores[CATEGORY_SCORES[key]])


def choose_area(raw, severity, issues, recommendations, scores):
    """(stored key, where it came from) for a graded answer; ("none", None) for a clean one. "ai" is the area the review named for the
    problem; anything else means it named no usable one and the caller should not present the key as the review's own."""
    if severity == "None":
        return "none", None
    # Evidence Consistency can be charged only when there are figures to compare: the sections have them, or the quoted lines do.
    quoted_figures = any(_FIGURE.search(item.get("quote") or item.get("original_sentence") or "") for item in issues + recommendations)
    usable = [key for key in DIMENSION_KEYS if key != "numeric_consistency" or scores.get("numeric_applicable") or quoted_figures]
    named = dimension_key(raw.get("failed_dimension"))
    if named in usable:
        return named, "ai"
    offered = [dimension_key(item.get("category")) for item in raw.get("recommendations") or [] if isinstance(item, dict)]
    from_advice = next((key for key in offered if key in usable), None)
    if from_advice:
        return from_advice, "ai_recommendation"
    return min(usable, key=lambda key: scores[key]), "model_fallback"


def normalize_explanation(raw, scores, role_a, text_a, role_b, text_b, adjacent=True):
    raw = raw if isinstance(raw, dict) else {}
    source = {role_a: text_a, role_b: text_b}
    aliases = {"Section A": role_a, "Section B": role_b,
               f"Section A ({role_a})": role_a, f"Section B ({role_b})": role_b}

    def friendly(value):
        """Plain text with any 'Section A/B' wording swapped for the real section names."""
        text = plain_text(value)
        for label, name in (("Section A", role_a), ("Section B", role_b)):
            text = text.replace(f"{label} ({name})", label)
            text = re.sub(rf"\b{label}\b", f'the "{name}" section', text, flags=re.I)
        return re.sub(r'^the "', 'The "', text)

    def section_name(value):
        if not isinstance(value, str):
            return None
        return value if value in source else aliases.get(value)

    def verified(section, quote):
        if not isinstance(section, str) or section not in source or not isinstance(quote, str) or not quote.strip():
            return None
        cleaned = plain_text(quote)
        _, ok = gemini.verify_quote(cleaned, source[section])
        if not ok:
            return closest_sentence(cleaned, source[section])
        pattern = re.sub(r"(?:\\ )+", lambda _: r"\s+", re.escape(cleaned))
        pattern = pattern.replace("'", "['‘’]").replace('"', '["“”]')
        match = re.search(pattern, source[section], flags=re.I)
        return match.group() if match else closest_sentence(cleaned, source[section])

    issues, unverified, rejected = [], [], []
    from services import scoring_profiles
    keep_rejected = scoring_profiles.enabled("proof_v1")   # candidate profile, OFF by default: keep the quotes the check refused
    for item in raw.get("highlighted_inconsistencies", []) if isinstance(raw.get("highlighted_inconsistencies"), list) else []:
        if isinstance(item, dict):
            section = section_name(item.get("section"))
            if (section and not NO_ISSUE.match(str(item.get("what") or "").strip())
                    and all(isinstance(item.get(k), str) and item[k].strip() for k in ("what", "why"))):
                quote = verified(section, item.get("quote"))
                if quote:   # strict traceability: a finding whose exact words are not in the manuscript is never scored
                    issues.append({"section": section, "quote": quote,
                                   "what": friendly(item["what"]), "why": friendly(item["why"])})
                else:       # ...but it is remembered as unverified, so a real problem is not lost because one answer slipped
                    unverified.append({"section": section, "what": friendly(item["what"]), "why": friendly(item["why"])})
                    if keep_rejected:
                        rejected.append({"section": section, "quote": item.get("quote"), "kind": "finding",
                                         "what": friendly(item["what"]), "reason": "These words are not in the section."})
                        unverified[-1]["quote"] = item.get("quote")
    recommendations = []
    for item in raw.get("recommendations", []) if isinstance(raw.get("recommendations"), list) else []:
        if not isinstance(item, dict):
            continue
        section = section_name(item.get("section"))
        revision = item.get("recommended_revision")
        original = verified(section, item.get("original_sentence"))
        # shortcut: multiline quotes often join table cells, revisit with sentence spans if wrapped prose is lost.
        if (section and original and "\n" not in original and isinstance(revision, str) and revision.strip()
                and revision != "No major inconsistencies found."
                and " ".join(plain_text(revision).split()) != " ".join(original.split())):  # a "revision" that changes nothing is noise
            recommendations.append({"section": section,
                                    "original_sentence": original,
                                    "recommended_revision": friendly(revision),
                                    "issue": friendly(item["issue"]) if isinstance(item.get("issue"), str) else "",
                                    "category": recommendation_category(item.get("category"), scores)})
    references = []
    for item in raw.get("reference_list", []) if isinstance(raw.get("reference_list"), list) else []:
        if isinstance(item, dict):
            section = section_name(item.get("section"))
            quote = verified(section, item.get("sentence"))
            if quote:
                references.append({"section": section, "sentence": quote})
            elif keep_rejected and section and item.get("sentence"):
                rejected.append({"section": section, "quote": item.get("sentence"), "kind": "other side", "what": "",
                                 "reason": "These words are not in the section."})
    bridges = []
    for item in raw.get("bridges", []) if isinstance(raw.get("bridges"), list) else []:
        if not isinstance(item, dict):
            continue
        section, sentence = section_name(item.get("section")), item.get("sentence")
        if (section and item.get("placement") in ("start", "end") and isinstance(sentence, str) and sentence.strip()
                and not META_PHRASE.search(sentence) and not already_there(sentence, source.get(section), item["placement"])):
            bridges.append({"section": section, "placement": item["placement"], "sentence": friendly(sentence)})
    severity = raw.get("severity").strip().capitalize() if isinstance(raw.get("severity"), str) else None
    quoted = bool(issues) or bool(recommendations)   # verified lines from the paper
    if severity not in SEVERITIES:  # no valid label: a quoted issue or recommendation means a real problem was found
        severity = "Moderate" if quoted else "None"
    if severity != "None" and not quoted:  # strict rule: no issue without a quotable contradiction
        severity = "None"
    if severity == "None":  # triage: no real inconsistency means no findings, no advice and no penalty
        issues, recommendations, references = [], [], []
        # a loosely linked pair is still worth a linking sentence: a soft suggestion, never a penalty
        if (scores.get("overall_coherence") or 0) >= FLOW_SUGGESTION_BELOW:
            bridges = []
    bridges = bridges[:2] if adjacent else []   # a linking sentence only makes sense between neighboring sections
    # The area is the one the AI named for the problem it quoted (2026-11-30). An answer that names no usable area is not moved to
    # another card in silence: it is logged, and the review asks again (_settle_category) before the model's weakest area stands.
    failed, area_source = choose_area(raw, severity, issues, recommendations, scores)
    if failed != "none":
        if area_source != "ai":
            logger.warning("v7 %s -> %s: the AI named no usable area (%r); %s (%s)", role_a, role_b,
                           raw.get("failed_dimension"), failed, area_source)
        for item in recommendations:   # the card a finding is coloured as is the card that loses the points
            item["category"] = SHORT_CATEGORY[failed]
    summary = raw.get("link_summary")
    comparison = raw.get("comparison") if isinstance(raw.get("comparison"), dict) else {}
    return {"severity": severity, "failed_dimension": failed, "coherence_scores": coherence_scores(scores), "link_summary": friendly(summary) if isinstance(summary, str) else "",
            "comparison": {key: friendly(comparison[key]) if isinstance(comparison.get(key), str) else ""
                           for key in ("a_says", "b_says")},
            "highlighted_inconsistencies": issues,
            "recommendations": recommendations, "reference_list": references, "bridges": bridges,
            "unverified": unverified[:5] if severity == "None" else [], **({"rejected_quotes": rejected[:10]} if rejected else {})}


async def _settle_category(result, raw, scores):
    """Asks once for the area of a problem whose review named no usable one. The model's weakest area stands only if this fails too."""
    if choose_area(raw, result["severity"], result["highlighted_inconsistencies"], result["recommendations"], scores)[1] != "model_fallback":
        return result
    problem = "; ".join(f'the "{item["section"]}" section says "{item["quote"]}" ({item["why"]})' for item in result["highlighted_inconsistencies"])
    problem = problem or "; ".join(f'the "{item["section"]}" section says "{item["original_sentence"]}" ({item["issue"]})'
                                   for item in result["recommendations"])
    try:
        answered = await _generate(CATEGORY_PROMPT.replace("{problem}", problem))
        named = dimension_key(answered.get("failed_dimension")) if isinstance(answered, dict) else None
    except Exception:
        logger.warning("v7 the area could not be asked for again", exc_info=True)
        return result
    if named and (named != "numeric_consistency" or _FIGURE.search(problem)):
        result["failed_dimension"] = named
        for item in result["recommendations"]:
            item["category"] = SHORT_CATEGORY[named]
    return result


async def _generate(prompt, max_tokens=None):
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
               "generationConfig": {"temperature": 0, "seed": 7, "responseMimeType": "application/json",
                                    **({"maxOutputTokens": max_tokens} if max_tokens else {})}}
    response = await gemini.post_gemini_with_retry(payload)
    response.raise_for_status()
    return json.loads(response.json()["candidates"][0]["content"]["parts"][0]["text"])


# The paper's general objective (services/objectives.py), set once per scan. Every pair review is told what it is, so a section that
# drifts from the aim or contradicts it is reported, whichever sections are compared and whatever the paper calls its objectives.
PAPER_OBJECTIVE = contextvars.ContextVar("paper_objective", default=None)


def _objective_note():
    found = PAPER_OBJECTIVE.get()
    if not found or not found.get("sentence"):
        return ""
    return (f" The paper's general objective, as stated in its \"{found['section']}\" section, is: \"{found['sentence'][:600]}\". "
            "If either section states a different aim, reports on something the objective does not cover, or leaves the objective "
            "unanswered where it should answer it (results, discussion, conclusion, abstract), report it with a quote.")


# {section name: role} of the paper being scanned, set once per scan. Only profile applicability_v1 uses it (OFF by default): each pair
# review is then told what relates its two sections and which parts apply to them (services/applicability.py).
SECTION_ROLES = contextvars.ContextVar("section_roles", default=None)
PART_QUESTION = {"objectives_alignment": '"context_alignment" (does the one section stay with the aim the other states?)',
                 "methodology_fit": '"methodology_fit" (was the work done, and reported, as proposed or described?)',
                 "numeric_consistency": '"numeric_consistency" (do the figures about the same thing agree?)',
                 "claim_support": '"claim_support" (are the claims supported by what they rest on?)'}


# Which one area a conflict belongs to (profile proof_v1). The order is Resync's own rule, pending expert validation.
CATEGORY_TEST = (
    " Give each conflict one category only, asking in this order and stopping at the first yes: (1) do both sentences give a "
    'figure or fact about the same thing, and do they differ? "numeric_consistency"; (2) does one say how the study was done and '
    'the other what it set out to do or what came out of it? "methodology_fit"; (3) does one claim, conclude or recommend '
    'something that the other has to show? "claim_support"; (4) does one state a problem or aim that the other should answer? '
    '"context_alignment". If none, do not report it.')


# Which section a recommendation changes (profile proof_v1): the research problem is what the other parts answer to.
ADVICE_SIDE = (
    " If the conclusion, results or literature review is about a different study, or does not answer the research problem or "
    "objectives, write the recommendation for THAT section and tell the student to fix it. Never advise rewriting the research "
    "problem or the objectives to match it.")


def _focus_note(role_a, role_b, numbers):
    from services import evidence, scoring_profiles
    rule = evidence.REVIEW_NOTE if scoring_profiles.enabled("evidence_v1") else ""   # candidate profile, OFF by default
    if scoring_profiles.enabled("coverage_v1"):
        rule += (" Compare by meaning: the same thing may be named differently, and shared words do not make two things the same. For "
                 "a figure, work out which people, phase, measure and denominator it describes before comparing it.")
    if scoring_profiles.enabled("proof_v1"):
        rule += (" For every inconsistency, reference_list must hold the exact sentence of the OTHER section that it conflicts "
                 "with; a finding without both sentences costs no points." + CATEGORY_TEST + ADVICE_SIDE)
    roles = SECTION_ROLES.get()
    if not roles or not scoring_profiles.enabled("applicability_v1"):
        return rule
    from services import applicability
    kinds = roles.get(role_a), roles.get(role_b)
    cells = applicability.cells_for(*kinds)["cells"]
    parts = [part for part in PART_QUESTION if cells[part]["counts"] and (part != "numeric_consistency" or numbers)]
    if not parts:
        return " Report a contradiction you can quote from both sections." + rule
    if scoring_profiles.enabled("understanding_v1"):
        for part in parts:
            first, second = applicability.expected(part, *kinds)
            rule += f' For "{part}", take from the first section {first}, and from the second {second}, before judging.'
    return (f" The first section is the {kinds[0] or 'unrecognised'} part and the second is the {kinds[1] or 'unrecognised'} part. For this "
            f"relationship, look in particular at: {'; '.join(PART_QUESTION[part] for part in parts)}. A problem of another category "
            "that the quotes show is still reported, under the category it belongs to.") + rule


def _pair_view(role_a, text_a, role_b, text_b, adjacent, numbers=False):
    """What Gemini is shown of one pair: both sections whole (a very long one keeps its start, middle and end, gemini.section_view),
    so an inconsistency in the middle of a section is seen too. Neighbours are still judged on how A ends and B begins."""
    view = _section_pair_view(role_a, text_a, role_b, text_b, adjacent)
    view["view_note"] += _objective_note() + _focus_note(role_a, role_b, numbers)
    return view


def _section_pair_view(role_a, text_a, role_b, text_b, adjacent):
    if adjacent:
        return {"view_note": ("You see both sections in full (a very long section has part of its middle left out). They connect where "
                              "Section A ends and Section B begins: judge whether Section B follows from how Section A ends, and report any "
                              "inconsistency you can quote from anywhere in either section."),
                "label_a": "the whole section", "label_b": "the whole section", "bridges_note": "",
                "text_a": gemini.section_view(text_a), "text_b": gemini.section_view(text_b)}
    return {"view_note": FAR_VIEW_NOTE,
            "label_a": "the whole section", "label_b": "the whole section",
            "bridges_note": "These two sections are not neighbors, so bridges MUST be an empty array.",
            "text_a": gemini.section_view(text_a), "text_b": gemini.section_view(text_b)}


def valid_cached_explanation(value, names):
    """Only reuse pair verdicts that the report can safely consume."""
    if not isinstance(value, dict) or value.get("severity") not in SEVERITIES:
        return False
    if value.get("failed_dimension") not in (*DIMENSION_KEYS, "none") or not isinstance(value.get("link_summary"), str):
        return False
    if not isinstance(value.get("coherence_scores"), dict) or not isinstance(value.get("comparison"), dict):
        return False
    if not all(isinstance(value["comparison"].get(k), str) for k in ("a_says", "b_says")):
        return False
    fields = {"recommendations": ("section", "original_sentence", "issue", "recommended_revision"),
              "highlighted_inconsistencies": ("section", "what", "why"),
              "reference_list": ("section", "sentence"), "bridges": ("section", "sentence")}
    for key, required in fields.items():
        items = value.get(key)
        if not isinstance(items, list):
            return False
        for item in items:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in required):
                return False
            if item["section"] not in names:
                return False
            if key == "highlighted_inconsistencies" and ("quote" not in item or not isinstance(item["quote"], (str, type(None)))):
                return False
            if key == "recommendations" and (item.get("kind", "edit") not in ("edit", "add")
                    or item.get("placement") not in (None, "start", "end")
                    or item.get("category") not in (None, "objectives", "methodology", "claims", "numeric")):
                return False
            if key == "bridges" and item.get("placement") not in ("start", "end"):
                return False
    return True


def pair_cache_key(role_a, text_a, role_b, text_b, scores, adjacent):
    """The fingerprint of everything the AI is shown for a pair: same text and ratings, same key, so the same saved verdict."""
    view = _pair_view(role_a, text_a, role_b, text_b, adjacent)
    ratings = {key: round(value, 4) if isinstance(value, (int, float)) else value for key, value in coherence_scores(scores).items()}
    focus = _focus_note(role_a, role_b, bool(scores.get("numeric_applicable")))   # part of the key only when the AI is shown it
    return VerdictCache.fingerprint(role_a, role_b, bool(adjacent), view["text_a"], view["text_b"], ratings,
                                    bool(scores.get("numeric_applicable")), *([focus] if focus else []))


def _finish_explanation(result, role_a, text_a, role_b, text_b):
    """Keeps only recommendations whose sentence really is in the section they name, one per sentence."""
    sources = {role_a: text_a, role_b: text_b}
    unique = {}
    for item in result["recommendations"]:
        if item["original_sentence"] in sources[item["section"]]:
            unique.setdefault((item["section"], item["original_sentence"]), item)
    result["recommendations"] = list(unique.values())
    return result


async def explain_pair(role_a, text_a, role_b, text_b, scores, culprits_a, culprits_b, adjacent=True):
    view = _pair_view(role_a, text_a, role_b, text_b, adjacent, bool(scores.get("numeric_applicable")))
    prompt = PAIR_PROMPT.format(rules=STRICT_RULES, a=role_a, b=role_b, **view,
                                scores=json.dumps(coherence_scores(scores)),
                                pair_score=scores.get("pair_score", scores["overall_coherence"]),
                                culprits_a=json.dumps(culprits_a), culprits_b=json.dumps(culprits_b))
    result = None
    for attempt in range(1, EXPLAIN_ATTEMPTS + 1):  # Gemini often returns a transient 429/503 under load
        try:
            raw = await _generate(prompt)
            if not isinstance(raw, dict):   # an answer that is not an object says nothing: it must not read as "reviewed, no issue"
                raise ValueError("the answer is not a JSON object")
            result = await _settle_category(normalize_explanation(raw, scores, role_a, text_a, role_b, text_b, adjacent), raw, scores)
            break
        except gemini.GeminiQuotaExhausted:
            logger.warning("v7 Gemini quota exhausted; %s -> %s left unreviewed", role_a, role_b)
            break  # no point retrying until the quota resets
        except Exception:
            logger.exception("v7 Gemini pair explanation failed for %s -> %s (attempt %s of %s)", role_a, role_b, attempt, EXPLAIN_ATTEMPTS)
            if attempt < EXPLAIN_ATTEMPTS:
                await asyncio.sleep(EXPLAIN_RETRY_PAUSE * attempt)
    if result is None:
        result = normalize_explanation({}, scores, role_a, text_a, role_b, text_b)
        result["severity"] = None  # unknown, so the pair is neither cleared nor penalized
        result["failed_dimension"] = None
    return _finish_explanation(result, role_a, text_a, role_b, text_b)


def _pair_block(item):
    """One numbered pair inside a batch prompt."""
    view = _pair_view(item["role_a"], item["text_a"], item["role_b"], item["text_b"], item["adjacent"],
                      bool(item["scores"].get("numeric_applicable")))
    scores = item["scores"]
    return (f"=== PAIR {item['id']} ===\n"
            f"First section name: {item['role_a']}\nSecond section name: {item['role_b']}\n"
            f"{view['view_note']}\n"
            f"First section ({item['role_a']}), {view['label_a']}: {view['text_a']}\n"
            f"Second section ({item['role_b']}), {view['label_b']}: {view['text_b']}\n"
            f"Model scores (0 to 1): {json.dumps(coherence_scores(scores))}\n"
            f"Pair score for the Strong/Fair/Weak assessment (0 to 1): {scores.get('pair_score', scores['overall_coherence'])}\n"
            f"Culprit sentences in the first section: {json.dumps(item['culprits_a'])}\n"
            f"Culprit sentences in the second section: {json.dumps(item['culprits_b'])}\n"
            + (f"{view['bridges_note']}\n" if view["bridges_note"] else ""))


async def explain_batch(items):
    """One Gemini call for several pairs at once. Returns {pair id: explanation} for every pair the answer covers; pairs
    it leaves out (or everything, if the call fails) are for the caller to review on their own.

    Each item: id, role_a, text_a, role_b, text_b, scores, culprits_a, culprits_b, adjacent."""
    if not items:
        return {}
    from services.evidence import neutral
    prompt = BATCH_PROMPT.replace("{count}", str(len(items))).replace("{rules}", STRICT_RULES) \
        .replace("{pairs}", "\n".join(_pair_block(item) for item in items))
    prompt = neutral(prompt)
    by_id = {str(item["id"]): item for item in items}
    for attempt in range(1, EXPLAIN_ATTEMPTS + 1):
        try:
            raw = await _generate(prompt, max_tokens=BATCH_MAX_OUTPUT_TOKENS)
            answered = raw.get("pairs") if isinstance(raw, dict) else None
            if not isinstance(answered, list):
                raise ValueError("the answer has no pairs array")
            found = {}
            for entry in answered:
                item = by_id.get(_pair_id(entry.get("pair_id"))) if isinstance(entry, dict) else None
                if item is None or item["id"] in found:
                    continue
                try:
                    explanation = normalize_explanation(entry, item["scores"], item["role_a"], item["text_a"], item["role_b"], item["text_b"], item["adjacent"])
                    explanation = await _settle_category(explanation, entry, item["scores"])
                    found[item["id"]] = _finish_explanation(explanation, item["role_a"], item["text_a"], item["role_b"], item["text_b"])
                except Exception:
                    logger.exception("v7 batch answer for pair %s could not be read", item["id"])
            if found:
                return found
            raise ValueError("the answer covers none of the pairs")
        except gemini.GeminiQuotaExhausted:
            logger.warning("v7 Gemini quota exhausted; a batch of %s pairs is left for single reviews", len(items))
            return {}
        except Exception:
            logger.exception("v7 Gemini batch of %s pairs failed (attempt %s of %s)", len(items), attempt, EXPLAIN_ATTEMPTS)
            if attempt < EXPLAIN_ATTEMPTS:
                await asyncio.sleep(EXPLAIN_RETRY_PAUSE * attempt)
    return {}


async def suggest_bridges_batch(items):
    """Linking sentences (end of A, start of B) for neighbors the main review wrote none for, in ONE call.
    Returns {pair id: two bridges}; pairs Gemini cannot do are left out. Each item: id, role_a, text_a, role_b, text_b."""
    if not items:
        return {}
    blocks = "\n".join(f'=== PAIR {item["id"]} ===\nFirst section name: {item["role_a"]}\nSecond section name: {item["role_b"]}\n'
                       f'The end of "{item["role_a"]}": {gemini.truncate_tail(item["text_a"])}\n'
                       f'The start of "{item["role_b"]}": {gemini.truncate_text(item["text_b"], 3500)}\n' for item in items)
    prompt = BRIDGE_BATCH_PROMPT.replace("{pairs}", blocks)
    by_id = {str(item["id"]): item for item in items}
    for attempt in range(1, EXPLAIN_ATTEMPTS + 1):
        try:
            raw = await _generate(prompt, max_tokens=BATCH_MAX_OUTPUT_TOKENS)
            answered = raw.get("pairs") if isinstance(raw, dict) else None
            found = {}
            for entry in answered if isinstance(answered, list) else []:
                item = by_id.get(_pair_id(entry.get("pair_id"))) if isinstance(entry, dict) else None
                sentences = entry.get("bridges") if item is not None else None
                if item is None or not isinstance(sentences, list):
                    continue
                sentences = [" ".join(s.split()) for s in sentences if isinstance(s, str) and s.strip()]
                if (len(sentences) == 2 and not any(META_PHRASE.search(s) or len(s.split()) > 45 for s in sentences)
                        and not already_there(sentences[0], item["text_a"], "end") and not already_there(sentences[1], item["text_b"], "start")):
                    found[item["id"]] = [{"section": item["role_a"], "placement": "end", "sentence": sentences[0]},
                                         {"section": item["role_b"], "placement": "start", "sentence": sentences[1]}]
            if found:
                return found
        except gemini.GeminiQuotaExhausted:
            return {}
        except Exception:
            logger.exception("v7 Gemini bridge batch of %s pairs failed (attempt %s of %s)", len(items), attempt, EXPLAIN_ATTEMPTS)
        if attempt < EXPLAIN_ATTEMPTS:
            await asyncio.sleep(EXPLAIN_RETRY_PAUSE * attempt)
    return {}


SUBJECT_BATCH_PROMPT = """You check whether sections of one thesis are about the same study. Below are numbered pairs of sections, each with the start of both sections.
{pairs}
For EACH pair decide ONLY this: are the two sections about the same subject, so that the second belongs in the same study as the first (a methods section and a results section of the same topic ARE the same subject)? Answer false only when they are about completely different subjects (for example coastal erosion and heart surgery). Do not judge writing quality, missing transitions or detail.
When the answer is false, also give subject_a and subject_b (each at most 10 words, plain words, what that section is about), and quote_a and quote_b: ONE sentence copied word for word from the first and from the second section that shows its subject.
Return JSON with one key, pairs: an array with one object per pair, in the same order, each with pair_id (the pair's number, copied exactly), same_subject (true or false), and when false subject_a, subject_b, quote_a, quote_b."""


# The second, stricter look at pairs the first answer called different studies (see v7_scan.apply_subject_check).
SUBJECT_CONFIRM_PROMPT = SUBJECT_BATCH_PROMPT.replace(
    "Answer false only when they are about completely different subjects (for example coastal erosion and heart surgery).",
    "A first review said these may be about different studies; check it carefully. Sections of ONE study often cover different aspects "
    "of it: background, theory, earlier studies, methods, limitations or recommendations, and they can use very different words. That is "
    "still the same study. Answer false only when the two sections could not possibly be parts of one paper (for example coastal erosion "
    "and heart surgery).")


def _squashed(value):
    return " ".join((value or "").split())


async def check_subjects_batch(items, answered=None, confirm=False):
    """In ONE call, finds the pairs whose two sections are about completely different subjects. Each item: id, role_a, text_a, role_b, text_b.
    Returns {pair id: {subject_a, subject_b, quote_a, quote_b}} for pairs answered false whose quotes really are in the text.
    `answered`, when given, receives the ids the AI really answered (same subject or not), so a failed call is not read as "same".
    `confirm` asks the stricter second question (SUBJECT_CONFIRM_PROMPT), remembered apart from the first."""
    answered = set() if answered is None else answered
    if not items:
        return {}
    # Each pair's answer is remembered, so scanning the same paper again gives the same result.
    keys = {item["id"]: VerdictCache.fingerprint("subject-check-confirm" if confirm else "subject-check", item["role_a"], gemini.truncate_text(item["text_a"], 2500),
                                                 item["role_b"], gemini.truncate_text(item["text_b"], 2500)) for item in items}
    saved = await VerdictCache.get_many(keys.values())
    known = {item["id"]: saved[keys[item["id"]]]["different"] for item in items
             if "different" in saved.get(keys[item["id"]], {})}
    answered.update(known)
    items = [item for item in items if item["id"] not in known]
    if not items:
        return {key: value for key, value in known.items() if value}
    blocks = "\n".join(f'=== PAIR {item["id"]} ===\nFirst section: "{item["role_a"]}": {gemini.truncate_text(item["text_a"], 2500)}\n'
                       f'Second section: "{item["role_b"]}": {gemini.truncate_text(item["text_b"], 2500)}\n' for item in items)
    prompt = (SUBJECT_CONFIRM_PROMPT if confirm else SUBJECT_BATCH_PROMPT).replace("{pairs}", blocks)
    by_id = {str(item["id"]): item for item in items}
    for attempt in range(1, EXPLAIN_ATTEMPTS + 1):
        try:
            raw = await _generate(prompt, max_tokens=BATCH_MAX_OUTPUT_TOKENS)
            answered_list = raw.get("pairs") if isinstance(raw, dict) else raw if isinstance(raw, list) else None
            if not isinstance(answered_list, list):
                raise ValueError(f"no pairs answered: {str(raw)[:200]}")
            different = {}
            for entry in answered_list:
                item = by_id.get(_pair_id(entry.get("pair_id"))) if isinstance(entry, dict) else None
                if item is None or entry.get("same_subject") is not False:
                    continue
                quote_a, quote_b = _squashed(entry.get("quote_a")), _squashed(entry.get("quote_b"))
                subject_a, subject_b = _squashed(entry.get("subject_a")), _squashed(entry.get("subject_b"))
                if quote_a and quote_b and subject_a and subject_b and quote_a in _squashed(item["text_a"]) and quote_b in _squashed(item["text_b"]):
                    different[item["id"]] = {"subject_a": subject_a, "subject_b": subject_b, "quote_a": quote_a, "quote_b": quote_b}
            answered_ids = {_pair_id(entry.get("pair_id")) for entry in answered_list if isinstance(entry, dict)}
            answered.update(item["id"] for item in items if str(item["id"]) in answered_ids)
            await VerdictCache.save_many({keys[item["id"]]: {"severity": "None", "different": different.get(item["id"])}
                                          for item in items if str(item["id"]) in answered_ids})
            return {**{key: value for key, value in known.items() if value}, **different}
        except gemini.GeminiQuotaExhausted:
            return {}
        except Exception:
            logger.exception("v7 Gemini subject check of %s pairs failed (attempt %s of %s)", len(items), attempt, EXPLAIN_ATTEMPTS)
        if attempt < EXPLAIN_ATTEMPTS:
            await asyncio.sleep(EXPLAIN_RETRY_PAUSE * attempt)
    return {}


async def explain_summary(flow, findings):
    data = [{"order": p["order"], "section_a": p["section_a"], "section_b": p["section_b"],
             "scores": p["scores"], "pair_score": p["pair_score"]} for p in flow if p["pair_score"] is not None]
    from services import scoring_profiles
    rules = STRICT_RULES
    if scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default: the summary may not say more than the reviews did
        if not findings:
            count = len(data)
            return (f"The AI review did not confirm any inconsistency in the {count} section {'pair' if count == 1 else 'pairs'} "
                    "it compared. This covers only those pairs, not the whole manuscript.")
        data = [{key: pair[key] for key in ("order", "section_a", "section_b")} for pair in data]
        findings = [{key: value for key, value in finding.items() if "score" not in key} for finding in findings]
        rules = "Describe only the verified findings listed. Never state a problem, a mismatch or a variation that is not one of them."
    prompt = SUMMARY_PROMPT.format(rules=rules, data=json.dumps({"pairs": data, "findings": findings}))
    try:
        raw = await _generate(prompt)
        summary = raw.get("summary") if isinstance(raw, dict) else None
        cleaned = plain_text(summary) if isinstance(summary, str) else ""
        return cleaned or None
    except Exception:
        logger.exception("v7 Gemini summary failed")
        return None
