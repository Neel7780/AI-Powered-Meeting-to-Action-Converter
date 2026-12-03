from __future__ import annotations

import io
import zipfile
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.parsers.clean import TranscriptParseError
from app.parsers.text import Segment, parse_text

MAX_DOCUMENT_XML_BYTES = 8 * 1024 * 1024
WORD_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def parse_docx(data: bytes | io.BytesIO | str) -> list[Segment]:
    """Extract paragraphs from the Word document without expanding unrelated ZIP entries."""
    if isinstance(data, io.BytesIO):
        data = data.getvalue()
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes):
        raise TranscriptParseError("DOCX data must be bytes or BytesIO stream")

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            try:
                document = archive.getinfo("word/document.xml")
            except KeyError as exc:
                raise TranscriptParseError("Invalid DOCX file: missing word/document.xml") from exc
            if document.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise TranscriptParseError("Unsupported DOCX compression")
            if document.file_size > MAX_DOCUMENT_XML_BYTES:
                raise TranscriptParseError("Expanded DOCX document exceeds the size limit")
            with archive.open(document) as stream:
                content = stream.read(MAX_DOCUMENT_XML_BYTES + 1)
        if len(content) > MAX_DOCUMENT_XML_BYTES:
            raise TranscriptParseError("Expanded DOCX document exceeds the size limit")

        tree = ElementTree.fromstring(content, forbid_dtd=True)
        paragraphs = []
        controls = {
            f"{WORD_NAMESPACE}tab": "\t",
            f"{WORD_NAMESPACE}br": "\n",
            f"{WORD_NAMESPACE}cr": "\n",
        }
        for paragraph in tree.findall(f"./{WORD_NAMESPACE}body/{WORD_NAMESPACE}p"):
            text = "".join(
                (node.text or "") if node.tag == f"{WORD_NAMESPACE}t" else controls.get(node.tag, "")
                for node in paragraph.iter()
            )
            if text.strip():
                paragraphs.append(text)
    except (zipfile.BadZipFile, ParseError, DefusedXmlException, OSError, RuntimeError) as exc:
        raise TranscriptParseError("Could not parse DOCX file") from exc

    if not paragraphs:
        raise TranscriptParseError("DOCX file contains no paragraph text")
    return parse_text("\n".join(paragraphs))
