import logging
import re
import io
import zipfile
import httpx
from fastapi import HTTPException, status

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 120 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 100 * 1024 * 1024
MAX_DOCUMENT_XML_BYTES = 40 * 1024 * 1024
MAX_ELEMENT_TEXT_CHARS = 500_000
MAX_DOCUMENT_CHARS = 600_000   # characters of text (paragraphs) in one document; raised from 500,000 on 2026-11-25
MAX_TOTAL_CHARS = 3_000_000   # everything read from one document, table rows included: only a memory guard
DOCX_COMPLEX_MESSAGE = "This document is too complex to read. Please save a simpler copy and try again."
READ_CHUNK_BYTES = 1024 * 1024


def bounded_read(stream, limit: int) -> bytearray:
    """Read at most limit bytes from a binary stream, raising on overflow."""
    data = bytearray()
    while True:
        chunk = stream.read(min(READ_CHUNK_BYTES, limit - len(data) + 1))
        if not chunk:
            return data
        if len(data) + len(chunk) > limit:
            raise ValueError("Stream exceeds size limit")
        data.extend(chunk)


async def bounded_download(response, limit: int = MAX_DOWNLOAD_BYTES) -> bytearray:
    """Consume an HTTP response without buffering more than the byte limit."""
    data = bytearray()
    async for chunk in response.aiter_bytes(READ_CHUNK_BYTES):
        if len(data) + len(chunk) > limit:
            raise HTTPException(status_code=413, detail="This Google Doc is too large to open (over 120 MB).")
        data.extend(chunk)
    return data


class BufferReader:
    """Seekable view without copying the entire buffer."""

    def __init__(self, data):
        self.data = memoryview(data)
        self.position = 0

    def seek(self, offset, whence=0):
        if whence == 1:
            offset += self.position
        elif whence == 2:
            offset += len(self.data)
        if offset < 0:
            raise ValueError("negative seek")
        self.position = offset
        return offset

    def tell(self):
        return self.position

    def read(self, size=-1):
        end = len(self.data) if size < 0 else min(len(self.data), self.position + size)
        result = self.data[self.position:end].tobytes()
        self.position = end
        return result

    def seekable(self):
        return True


def _check_element_text(stream):
    """Count text during streaming before an individual block grows too large."""
    from xml.parsers import expat
    parser = expat.ParserCreate(namespace_separator="}")
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    depth = 0
    block_depth = None
    text_depth = None
    chars = 0

    def start(name, attrs):
        nonlocal depth, block_depth, text_depth, chars
        depth += 1
        if depth == 3 and name in (ns + "p", ns + "tbl"):
            block_depth, chars = depth, 0
        if block_depth is not None:
            if name == ns + "t":
                text_depth = depth
            elif name in (ns + "tab", ns + "br", ns + "cr"):
                chars += 1
                if chars > MAX_ELEMENT_TEXT_CHARS:
                    raise HTTPException(status_code=413, detail=DOCX_COMPLEX_MESSAGE)

    def end(name):
        nonlocal depth, block_depth, text_depth
        if text_depth == depth:
            text_depth = None
        if block_depth == depth:
            block_depth = None
        depth -= 1

    def text(data):
        nonlocal chars
        if text_depth is not None:
            chars += len(data)
            if chars > MAX_ELEMENT_TEXT_CHARS:
                raise HTTPException(status_code=413, detail=DOCX_COMPLEX_MESSAGE)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    while chunk := stream.read(64 * 1024):
        parser.Parse(chunk, False)
    parser.Parse(b"", True)


def validate_docx_archive(file_bytes: bytes) -> None:
    """Reject oversized archives before python-docx decompresses their members."""
    with zipfile.ZipFile(BufferReader(file_bytes)) as archive:
        members = archive.infolist()
        if (len(members) > 20_000
                or sum(member.file_size for member in members) > MAX_DECOMPRESSED_BYTES
                or any(member.file_size > MAX_ARCHIVE_MEMBER_BYTES for member in members)):
            raise HTTPException(status_code=413, detail="This document is too large to open. Please use a smaller file.")
        if any(member.filename == "word/document.xml" and member.file_size > MAX_DOCUMENT_XML_BYTES for member in members):
            raise HTTPException(status_code=413, detail=DOCX_COMPLEX_MESSAGE)
        for member in members:
            with archive.open(member) as stream:
                if member.filename == "word/document.xml":
                    _check_element_text(stream)
                else:
                    while stream.read(READ_CHUNK_BYTES):
                        pass


