from __future__ import annotations

import io

from app.parsers.clean import TranscriptParseError
from app.parsers.text import Segment, parse_text


def parse_pdf(data: bytes | io.BytesIO | str) -> list[Segment]:
    """
    Parses a .pdf transcript by extracting text across pages and delegating to parse_text.
    """
    raw_bytes: bytes
    if isinstance(data, bytes):
        raw_bytes = data
    elif isinstance(data, io.BytesIO):
        raw_bytes = data.getvalue()
    elif isinstance(data, str):
        raw_bytes = data.encode("utf-8")
    else:
        raise TranscriptParseError("PDF data must be bytes or BytesIO stream")

    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise TranscriptParseError("PDF parser dependency (pypdf) is not installed") from exc

    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            raise TranscriptParseError("PDF file is password-protected and cannot be parsed")

        pages_text: list[str] = []
        for page in reader.pages:
            extracted = page.extract_text() or ""
            if extracted.strip():
                pages_text.append(extracted)
    except TranscriptParseError:
        raise
    except Exception as exc:
        raise TranscriptParseError(f"Could not parse PDF file: {exc}") from exc

    if not pages_text:
        raise TranscriptParseError("PDF file contains no extractable text")

    combined_text = "\n".join(pages_text)
    return parse_text(combined_text)
