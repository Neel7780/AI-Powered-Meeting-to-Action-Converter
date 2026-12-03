"""Turn the model's items into extracted_items rows, flagging anything uncertain (BE-3).

Pure functions: no DB, no network.
"""

import re
from datetime import datetime
from uuid import uuid4

from app.services.llm.prompt import LLMItem
from app.utils.dates import explicit_deadline_time, to_utc

MIN_CONFIDENCE = 0.70

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_AI_OWNER_NAMES = {"ai", "ai agent", "copilot", "ai copilot", "agent", "bot"}
_UNKNOWN_SPEAKERS = {"speaker", "unknown", "unknown speaker", "you", "me"}
_SELF_COMMITMENT = re.compile(
    r"^(?:(?:yes|sure|okay|ok|yeah|absolutely)[,.!]\s+)*"
    r"i(?:\s+will\b|'ll\b|(?:\s+am|'m)\s+going\s+to\b)(?!\s+(?:not|never)\b)",
    re.IGNORECASE,
)


def _match_roster_refs(name: str, roster_names: dict[str, str]) -> list[str]:
    if not name or name in _UNKNOWN_SPEAKERS:
        return []
    matches = []
    for ref, full_name in roster_names.items():
        normalized = normalise(full_name).casefold()
        if name == normalized or name == normalized.split(" ")[0]:
            matches.append(ref)
    return matches



def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_QUOTES)).strip()


def _clamp(value: float | None) -> float | None:
    return None if value is None else min(max(value, 0.0), 1.0)


def _low(value: float | None) -> bool:
    return value is None or value < MIN_CONFIDENCE


def _find_action_quote(excerpt: str, segments: list[dict]) -> tuple[str, dict, dict] | None:
    # Match caption punctuation/case variants, then store the words exactly as captured.
    token_pattern = [
        "['‘’]" if char == "'" else '["“”]' if char == '"' else r"\s+" if char == " " else re.escape(char)
        for char in normalise(excerpt).rstrip(".!?")
    ]
    if not token_pattern:
        return None
    pattern = re.compile(r"(?<!\w)" + "".join(token_pattern) + r"[.!?]*(?!\w)", re.IGNORECASE)
    matches = []
    for i, first in enumerate(segments):
        text = first["text"]
        last = first
        match = pattern.search(text)
        speaker = first.get("speaker_name")
        if not match and speaker and speaker.casefold() not in {"speaker", "unknown"}:
            remaining = len(excerpt.split())
            for index in range(i + 1, len(segments)):
                following = segments[index]
                if following.get("speaker_name") != speaker or remaining <= 0:
                    break
                remaining -= len(following["text"].split())
                text += " " + following["text"]
                match = pattern.search(text)
                if match:
                    if match.start() < len(first["text"]):
                        last = following
                    else:
                        match = None
                    break
        if match:
            matches.append((match.group(), first, last))
    if not matches:
        return None
    quote, first, last = matches[0]
    if any(start.get("speaker_name") != first.get("speaker_name") for _, start, _ in matches[1:]):
        # Identical words from different speakers cannot establish the owner of a commitment.
        first = {**first, "speaker_name": None}
    return quote, first, last


