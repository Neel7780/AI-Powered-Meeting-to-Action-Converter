"""Smart meeting heading normalization and topic-based title synthesis."""

import re
from typing import Any

_MEET_CODE_RE = r"[a-z]{3}-[a-z]{4}-[a-z]{3}"
_GENERIC_TITLE_RE = re.compile(
    rf"^(?:"
    rf"meet(?:\s*[-–:|]\s*(?:{_MEET_CODE_RE}|meeting|call|session))?"
    rf"|{_MEET_CODE_RE}"
    rf"|(?:google\s+meet|zoom|microsoft\s+teams|teams)(?:(?:\s*[-–:|]\s*|\s+)(?:meeting|call|session|{_MEET_CODE_RE}|\d[\d -]{{7,}}))?"
    rf"|untitled(?:\s+meeting)?"
    rf"|live\s+meeting"
    rf"|meeting"
    rf")$",
    re.IGNORECASE,
)

_FILLER_PREFIX_RE = re.compile(
    r"^(?:(?:hello|hi|hey|okay|ok|alright|so|well|um+|uh+|good\s+(?:morning|afternoon|evening)|am\s+i\s+available|can\s+you\s+hear\s+me|let'?s\s+(?:start|begin|get\s+started))\b[,\s.!?;:-]*)+",
    re.IGNORECASE,
)

_BOILERPLATE_TOPIC_PREFIX_RE = re.compile(
    r"^(?:discussion|topic|section)\s+\d+\s*:\s*",
    re.IGNORECASE,
)


def is_generic_meeting_title(title: str | None) -> bool:
    """Return True when title is empty or a browser/Meet room placeholder like 'Meet - xyz'."""
    cleaned = re.sub(r"\s+", " ", (title or "").strip())
    if not cleaned:
        return True
    return bool(_GENERIC_TITLE_RE.match(cleaned))


def _clean_heading_candidate(raw: str | None, max_len: int = 72) -> str | None:
    """Normalize a candidate string into a concise, readable meeting heading."""
    if not raw:
        return None
    text = re.sub(r"^\[?[^\]:]{1,30}\]?:\s*", "", raw.strip())
    text = _BOILERPLATE_TOPIC_PREFIX_RE.sub("", text).strip()
    text = _FILLER_PREFIX_RE.sub("", text).strip()
    text = re.sub(r"\s+", " ", text).strip(" .,-–:;!?\"'")
    if not text or len(text) < 4 or is_generic_meeting_title(text):
        return None

    # Prefer stopping at sentence boundary when text is long
    first_sentence = re.split(r"[.!?]+(?:\s+|$)", text)[0].strip(" .,-–:;!?\"'")
    if len(first_sentence) >= 6:
        text = first_sentence

    if len(text) > max_len:
        cut = text[:max_len].rsplit(" ", 1)[0].strip(" .,-–:;!?\"'")
        text = cut if len(cut) >= 12 else text[:max_len].strip()

    if len(text) < 4 or is_generic_meeting_title(text):
        return None
    return text[0].upper() + text[1:]


def _extract_attr(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def derive_deterministic_meeting_heading(
    *,
    summary: Any = None,
    chapters: Any = None,
    extracted_items: list[dict[str, Any]] | None = None,
    tasks: list[dict[str, Any]] | None = None,
    segments: list[dict[str, Any]] | None = None,
    canonical_text: str | None = None,
) -> str | None:
    """Derive a descriptive meeting heading from stored summary, chapters, tasks, or transcript."""
    # 1. Best chapter title (from cached/generated chapters)
    chap_list = _extract_attr(chapters, "chapters") if chapters is not None else None
    if isinstance(chap_list, list):
        for ch in chap_list:
            candidate = _clean_heading_candidate(_extract_attr(ch, "title"))
            if candidate:
                return candidate

    # 2. Best discussion point topic or overview from summary
    if summary is not None:
        dps = _extract_attr(summary, "key_discussion_points")
        if isinstance(dps, list):
            for dp in dps:
                candidate = _clean_heading_candidate(_extract_attr(dp, "topic"))
                if candidate:
                    return candidate

    # 3. Confirmed tasks or extracted action/decision items
    item_titles: list[str] = []
    for t in tasks or []:
        t_title = _clean_heading_candidate(_extract_attr(t, "title"), max_len=48)
        if t_title:
            item_titles.append(t_title)
    for it in extracted_items or []:
        if _extract_attr(it, "review_status") == "rejected":
            continue
        t_title = _clean_heading_candidate(_extract_attr(it, "task"), max_len=48)
        if t_title and t_title not in item_titles:
            item_titles.append(t_title)

    if len(item_titles) >= 2:
        combined = f"{item_titles[0]} & {item_titles[1]}"
        if len(combined) <= 78:
            return combined
        return item_titles[0]
    if len(item_titles) == 1:
        return item_titles[0]

    # 4. Transcript segments / canonical text fallback
    for seg in segments or []:
        candidate = _clean_heading_candidate(_extract_attr(seg, "text"), max_len=64)
        if candidate and len(candidate.split()) >= 3:
            return candidate

    if canonical_text:
        for line in canonical_text.splitlines():
            candidate = _clean_heading_candidate(line, max_len=64)
            if candidate and len(candidate.split()) >= 3:
                return candidate

    return None


def resolve_meeting_heading(
    current_title: str | None,
    *,
    llm_heading: str | None = None,
    summary: Any = None,
    chapters: Any = None,
    extracted_items: list[dict[str, Any]] | None = None,
    tasks: list[dict[str, Any]] | None = None,
    segments: list[dict[str, Any]] | None = None,
    canonical_text: str | None = None,
) -> str | None:
    """Return an upgraded heading only when current_title is a generic placeholder."""
    if not is_generic_meeting_title(current_title):
        return None

    cleaned_llm = _clean_heading_candidate(llm_heading, max_len=72)
    if cleaned_llm:
        return cleaned_llm

    return derive_deterministic_meeting_heading(
        summary=summary,
        chapters=chapters,
        extracted_items=extracted_items,
        tasks=tasks,
        segments=segments,
        canonical_text=canonical_text,
    )
