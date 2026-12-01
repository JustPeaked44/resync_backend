"""The server's template check, the same rules as the web app: 5 MB, template headings, and no written paper."""
import asyncio
import io
import zipfile

import pytest
from fastapi import HTTPException

import main
from services import template_check as check

_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
HEADINGS = ["CHAPTER 1", "Introduction", "Background of the Study", "CHAPTER 2", "Review of Related Literature",
            "CHAPTER 3", "Research Methodology", "Results and Discussion", "Conclusion", "References"]


def written(words):
    return " ".join(f"word{n}" for n in range(words))


def docx(lines, cells=(), picture=0):
    run = lambda text: f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    table = "".join(f"<w:tr><w:tc>{run(cell)}</w:tc></w:tr>" for cell in cells)
    body = "".join(run(line) for line in lines) + (f"<w:tbl>{table}</w:tbl>" if table else "")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document {_NS}><w:body>{body}</w:body></w:document>")
        if picture:
            z.writestr("word/media/image1.png", b"\x00" * picture)
    return out.getvalue()


def test_a_template_is_accepted_as_word_text_or_table():
    assert check.template_refusal(docx(HEADINGS), "school.docx") is None
    assert check.template_refusal("\n".join(HEADINGS).encode(), "school.txt") is None
    assert check.template_refusal(docx(["Chapter outline"], cells=HEADINGS), "table.docx") is None


def test_a_written_paper_is_refused_even_with_every_heading():
    paper = ["Introduction", written(120), "Methodology", written(90), "Results", written(60), "Conclusion", "References"]
    assert check.template_refusal(docx(paper), "paper.docx") == check.MANUSCRIPT_MESSAGE
    assert check.looks_like_manuscript(["Introduction", written(40), "Methodology", written(40)])
    assert check.template_refusal(docx(HEADINGS, cells=[written(60), written(60)]), "in-a-table.docx") == check.MANUSCRIPT_MESSAGE


def test_short_notes_or_one_long_instruction_are_still_a_template():
    assert not check.looks_like_manuscript(["Introduction", written(39), "Methodology", written(39), "Results", written(39)])
    assert not check.looks_like_manuscript([written(60)] + ["A short heading here"] * 30)
    assert not check.looks_like_manuscript([written(40), written(40)] + ["A short heading here"] * 100)
    assert not check.looks_like_manuscript([])


def test_the_limit_is_5_mb_including_pictures():
    assert check.template_refusal(docx(HEADINGS, picture=4 * 1024 * 1024), "ok.docx") is None
    assert check.template_refusal(docx(HEADINGS, picture=5 * 1024 * 1024), "big.docx") == check.TOO_LARGE_MESSAGE


@pytest.mark.parametrize("lines", [["Education", "Skills", "Work Experience", "References"], ["Introduction", "Methodology"],
                                   ["Introduction", "Results", "Conclusion", "References"]])
def test_other_documents_are_not_templates(lines):
    assert check.template_refusal(docx(lines), "other.docx") == check.NOT_A_TEMPLATE_MESSAGE


def test_unreadable_files_are_refused():
    assert check.template_refusal(b"not a zip", "broken.docx") == check.UNREADABLE_MESSAGE
    assert check.template_refusal(b"%PDF", "template.pdf") == check.UNREADABLE_MESSAGE


def test_the_endpoint_checks_a_google_docs_link(monkeypatch):
    async def download(doc_id):
        return docx(HEADINGS), "School Template.docx"
    monkeypatch.setattr(main, "download_google_docx", download)
    answer = asyncio.run(main.check_template_upload(file=None, doc_url="https://docs.google.com/document/d/abcDEF123456/edit",
                                                    authenticated_user_id="u"))
    assert answer.is_template and answer.reason is None


def test_the_endpoint_needs_a_file_or_a_link():
    with pytest.raises(HTTPException) as error:
        asyncio.run(main.check_template_upload(file=None, doc_url=None, authenticated_user_id="u"))
    assert error.value.status_code == 400
