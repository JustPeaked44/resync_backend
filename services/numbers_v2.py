"""Profile numbers_v2 (OFF by default): a quantity-matching number check. Deterministic, no model and no AI calls.

1. Each figure is read from the WHOLE section as (value, unit, what it measures): "120 respondents" -> (120, count, respondents). Units:
   counts, percentages, means, standard deviations and "x out of y" scale values.
   Known recall limit: a changed percentage that is also reworded ("65% rated the feedback useful" / "40% found the comments helpful")
   is not matched, so it is not reported. Matching it would need meaning, not words; it is left to the AI review.
2. The same quantity is matched across the two sections of a pair, on the same unit AND the same measured noun ("% of learners",
   "respondents"). Only a CONFIDENT match can pass or fail; an ambiguous match is "unverified": no pass, not counted, no penalty.
3. When no quantity matches, the numeric check of the pair is "unverified": it earns no pass and is not counted (it replaces the
   `no_figure_conflict` full-credit path of the default scoring). Unrelated numbers earn nothing.
4. A figure in the Abstract or Conclusion that is neither found in the Results nor derivable from it (a percentage of a stated
   total, or a count from a percentage) gets an INFORMATIONAL note, "not found in Results, please verify". It is never charged.
5. Internal checks: percentages that should total 100, subgroup counts that should total the sample size, and a p-value that
   contradicts the wording ("significant" with p > 0.05, which reuses v7_scan.significance_mismatches).
6. Findings carry the quoted sentence, in the shape of the existing findings.

Combining with the model's numeric head (design choice, pending expert validation): with no matched quantity the head is ignored;
with matched quantities a rule-found mismatch is charged as a quoted problem, so a high model score cannot override it, and a
matching pair takes the STRICTER of the rule result and the model head: the point is earned only when the head also passes.
Known limit: one matched quantity (the sample size alone, say) makes the whole pair "matched", whatever else stays unmatched.

Every number below that decides a match is a named placeholder: UNTUNED - needs labelled data.
"""
import json
import re
from typing import Any, Dict, List, Optional

from services import v7_scan

# UNTUNED - needs labelled data. The smallest sensible placeholders.
MIN_SHARED_WORDS = 2        # a percentage or number is the same quantity only when its sentences share this many content words
PERCENT_TOLERANCE = 0.5     # two percentages within this many points are equal (rounding)
SUM_TOLERANCE = 0.5         # percentages that should total 100 may be off by this many points before they are flagged
SUM_NEAR = 5.0              # a total is only checked when it lies within this many points of 100: a sentence listing some of the groups is left alone
COUNT_NEAR = 0.1            # subgroup counts are only compared with the sample size when their sum is within this share of it
DESIGN = "design choice, pending expert validation"
SEVERITY_MISMATCH = "Moderate"    # design choice, pending expert validation (the headcount rule of the default scoring is Moderate)
NOTE_SEVERITY = "informational; design choice, pending expert validation"   # a note, never charged
DISAGREE_HEAD_PASS = 0.5          # the model head "passes" at or above this (the default scoring's CHECK_PASS_AT)

# Words too generic to say what a figure measures: they never count as shared. Design choice, untuned (no list was fitted to any paper).
GENERIC_WORDS = frozenset((
    "study studies research paper section analysis data result results finding findings score scores programme program project work "
    "average mean total overall number rate level levels value values figure percent percentage increase increased decrease decreased "
    "rose rise fell drop dropped improved improvement gain gains change changes reported shown showed found using used based per "
    "participant participants respondent respondents").split())
_FILLER = frozenset(("by", "of", "to", "at", "was", "were", "is", "are", "be", "been", "about", "around", "nearly", "almost"))

_PERCENT_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*%")
_N_RE = re.compile(r"\bn\s*=\s*(\d{1,3}(?:,\d{3})+|\d+)", re.I)
_STOP = set("the a an of and or to in on for with by at as is are was were be been this that these those it its from than then which who "
            "after before about over under into per each all any more most less not no also both between among their there".split())
