"""Isolated PDF text extraction entry point for the transcript parser."""

from __future__ import annotations

import io
import sys

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 200
MAX_TEXT_CHARS = 2_000_000


def extract_text(raw: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted:
        raise ValueError("PDF file is password-protected")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ValueError("PDF exceeds the page limit")

    pages = []
    char_count = 0
    for page in reader.pages:
        page_text = page.extract_text() or ""
        char_count += len(page_text)
        if char_count > MAX_TEXT_CHARS:
            raise ValueError("PDF exceeds the extracted text limit")
        if page_text.strip():
            pages.append(page_text)
    return "\n".join(pages)


def main() -> None:
    # Render runs on Linux, where these limits isolate parser memory and CPU.
    if sys.platform.startswith("linux"):
        import resource

        memory_limit = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
        resource.setrlimit(resource.RLIMIT_CPU, (5, 5))

    raw = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    if len(raw) > MAX_PDF_BYTES:
        raise SystemExit(1)
    try:
        text = extract_text(raw)
    except Exception:
        raise SystemExit(1) from None
    sys.stdout.buffer.write(text.encode("utf-8"))


if __name__ == "__main__":
    main()
