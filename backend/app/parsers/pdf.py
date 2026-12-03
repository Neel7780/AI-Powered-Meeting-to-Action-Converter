from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

from app.parsers.clean import TranscriptParseError
from app.parsers.text import Segment, parse_text
from app.services.pdf_transcript import MAX_PDF_BYTES

PARSE_TIMEOUT_SECONDS = 10


def parse_pdf(data: bytes | io.BytesIO | str) -> list[Segment]:
    """Extract PDF text in a separate process with bounded runtime and output."""
    if isinstance(data, io.BytesIO):
        data = data.getvalue()
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes):
        raise TranscriptParseError("PDF data must be bytes or BytesIO stream")
    if len(data) > MAX_PDF_BYTES:
        raise TranscriptParseError("PDF exceeds the upload size limit")

    env = {"SystemRoot": os.environ["SystemRoot"]} if "SystemRoot" in os.environ else {}
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.services.pdf_transcript"],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=PARSE_TIMEOUT_SECONDS,
            check=True,
            cwd=Path(__file__).resolve().parents[2],
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise TranscriptParseError("PDF extraction exceeded the time limit") from exc
    except (subprocess.CalledProcessError, OSError) as exc:
        raise TranscriptParseError("Could not parse PDF file within resource limits") from exc

    if not result.stdout.strip():
        raise TranscriptParseError("PDF file contains no extractable text")
    return parse_text(result.stdout.decode("utf-8"))
