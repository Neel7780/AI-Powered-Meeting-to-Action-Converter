"""Comprehensive white-box tests covering every branch of app/services/email.py."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.core.config import settings
from app.services import email as email_mod


def _tbl(data=None, *, side_effect=None):
    t = MagicMock()
    for m in ("select", "eq", "neq", "gte", "lte", "in_", "limit", "insert", "update"):
        getattr(t, m).return_value = t
    t.not_.is_.return_value = t
    if side_effect is not None:
        t.execute.side_effect = side_effect
    else:
        t.execute.return_value = MagicMock(data=data)
    return t


class TestLowLevelSendEmailAndFormatting:
    def test_brevo_attachments_bytes_and_str(self, monkeypatch):
        monkeypatch.setattr(settings, "BREVO_API_KEY", "xkeysib-123")
        monkeypatch.setattr(settings, "MAIL_FROM", "noreply@example.com")
        with patch("app.services.email.httpx.post", return_value=MagicMock(is_error=False)) as mock_post:
            email_mod.send_email(
                "u@example.com",
                "Sub",
                "<p>Hi</p>",
                "Hi",
                attachments=[
                    {"filename": "a.bin", "content": b"abc"},
                    {"filename": "b.txt", "content": "def"},
                ],
            )
        sent = mock_post.call_args.kwargs["json"]
        assert len(sent["attachment"]) == 2
        assert sent["sender"] == {"name": "ActionPulse", "email": "noreply@example.com"}

    def test_smtp_unconfigured_attachments_and_login(self, monkeypatch):
        monkeypatch.setattr(settings, "BREVO_API_KEY", "")
        monkeypatch.setattr(settings, "SMTP_HOST", "")
        with pytest.raises(RuntimeError, match="SMTP_HOST"):
            email_mod.send_email("u@example.com", "S", "<p>H</p>", "T")

        monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
        monkeypatch.setattr(settings, "SMTP_PORT", 587)
        monkeypatch.setattr(settings, "SMTP_USER", "user@example.com")
        monkeypatch.setattr(settings, "SMTP_PASS", "app-pass")

        mock_srv = MagicMock()
        with patch("smtplib.SMTP") as mock_smtp:
            mock_smtp.return_value.__enter__.return_value = mock_srv
            email_mod.send_email(
                "u@example.com",
                "S",
                "<p>H</p>",
                "T",
                attachments=[
                    {"filename": "a.bin", "content": b"bytes"},
                    {"filename": "b.txt", "content": "text", "maintype": "text", "subtype": "plain"},
                ],
            )
        mock_srv.login.assert_called_once_with("user@example.com", "app-pass")
        mock_srv.send_message.assert_called_once()

    def test_format_deadline_utc_fallback_and_bad_string(self):
        with patch("app.services.email.ZoneInfo", side_effect=RuntimeError("no zoneinfo")):
            out = email_mod._format_deadline("2026-10-05T12:30:00Z", "Bad/TZ")
            assert "UTC" in out

        assert email_mod._format_deadline("not-an-iso-date", "UTC") == "not-an-iso-date"


class TestNotifyTasksAssignedWhiteBox:
    def test_empty_tasks_client_failure_and_missing_meeting(self):
        email_mod.notify_tasks_assigned(uuid4(), [])

        with patch("app.services.email.get_supabase_client", side_effect=RuntimeError("no db")):
            email_mod.notify_tasks_assigned(uuid4(), [uuid4()])

        db = MagicMock()
        db.table.return_value = _tbl([])
        with patch("app.services.email.get_supabase_client", return_value=db):
            email_mod.notify_tasks_assigned(uuid4(), [uuid4()])

    def test_missing_profile_inapp_err_update_err_and_send_err_and_outer_err(self):
        mid = str(uuid4())
        t1, t2 = str(uuid4()), str(uuid4())
        u_ok, u_no_prof, u_no_email = str(uuid4()), str(uuid4()), str(uuid4())

        # Case A: send_email succeeds, in-app insert fails, mark-sent update fails
        notif = MagicMock()
        notif.insert.return_value.execute.side_effect = [
            MagicMock(data=[{"id": "1"}]),  # email pending ok
            RuntimeError("in-app fail"),    # in-app fails
        ]
        notif.update.return_value.eq.return_value.execute.side_effect = RuntimeError("update sent fail")

        def router_a(name):
            if name == "meetings":
                return _tbl([{"id": mid, "title": "Sync", "workspace_id": "ws-1"}])
            if name == "tasks":
                return _tbl([
                    {"id": t1, "title": "T1", "priority": "urgent", "source_excerpt": "", "external_owner_label": None},
                    {"id": t2, "title": "T2", "priority": "normal", "source_excerpt": "Q", "external_owner_label": None},
                ])
            if name == "task_assignees":
                return _tbl([
                    {"task_id": t1, "user_id": u_ok, "is_primary": True},
                    {"task_id": t2, "user_id": u_no_prof, "is_primary": True},
                ])
            if name == "workspace_members":
                return _tbl([{"user_id": u_ok}, {"user_id": u_no_prof}, {"user_id": u_no_email}])
            if name == "profiles":
                return _tbl([
                    {"id": u_ok, "email": "ok@example.com", "display_name": "OK", "timezone": "UTC"},
                    {"id": u_no_email, "email": "", "display_name": "NoEmail"},
                ])
            if name == "notifications":
                return notif
            return _tbl([])

        db_a = MagicMock()
        db_a.table.side_effect = router_a
        with (
            patch("app.services.email.get_supabase_client", return_value=db_a),
            patch("app.services.email.send_email"),
        ):
            email_mod.notify_tasks_assigned(mid, [t1, t2])

        # Case B: u_no_email skipped, send_email fails and mark-failed update also fails
        notif_b = MagicMock()
        notif_b.insert.return_value.execute.return_value = MagicMock(data=[{"id": "1"}])
        notif_b.update.return_value.eq.return_value.execute.side_effect = RuntimeError("update failed fail")

        def router_b(name):
            if name == "task_assignees":
                return _tbl([
                    {"task_id": t1, "user_id": u_ok, "is_primary": True},
                    {"task_id": t2, "user_id": u_no_email, "is_primary": True},
                ])
            if name == "notifications":
                return notif_b
            return router_a(name)

        db_b = MagicMock()
        db_b.table.side_effect = router_b
        with (
            patch("app.services.email.get_supabase_client", return_value=db_b),
            patch("app.services.email.send_email", side_effect=RuntimeError("smtp down")),
        ):
            email_mod.notify_tasks_assigned(mid, [t1, t2])

        # Case C: outer exception caught
        db_c = MagicMock()
        db_c.table.side_effect = RuntimeError("boom")
        with patch("app.services.email.get_supabase_client", return_value=db_c):
            email_mod.notify_tasks_assigned(mid, [t1])


class TestFollowupRemindersNudgesAndInvitations:
    def test_send_meeting_followup_and_reminder_optional_links(self):
        with patch("app.services.email.send_email", side_effect=[None, RuntimeError("fail")]):
            sent, failed = email_mod.send_meeting_followup(
                ["  ", "a@example.com", "b@example.com"],
                "Subject",
                "<p>H</p>",
                "T",
            )
        assert sent == 1
        assert failed == ["b@example.com"]

        with patch("app.services.email.send_email") as mock_send:
            email_mod.send_meeting_reminder_email(
                to="u@example.com",
                user_name="User",
                meeting_title="Standup",
                starts_at_str="2026-10-27T10:00:00Z",
                conference_url=None,
                meeting_link="",
            )
            mock_send.assert_called_once()

    def test_ics_and_gcal_naive_datetime_and_no_conference(self):
        naive = datetime(2026, 11, 25, 10, 0)
        ics_bad = email_mod.generate_ics_calendar_content(
            uuid4(), "Sync", naive, tz_name="Invalid/TZ", conference_url=None
        )
        assert "URL:" not in ics_bad
        ics_good = email_mod.generate_ics_calendar_content(
            uuid4(), "Sync", naive, tz_name="UTC", conference_url="https://meet.google.com/abc-defg-hij"
        )
        assert "URL:https://meet.google.com/abc-defg-hij" in ics_good

        gcal_bad = email_mod.generate_google_calendar_url("Sync", naive, tz_name="Invalid/TZ", conference_url=None)
        assert "&location=" not in gcal_bad
        gcal_good = email_mod.generate_google_calendar_url("Sync", naive, tz_name="UTC", conference_url=None)
        assert "calendar.google.com" in gcal_good

    def test_send_meeting_schedule_invitations_all_branches(self):
        mid, wid = uuid4(), uuid4()
        uid = str(uuid4())

        # 1. No recipients -> returns (0, []) and covers DB query exceptions (organiser & workspace)
        db_err = MagicMock()
        db_err.table.side_effect = lambda _n: _tbl(side_effect=RuntimeError("db err"))
        with patch("app.services.email.get_supabase_client", return_value=db_err):
            cnt0, rec0 = email_mod.send_meeting_schedule_invitations(
                mid,
                wid,
                "Sync",
                datetime(2026, 11, 25, 10, 0),
                organiser_id=uuid4(),
                participant_user_ids=[uid],
                external_participants=["   ", "invalid"],
            )
        assert cnt0 == 0 and rec0 == []

        # Also organiser_id set with empty profile & workspace rows (744->751, 754->760)
        db_empty_meta = MagicMock()
        db_empty_meta.table.return_value = _tbl([])
        with patch("app.services.email.get_supabase_client", return_value=db_empty_meta):
            cnt_e, rec_e = email_mod.send_meeting_schedule_invitations(
                mid,
                wid,
                "Sync",
                datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc),
                organiser_id=uuid4(),
                participant_user_ids=None,
                external_participants=None,
            )
        assert cnt_e == 0 and rec_e == []

        # 2. Full mix: member without email skipped, external email with '@' where parseaddr returns '',
        # naive dt + invalid recipient tz, 90min duration, no conf/desc,
        # notification insert errors, member send_email failure + failed notification insert error
        u2 = str(uuid4())
        notif_tbl = _tbl(side_effect=RuntimeError("notif err"))

        def table_mix(name):
            if name == "profiles":
                t = MagicMock()
                t.select.return_value = t
                t.in_.return_value = t
                t.eq.return_value = t
                t.limit.return_value = t
                t.execute.return_value = MagicMock(data=[
                    {"id": uid, "email": "mem@example.com", "display_name": "Mem", "timezone": "Invalid/TZ"},
                    {"id": u2, "email": "no-at", "display_name": "Bad"},
                ])
                return t
            if name == "workspaces":
                return _tbl([{"name": "Team"}])
            if name == "notifications":
                return notif_tbl
            return _tbl([])

        db_mix = MagicMock()
        db_mix.table.side_effect = table_mix
        with (
            patch("app.services.email.get_supabase_client", return_value=db_mix),
            patch("app.services.email.send_email", side_effect=[None, RuntimeError("ext fail")]),
        ):
            sent_cnt, sent_rec = email_mod.send_meeting_schedule_invitations(
                mid,
                wid,
                "Sync",
                datetime(2026, 11, 25, 10, 0),
                duration_minutes=90,
                tz_name="UTC",
                conference_url=None,
                description=None,
                organiser_id=None,
                participant_user_ids=[uid, u2],
                external_participants=["mem@example.com", "a@b@c"],
            )
        assert sent_cnt == 1
        assert sent_rec == ["mem@example.com"]

        # Member send_email failure + failed notification insert error (1024-1036)
        with (
            patch("app.services.email.get_supabase_client", return_value=db_mix),
            patch("app.services.email.send_email", side_effect=RuntimeError("member fail")),
        ):
            sent_cnt_f, sent_rec_f = email_mod.send_meeting_schedule_invitations(
                mid, wid, "Sync", datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc),
                participant_user_ids=[uid],
            )
        assert sent_cnt_f == 0 and sent_rec_f == []

        # Also duration < 60 branch
        with (
            patch("app.services.email.get_supabase_client", return_value=db_mix),
            patch("app.services.email.send_email", return_value=None),
        ):
            sent_cnt2, _ = email_mod.send_meeting_schedule_invitations(
                mid,
                wid,
                "Quick Sync",
                datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc),
                duration_minutes=30,
                tz_name="UTC",
                external_participants=["ext2@example.com"],
            )
        assert sent_cnt2 == 1

    def test_process_pre_meeting_reminders_all_branches(self):
        with patch("app.services.email.get_supabase_client", side_effect=RuntimeError("down")):
            assert email_mod.process_pre_meeting_reminders() == 0

        # Empty meetings
        db0 = MagicMock()
        db0.table.return_value = _tbl([])
        with patch("app.services.email.get_supabase_client", return_value=db0):
            assert email_mod.process_pre_meeting_reminders() == 0

        # Outer exception
        db_boom = MagicMock()
        db_boom.table.side_effect = RuntimeError("db err")
        with patch("app.services.email.get_supabase_client", return_value=db_boom):
            assert email_mod.process_pre_meeting_reminders() == 0

        # Complex meetings list covering: no user_ids, no active members, missing email,
        # fallback without meeting_id column, duplicate skip, in-app fallback & error, send failure
        m_nouser = {"id": "m0", "workspace_id": "w1", "organiser_id": None}
        m_noactive = {"id": "m1", "workspace_id": "w1", "organiser_id": "u-gone"}
        m_noemail = {"id": "m2", "workspace_id": "w1", "organiser_id": "u-no-email", "starts_at": "2026-12-01T10:00:00Z"}
        m_dup = {"id": "m3", "workspace_id": "w1", "organiser_id": "u-dup", "starts_at": "2026-12-01T10:00:00Z"}
        m_fail = {"id": "m4", "workspace_id": "w1", "organiser_id": "u-fail", "starts_at": "2026-12-01T10:00:00Z"}

        mp_tbl = MagicMock()
        mp_tbl.select.return_value = mp_tbl
        mp_tbl.eq.return_value = mp_tbl
        mp_tbl.not_.is_.return_value = mp_tbl
        mp_tbl.execute.side_effect = [
            MagicMock(data=[]),                   # m0
            MagicMock(data=[{"user_id": None}]),  # m1
            MagicMock(data=[]),                   # m2
            MagicMock(data=[]),                   # m3
            MagicMock(data=[]),                   # m4
        ]

        wm_tbl = MagicMock()
        wm_tbl.select.return_value = wm_tbl
        wm_tbl.eq.return_value = wm_tbl
        wm_tbl.in_.return_value = wm_tbl
        wm_tbl.execute.side_effect = [
            MagicMock(data=[]),                        # m1 -> no active
            MagicMock(data=[{"user_id": "u-no-email"}]),
            MagicMock(data=[{"user_id": "u-dup"}]),
            MagicMock(data=[{"user_id": "u-fail"}]),
        ]

        prof_tbl = MagicMock()
        prof_tbl.select.return_value = prof_tbl
        prof_tbl.in_.return_value = prof_tbl
        prof_tbl.execute.side_effect = [
            MagicMock(data=[{"id": "u-no-email", "email": None}]),
            MagicMock(data=[{"id": "u-dup", "email": "dup@example.com"}]),
            MagicMock(data=[{"id": "u-fail", "email": "fail@example.com"}]),
        ]

        notif_tbl = MagicMock()
        notif_tbl.insert.return_value.execute.side_effect = [
            RuntimeError("no col"), RuntimeError("dup"),           # m3 (u-dup)
            RuntimeError("no col"), MagicMock(data=[{"id": "1"}]),   # m4 (u-fail) email pending
            RuntimeError("in-app 1"), RuntimeError("in-app 2"),      # m4 (u-fail) in-app
        ]
        notif_tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

        tables = {
            "meetings": _tbl([m_nouser, m_noactive, m_noemail, m_dup, m_fail]),
            "meeting_participants": mp_tbl,
            "workspace_members": wm_tbl,
            "profiles": prof_tbl,
            "notifications": notif_tbl,
        }
        db_complex = MagicMock()
        db_complex.table.side_effect = lambda name: tables.get(name, _tbl([]))
        with (
            patch("app.services.email.get_supabase_client", return_value=db_complex),
            patch("app.services.email.send_meeting_reminder_email", side_effect=RuntimeError("smtp fail")),
        ):
            assert email_mod.process_pre_meeting_reminders() == 0

    def test_process_post_meeting_nudges_all_branches(self):
        with patch("app.services.email.get_supabase_client", side_effect=RuntimeError("down")):
            assert email_mod.process_post_meeting_nudges() == 0

        db0 = MagicMock()
        db0.table.return_value = _tbl([])
        with patch("app.services.email.get_supabase_client", return_value=db0):
            assert email_mod.process_post_meeting_nudges() == 0

        db_boom = MagicMock()
        db_boom.table.side_effect = RuntimeError("boom")
        with patch("app.services.email.get_supabase_client", return_value=db_boom):
            assert email_mod.process_post_meeting_nudges() == 0

        meetings = [
            {"id": "m-done", "workspace_id": "w1", "organiser_id": "u1"},
            {"id": "m-noorg", "workspace_id": "w1", "organiser_id": ""},
            {"id": "m-former", "workspace_id": "w1", "organiser_id": "u-former"},
            {"id": "m-noemail", "workspace_id": "w1", "organiser_id": "u-noemail"},
            {"id": "m-dup", "workspace_id": "w1", "organiser_id": "u-dup"},
            {"id": "m-fail", "workspace_id": "w1", "organiser_id": "u-fail"},
        ]

        wm_tbl = MagicMock()
        wm_tbl.select.return_value = wm_tbl
        wm_tbl.eq.return_value = wm_tbl
        wm_tbl.execute.side_effect = [
            MagicMock(data=[]),             # m-former
            MagicMock(data=[{"user_id": "u-noemail"}]),
            MagicMock(data=[{"user_id": "u-dup"}]),
            MagicMock(data=[{"user_id": "u-fail"}]),
        ]

        prof_tbl = MagicMock()
        prof_tbl.select.return_value = prof_tbl
        prof_tbl.eq.return_value = prof_tbl
        prof_tbl.execute.side_effect = [
            MagicMock(data=[]),  # m-noemail
            MagicMock(data=[{"email": "dup@example.com"}]),
            MagicMock(data=[{"email": "fail@example.com"}]),
        ]

        notif_tbl = MagicMock()
        notif_tbl.insert.return_value.execute.side_effect = [
            RuntimeError("no col"), RuntimeError("dup"),          # m-dup
            RuntimeError("no col"), MagicMock(data=[{"id": "1"}]),  # m-fail email pending
            RuntimeError("in-app 1"), RuntimeError("in-app 2"),     # m-fail in-app
        ]
        notif_tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

        tables = {
            "meetings": _tbl(meetings),
            "transcripts": _tbl([{"meeting_id": "m-done"}]),
            "workspace_members": wm_tbl,
            "profiles": prof_tbl,
            "notifications": notif_tbl,
        }
        db = MagicMock()
        db.table.side_effect = lambda name: tables.get(name, _tbl([]))
        with (
            patch("app.services.email.get_supabase_client", return_value=db),
            patch("app.services.email.send_meeting_transcript_nudge_email", side_effect=RuntimeError("smtp err")),
        ):
            assert email_mod.process_post_meeting_nudges() == 0

    def test_deadline_24h_reminders_all_branches(self):
        # Priorities high / normal & empty board_url / source_excerpt
        with patch("app.services.email.send_email") as mock_send:
            email_mod.send_task_deadline_reminder_email(
                to="a@b.com", user_name="A", task_title="T",
                deadline_utc_str="2026-10-28T12:00:00Z", priority="high",
                source_excerpt=None, board_url="",
            )
            email_mod.send_task_deadline_reminder_email(
                to="a@b.com", user_name="A", task_title="T",
                deadline_utc_str="2026-10-28T12:00:00Z", priority="normal",
                source_excerpt="Quote", board_url="https://app.example/board",
            )
        assert mock_send.call_count == 2

        with patch("app.services.email.get_supabase_client", side_effect=RuntimeError("down")):
            assert email_mod.process_deadline_24h_reminders() == 0

        # Empty tasks
        db0 = MagicMock()
        db0.table.return_value = _tbl([])
        with patch("app.services.email.get_supabase_client", return_value=db0):
            assert email_mod.process_deadline_24h_reminders() == 0

        # Only external tasks
        db_ext = MagicMock()
        db_ext.table.return_value = _tbl([{"id": "t1", "external_owner_label": "Vendor"}])
        with patch("app.services.email.get_supabase_client", return_value=db_ext):
            assert email_mod.process_deadline_24h_reminders() == 0

        # No assignees
        def r_no_ass(name):
            return _tbl([{"id": "t1", "workspace_id": "w1"}]) if name == "tasks" else _tbl([])

        db_na = MagicMock()
        db_na.table.side_effect = r_no_ass
        with patch("app.services.email.get_supabase_client", return_value=db_na):
            assert email_mod.process_deadline_24h_reminders() == 0

        # Assignees with missing user_id / missing workspace_ids
        def r_empty_ids(name):
            if name == "tasks":
                return _tbl([{"id": "t1", "workspace_id": None}])
            if name == "task_assignees":
                return _tbl([{"task_id": "t1", "user_id": None}])
            return _tbl([])

        db_ei = MagicMock()
        db_ei.table.side_effect = r_empty_ids
        with patch("app.services.email.get_supabase_client", return_value=db_ei):
            assert email_mod.process_deadline_24h_reminders() == 0

        # Full edge mix: empty t_id/u_id, duplicate pair, unknown task, inactive member,
        # missing email, in-app insert fail, send_email fail
        notif_d24 = MagicMock()
        notif_d24.insert.return_value.execute.side_effect = [
            MagicMock(data=[{"id": "1"}]),  # email pending ok
            RuntimeError("in-app fail"),    # in-app error swallowed
        ]
        notif_d24.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

        def r_mix(name):
            if name == "tasks":
                return _tbl([
                    {"id": "t-ok", "workspace_id": "w1", "title": "T", "deadline_utc": "2026-10-28T12:00:00Z"},
                    {"id": "t-nomem", "workspace_id": "w1", "title": "T2", "deadline_utc": "2026-10-28T12:00:00Z"},
                    {"id": "t-noemail", "workspace_id": "w1", "title": "T3", "deadline_utc": "2026-10-28T12:00:00Z"},
                ])
            if name == "task_assignees":
                return _tbl([
                    {"task_id": None, "user_id": "u1"},
                    {"task_id": "t-ok", "user_id": "u1"},
                    {"task_id": "t-ok", "user_id": "u1"},          # duplicate pair
                    {"task_id": "t-missing", "user_id": "u1"},     # missing task
                    {"task_id": "t-nomem", "user_id": "u-gone"},   # non-member
                    {"task_id": "t-noemail", "user_id": "u-ne"},   # no email
                ])
            if name == "workspace_members":
                return _tbl([{"workspace_id": "w1", "user_id": "u1"}, {"workspace_id": "w1", "user_id": "u-ne"}])
            if name == "profiles":
                return _tbl([
                    {"id": "u1", "email": "u1@example.com", "display_name": "U1"},
                    {"id": "u-ne", "email": ""},
                ])
            if name == "notifications":
                return notif_d24
            return _tbl([])

        db_mix = MagicMock()
        db_mix.table.side_effect = r_mix
        with (
            patch("app.services.email.get_supabase_client", return_value=db_mix),
            patch("app.services.email.send_task_deadline_reminder_email", side_effect=RuntimeError("smtp down")),
        ):
            assert email_mod.process_deadline_24h_reminders() == 0

        # Outer exception
        db_boom = MagicMock()
        db_boom.table.side_effect = RuntimeError("boom")
        with patch("app.services.email.get_supabase_client", return_value=db_boom):
            assert email_mod.process_deadline_24h_reminders() == 0