# Means, standard deviations and "x out of y" scale values.
_MEAN_RE = re.compile(r"(?:\b(?:weighted\s+mean|mean|average)\b[^.;()\d]{0,80}?(?:\bwas\b|\bis\b|\bof\b|\bat\b|=|:)|\bM\s*=)\s*(\d+(?:\.\d+)?)(?![\d%]|\.\d)", re.I)
_SD_RE = re.compile(r"\b(?:SD|S\.D\.|standard\s+deviation)(?![A-Za-z])(?:[^.;()\d]{0,60}?(?:\bwas\b|\bis\b|\bof\b|=|:))?\s*(\d+(?:\.\d+)?)(?![\d%]|\.\d)", re.I)
_SCALE_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s+out\s+of\s+(?:a\s+possible\s+)?(\d+(?:\.\d+)?)(?![\d%]|\.\d)", re.I)
# Words that name a different measurement of the same variable (before/after, which group). Two figures are the same quantity only when
# their sentences use the same ones. Structural list, design choice, untuned: it was not fitted to any paper.
_QUALIFIERS = frozenset(("before after pre post pre-test post-test pretest posttest baseline final initial first second third control "
                         "experimental male female boys girls men women").split())
_SCALE_WORDS = frozenset("mean average weighted standard deviation out possible".split())
_DECIMAL_UNITS = ("mean", "sd", "scale")


def _context_words(sentence: str, start: int, end: int) -> frozenset:
    """The content words of the clause around a mean, SD or scale value (a wider window than a percentage: "the mean essay score of the
    learners was 3.45" names the variable further back)."""
    before = re.findall(r"[A-Za-z][A-Za-z-]+", sentence[:start])[-10:]
    after = re.findall(r"[A-Za-z][A-Za-z-]+", sentence[end:])[:5]
    return frozenset(w.lower() for w in before + after
                     if len(w) > 2 and w.lower() not in _STOP | _FILLER | _SCALE_WORDS and w.lower() not in GENERIC_WORDS)


def _variable(sentence: str, start: int) -> str:
    """What a mean, SD or scale value measures: the first content word after the last "mean"/"average" before the figure, else the nearest
    content word before the figure. "" when the sentence does not say."""
    skip = _STOP | _FILLER | _SCALE_WORDS | GENERIC_WORDS
    head = sentence[:start]
    marks = list(re.finditer(r"\b(?:mean|average)\b", head, re.I))
    after = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]+", head[marks[-1].end():] if marks else "")]
    for word in after + [w.lower() for w in reversed(re.findall(r"[A-Za-z][A-Za-z-]+", head)[-6:])]:
        if len(word) > 2 and word not in skip and word not in _QUALIFIERS:
            return word
    return ""


def _decimal_figures(sentence: str) -> List[Dict[str, Any]]:
    """The means, standard deviations and "x out of y" values of one sentence. A mean written "3.45 out of 5" is one figure with a scale."""
    qualifiers = frozenset(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]+", sentence)) & _QUALIFIERS
    scales = {m.start(1): float(m.group(2)) for m in _SCALE_RE.finditer(sentence)}
    found, used = [], set()

    def add(unit, match, of=None):
        start, end = match.start(1), match.end(1)
        text = match.group(1)
        found.append({"value": float(text), "unit": unit, "what": _variable(sentence, start), "of": of,
                      "decimals": len(text.partition(".")[2]), "qualifiers": qualifiers,
                      "words": _context_words(sentence, start, end), "sentence": sentence})
        used.add(start)

    for m in _SD_RE.finditer(sentence):
        add("sd", m)
    for m in _MEAN_RE.finditer(sentence):
        if m.start(1) in used or v7_scan._COUNT_RE.match(sentence, m.start(1)):   # "an average of 120 respondents" is a count
            continue
        add("mean", m, scales.get(m.start(1)))
    for m in _SCALE_RE.finditer(sentence):
        if m.start(1) not in used:
            add("scale", m, float(m.group(2)))
    return found


