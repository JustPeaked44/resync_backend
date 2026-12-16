import re
import threading
from typing import Dict, List, Any, Optional

_nlp_lock = threading.Lock()


def __getattr__(name):
    if name != "nlp":
        raise AttributeError(name)
    # The legacy AI text service imports this pipeline; parsing does not use it.
    with _nlp_lock:
        if "nlp" not in globals():
            import spacy
            pipeline = spacy.blank("en")
            pipeline.add_pipe("sentencizer")
            globals()["nlp"] = pipeline
        return globals()["nlp"]

# Default Capstone TOC Template
DEFAULT_TOC_TEMPLATE = [

  "Title",
  "Rationale of the Study",
  "Objectives of the Study",
  "Scope and Limitation of the Study",
  "Significance of the Study",
  "Flow of the Study",
  "Definition of Terms",
  "Theoretical Background",
  "Related Literature",
  "Related Studies",
  "Comparative Matrix",
  "Software Engineering Methodology",
  "Business Model Canvas",
  "Program Workflow",
  "Validation Board",
  "Gantt Chart",
  "Functional Decomposition Diagram",
  "Use Case Diagram",
  "User Interface Design",
  "Storyboard",
  "Entity Relationship Diagram",
  "Data Dictionary",
  "Network Model",
  "Network Topology",
  "Technology Stack Diagram",
  "Software Specification",
  "Hardware Specification",
  "Program Specification",
  "List of Modules",
  "Unit Testing",
  "Integration testing",
  "Alpha Acceptance Testing",
  "Deployment Diagram",
  "Implementation Budget",
  "User Guide",
  "Project Schedule",
  "Conclusion",
  "Recommendations",
  "References",
  "Appendices"
]

# ---------------------------------------------------------------------------
# Role Normalization Mapping
# Maps lowercase heading keywords → standardized internal role strings.
# Used by normalize_role() to canonicalize user-submitted TOC headings.
# ---------------------------------------------------------------------------
ROLE_MAPPING: dict = {
    # abstract
    "abstract":                          "abstract",
    "executive summary":                 "abstract",

    # introduction
    "introduction":                      "introduction",
    "background":                        "introduction",
    "background of the study":           "introduction",
    "rationale":                         "introduction",
    "rationale of the study":            "introduction",
    # the short sections of a thesis' first chapter: each is a section of its own, so text is not credited to the section above it
    "significance of the study":         "introduction",
    "flow of the study":                 "introduction",
    "organization of the study":         "introduction",
    "definition of terms":               "introduction",
    "definition of key terms":           "introduction",
    "operational definition of terms":   "introduction",

    # objectives
    "objectives":                        "objectives",
    "aim":                               "objectives",
    "aims":                              "objectives",
    "purpose":                           "objectives",
    "statement of the problem":          "objectives",
    "research questions":                "objectives",
    "goals":                             "objectives",
    "objectives of the study":           "objectives",

    # methodology
    "method":                            "methodology",
    "methods":                           "methodology",
    "methodology":                       "methodology",
    "procedure":                         "methodology",
    "design":                            "methodology",
    "materials":                         "methodology",
    "materials and methods":             "methodology",
    "study design":                      "methodology",
    "approach":                          "methodology",
    "software engineering methodology":  "methodology",
    "research methodology":              "methodology",

    # results
    "result":                            "results",
    "results":                           "results",
    "finding":                           "results",
    "findings":                          "results",
    "data analysis":                     "results",
    "presentation":                      "results",
    "results and discussion":            "results",
    "results and analysis":              "results",

    # discussion
    "discussion":                        "discussion",
    "interpretation":                    "discussion",
    "analysis of results":               "discussion",
    "discussion of results":             "discussion",
    "discussion of findings":            "discussion",

    # conclusion
    "conclusion":                        "conclusion",
    "conclusions":                       "conclusion",
    "summary":                           "conclusion",
    "recommendation":                    "conclusion",
    "recommendations":                   "conclusion",
    "concluding remarks":                "conclusion",
    "final remarks":                     "conclusion",
    "closing remarks":                   "conclusion",

    # parts of the paper that many theses give a heading of their own (owner request 2026-12-16: every section is read and compared)
    "conceptual framework":              "literature",
    "theoretical framework":             "literature",
    "theoretical background":            "literature",
    "ethical consideration":             "ethics",
    "ethical considerations":            "ethics",

    # references
    "references":                        "references",
    "bibliography":                      "references",

    # limitations
    "limitation":                        "limitations",
    "limitations":                       "limitations",
    "scope and limitation":              "limitations",
    "scope and limitation of the study": "limitations",
    "scope and limitations of the study": "limitations",
    "scope and delimitation":            "limitations",
    "scope and delimitations":           "limitations",
    "scope and delimitation of the study": "limitations",
    "delimitations of the study":        "limitations",

    # future_work
    "future work":                       "future_work",
    "future research":                   "future_work",
    "recommendations for future":        "future_work",

    # literature
    "review of related literature":      "literature",
    "review of related literature & studies": "literature",
    "related literature":                "literature",
    "related studies":                   "literature",
    "review of literature":              "literature",
    "literature review":                 "literature",
}

# Other words papers use for the parts that must agree (the objective or purpose, methodology, results, discussion and
# conclusion), across quantitative, qualitative, developmental (capstone), experimental and review papers. A heading counts
# only when it is the whole heading, and only when the paper has no section of that part under the usual words above, so a
# paper that is already read well keeps its sections.
_OTHER_WORDS = {
    "objectives": (
        "general objective", "general objectives", "specific objective", "specific objectives", "research objective",
        "research objectives", "study objectives", "project objectives", "statement of objectives", "study aim", "study aims",
        "research aim", "research aims", "aim of the study", "aims of the study", "aim of the research", "purpose of the study",
        "purpose of the research", "research problem", "research problems", "statement of the research problem",
        "research question", "guide questions", "guiding questions", "central question", "central questions", "hypothesis",
        "hypotheses", "research hypothesis", "research hypotheses", "null hypothesis", "null hypotheses",
        "statement of the hypothesis"),
    "methodology": (
        "participants", "respondents", "research participants", "research respondents", "participants of the study",
        "respondents of the study", "informants", "key informants", "subjects of the study", "sampling", "sampling technique",
        "sampling techniques", "sampling procedure", "sample and sampling technique", "research instrument",
        "research instruments", "instrumentation", "instruments", "measures", "data collection", "data collection procedure",
        "data collection procedures", "data gathering", "data gathering procedure", "data gathering procedures",
        "treatment of data", "statistical treatment", "statistical treatment of data", "statistical analysis", "research locale",
        "research environment", "research setting", "locale of the study", "experimental setup", "experimental set-up",
        "system development life cycle", "software development methodology", "development model", "search strategy",
        "eligibility criteria", "inclusion and exclusion criteria"),
    "results": (
        "analysis of data", "analysis and findings", "presentation of data", "themes", "emergent themes", "themes and subthemes",
        "outcomes", "testing results", "system testing results", "evaluation results"),
    "discussion": ("implications", "implications of the study", "practical implications", "analysis and discussion"),
    "conclusion": ("summary of the study",),
}
OTHER_WORDING: dict = {phrase: role for role, phrases in _OTHER_WORDS.items() for phrase in phrases}
# Headings that say how the data will be analysed hold the words "data analysis", which alone names the results.
METHOD_NOT_RESULTS = frozenset(("data analysis procedure", "data analysis procedures"))
KNOWN_ROLES = frozenset(ROLE_MAPPING.values())
_HEADING_NUMBERING = re.compile(r"(?i)^(?:chapter\s+(?:[ivxlcdm]+|\d+)\b[\s:.\-\u2013\u2014]*|section\s+[\d.]+\s*|\d+(?:\.\d+)*[.)]?\s+|(?:[ivxlc]+|[a-z])[.)]\s+)")
PROSE_AFTER_HEADING_WORDS = 6   # what follows a heading is writing, not another table cell


