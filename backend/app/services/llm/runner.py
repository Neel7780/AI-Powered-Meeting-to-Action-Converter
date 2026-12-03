"""Background extraction job (BE-3): transcript -> extracted_items + llm_runs."""

import logging
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.services.caption_cleaner import prepare_transcript_for_llm
from app.services.llm.chain import extract
from app.services.llm.prompt import build_roster, strip_transcript_tags
from app.services.llm.title_service import resolve_meeting_heading
from app.services.llm.validate import validate_items

_FALLBACK_TIMEZONES = {
    "Asia/Kolkata": timezone(timedelta(hours=5, minutes=30), name="IST"),
    "Asia/Calcutta": timezone(timedelta(hours=5, minutes=30), name="IST"),
}

logger = logging.getLogger(__name__)

def _load_members(db, workspace_id: str) -> list[dict]:
    member_ids = [
        m["user_id"]
        for m in db.table("workspace_members").select("user_id").eq("workspace_id", workspace_id).execute().data
    ]
    if not member_ids:
        return []
    profiles = db.table("profiles").select("id, display_name, email").in_("id", member_ids).execute().data
    return [{"user_id": p["id"], "display_name": p.get("display_name"), "email": p.get("email")} for p in profiles]


def run_extraction(meeting_id: UUID | str) -> None:
    """Never raises: it runs after the 202 response. Sets meetings.status to 'ready' or 'failed'."""
    mid = str(meeting_id)
    try:
        db = get_supabase_client()
        meeting = db.table("meetings").select("*").eq("id", mid).execute().data[0]
        transcript = (
            db.table("transcripts").select("id, canonical_text, file_name").eq("meeting_id", mid).execute().data[0]
        )
        segments = (
            db.table("transcript_segments")
            .select("text, speaker_name, start_ms, end_ms")
            .eq("transcript_id", transcript["id"])
            .order("segment_index")
            .execute()
            .data
        )
        members = _load_members(db, meeting["workspace_id"])
        roster_text, refs = build_roster(members)

        starts_at = datetime.fromisoformat(meeting["starts_at"])
        tz_key = (meeting.get("timezone") or "UTC").strip()
        try:
            tz_info = ZoneInfo(tz_key)
        except ZoneInfoNotFoundError:
            tz_info = _FALLBACK_TIMEZONES.get(tz_key, UTC)
        local_start = starts_at.astimezone(tz_info)
        canonical_text = transcript["canonical_text"] or ""
        prompt_text = strip_transcript_tags(canonical_text)
        if transcript.get("file_name") != "extension_transcript.vtt":
            prompt_text = prepare_transcript_for_llm(prompt_text)

        result, calls = extract({
            "title": meeting["title"],
            "meeting_date": local_start.date().isoformat(),
            "weekday": local_start.strftime("%A"),
            "timezone": meeting["timezone"],
            "roster": roster_text,
            "transcript": prompt_text,
        })

        try:
            db.table("llm_runs").insert([
                {
                    "meeting_id": mid,
                    "provider": c.provider or "bedrock",
                    "model_version": c.model_version or settings.BEDROCK_MODEL_ID,
                    "input_tokens": c.input_tokens,
                    "output_tokens": c.output_tokens,
                    "latency_ms": c.latency_ms,
                    "est_cost_inr": None,
                    "payload_hash": c.payload_hash,
                    "success": c.error_code is None,
                    "error_code": c.error_code,
                }
                for c in calls
            ]).execute()
        except Exception as exc:
            logger.warning("Could not record extraction telemetry meeting=%s error=%s", mid, type(exc).__name__)

        if result is None:
            logger.warning("extraction failed meeting=%s error=%s", mid, calls[-1].error_code if calls else "unknown")
            db.table("meetings").update({"status": "failed"}).eq("id", mid).execute()
            return

        rows = validate_items(
            result.items,
            canonical_text=canonical_text,
            segments=segments,
            roster_refs=refs,
            roster_names={ref: member.get("display_name") or (member.get("email") or "").split("@")[0]
                          for ref, member in zip(refs, members, strict=True)},
            timezone=meeting["timezone"],
            meeting_starts_at=starts_at,
        )
        if any(item.type == "action" for item in result.items) and not any(row["type"] == "action" for row in rows):
            logger.warning("extraction returned no usable action quotes meeting=%s", mid)
            db.table("meetings").update({"status": "failed"}).eq("id", mid).execute()
            return
        if rows:
            successful_call = calls[-1] if calls else None
            insert_rows = []
            for r in rows:
                row_copy = {k: v for k, v in r.items() if k != "depends_on_index"}
                row_copy.update({
                    "meeting_id": mid,
                    "provider": (successful_call and successful_call.provider) or "bedrock",
                    "model_version": (successful_call and successful_call.model_version) or settings.BEDROCK_MODEL_ID,
                })
                insert_rows.append(row_copy)

            inserted = db.table("extracted_items").insert(insert_rows).execute()
            inserted_items = inserted.data or []

            # Link sequential dependencies between candidate items if detected
            for idx, r in enumerate(rows):
                dep_idx = r.get("depends_on_index")
                if dep_idx is not None and 0 <= dep_idx < len(inserted_items) and idx < len(inserted_items):
                    prereq_id = inserted_items[dep_idx]["id"]
                    curr_id = inserted_items[idx]["id"]
                    try:
                        db.table("extracted_items").update({
                            "rejection_reason": f"depends_on:{prereq_id}"
                        }).eq("id", curr_id).execute()
                    except Exception as err:
                        logger.warning("Failed to link candidate dependency: %s", err)
        upgraded_title = resolve_meeting_heading(
            meeting.get("title"),
            llm_heading=getattr(result, "meeting_title", None),
            extracted_items=rows,
            segments=segments,
            canonical_text=canonical_text,
        )
        db.table("meetings").update({"status": "ready"}).eq("id", mid).execute()
        if upgraded_title and meeting.get("title") is not None:
            try:
                db.table("meetings").update({"title": upgraded_title}).eq(
                    "id", mid
                ).eq("title", meeting["title"]).execute()
            except Exception as exc:
                logger.warning("Failed to persist generated meeting heading for %s: %s", mid, exc)
        logger.info(
            "extraction ready meeting=%s items=%d flagged=%d latency_ms=%d",
            mid, len(rows), sum(r["uncertainty_flag"] for r in rows), sum(c.latency_ms for c in calls),
        )
    except Exception as exc:
        # Log the type only: messages from the DB or SDK can echo transcript text.
        logger.error("extraction crashed meeting=%s error=%s", mid, type(exc).__name__)
        try:
            get_supabase_client().table("meetings").update({"status": "failed"}).eq("id", mid).execute()
        except Exception:
            logger.error("could not mark meeting=%s failed", mid)
