"""Is an uploaded file really a manuscript template: a list of the chapter and section headings a paper must have?

The same rules as the web app (src/lib/templateCheck.ts), for apps that ask the server (POST /api/templates/check). A
template also relaxes the research-paper check, so no other document may pass as one, a written paper least of all.
"""
import re
import zipfile
from typing import List, Optional

from services.ingestion import BufferReader, validate_docx_archive

MAX_TEMPLATE_BYTES = 5 * 1024 * 1024          # the file as chosen, pictures included
TOO_LARGE_MESSAGE = "This template is larger than 5 MB. Please use a smaller file."
UNREADABLE_MESSAGE = "Could not read this template. Upload a Word document (.docx) or a text file (.txt)."
NOT_A_TEMPLATE_MESSAGE = ("Could not read this template because it is not a manuscript template. A template lists your school's "
                          "chapter and section headings, including Methodology and at least two others, for example Introduction, "
                          "Related Literature, Results or Conclusion. No template will be sent.")
MANUSCRIPT_MESSAGE = ("Could not read this template because it looks like a written paper, not a template. A template lists the "
                      "headings a paper must have, with little writing under them. Upload your school\u2019s template here and your "
                      "paper in the next step. No template will be sent.")

# A heading counts when it starts with the research term, so "Findings, evidence and rules" in a manual is only one kind.
_KINDS = [(name, re.compile(pattern)) for name, pattern in (
    ("abstract", r"^abstract\b"),
    ("introduction", r"^(introduction|background\b|rationale\b|statement of the problem|the problem\b|problem and (its )?(background|setting))"),
    ("objectives", r"^((general |specific |research )?objectives?\b|objectives? of the study|research questions?\b|purpose of the study)"),
    ("literature", r"^((review of )?(the )?related (literature|studies|works?)|review of (the )?(related )?literature|literature review|(theoretical|conceptual) framework)"),
    ("methodology", r"\bmethodology\b|^((research )?methods?\b|methods? of (research|the study)|materials and methods|research (design|locale|instrument|procedure)|data (gathering|collection))"),
    ("results", r"^(results?\b|findings\b|discussion\b|(presentation|analysis|interpretation)\b.*\b(data|results?|findings))"),
    ("conclusion", r"^(summary\b.*\b(findings|conclusions?|recommendations?)|conclusions?\b|recommendations\b)"),
    ("references", r"^(references|bibliography|works cited|literature cited)\b"),
    ("study-scope", r"^(scope\b|significance of|delimitations?\b|limitations? of the study|definition of terms)"),
)]
_MIN_KINDS = 3
_MAX_HEADING_WORDS = 12
_MAX_QUESTION_SHARE = 0.15
_PARAGRAPH_WORDS = 40
_WRITTEN_PARAGRAPHS = 2
_WRITTEN_SHARE = 0.2
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _without_numbering(line: str) -> str:
    text = re.sub(r"""^["'\s]+|["',:\s]+$""", "", line.lower().strip())
    text = re.sub(r"^chapter\s+(\d+|[ivxl]+|one|two|three|four|five|six)\b[\s.:\-\u2013\u2014]*", "", text)
    return re.sub(r"^(\d+(\.\d+)*[.)]?|[ivxl]+[.)])\s+", "", text)


def looks_like_template(lines: List[str], mostly_headings: bool = False) -> bool:
    """`lines` are the document's paragraphs; `mostly_headings` demands that nearly every line be one (a text file)."""
    filled = [line.strip() for line in lines if line.strip()]
    if sum(line.endswith("?") for line in filled) > len(filled) * _MAX_QUESTION_SHARE:   # a questionnaire
        return False
    headings = [line for line in filled if len(line.split()) <= _MAX_HEADING_WORDS and not line.endswith((".", "?", "!"))]
    if mostly_headings and len(headings) < len(filled) * 0.7:
        return False
    found = set()
    for heading in map(_without_numbering, headings):
        kind = next((name for name, pattern in _KINDS if pattern.search(heading)), None)
        if kind:
            found.add(kind)
    return "methodology" in found and len(found) >= _MIN_KINDS


def looks_like_manuscript(lines: List[str]) -> bool:
    """True when long paragraphs make up a good part of the document's words: a paper, not a list of headings."""
    sizes = [len(line.split()) for line in lines]
    long = [size for size in sizes if size >= _PARAGRAPH_WORDS]
    return len(long) >= _WRITTEN_PARAGRAPHS and sum(long) >= sum(sizes) * _WRITTEN_SHARE


def _docx_paragraphs(data) -> List[str]:
    """Every paragraph of a Word file, table cells included."""
    from lxml import etree

    validate_docx_archive(data)
    lines: List[str] = []
    runs: List[str] = []
    with zipfile.ZipFile(BufferReader(data)) as archive, archive.open("word/document.xml") as stream:
        for _, element in etree.iterparse(stream, tag=(_W + "t", _W + "tab", _W + "p"), resolve_entities=False, no_network=True):
            if element.tag == _W + "t":
                runs.append(element.text or "")
            elif element.tag == _W + "tab":
                runs.append(" ")
            else:
                line = "".join(runs).strip()
                if line:
                    lines.append(line)
                runs = []
            element.clear()
    return lines


def template_refusal(data, filename: str) -> Optional[str]:
    """Why this file cannot be used as a template, or None when it can."""
    if len(data) > MAX_TEMPLATE_BYTES:
        return TOO_LARGE_MESSAGE
    name = (filename or "").lower()
    text_file = name.endswith(".txt")
    try:
        if text_file:
            lines = [line.strip() for line in bytes(data).decode("utf-8-sig", "replace").splitlines() if line.strip()]
        elif name.endswith(".docx"):
            lines = _docx_paragraphs(data)
        else:
            return UNREADABLE_MESSAGE
    except Exception:   # a damaged, locked or oversized file
        return UNREADABLE_MESSAGE
    if looks_like_manuscript(lines):
        return MANUSCRIPT_MESSAGE
    return None if looks_like_template(lines, text_file) else NOT_A_TEMPLATE_MESSAGE