def extract_docx_text(file_bytes) -> str:
    return extract_docx_with_metadata(file_bytes, include_metadata=False)[0]


def extract_docx_with_metadata(file_bytes, include_metadata=True):
    """Extract top-level paragraphs and tables in document order, without loading pictures or the whole XML tree."""
    from lxml import etree
    from docx.oxml import parse_xml
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines = []
    records = []
    count = 0
    guard = [MAX_DOCUMENT_CHARS + 2]
    table_id = 0

    def append(text, cells=None, table=None):
        nonlocal count, lines, records
        if not text:
            return
        lines.append(text)
        if include_metadata:
            records.append({"text": text, "cells": cells, "table": table})
        count += len(text) + 1
        if count > guard[0]:
            cleaned = DocumentIngestionService.strip_document_noise("\n".join(lines))
            DocumentIngestionService.enforce_size_limits(cleaned)
            lines = [cleaned] if cleaned else []
            count = len(cleaned)
            guard[0] = count + 300_000   # clean again only after much more text, however long the table rows keep it
            kept = []
            offset = 0
            for record in records:
                piece = DocumentIngestionService.strip_document_noise(record["text"])
                if piece:
                    position = cleaned.find(piece, offset)
                    if position >= 0:
                        kept.append({**record, "text": piece})
                        offset = position + len(piece)
            records = kept

    validate_docx_archive(file_bytes)
    with zipfile.ZipFile(BufferReader(file_bytes)) as archive:
        with archive.open("word/document.xml") as stream:
            context = etree.iterparse(stream, events=("start", "end"), resolve_entities=False, no_network=True)
            depth = 0
            for event, element in context:
                if event == "start":
                    depth += 1
                    continue
                if depth == 3 and element.tag in (ns + "p", ns + "tbl"):
                    node = parse_xml(etree.tostring(element))
                    if element.tag == ns + "p":
                        append(Paragraph(node, None).text.strip())
                    else:
                        table_id += 1
                        table_chars = 0
                        for row in Table(node, None).rows:
                            all_cells = [cell.text.strip() for cell in row.cells]
                            cells = [cell for cell in all_cells if cell]
                            unique = []
                            for cell in cells:
                                if not unique or cell != unique[-1]:
                                    unique.append(cell)
                            row_text = " | ".join(unique)
                            table_chars += len(row_text) + 1
                            if table_chars > MAX_ELEMENT_TEXT_CHARS + 1:
                                raise HTTPException(status_code=413, detail=DOCX_COMPLEX_MESSAGE)
                            append(row_text, all_cells, table_id)
                    element.clear()
                    while element.getprevious() is not None:
                        del element.getparent()[0]
                depth -= 1
    return "\n".join(lines), records


def looks_like_html_document(text: str) -> bool:
    return bool(re.match(r"(?is)^\s*(?:<!doctype\s+html\b|<html\b)", text.lstrip("\ufeff")))