def _heading_phrase(line: str) -> str:
    """A heading without its numbering, "(2)" suffix or end punctuation, lower case, with "&" as "and"."""
    text = _HEADING_NUMBERING.sub("", (line or "").strip())
    text = re.sub(r"\s*\(\d+\)$", "", text).replace("&", " and ")
    return " ".join(text.lower().split()).strip(" .:-\u2013\u2014")


class ManuscriptParserService:
    """
    Parses raw manuscript text and segments it into
    structured sections matching the mandatory Department Template TOC.
    """

    @classmethod
    def parse_for_scan(cls, text: str, template_toc: List[str] = None, source_records: List[Dict[str, Any]] = None) -> Dict[str, Any]:
        """How a scan splits a manuscript: the same way with or without a template, so the same paper gets the same sections,
        the same saved AI verdicts, and so the same score and recommendations. A template only says whether the paper was
        written to it (services/paper_check.template_problem); its headings split a paper only when the paper has no
        headings of its own that can be found."""
        if template_toc:
            own = cls.parse_manuscript_sections(text, None, source_records)
            if own.get("structure") != "split":
                return own
        return cls.parse_manuscript_sections(text, template_toc, source_records)

    @classmethod
    def parse_manuscript_sections(
        cls,
        text: str,
        template_toc: List[str] = None,
        source_records: List[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Segments raw manuscript text into structured section blocks.

        If `template_toc` is provided (and contains real content after
        filtering placeholder junk), sections are parsed against that
        template and keyed by the original template heading strings — this
        is the existing TOC-driven path. Recognized academic headings absent
        from the template are retained under their manuscript heading names.
        If `template_toc` is None (omitted
        entirely by the caller), "scan and go" auto-detection is used
        instead (see auto_detect_sections()): sections are detected
        heuristically from the document itself and keyed by source-ordered
        occurrence names; `section_roles` maps those names to canonical roles.

        Args:
            text: Raw manuscript text to parse.
            template_toc: Optional ordered list of mandatory section
                headings. Pass None to trigger auto-detection instead of
                requiring a template.

        Returns:
            Dict with keys: "parsed_sections", "total_sections_count",
            "section_roles", "auto_detected", "detection_confidence",
            "section_order".
        """
        lines = cls._split_column_headings(cls._unweave_columns(text.splitlines()))
        page_entry = re.compile(r'^\s*([^|]*[a-zA-Z][^|]*)\s*\|\s*(\d{1,3}|[ivxlcdm]+)\s*$', re.I)
        def page_number(line):
            match = page_entry.fullmatch(line)
            if not match:
                return None
            page = match.group(2).lower()
            if page.isdecimal():
                number = int(page)
            else:
                if not re.fullmatch(r'(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})', page):
                    return None
                values = {'i': 1, 'v': 5, 'x': 10, 'l': 50, 'c': 100, 'd': 500, 'm': 1000}
                number = sum(-values[c] if i + 1 < len(page) and values[c] < values[page[i + 1]] else values[c] for i, c in enumerate(page))
            return number if 0 < number <= 999 else None

        skip = set()
        offsets = []
        offset = 0
        for line in text.splitlines(keepends=True):
            offsets.append(offset)
            offset += len(line)
        front_end = 0   # the scan starts after the table of contents (and the lists of tables and figures that follow it)
        start = 0
        while start < len(lines) and offsets[start] * 4 < len(text):
            end = start
            previous = 0
            count = 0
            while end < len(lines):
                number = page_number(lines[end])
                if number is not None and number >= previous:
                    previous = number
                    count += 1
                    end += 1
                    continue
                if count and re.match(r'(?i)^\s*chapter\s+(?:[ivxlcdm]+|\d+)\b', lines[end]) and end + 1 < len(lines):
                    following = page_number(lines[end + 1])
                    if following is not None and following >= previous:
                        end += 1
                        continue
                else:
                    break
                break
            # shortcut: early page-shaped data tables can match, upgrade when contents can be identified reliably.
            if count >= 5:
                skip.update(range(start, end))
                heading = start - 1
                named = False
                while heading >= 0 and re.fullmatch(r'(?i)\s*(?:table of contents|contents|list of .+|chapter\s+(?:[ivxlcdm]+|\d+)\b.*)\s*', lines[heading]):
                    named = named or bool(re.fullmatch(r'(?i)\s*(?:table of contents|contents|list of .+)\s*', lines[heading]))
                    skip.add(heading)
                    heading -= 1
                if named:
                    front_end = max(front_end, end)
            start = max(end, start + 1)
        if front_end:   # the lists of tables, figures and the like that follow the contents are table rows, not prose
            i, listed = front_end, False
            while i < len(lines):
                line = lines[i].strip()
                is_list = bool(re.fullmatch(r'(?i)list of .+', line))
                if is_list or not line or (('|' in line) and len(line) < 160) or re.fullmatch(r'(?i)[ivxlcdm\d]{1,6}', line):
                    listed = listed or is_list
                    i += 1
                    continue
                break
            if listed:
                front_end = i
        skip.update(range(front_end))   # everything before the end of the contents is front matter, not part of the study
        skip.update(cls._typed_contents(lines))
        # shortcut: requires a standalone Chapter I and Introduction, expand for other layouts when observed.
        for toc in range(len(lines)):
            if not re.fullmatch(r"(?i)\s*(?:table of contents|contents)\s*", lines[toc]):
                continue
            for chapter in range(toc + 1, len(lines) - 1):
                if (re.fullmatch(r"(?i)\s*chapter\s+i\s*", lines[chapter])
                        and re.fullmatch(r"(?i)\s*introduction\s*", lines[chapter + 1])
                        and sum(bool(re.search(r"(?i)(?:\||\t|\.{2,})\s*(?:\d{1,3}|[ivxlcdm]+)\s*$", row))
                                for row in lines[toc + 1:chapter]) >= 5):
                    skip.update(range(toc, chapter + 1))
                    abstract = next((i for i in range(toc - 1, -1, -1)
                                     if re.fullmatch(r"(?i)\s*abstract\s*", lines[i])), None)
                    if abstract is not None:
                        skip.difference_update(range(abstract, toc))
                    break
            break
        text = "\n".join(cls._without_diagram_text([line for i, line in enumerate(lines) if i not in skip]))
        result = cls._parse_manuscript_sections(text, template_toc, bool(skip))
        cls._read_other_wording(result)
        if source_records:
            cls._attach_preview(result, source_records)
        return result

    # A numbered heading such as "3 Results", "2.1 Research design" or "5 Conclusion and recommendations".
    NUMBERED_HEADING = re.compile(r"^\d{1,2}(?:\.\d{1,2}){0,3}\.?\s+[A-Z][A-Za-z ,&/()'\-]{2,70}$")

    # A file is read as two columns joined by tabs when at least this share of its lines (and this many) hold text on both sides of a
    # tab, at least 4 words each. Converted two-column journal papers: 28-39% (140 to 400 lines); other files at most 19%, or few lines.
    WOVEN_SHARE = 0.25
    WOVEN_MIN_LINES = 100

    @classmethod
    def _unweave_columns(cls, lines: List[str]) -> List[str]:
        """A two-column PDF converted to Word (pdf24 and the like) keeps each printed line as "left column <tab> right column", so the
        text reads across both columns, line by line, and a conclusion ends up under the other column's "Ethics statement". In a run
        of such lines the left parts are one column and the right parts the other: they are put back as all the left parts, then all
        the right parts. Only a file where many lines are joined this way is changed."""
        both = lambda line: "\t" in line and all(len(side.split()) >= 4 for side in line.split("\t", 1))
        filled = [line for line in lines if line.strip()]
        woven = sum(both(line) for line in filled)
        if woven < cls.WOVEN_MIN_LINES or woven < cls.WOVEN_SHARE * len(filled):
            return lines
        out, left, right = [], [], []
        for line in lines + [""]:
            if "\t" in line:
                a, _, b = line.partition("\t")
                if a.strip():
                    left.append(a.rstrip())
                if b.strip():
                    right.append(b.strip())
                continue
            if left or right:
                out.extend(left + right)
                left, right = [], []
            out.append(line)
        return out[:-1]

    @classmethod
    def _split_column_headings(cls, lines: List[str]) -> List[str]:
        """A two-column PDF converted to Word joins the two columns of a line with a tab, so a heading shares its line with text from
        the other column ("3 Results \texamination (Table 4) accounted for ..."). It was never found as a heading, and a whole journal
        paper was read as three parts. The heading is put on a line of its own; the other column's text stays next to it."""
        out = []
        for line in lines:
            if "\t" not in line:
                out.append(line)
                continue
            left, _, right = line.partition("\t")
            left, right = left.strip(), right.strip()
            heading = lambda side: bool(cls.NUMBERED_HEADING.match(side)) and len(side.split()) <= 9
            if left and right and heading(left) and not heading(right):
                out.extend([left, right])
            elif left and right and heading(right) and not heading(left):
                out.extend([left, right])
            elif left and right and heading(left) and heading(right):
                out.extend([left, right])
            else:
                out.append(line)
        return out

    @staticmethod
    def _typed_contents(lines: List[str]) -> range:
        """The lines of a contents page typed with tabs, wide gaps or dot leaders before the page numbers, from its
        "Table of Contents" title to the last numbered entry before the writing starts (lists of tables, figures and
        appendices included). Read as text, those entries became sections of their own, and the scan then compared and gave
        advice about contents lines. Empty when there is no such page."""
        title = re.compile(r"(?i)^\s*(?:table\s+of\s+contents|contents)\s*$")
        numbered = re.compile(r"(?i)(?:\t|\s{2,}|\.{3,}|…|\|)[\s.…]*(?:\d{1,3}|[ivxlc]{1,7})\s*\|?\s*$")
        for start, line in enumerate(lines[: max(1, len(lines) * 2 // 5)]):
            if not title.match(line):
                continue
            last, count = start, 0
            for index in range(start + 1, len(lines)):
                if numbered.search(lines[index]):
                    last, count = index, count + 1
                elif len(lines[index].split()) >= 25:      # a paragraph: the contents are over
                    break
            if count >= 5:
                return range(start, last + 1)
        return range(0)

    @staticmethod
    def _without_diagram_text(lines):
        """Drops the text that sits inside a figure (a run of bullet labels just before its "Figure N:" caption) and the caption itself:
        diagram labels are not prose and only produce meaningless recommendations."""
        caption = re.compile(r'(?i)^\s*(?:figure|fig\.?)\s*\d+[a-z]?\s*[:.\-\u2013\u2014]')
        bullet = re.compile(r'^\s*[\u25cf\u2022\u25aa\u25e6\u25a0\u25a1\u25cb*\-\u2013]\s*\S')
        out = []
        for line in lines:
            if not caption.match(line):
                out.append(line)
                continue
            j = len(out)
            while j > 0 and len(out[j - 1].split()) <= 6 and not re.search(r'[.!?:]\s*$', out[j - 1].strip()):
                j -= 1
            run = out[j:]
            first = next((k for k, text in enumerate(run) if bullet.match(text)), None)
            if first is not None and sum(bool(bullet.match(text)) for text in run) >= 3:
                del out[j + first:]
        return out

    @classmethod
    def _attach_preview(cls, result, records):
        """Align source records with parsed body lines; omit blocks when alignment is uncertain."""
        from bisect import bisect_left
        from services.ingestion import DocumentIngestionService

        lines = []
        for record in records:
            cleaned = DocumentIngestionService.strip_document_noise(record["text"])
            for index, line in enumerate(cleaned.splitlines()):
                if line.strip():
                    lines.append((line.strip(), record if index == 0 else None))
        headings, positions, variants = {}, {}, {}
        for index, (line, record) in enumerate(lines):
            if record and record.get("cells") is None:
                headings.setdefault(line.casefold(), []).append(index)
            positions.setdefault(line, []).append(index)
            cells = tuple(record["cells"]) if record and record.get("cells") is not None else None
            variants.setdefault(line, []).append(cells)
        ambiguous_suffix = {}
        for line, values in variants.items():
            seen = set()
            flags = [False] * len(values)
            for index in range(len(values) - 1, -1, -1):
                if len(seen) < 2:
                    seen.add(values[index])
                flags[index] = len(seen) > 1
            ambiguous_suffix[line] = flags
        cursor = 0
        display_names, blocks_by_section, ambiguous_bases = dict(result.get("display_names") or {}), {}, set()
        for name in result.get("section_order", []):
            body = result["parsed_sections"].get(name, "")
            body_lines = [line.strip() for line in body.splitlines() if line.strip()]
            if not body_lines:
                continue
            base = re.sub(r" \(\d+\)$", "", name)
            heading = re.sub(r" \(\d+\)$", "", (display_names.get(name) or name).splitlines()[0]).casefold()
            matches = headings.get(heading, [])
            if len(matches) != 1 or matches[0] < cursor:
                ambiguous_bases.add(base)
                continue
            search_cursor = matches[0] + 1
            selected_indices = []
            ambiguous = False
            previous = matches[0]
            toc_line_re = re.compile(r"\.{3,}|\.{2,}\s*\d+\s*$|\s{3,}\d{1,3}\s*$")
            for body_line in body_lines:
                candidates = positions.get(body_line, [])
                found = bisect_left(candidates, search_cursor)
                if found == len(candidates):
                    break
                if ambiguous_suffix[body_line][found]:
                    ambiguous = True
                selected = candidates[found]
                for skipped, record in lines[previous + 1:selected]:
                    if result.get("structure") != "template" or not record or record.get("cells") is not None or not toc_line_re.search(skipped):
                        ambiguous = True
                selected_indices.append(selected)
                previous = selected
                search_cursor = selected + 1
            if len(selected_indices) != len(body_lines):
                ambiguous_bases.add(base)
                continue
            display_names.setdefault(name, name)
            selected = [lines[index] for index in selected_indices]
            cursor = search_cursor
            if ambiguous:
                ambiguous_bases.add(base)
                continue
            if not any(record and record.get("cells") is not None for _, record in selected):
                continue
            blocks = []
            table_id = None
            for line, record in selected:
                if record and record.get("cells") is not None:
                    if not blocks or table_id != record["table"]:
                        blocks.append({"type": "table", "rows": []})
                    blocks[-1]["rows"].append(record["cells"])
                    table_id = record["table"]
                elif record is None:
                    if blocks and blocks[-1]["type"] == "paragraph":
                        blocks[-1]["text"] += "\n" + line
                    continue
                else:
                    table_id = None
                    if blocks and blocks[-1]["type"] == "paragraph":
                        blocks[-1]["text"] += "\n" + line
                    else:
                        blocks.append({"type": "paragraph", "text": line})
            blocks_by_section[name] = blocks
        blocks_by_section = {name: blocks for name, blocks in blocks_by_section.items()
                             if re.sub(r" \(\d+\)$", "", name) not in ambiguous_bases}
        result["display_names"] = display_names
        result["section_blocks"] = blocks_by_section

    ABSTRACT_MIN_WORDS = 100

    @classmethod
    def _unlabelled_abstract(cls, text, sections, order, roles, display_names):
        """Many journals (Frontiers, for one) print the abstract with no "Abstract" heading, right before the "Keywords" line. It sat
        in the front matter and was dropped, with the study's own summary claims in it (2026-11-30: "a graduate's score on the
        teacher licensure exam has an impact on their success", in a correlational study). When no part has the abstract role, the
        longest paragraph of at least ABSTRACT_MIN_WORDS words among the five lines before a Keywords line, in the first third of
        the paper and in no section yet, becomes the Abstract."""
        if "abstract" in roles.values():
            return sections, order, roles, display_names
        lines = text.splitlines()
        keywords = next((i for i, line in enumerate(lines[: max(1, len(lines) // 3)])
                         if re.match(r"(?i)^\s*key\s*-?\s*words?\b", line)), None)
        if keywords is None:
            return sections, order, roles, display_names
        candidates = [line.strip() for line in lines[max(0, keywords - 5):keywords] if len(line.split()) >= cls.ABSTRACT_MIN_WORDS]
        if not candidates:
            return sections, order, roles, display_names
        abstract = max(candidates, key=lambda line: len(line.split()))
        if any(abstract[:200] in (body or "") for body in sections.values()) or "abstract" in sections:
            return sections, order, roles, display_names
        sections = {"abstract": abstract, **sections}
        roles = {"abstract": "abstract", **roles}
        display_names = {"abstract": "Abstract", **display_names}
        return sections, ["abstract"] + list(order), roles, display_names

    # The labels a structured abstract uses (as in PLOS ONE, BMC, medical journals), by the order they come in.
    ABSTRACT_PART_ORDER = {
        "background": 0, "introduction": 0, "context": 0, "rationale": 0,
        "objective": 1, "objectives": 1, "aim": 1, "aims": 1, "purpose": 1,
        "method": 2, "methods": 2, "methodology": 2, "design": 2, "materials and methods": 2, "setting": 2, "participants": 2,
        "results": 3, "findings": 3,
        "conclusion": 4, "conclusions": 4, "discussion": 4, "implications": 4,
    }
    ABSTRACT_PART_MAX_WORDS = 300

    @classmethod
    def _fold_structured_abstract(cls, sections, order, roles, display_names):
        """A structured abstract (Background / Methods / Results / Conclusion subheadings, each a short paragraph) was read as the
        paper's own Methods, Results and Conclusion: the scan then compared the abstract with its own parts and flagged "missing links"
        inside it, and the paper's real sections were paired with the abstract's. Those short parts, in their usual order right after
        the Abstract and before the paper itself starts, are joined back into the Abstract."""
        names = list(order)
        start = next((i for i, name in enumerate(names) if roles.get(name) == "abstract"), None)
        if start is None:
            return sections, order, roles, display_names
        base = lambda name: re.sub(r" \(\d+\)$", "", name).strip().lower()
        folded, last_rank = [], -1
        for name in names[start + 1:]:
            rank = cls.ABSTRACT_PART_ORDER.get(base(name))
            if rank is None or rank <= last_rank or len((sections.get(name) or "").split()) > cls.ABSTRACT_PART_MAX_WORDS:
                break
            folded.append(name)
            last_rank = rank
        rest = names[start + 1 + len(folded):]
        # Only a real structured abstract: at least two parts that end with results or a conclusion, then the paper itself starts over
        # (its Background, Introduction or Methods comes next). A short paper whose real sections are all brief does not start over.
        restart = cls.ABSTRACT_PART_ORDER.get(base(rest[0])) if rest else None
        if len(folded) < 2 or last_rank < 3 or len(rest) < 2 or restart is None or restart >= last_rank:
            return sections, order, roles, display_names
        abstract = names[start]
        text = sections.get(abstract) or ""
        for name in folded:
            label = (display_names.get(name) or name).splitlines()[0]
            text += "\n" + base(label).capitalize() + "\n" + (sections.get(name) or "")
        sections = {name: value for name, value in sections.items() if name not in folded}
        sections[abstract] = text.strip()
        roles = {name: value for name, value in roles.items() if name not in folded}
        display_names = {name: value for name, value in display_names.items() if name not in folded}
        order = [name for name in names if name not in folded]
        # "conclusion (2)" becomes "conclusion" again when the first one was the abstract's
        renames = {name: base(name) for name in order if base(name) != name.lower() and base(name) not in [n.lower() for n in order]
                   and sum(base(other) == base(name) for other in order) == 1}
        if renames:
            sections = {renames.get(name, name): value for name, value in sections.items()}
            roles = {renames.get(name, name): value for name, value in roles.items()}
            display_names = {renames.get(name, name): re.sub(r" \(\d+\)$", "", value) if name in renames else value
                             for name, value in display_names.items()}
            order = [renames.get(name, name) for name in order]
        return sections, order, roles, display_names

    @classmethod
    def _parse_manuscript_sections(cls, text, template_toc=None, has_contents=False):
        # Remember whether the caller omitted the TOC entirely, before the
        # junk-filtering step below reassigns template_toc. Only a genuine
        # omission routes to auto-detection; a TOC that filters down to
        # empty (e.g. Swagger's ["string"] placeholder) still falls back to
        # the default template, preserving existing behavior.
        toc_was_omitted = template_toc is None

        # Filter out Swagger UI default placeholder strings like ["string"]
        if template_toc:
            template_toc = [
                s.strip() for s in template_toc
                if s and s.strip().lower() not in ["string", "none", "null", ""]
            ]

        if toc_was_omitted:
            # --- "Scan and go" auto-detection path (no template supplied) ---
            detection = cls.detect_structure(text)
            parsed_sections = detection["sections"]
            # Keep each detected occurrence in source order. Downstream scoring
            # still groups these keys through section_roles when it needs roles.
            section_roles: Dict[str, str] = detection.get(
                "section_roles",
                {role: role for role in parsed_sections},
            )

            order = detection.get("section_order", list(parsed_sections))
            display_names = detection.get("display_names", {})
            parsed_sections, order, section_roles, display_names = cls._unlabelled_abstract(
                text, parsed_sections, order, section_roles, display_names)
            parsed_sections, order, section_roles, display_names = cls._fold_structured_abstract(
                parsed_sections, order, section_roles, display_names)
            return {
                "parsed_sections": parsed_sections,
                "total_sections_count": len(parsed_sections),
                "section_roles": section_roles,
                "auto_detected": True,
                "structure": detection.get("structure", "headings"),
                "detection_confidence": detection["confidence"],
                "section_order": order,
                "display_names": display_names,
            }

        # Fallback to default TOC template if list is empty or invalid
        if not template_toc or len(template_toc) == 0:
            template_toc = DEFAULT_TOC_TEMPLATE

        # 1. Split document by non-empty lines
        lines = [line.strip() for line in text.split("\n") if line.strip()]

        parsed_sections_lines: Dict[str, List[str]] = {section: [] for section in template_toc}
        current_section = None if has_contents else template_toc[0]
        matched_section_keys: List[str] = []


        # 2. Iterate line-by-line and match headings
        toc_line_re = re.compile(r"\.{3,}|\.{2,}\s*\d+\s*$|\s{3,}\d{1,3}\s*$")
        for line in lines:
            # Skip TOC-style "Heading . . . . 14" lines
            if toc_line_re.search(line):
                continue
            if line.strip().lower() in ["appendices", "appendix", "curriculum vitae"]:
                current_section = None
                continue
            matched_header = cls._match_header(line, template_toc)
            if matched_header:
                section_key = matched_header
                if section_key in parsed_sections_lines:
                    existing_content = "\n".join(parsed_sections_lines[section_key]).strip()
                    if len(existing_content) >= 150:
                        occurrence = 2
                        while f"{matched_header} ({occurrence})" in parsed_sections_lines:
                            occurrence += 1
                        section_key = f"{matched_header} ({occurrence})"
                parsed_sections_lines.setdefault(section_key, [])
                # If the section accumulated very little content so far it was
                # probably a TOC occurrence — reset and start fresh from here.
                if len("\n".join(parsed_sections_lines[section_key]).strip()) < 150:
                    parsed_sections_lines[section_key] = []
                current_section = section_key
                if section_key not in matched_section_keys:
                    matched_section_keys.append(section_key)
            else:
                if current_section and current_section in parsed_sections_lines:
                    parsed_sections_lines[current_section].append(line)

        # 3. Join with newlines (a space-joined blob collapses a multi-entry
        # References list into one line, which downstream reference
        # segmentation can't split) and clean up leading/trailing whitespace
        ordered_keys = matched_section_keys + [
            section for section in parsed_sections_lines if section not in matched_section_keys
        ]
        parsed_sections = {
            key: "\n".join(parsed_sections_lines[key]).strip()
            for key in ordered_keys
        }

        # 4. Identify missing mandatory sections (< 20 characters)
        # 5. Build section_roles: map each heading → standardized internal role
        section_roles: Dict[str, str] = {
            heading: cls.normalize_role(heading)
            for heading in parsed_sections.keys()
        }

        return {
            "parsed_sections": parsed_sections,
            "total_sections_count": len(parsed_sections),
            "section_roles": section_roles,  # heading → standardized role
            "auto_detected": False,
            "structure": "template",
            "detection_confidence": 1.0,
            "section_order": list(parsed_sections),
            "display_names": {name: name for name in parsed_sections},
        }

    @classmethod
    def auto_detect_sections(cls, text: str) -> Dict[str, Any]:
        """
        Detects academic section headings in raw manuscript text without a
        template TOC ("scan and go" mode), mapping each detected heading to
        a canonical role via ROLE_MAPPING.

        Heading candidates are identified line-by-line using heuristics:
        short lines (<80 chars), no trailing period, and a remainder (after
        stripping chapter/section/numbering prefixes) that matches a known
        ROLE_MAPPING keyword. Lines that don't resolve to a role are treated
        as body text of whichever section is currently open.

        A deterministic confidence score (0.0-1.0) is computed from how many
        core/extra academic roles were found and whether they appeared in a
        plausible reading order. This method makes no external model calls;
        detection is purely regex/heuristic-based, matching the rest of this
        module's lightweight, reproducible design.

        Args:
            text: Raw manuscript text to scan.

        Returns:
            Dict with keys:
                "sections": Dict[str, str] mapping each detected section
                    occurrence to its body text, in source order. Repeated
                    canonical roles receive a numbered suffix.
                "confidence": float in [0.0, 1.0] estimating how reliable
                    the auto-detection is for this document.
                "detected_headings": List[str] of the raw heading lines
                    found, in document order.
                "section_roles": Dict[str, str] mapping occurrence names to
                    canonical roles.
        """
        core_roles = ("introduction", "methodology", "results", "discussion")
        extra_roles = ("abstract", "objectives", "conclusion", "references")
        canonical_order = [
            "abstract", "introduction", "objectives", "methodology",
            "results", "discussion", "conclusion", "references",
        ]
        prefix_re = re.compile(
            r"(?i)^(chapter\s+[ivxlcdm\d]+[\:\.-]?|section\s+[\d\.]+|[\d\.]+)\s*"
        )

        lines = [line.strip() for line in text.split("\n") if line.strip()]

        sections_lines: Dict[str, List[str]] = {}
        heading_keys: Dict[str, List[str]] = {}
        section_roles: Dict[str, str] = {}
        display_names: Dict[str, str] = {}
        detected_headings: List[str] = []
        detected_roles_in_order: List[str] = []
        current_section_key: Optional[str] = None
        references_key: Optional[str] = None
        last_number: Optional[tuple] = None   # the last numbered heading taken, e.g. (2,) for "2 Methodology"

        # The parts no usual heading names: for these, other wording is accepted too (OTHER_WORDING).
        wanted = set(_OTHER_WORDS) - {cls._detect_heading_role(line, prefix_re) for line in lines}

        # 1. Walk lines, classifying each as a heading (role-mapped) or body text
        table_neighbors = {"test case description", "expected result", "actual result", "pre-condition",
                           "remarks", "critical", "number", "table name", "fk referenced table"}
        for index, line in enumerate(lines):
            previous = lines[index - 1].lower() if index else ""
            following = lines[index + 1].lower() if index + 1 < len(lines) else ""
            in_table = ((line.lower() in {"expected result", "actual result", "test results"}
                         and (previous in table_neighbors or following in table_neighbors))
                        or (line.lower() == "recommendation" and
                            (re.match(r"table\s+\d", previous) or previous == "fk referenced table")))
            role = None if in_table else (cls._detect_heading_role(line, prefix_re) or cls._other_wording_role(
                line, lines[index + 1] if index + 1 < len(lines) else "", wanted))
            number = re.match(r"^(\d+(?:\.\d+)*)\s", line) if role else None
            if number:
                # "2 Methodology" then "1.2 Statement of the problem": numbering that goes back is a two-column page read out of
                # order, so the lower heading is kept as text of the section that is open.
                value = tuple(int(part) for part in number.group(1).split("."))
                if last_number and value < last_number:
                    role = None
                else:
                    last_number = value
            if role and references_key and role != "references":
                # Appendix headings and tables after the reference list are not manuscript sections.
                current_section_key = None
                continue
            if role == "references" and references_key and len(" ".join(sections_lines[references_key]).strip()) >= 150:
                current_section_key = references_key  # extra reference lists stay one section
                continue
            if role:
                heading = re.sub(r" \(\d+\)$", "", prefix_re.sub("", line).strip().lower())
                # If we already have this literal heading and its content so far is very
                # short (< 150 chars), it was likely a TOC entry — discard it
                # and restart accumulation from this real heading occurrence.
                previous_keys = heading_keys.get(heading, [])
                previous_key = previous_keys[-1] if previous_keys else None
                if previous_key and len("\n".join(sections_lines[previous_key]).strip()) < 150:
                    section_key = previous_key
                    sections_lines[section_key] = []
                else:
                    occurrence = len(previous_keys) + 1
                    section_key = heading if occurrence == 1 else f"{heading} ({occurrence})"
                    heading_keys.setdefault(heading, []).append(section_key)
                    sections_lines[section_key] = []
                section_roles[section_key] = role
                display_names[section_key] = line
                current_section_key = section_key
                if role == "references":
                    references_key = section_key
                detected_headings.append(line)
                detected_roles_in_order.append(role)
            elif current_section_key is not None:
                sections_lines[current_section_key].append(line)

        # 2. Join with newlines (see parse_manuscript_sections for why: a
        # space-joined blob collapses a multi-entry References list into
        # one line) and clean up leading/trailing whitespace
        sections = {k: "\n".join(v).strip() for k, v in sections_lines.items()}

        # 3. Confidence calculation (deterministic, additive/subtractive)
        confidence = 0.0
        if detected_headings:
            confidence += 0.2

        found_roles = set(detected_roles_in_order)
        for role in core_roles:
            if role in found_roles:
                confidence += 0.2
        for role in extra_roles:
            if role in found_roles:
                confidence += 0.05

        # Order check: sequence of canonical indices for detected roles that
        # are part of the canonical order, in the order they were detected.
        # If that index sequence is not non-decreasing anywhere, the
        # document's section order looks wrong — apply the penalty once.
        order_indices = [
            canonical_order.index(role)
            for role in detected_roles_in_order
            if role in canonical_order
        ]
        order_is_wrong = any(
            order_indices[i] > order_indices[i + 1]
            for i in range(len(order_indices) - 1)
        )
        if order_is_wrong:
            confidence -= 0.3

        confidence = max(0.0, min(1.0, confidence))

        return {
            "sections": sections,
            "confidence": confidence,
            "detected_headings": detected_headings,
            "section_roles": section_roles,
            "section_order": list(sections),
            "display_names": display_names,
        }

    # ------------------------------------------------------------------
    # Papers that do not use the usual capstone headings
    # ------------------------------------------------------------------
    MIN_USABLE_SECTIONS = 3        # fewer than this and the usual-heading result is not enough to compare anything
    MIN_COVERAGE = 0.25            # share of the paper's words the sections must hold
    MIN_SECTION_WORDS = 5
    MIN_WORDS_TO_SPLIT = 150

    @classmethod
    def _usable_words(cls, sections: Dict[str, str], roles: Dict[str, str]) -> tuple:
        usable = [len(body.split()) for name, body in sections.items()
                  if roles.get(name) != "references" and len(body.split()) >= cls.MIN_SECTION_WORDS]
        return len(usable), sum(usable)

    @classmethod
    def _enough(cls, detection: Dict[str, Any], total_words: int) -> bool:
        count, words = cls._usable_words(detection["sections"], detection.get("section_roles", {}))
        return count >= cls.MIN_USABLE_SECTIONS and words >= cls.MIN_COVERAGE * max(total_words, 1)

    @classmethod
    def detect_structure(cls, text: str) -> Dict[str, Any]:
        """
        Splits a paper into sections whatever its layout. Three layers, each used only when the one before it did not
        find enough to compare (see _enough): 1) the usual academic headings (auto_detect_sections), 2) headings found
        by their shape (numbered, Roman numeral, "Chapter N", ALL CAPS, short title lines), 3) equal parts in reading
        order. The result says which layer was used in "structure": "headings", "structure" or "split".
        """
        total_words = len(text.split())
        usual = cls.auto_detect_sections(text)
        if cls._enough(usual, total_words):
            return {**usual, "structure": "headings"}
        shaped = cls._detect_shaped_headings(text)
        if cls._enough(shaped, total_words):
            return {**shaped, "structure": "structure"}
        split = cls._split_into_parts(text)
        if split["sections"]:
            return {**split, "structure": "split"}
        # nothing better: keep whichever layer found the most, even if it is little
        best = max((usual, shaped), key=lambda found: cls._usable_words(found["sections"], found.get("section_roles", {}))[1])
        return {**best, "structure": "headings" if best is usual else "structure"}

    _CHAPTER_RE = re.compile(r"(?i)^(chapter|part|section|unit)\s+(?:[ivxlcdm]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b[\s:.\-–—]*(.*)$")
    _NUMBERED_RE = re.compile(r"^(?:\d+(?:\.\d+)*[.)]?|[IVXLC]+[.)]|[A-Z][.)])\s+(?=[A-Za-z])(.+)$")
    _NOT_HEADING_RE = re.compile(r"\.{3,}|\s\d{1,3}$|[|@]|https?://|^(?:figure|fig\.|table|chart|source|note)\b|^[*•☐☑☒\-]\s", re.I)

    @classmethod
    def _heading_text(cls, line: str, next_line: str) -> Optional[str]:
        """The cleaned heading name when `line` looks like a heading by its shape, else None."""
        if not 3 <= len(line) <= 90 or cls._NOT_HEADING_RE.search(line):
            return None
        if line.endswith((".", ",", ";", ":", "?", "!")) or line.count("(") != line.count(")"):
            return None
        words = line.split()
        next_words = len(next_line.split())
        chapter = cls._CHAPTER_RE.match(line)
        if chapter:
            return None if len(words) > 14 else (chapter.group(2).strip() or line)
        if len(words) > 12 or next_words < 6:
            return None
        numbered = cls._NUMBERED_RE.match(line)
        if numbered:
            title = numbered.group(1).strip()
            return title if title[:1].isupper() and len(title.split()) <= 10 else None
        letters = [c for c in line if c.isalpha()]
        if len(letters) >= 4 and all(c.isupper() for c in letters):
            return line
        capitalized = sum(word[:1].isupper() for word in words)
        if 1 <= len(words) <= 9 and line[:1].isupper() and next_words >= 12 and (len(words) <= 3 or capitalized >= len(words) / 2
                                                                                 or not any(word.islower() and len(word) > 3 for word in words[1:])):
            return line
        # a short plain phrase before a long paragraph ("Why we did this")
        if 2 <= len(words) <= 7 and line[:1].isupper() and next_words >= 20 and not re.search(r"\b(?:is|are|was|were|has|have|will|can)\b", line, re.I):
            return line
        return None

    @classmethod
    def _role_for(cls, name: str) -> str:
        cleaned = re.sub(r"^[^a-z]+", "", name.lower()).strip()
        if cleaned in ROLE_MAPPING:
            return ROLE_MAPPING[cleaned]
        matches = [(keyword, role) for keyword, role in ROLE_MAPPING.items()
                   if re.search(r"(?<!\w)" + re.escape(keyword) + r"(?!\w)", cleaned)]
        return max(matches, key=lambda match: len(match[0]))[1] if matches else "body"

    @classmethod
    def _detect_shaped_headings(cls, text: str) -> Dict[str, Any]:
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        found: List[tuple] = []          # (first line, last line, name) of each heading
        index = 0
        while index < len(lines):
            line = lines[index]
            following = lines[index + 1] if index + 1 < len(lines) else ""
            name = cls._heading_text(line, following)
            end = index
            if name and cls._CHAPTER_RE.match(line) and not cls._CHAPTER_RE.match(line).group(2).strip() and following \
                    and len(following.split()) <= 12 and not following.endswith((".", ",", ";")) and not cls._NOT_HEADING_RE.search(following):
                name, end = following.strip(), index + 1     # "CHAPTER 1" then its title on the next line
            if not name and re.fullmatch(r"(?i)(?:references|bibliography|works cited|literature cited)", line) and index >= len(lines) * 0.5:
                name = line   # the reference list heading has no number, but it still ends the last section and starts the list
            if name:
                found.append((index, end, name))
            index = end + 1
        # a line repeated many times is a running page header, not a heading
        repeats: Dict[str, int] = {}
        for _, _, name in found:
            repeats[name.lower()] = repeats.get(name.lower(), 0) + 1
        found = [item for item in found if repeats[item[2].lower()] < 4]

        sections_lines: Dict[str, List[str]] = {}
        roles: Dict[str, str] = {}
        display_names: Dict[str, str] = {}
        seen: Dict[str, int] = {}
        for position, (heading_start, end, name) in enumerate(found):
            body_end = found[position + 1][0] if position + 1 < len(found) else len(lines)   # up to the next heading's first line
            key = re.sub(r"^[^A-Za-z]+", "", name).strip().lower() or name.lower()
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{key} ({seen[key]})"
            sections_lines[key] = lines[end + 1:body_end]
            display_names[key] = "\n".join(lines[heading_start:end + 1])
            roles[key] = cls._role_for(key)
            if roles[key] == "references":
                sections_lines[key] = lines[end + 1:]        # everything after the reference list stays with it
                break
        sections = {key: "\n".join(body).strip() for key, body in sections_lines.items()}
        return {"sections": sections, "confidence": 0.5, "detected_headings": [item[2] for item in found],
                "section_roles": roles, "section_order": list(sections), "display_names": display_names}

    @classmethod
    def _split_into_parts(cls, text: str) -> Dict[str, Any]:
        """No headings at all: equal parts in reading order, the first as the introduction and the last as the conclusion."""
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        references: List[str] = []
        for position in range(len(lines) - 1, -1, -1):
            if re.fullmatch(r"(?i)(?:references|bibliography|works cited|literature cited)", lines[position]) \
                    and position >= len(lines) * 0.5:
                references = lines[position + 1:]
                lines = lines[:position]
                break
        pieces: List[str] = []
        for line in lines:
            if len(line.split()) > 400:                      # one giant paragraph: cut it at sentence ends
                sentences = re.split(r"(?<=[.!?])\s+", line)
                chunk: List[str] = []
                for sentence in sentences:
                    chunk.append(sentence)
                    if len(" ".join(chunk).split()) >= 150:
                        pieces.append(" ".join(chunk))
                        chunk = []
                if chunk:
                    pieces.append(" ".join(chunk))
            else:
                pieces.append(line)
        total = sum(len(piece.split()) for piece in pieces)
        if total < cls.MIN_WORDS_TO_SPLIT:
            return {"sections": {}, "confidence": 0.0, "detected_headings": [], "section_roles": {}, "section_order": []}
        count = max(4, min(8, round(total / 1200)))
        target = total / count
        groups: List[List[str]] = [[]]
        used = 0
        for piece in pieces:
            if len(groups) < count and used >= target * len(groups) and groups[-1]:
                groups.append([])
            groups[-1].append(piece)
            used += len(piece.split())
        sections: Dict[str, str] = {}
        roles: Dict[str, str] = {}
        for number, group in enumerate(groups, 1):
            name = f"part {number} of {len(groups)}"
            sections[name] = "\n".join(group)
            roles[name] = "introduction" if number == 1 else "conclusion" if number == len(groups) else "body"
        if references:
            sections["references"] = "\n".join(references)
            roles["references"] = "references"
        return {"sections": sections, "confidence": 0.2, "detected_headings": [], "section_roles": roles, "section_order": list(sections)}

    @staticmethod
    def _other_wording_role(line: str, next_line: str, wanted) -> Optional[str]:
        """The part a line names in other wording, when the line is that heading alone with writing under it."""
        if (not wanted or len(line) >= 80 or line.rstrip().endswith((".", ",", ";")) or "|" in line
                or re.search(r"(?:\t|\s{2,})\d{1,3}$", line) or not re.match(r"[A-Z0-9]", line)
                or len(next_line.split()) < PROSE_AFTER_HEADING_WORDS):
            return None
        role = OTHER_WORDING.get(_heading_phrase(line))
        return role if role in wanted else None

    @staticmethod
    def _read_other_wording(result: Dict[str, Any]) -> None:
        """For a paper split by the shape of its headings, or by a template: a section named in other wording takes that part
        when no section has it yet."""
        roles = result.get("section_roles")
        if roles is None:
            return
        present = set(roles.values())
        for name in result.get("parsed_sections", {}):
            if roles.get(name) == "results" and _heading_phrase(name) in METHOD_NOT_RESULTS:
                roles[name] = "methodology"
            role = OTHER_WORDING.get(_heading_phrase(name))
            if role and role not in present and (roles.get(name) == "body" or roles.get(name) not in KNOWN_ROLES | {"body"}):
                roles[name] = role

    @classmethod
    def _detect_heading_role(cls, line: str, prefix_re: "re.Pattern") -> Optional[str]:
        """
        Determines whether `line` is an academic heading candidate and, if
        so, which canonical role it maps to.

        A line is a heading candidate if it is short (<80 chars), does not
        end with a period, and — after stripping a leading chapter/section/
        numbering prefix — its remainder matches a ROLE_MAPPING keyword via
        _best_role_match(). A numbering prefix alone (e.g. "2.1" or
        "CHAPTER II") with no recognizable keyword on the same line is not
        sufficient to assign a role; such lines are treated as body text by
        the caller.

        Args:
            line: A single stripped, non-empty line of manuscript text.
            prefix_re: Compiled regex for stripping chapter/section/
                numbering prefixes (mirrors the pattern used by
                normalize_role and _match_header).

        Returns:
            The matched role string, or None if the line is not a
            recognizable heading.
        """
        if (len(line) >= 80 or line.rstrip().endswith(".")
                or re.match(r"^(?:[*•☐☑☒\-]\s*|\d+[.)]\s+)", line)
                or re.search(r"(?:	|\s{2,})\d{1,3}$", line)
                or "|" in line or line.rstrip().endswith(",") or line.count("(") != line.count(")")
                or re.match(r"(?i)^(?:figure|fig\.|table|chart)\s+\d+", line)):
            return None

        remainder = prefix_re.sub("", line).strip()
        if remainder.endswith(":") or ":" in remainder or len(remainder) < 3:
            return None
        cleaned = remainder.lower()
        # Remove any remaining leading non-alpha characters
        cleaned = re.sub(r"^[^a-z]+", "", cleaned).strip()

        if not cleaned:
            return None

        if cleaned in ROLE_MAPPING:
            return ROLE_MAPPING[cleaned]
        # A numbered heading in sentence case, as journals write them ("5 Conclusion and recommendations"): the number and a section
        # word at its start are enough, without capitals on every word.
        if re.match(r"^\d{1,2}\.?\s+[A-Z]", line) and len(remainder.split()) <= 6:   # top level only: "2.3 Background ..." is a sub-part
            starts = [(keyword, role) for keyword, role in ROLE_MAPPING.items()
                      if re.match(re.escape(keyword) + r"(?![\w-])", cleaned)]
            if starts:
                return max(starts, key=lambda match: len(match[0]))[1]
        words = re.findall(r"[A-Za-z]+", remainder)
        if (len(words) < 2 or sum(word[0].isupper() for word in words) < 2
                or sum(word[0].isupper() for word in words) < len(words) / 2):
            return None
        # Not a heading, only a line of text that holds a heading word (2026-11-30, a two-column journal paper): a citation in brackets
        # ("(TIMSS 2019 International Results in Mathematics and Science, 2019)"), a line cut mid-sentence ("Results-based Management
        # System (RPMS) ratings for"), or the word inside a hyphenated term ("Results-based").
        if (remainder.startswith("(") or re.search(r"\b(?:19|20)\d{2}\b", remainder)
                or re.search(r"(?i)\b(?:for|of|the|and|in|to|with|on|by|a|an|or|as|at|from)$", remainder)):
            return None
        matches = [(keyword, role) for keyword, role in ROLE_MAPPING.items()
                   if re.search(r"(?<!\w)" + re.escape(keyword) + r"(?![\w-])", cleaned)]   # "Analysis-Design Phase" yes, "Results-based" no
        return max(matches, key=lambda match: len(match[0]))[1] if matches else None

    @staticmethod
    def _best_role_match(cleaned: str) -> Optional[str]:
        """
        Finds the best ROLE_MAPPING match for an already-cleaned heading
        string.

        Searches ROLE_MAPPING for keywords that equal, contain, or are
        contained by `cleaned`. An exact keyword match always wins (it is
        unambiguous); otherwise the longest matching keyword wins (most
        specific partial match). This exact-match priority matters for
        short, common headings like "Discussion" or "Results": without it,
        a longer superstring keyword such as "results and discussion"
        (mapped to "results") would incorrectly outrank the exact
        "discussion" keyword purely by character count. Shared by
        normalize_role() (TOC-heading path) and _detect_heading_role()
        (auto-detect path) so both stay consistent.

        Args:
            cleaned: A lowercased, prefix-stripped heading string.

        Returns:
            The best-matching role string, or None if no ROLE_MAPPING
            keyword matches.
        """
        # Exact match first: unambiguous and should never lose to a
        # longer superstring keyword.
        if cleaned in ROLE_MAPPING:
            return ROLE_MAPPING[cleaned]

        matches = [
            (keyword, role)
            for keyword, role in ROLE_MAPPING.items()
            if keyword in cleaned or cleaned in keyword
        ]

        if not matches:
            return None

        # Longest matching keyword wins (most specific)
        best_keyword, best_role = max(matches, key=lambda x: len(x[0]))
        return best_role

    @staticmethod
    def normalize_role(heading: str) -> str:
        """
        Normalizes a raw TOC heading string to a standardized internal role key.

        Steps:
        1. Strip leading numbers / punctuation (e.g., "1. Methodology" → "methodology").
        2. Lowercase and clean.
        3. Match against ROLE_MAPPING keys via the shared _best_role_match()
           helper. If multiple match, the longest keyword wins (most
           specific match wins).
        4. If no match, log a warning and return the cleaned heading unchanged.

        Returns one of the standard roles defined in ROLE_MAPPING, or the cleaned
        heading string if no mapping exists.
        """
        import logging as _logging
        _logger = _logging.getLogger("resync.parser")

        if not heading:
            return ""

        # Step 1 & 2: clean heading
        cleaned = re.sub(
            r"(?i)^(chapter\s+[ivxlcdm\d]+[\:\.-]?|section\s+[\d\.]+|[\d\.]+)\s*",
            "",
            heading.strip()
        ).strip().lower()
        # Remove any remaining leading non-alpha characters
        cleaned = re.sub(r"^[^a-z]+", "", cleaned).strip()

        # Step 3: find best matching ROLE_MAPPING key via shared helper
        best_role = ManuscriptParserService._best_role_match(cleaned)

        if best_role is None:
            _logger.warning(
                "normalize_role: No role mapping found for heading %r (cleaned: %r). Retaining original.",
                heading, cleaned
            )
            return cleaned  # retain cleaned heading if no match

        return best_role

    @staticmethod
    def _match_header(line: str, template_toc: List[str]) -> str:
        """
        Matches a line of text against expected template TOC headers.
        Ignores leading numbers/labels (e.g., "CHAPTER I: INTRODUCTION" -> "Introduction").
        Only matches if line is short (<= 10 words) to avoid catching body sentences.
        """
        # Guard: Heading lines are short (<= 10 words / 80 characters)
        if len(line.split()) > 10 or len(line) > 80:
            return None

        # Strip leading chapter/section labels (e.g., "CHAPTER I: INTRODUCTION" -> "introduction")
        clean_line = re.sub(r"(?i)^(chapter\s+[ivxlcdm\d]+[\:\.-]?|section\s+[\d\.]+|[\d\.]+)\s*", "", line).strip().lower()
        
        for header in template_toc:
            clean_header = header.strip().lower()
            # Allow heading decorations, not prose such as "References the user".
            suffix = clean_line[len(clean_header):].strip()
            if clean_line == clean_header or (
                clean_line.startswith(clean_header)
                and (suffix == "s" or suffix.startswith(("(", "/", "cont'd", "cont’d", "summary")))
            ):
                return header
        # Keep known academic headings under their own names when a template
        # uses different wording; do not relabel them as unrelated template topics.
        if clean_line in ROLE_MAPPING and (
            len(clean_line.split()) > 1 or clean_line in ROLE_MAPPING.values()
        ):
            return line.strip()
        return None