def validate_items(
    items: list[LLMItem],
    *,
    canonical_text: str,
    segments: list[dict],
    roster_refs: dict[str, str],
    timezone: str,
    meeting_starts_at: datetime,
    roster_names: dict[str, str] | None = None,
    allow_owner_override: bool = False,
    approved_actions: dict[int, str] | None = None,
) -> list[dict]:
    """Return extracted_items rows (without meeting_id/provider/model_version).

    A flag is only a badge for the reviewer; it never blocks approval.
    """
    transcript = normalise(canonical_text)
    rows: list[dict] = []
    model_to_row: dict[int, int] = {}

    for i, item in enumerate(items):
        excerpt = item.source_excerpt.strip()
        task = (item.task or "").strip() or None
        if not excerpt or (item.type == "action" and not task):
            continue  # the DB would reject these rows anyway

        needle = normalise(excerpt)
        verbatim = needle in transcript
        seg = next(
            (s for s in segments if s.get("start_ms") is not None and needle in normalise(s["text"])),
            None,
        )
        end_seg = seg
        if item.type == "action":
            evidence = _find_action_quote(excerpt, segments or [
                {"text": line} for line in canonical_text.splitlines()
            ])
            if evidence is None:
                continue
            excerpt, seg, end_seg = evidence
            needle = normalise(excerpt)
            verbatim = True

        owner_user_id = roster_refs.get(item.owner_ref) if item.owner_ref else None
        owner_name = (item.owner_name or "").strip() or None
        is_ai_agent = (
            item.type == "action"
            and bool(owner_name and normalise(owner_name).casefold() in _AI_OWNER_NAMES)
            and (allow_owner_override or re.search(
                r"\b(?:ai|copilot|agent|bot)\b", needle, re.IGNORECASE
            ) is not None)
        )
        owner_conf = _clamp(item.owner_confidence)
        if is_ai_agent:
            owner_user_id = None
            owner_name = "AI Agent"
        elif item.type == "action" and roster_names is not None:
            name = normalise(owner_name or roster_names.get(item.owner_ref, "")).casefold()
            matches = _match_roster_refs(name, roster_names)
            speaker = normalise(seg.get("speaker_name") or "").casefold() if seg else ""
            proposed_owner = owner_user_id
            owner_user_id = None
            if len(matches) == 1:
                matched_ref = matches[0]
                full_name = normalise(roster_names[matched_ref]).casefold()
                first_name = full_name.split(" ")[0]
                aliases = {full_name}
                first_name_matches = sum(
                    normalise(member).casefold().split(" ")[0] == first_name for member in roster_names.values()
                )
                if first_name_matches == 1:
                    aliases.add(first_name)
                named_in_quote = any(
                    re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", needle.casefold())
                    for alias in aliases
                )
                matched_user_id = roster_refs[matched_ref]
                first_person = re.search(r"\bI\b", needle, re.IGNORECASE)
                speaker_is_owner = first_person and speaker in aliases
                if named_in_quote or speaker_is_owner or (allow_owner_override and proposed_owner == matched_user_id):
                    owner_user_id = matched_user_id
            # The model can omit the owner even when a captured speaker makes a clear
            # first-person commitment. Use the quote and a unique workspace match.
            unresolved_owner = not proposed_owner and (
                not owner_name or normalise(owner_name).casefold() in _UNKNOWN_SPEAKERS
            )
            if unresolved_owner and not allow_owner_override and _SELF_COMMITMENT.match(needle):
                speaker_refs = _match_roster_refs(speaker, roster_names)
                if len(speaker_refs) == 1:
                    ref = speaker_refs[0]
                    owner_user_id = roster_refs[ref]
                    owner_name = roster_names[ref]
                    owner_conf = 0.9
            if owner_name and normalise(owner_name).casefold() in _AI_OWNER_NAMES:
                owner_name = None
        deadline_time = explicit_deadline_time(item.deadline_raw) or item.deadline_time
        if not deadline_time and verbatim and item.deadline_raw and normalise(item.deadline_raw) in needle:
            deadline_time = explicit_deadline_time(excerpt)
        deadline = to_utc(item.deadline_date, deadline_time, timezone)
        confidence = _clamp(item.confidence)

        flagged = not verbatim or _low(confidence)
        if item.type == "action":
            flagged = (
                flagged
                or (owner_user_id is None and not is_ai_agent)  # nobody named, an external person, or an unknown ref
                or deadline is None
                or _low(owner_conf)
                or deadline < meeting_starts_at
            )

        source_start_ms = seg.get("start_ms") if seg else None
        source_end_ms = end_seg.get("end_ms") if end_seg else None
        model_to_row[i] = len(rows)
        rows.append({
            "type": item.type,
            "task": task,
            "owner_name": owner_name,
            "owner_user_id": owner_user_id,
            "owner_confidence": owner_conf,
            "deadline_raw": item.deadline_raw,
            "deadline_utc": deadline.isoformat() if deadline else None,
            "deadline_timezone": timezone if deadline else None,
            "deadline_confidence": _clamp(item.deadline_confidence),
            "priority": item.priority,
            "source_excerpt": excerpt,
            "source_start_ms": source_start_ms if source_end_ms is not None else None,
            "source_end_ms": source_end_ms if source_start_ms is not None else None,
            "confidence": confidence,
            "uncertainty_flag": flagged,
            "depends_on_index": None,
        })
        if approved_actions and item.depends_on_approved_item_number is not None and item.type == "action" and verbatim:
            approved_id = approved_actions.get(item.depends_on_approved_item_number)
            if approved_id:
                rows[-1]["approved_prerequisite_id"] = approved_id

    dependencies: dict[int, int] = {}
    for index, row_index in model_to_row.items():
        prerequisite_index = items[index].depends_on_task_index
        prerequisite = model_to_row.get(prerequisite_index) if prerequisite_index is not None else None
        if (
            rows[row_index]["type"] == "action"
            and "approved_prerequisite_id" not in rows[row_index]
            and prerequisite is not None
            and prerequisite != row_index
            and rows[prerequisite]["type"] == "action"
        ):
            dependencies[row_index] = prerequisite

    # Check cycles after remapping model positions to the rows that actually survived validation.
    validated: set[int] = set()
    for start in dependencies.copy():
        path: dict[int, int] = {}
        current = start
        while current in dependencies and current not in validated and current not in path:
            path[current] = len(path)
            current = dependencies[current]
        if current in path:
            for cyclic in list(path)[path[current]:]:
                del dependencies[cyclic]
        validated.update(path)
    for row_index, prerequisite in dependencies.items():
        rows[row_index]["depends_on_index"] = prerequisite

    return rows


def candidate_insert_rows(rows: list[dict], **fields: str) -> list[dict]:
    """Insert suggestions and their prerequisite IDs together, independent of response order."""
    ids = [str(uuid4()) for _ in rows]
    records = []
    for row, candidate_id in zip(rows, ids, strict=True):
        record = row.copy()
        dependency = record.pop("depends_on_index")
        approved_id = record.pop("approved_prerequisite_id", None)
        prerequisite_id = ids[dependency] if dependency is not None else approved_id
        record["rejection_reason"] = f"depends_on:{prerequisite_id}" if prerequisite_id else None
        records.append({**record, **fields, "id": candidate_id})
    return records