class DocumentIngestionService:
    """
    Handles fetching and cleaning plaintext from public Google Docs URLs.
    Excludes images, charts, and non-text noise.
    """
    
    @staticmethod
    def extract_google_doc_id(url: str) -> str:
        """Extracts the unique Document ID from a Google Docs link."""
        pattern = r"/document/d/([a-zA-Z0-9_-]+)"
        match = re.search(pattern, url)
        if not match:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Google Docs URL format. Please provide a valid shareable link."
            )
        return match.group(1)

    @classmethod
    async def fetch_plaintext_from_gdoc(cls, doc_url: str) -> str:
        """
        Asynchronously fetches plaintext directly from Google Docs export URL.
        Includes 30s timeout, browser headers, and SSL resilience.
        """
        doc_id = cls.extract_google_doc_id(doc_url)
        export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=txt"

        # Browser User-Agent prevents Google throttling
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

        # 60-second timeout; TLS verification stays on (not bypassed).
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=60.0,
            headers=headers
        ) as client:
            try:
                async with client.stream("GET", export_url) as response:
                    if response.status_code == 404:
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Google Doc not found. Please verify the document URL exists."
                        )
                    elif response.status_code != 200:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Unable to access document. Make sure sharing is set to 'Anyone with the link can view'."
                        )
                    raw_text = (await bounded_download(response)).decode(response.encoding or "utf-8", errors="replace")

                # Catch Private Document Redirect (Google returns HTML login page)
                if looks_like_html_document(raw_text):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Document access restricted. Please change Google Doc permissions to 'Anyone with the link can view'."
                    )

                # Clean invisible UTF-8 Byte Order Mark (BOM)
                raw_text = raw_text.lstrip('\ufeff')

                if not raw_text.strip():
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="The submitted Google Doc appears to be empty."
                    )
                
                # Clean non-text noise
                cleaned_text = cls.strip_document_noise(raw_text)
                return cls.enforce_size_limits(cleaned_text)

            except HTTPException:
                # Explicitly re-raise 400, 403, and 404 status codes
                raise
            except Exception as exc:
                logging.getLogger("resync.ingestion").error(
                    "Network error fetching Google Doc %s: %s", doc_id, exc
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Network error while fetching the Google Doc ({type(exc).__name__})."
                )

    @classmethod
    async def extract_plaintext_from_upload(cls, file_bytes: bytes, filename: str, include_metadata=False):
        """
        Extracts plaintext from an uploaded .pdf or .docx file.
        """
        filename_lower = filename.lower()
        
        try:
            records = None
            if filename_lower.endswith(".docx"):
                if include_metadata:
                    raw_text, records = extract_docx_with_metadata(file_bytes)
                else:
                    raw_text = extract_docx_text(file_bytes)
            elif filename_lower.endswith(".pdf"):
                import pypdf
                pdf_reader = pypdf.PdfReader(io.BytesIO(file_bytes))
                pages_text = []
                for page in pdf_reader.pages:
                    text = page.extract_text()
                    if text:
                        pages_text.append(text)
                raw_text = "\n".join(pages_text)
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Unsupported file format. Please upload a .docx or .pdf file."
                )
                
            if not raw_text.strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The uploaded document appears to be empty or contains no extractable text."
                )
                
            # Clean non-text noise
            cleaned_text = cls.strip_document_noise(raw_text)
            cleaned_text = cls.enforce_size_limits(cleaned_text)
            return (cleaned_text, records) if include_metadata else cleaned_text
        except HTTPException:
            raise
        except Exception as exc:
            logging.getLogger("resync.ingestion").error(
                "Error extracting text from uploaded file %s: %s", filename, exc
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unable to extract text from the uploaded file ({filename}). It may be corrupted or encrypted. ({type(exc).__name__})"
            )

    @staticmethod
    def strip_document_noise(text: str) -> str:
        """
        Removes figure captions, table labels, and ASCII formatting artifacts 
        so they do not distort sentence vector embeddings.
        """
        # Only a caption line goes: "Table 2. Profile of the respondents". A paragraph that STARTS with the table's name is the
        # interpretation of the table ("Table 2 shows the bivariate correlations ... p = 0.088"), which theses put under every table;
        # removing it hid whole Results paragraphs from the scan (2026-11-30).
        caption = re.compile(r"(?i)^\s*(?:figure|fig\.|table|chart)\s+\d+[\d\.]*")
        prose_verb = re.compile(r"(?i)\b(?:shows?|showed|shown|presents?|presented|reveals?|revealed|displays?|displayed|indicates?|"
                                r"indicated|illustrates?|depicts?|summari[sz]e[sd]?|lists?|reports?|contains?|provides?|gives?|"
                                r"describes?|compares?|demonstrates?|highlights?)\b")
        text = "\n".join("" if caption.match(line) and len(line.split()) <= 30 and not prose_verb.search(line) else line
                         for line in text.replace("\r\n", "\n").split("\n"))
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
        
    @classmethod
    def enforce_size_limits(cls, text: str) -> str:
        """Refuses a document with more than MAX_DOCUMENT_CHARS characters of text. Table rows (lines of cells joined by " | ")
        are not read by the scan, so they do not count toward that limit; MAX_TOTAL_CHARS only guards memory. While a document is
        still being read the check runs on what has been read so far, so the message says "more than", not an exact size."""
        char_count = len(text)
        prose = sum(len(line) + 1 for line in text.split("\n") if " | " not in line)

        if char_count > 200_000:
            logging.getLogger("resync.ingestion").warning(f"Large document ingested: {char_count} characters ({prose} of text).")

        if prose > MAX_DOCUMENT_CHARS:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Document is too large to process. It has more than {MAX_DOCUMENT_CHARS:,} characters of text, which is the limit."
            )
        if char_count > MAX_TOTAL_CHARS:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Document is too large to process. With its tables it has more than {MAX_TOTAL_CHARS:,} characters, which is the limit."
            )

        return text