_GENDER_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)\s+(?:were\s+)?(male|female|men|women|boys|girls)s?\b", re.I)


def _clean(text: str) -> str:
    """Drops what is not data: links, citation years, numbered references, 'Table 3'."""
    text = re.sub(r"https?://\S+|\bdoi\s*:\s*\S+|\b10\.\d{4,9}/\S+", " ", text or "", flags=re.I)
    text = re.sub(r"\([^()]*\b(?:19|20)\d{2}[a-z]?\s*\)", " ", text)
    text = re.sub(r"\b(?:figure|fig\.?|table|chapter|section|page|pp?\.)\s*\d+(?:\.\d+)*\b", " ", text, flags=re.I)
    return re.sub(r"\[\d+(?:\s*[,–-]\s*\d+)*\]", " ", text)


def _words(sentence: str, start: int, end: int) -> frozenset:
    """The content words within about five words of the figure, generic words left out: what the figure is about."""
    before = re.findall(r"[A-Za-z][A-Za-z-]+", sentence[:start])[-5:]
    after = re.findall(r"[A-Za-z][A-Za-z-]+", sentence[end:])[:5]
    return frozenset(w.lower() for w in before + after if len(w) > 2 and w.lower() not in _STOP and w.lower() not in GENERIC_WORDS)


def _measured_noun(sentence: str, start: int, end: int) -> str:
    """What a percentage measures: the noun after "% of (the)", else the nearest non-generic word just before the figure, else just after.
    "" when the sentence does not say (then the figure cannot be matched with confidence)."""
    after = re.match(r"\s*(?:of\s+)?(?:the\s+|all\s+|our\s+)?([A-Za-z][A-Za-z-]+)", sentence[end:])
    tail = sentence[end:]
    if re.match(r"\s*of\b", tail) and after and after.group(1).lower() not in _STOP and after.group(1).lower() not in GENERIC_WORDS:
        return after.group(1).lower()
    for word in reversed(re.findall(r"[A-Za-z][A-Za-z-]+", sentence[:start])[-3:]):
        w = word.lower()
        if w not in _STOP and w not in _FILLER and w not in GENERIC_WORDS and len(w) > 2:
            return w
    return ""


def extract_figures(text: str) -> List[Dict[str, Any]]:
    """[{"value", "unit" ("count", "percent", "mean", "sd" or "scale"), "what", "words", "sentence"}] for every figure in the WHOLE text."""
    figures = []
    for line in _clean(text).splitlines():
        for sentence in v7_scan._SENTENCE_RE.split(line):
            sentence = sentence.strip()
            if not sentence:
                continue
            side_group = bool(v7_scan._SIDE_GROUP_RE.search(sentence))   # a pilot or focus group is not the main sample
            for m in v7_scan._COUNT_RE.finditer(sentence):
                number = int(m.group(1).replace(",", ""))
                if side_group or number < 10 or ("," not in m.group(1) and 1900 <= number <= 2100):
                    continue
                figures.append({"value": float(number), "unit": "count", "what": v7_scan._COUNT_GROUPS[m.group(2).lower()],
                                "words": frozenset(), "sentence": sentence})
            for m in _N_RE.finditer(sentence):
                if not side_group:
                    figures.append({"value": float(m.group(1).replace(",", "")), "unit": "count", "what": "respondents",
                                    "words": frozenset(), "sentence": sentence})
            for m in _PERCENT_RE.finditer(sentence):
                figures.append({"value": float(m.group(1)), "unit": "percent", "what": _measured_noun(sentence, m.start(), m.end()),
                                "words": _words(sentence, m.start(), m.end()), "sentence": sentence})
            figures.extend(_decimal_figures(sentence))
    return figures


def same_quantity(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """A CONFIDENT match: the same unit and the same measured noun, and for a percentage at least MIN_SHARED_WORDS non-generic words
    in common. A mean, SD or scale value needs the same, plus the same qualifiers (before/after, which group) and, when both sentences
    give a scale, the same scale. Anything less is ambiguous and is not matched (the pair stays unverified)."""
    if a["unit"] != b["unit"] or not a["what"] or a["what"] != b["what"]:
        return False
    if a["unit"] == "count":
        return True
    if a["unit"] in _DECIMAL_UNITS:
        if a["qualifiers"] != b["qualifiers"] or (a["of"] and b["of"] and a["of"] != b["of"]):
            return False
    return len(a["words"] & b["words"]) >= MIN_SHARED_WORDS


def equal(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    if a["unit"] in _DECIMAL_UNITS:
        if a["decimals"] == b["decimals"]:
            return abs(a["value"] - b["value"]) < 1e-9
        # one section rounds the figure: "3.45" and "3.5" agree
        return abs(a["value"] - b["value"]) <= 0.5 * 10 ** -min(a["decimals"], b["decimals"]) + 1e-9
    return abs(a["value"] - b["value"]) <= (PERCENT_TOLERANCE if a["unit"] == "percent" else 0)


def _label(figure: Dict[str, Any]) -> str:
    value = f"{figure['value']:g}"
    if figure["unit"] in _DECIMAL_UNITS:
        value = f"{figure['value']:.{figure['decimals']}f}" + (f" out of {figure['of']:g}" if figure["of"] else "")
        return f"{({'mean': 'mean ', 'sd': 'SD ', 'scale': ''}[figure['unit']])}{value} ({figure['what']})"
    return f"{value}% ({figure['what']})" if figure["unit"] == "percent" else f"{value} {figure['what']}"


def compare(text_a: str, text_b: str, name_a: str, name_b: str, role_a: Optional[str] = None,
            role_b: Optional[str] = None) -> Dict[str, Any]:
    """{"state": "unverified" | "matched" | "mismatch", "matches": n, "findings": [...], "notes": [...], "figures_extracted": n,
    "figures_verified": n, "verified": "1 of 6 matched"} for two sections. A figure is verified when it was confidently matched with a figure
    of the other section and the two values agree; a mismatched or unmatched figure is not. The share is for the trace only: no score uses it."""
    figures_a, figures_b = extract_figures(text_a), extract_figures(text_b)
    findings, matches, verified = [], 0, set()
    first, second, first_name, second_name = figures_a, figures_b, name_a, name_b
    for fa in first:
        partners = [fb for fb in second if same_quantity(fa, fb)]
        if not partners:
            continue
        # an ambiguous quantity (a section giving several different values for it) is left alone, like the default headcount rule
        values_b = {fb["value"] for fb in partners}
        values_a = {x["value"] for x in first if same_quantity(fa, x)}
        if len(values_b) != 1 or len(values_a) != 1:
            continue
        matches += 1
        fb = partners[0]
        if equal(fa, fb):
            verified.update([id(fa)] + [id(x) for x in partners])
        if not equal(fa, fb):
            findings.append({"kind": "mismatch", "severity": SEVERITY_MISMATCH, "section": second_name, "quote": fb["sentence"],
                             "other_section": first_name, "other_quote": fa["sentence"],
                             "what": f"Different value for the same quantity ({_label(fa)} / {_label(fb)})",
                             "why": f"{first_name.title()} says {_label(fa)}, but {second_name.title()} says {_label(fb)}."})
    roles = {role_a: (text_a, name_a, figures_a), role_b: (text_b, name_b, figures_b)}
    notes = []
    if "results" in roles and ({"abstract", "conclusion"} & set(roles)) and role_a != role_b:
        results_values = {f["value"] for f in roles["results"][2]}
        for role in ("abstract", "conclusion"):
            if role not in roles:
                continue
            for figure in roles[role][2]:
                compared = any(same_quantity(figure, r) for r in roles["results"][2])   # a compared figure is a match or a mismatch already
                if compared or figure["value"] in results_values or derivable(figure, roles["results"][0], roles["results"][2]):
                    continue
                # Neither found nor derivable: an informational note only. It is never charged and never changes the score.
                notes.append({"kind": "not_found_in_results", "severity": NOTE_SEVERITY, "section": roles[role][1],
                              "quote": figure["sentence"],
                              "what": "Not found in Results, please verify",
                              "why": f"{_label(figure)} is stated in the {role} but the results do not report it or give the numbers it can be worked out from."})
    state = "mismatch" if findings else "matched" if matches else "unverified"
    extracted = len(figures_a) + len(figures_b)
    return {"state": state, "matches": matches, "findings": findings, "notes": notes, "figures_extracted": extracted,
            "figures_verified": len(verified), "verified": f"{len(verified)} of {extracted} matched"}


def _numbers_in(text: str) -> List[float]:
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?![\w%])", _clean(text))]


def derivable(figure: Dict[str, Any], results_text: str, results_figures: List[Dict[str, Any]]) -> bool:
    """Is the figure worked out from the results? A percentage equal to a number in the results divided by a stated total (a headcount
    the results give), or a count equal to a percentage in the results of a stated total, each within PERCENT_TOLERANCE (rounding)."""
    totals = {f["value"] for f in results_figures if f["unit"] == "count"}
    if figure["unit"] == "percent":
        return any(total and abs(n / total * 100 - figure["value"]) <= PERCENT_TOLERANCE
                   for total in totals for n in _numbers_in(results_text) if 0 < n < total)
    if figure["unit"] != "count":
        return False   # a mean, SD or scale value cannot be worked out from other figures here
    percents = {f["value"] for f in results_figures if f["unit"] == "percent"}
    return any(abs(p / 100 * total - figure["value"]) <= PERCENT_TOLERANCE for p in percents for total in totals)


def internal_findings(section: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Checks inside one section: percentages that should total 100, subgroup counts that should total the sample size, and a
    p-value that contradicts the wording (the default scoring's own rule is reused)."""
    text = section["text"] or ""
    found = []
    for line in _clean(text).splitlines():
        for sentence in v7_scan._SENTENCE_RE.split(line):
            percents = [float(m.group(1)) for m in _PERCENT_RE.finditer(sentence)]
            total = sum(percents)
            if len(percents) >= 2 and abs(total - 100) > SUM_TOLERANCE and abs(total - 100) <= SUM_NEAR:
                found.append({"kind": "percent_total", "severity": SEVERITY_MISMATCH, "section": section["name"], "quote": sentence.strip(),
                              "what": "Percentages that should total 100 do not",
                              "why": f"The percentages in this sentence add up to {total:g}, not 100."})
    counts = v7_scan._counts_in(text)
    for sentence in v7_scan._SENTENCE_RE.split(text):
        groups = [int(m.group(1).replace(",", "")) for m in _GENDER_RE.finditer(sentence)]
        sizes = {n for numbers in counts.values() for n in numbers}
        if len(groups) >= 2 and len(sizes) == 1:
            (size,) = sizes
            if sum(groups) != size and abs(sum(groups) - size) <= COUNT_NEAR * size:
                found.append({"kind": "count_total", "severity": SEVERITY_MISMATCH, "section": section["name"], "quote": sentence.strip(),
                              "what": "Counts that should total the sample size do not",
                              "why": f"The counts in this sentence add up to {sum(groups):,}, but the sample is {size:,}."})
    for sentence, p_text, _ in v7_scan.significance_mismatches(text):
        found.append({"kind": "p_value", "severity": SEVERITY_MISMATCH, "section": section["name"], "quote": sentence,
                      "what": "A result above p = 0.05 is called significant",
                      "why": f"The sentence calls the results significant, but it reports {p_text}, which is above the 0.05 level."})
    return found


def _add(pair: Dict[str, Any], finding: Dict[str, Any]) -> None:
    explanation = pair["explanation"] or v7_scan._empty_explanation()
    if any(item.get("quote") == finding["quote"] for item in explanation["highlighted_inconsistencies"]):
        pair["explanation"] = explanation
        return   # already quoted by a default rule: reuse it, never charge it twice
    explanation["highlighted_inconsistencies"].append({
        **{k: finding[k] for k in ("section", "quote", "what", "why")},
        **({"within": True} if finding.get("kind") in ("count_total", "percent_total", "p_value") else {})})
    explanation["recommendations"].append({
        "section": finding["section"], "original_sentence": finding["quote"], "recommended_revision": finding["quote"], "kind": "edit",
        "issue": finding["why"] + " Check the figure and use the correct one in both places.", "category": "numeric",
        "source": "Number check (quantity matching): the same quantity is compared across sections, and totals inside a section (fixed rule)"})
    v7_scan.charge_dimension(explanation, "numeric_consistency", finding["severity"])
    pair["numeric_applicable"] = True
    pair["explanation"] = explanation


def apply_numbers_v2(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], roles: Dict[str, str]) -> None:
    """Attaches pair["numbers_v2"] to every scored pair and charges each finding as a quoted problem. Call after the default fixed rules."""
    for pair in flow:
        if pair["scores"]["overall_coherence"] is None:
            continue
        a, b = sections[pair["index_a"]], sections[pair["index_b"]]
        role_a = (roles or {}).get(a["name"]) or a.get("role")
        role_b = (roles or {}).get(b["name"]) or b.get("role")
        result = compare(a["text"], b["text"], a["name"], b["name"], role_a, role_b)
        pair["numbers_v2"] = result
        for finding in result["findings"]:
            _add(pair, finding)
    for index, section in enumerate(sections):
        for finding in internal_findings(section):
            target = v7_scan._pair_with(flow, index)
            if target is not None:
                _add(target, finding)
                target.setdefault("numbers_v2", {"state": "unverified", "matches": 0, "findings": []})["findings"].append(finding)


def disagreements(flow: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pairs where the quantity rule and the model's numeric head disagree: the rule found a mismatch while the head passes the pair,
    or the quantities match while the head fails it. For review; it changes nothing."""
    out = []
    for pair in flow:
        result = pair.get("numbers_v2")
        head = pair["scores"].get("numeric_consistency")
        if not result or head is None or result["state"] == "unverified":
            continue
        rule_fails = result["state"] == "mismatch"
        if (rule_fails and head >= DISAGREE_HEAD_PASS) or (not rule_fails and head < DISAGREE_HEAD_PASS):
            out.append({"pair": [pair["section_a"], pair["section_b"]], "rule_state": result["state"], "model_head": round(head, 4),
                        "quotes": [f["quote"] for f in result["findings"]]})
    return out


def disagreement_rate(flow: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"pairs", "with_a_verdict", "disagreements", "rate_of_verdicts", "rate_of_all"}: the rate on pairs the rule could judge and on all pairs."""
    scored = [p for p in flow if p["scores"].get("numeric_consistency") is not None]
    verdicts = [p for p in scored if p.get("numbers_v2") and p["numbers_v2"]["state"] != "unverified"]
    count = len(disagreements(flow))
    return {"pairs": len(scored), "with_a_verdict": len(verdicts), "disagreements": count,
            "rate_of_verdicts": round(count / len(verdicts), 4) if verdicts else None,
            "rate_of_all": round(count / len(scored), 4) if scored else None}


def write_disagreement_log(flow: List[Dict[str, Any]], path: str, label: str = "") -> int:
    """Appends one JSON line per disagreement, with the quoted text, to a file for review. Returns how many were written."""
    rows = disagreements(flow)
    if rows:
        with open(path, "a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(dict(row, source=label), ensure_ascii=False) + "\n")
    return len(rows)
