"""
Comprehensive white-box tests for:
- app/api/chat.py
- app/api/meeting_automation.py
"""
from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.main import app
from app.schemas.chat import ChatResponse


client = TestClient(app)


def _q(data=None, count=None, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "neq", "in_", "is_", "lt", "lte", "gte", "ilike", "order", "range", "limit", "insert", "update", "upsert", "delete"):
        getattr(q, m).return_value = q
    not_proxy = MagicMock()
    for m in ("is_", "eq", "in_"):
        getattr(not_proxy, m).return_value = q
    q.not_ = not_proxy
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data if data is not None else [], count=count)
    return q


class TestChatRouterWhiteBox:
    def test_chat_helpers_ssrf_streaming_and_link_preview(self, monkeypatch):
        from app.api.chat import (
            ChatRequest,
            _clean_meta_text,
            _persist_chat_turn,
            _sanitize_http_url,
            _validate_chat_request,
            is_safe_url,
        )
        import asyncio

        assert _clean_meta_text(None) is None
        assert _clean_meta_text("  Hi &amp; Bye ") == "Hi & Bye"
        assert _sanitize_http_url("   ", "https://example.com") is None
        assert _sanitize_http_url("ftp://example.com/a", "https://example.com") is None
        assert _sanitize_http_url("/img.png", "https://example.com/p") == "https://example.com/img.png"

        assert is_safe_url("https:///path") is False
        with patch("app.api.chat.socket.getaddrinfo", return_value=[]):
            assert is_safe_url("https://example.com") is False
        with patch("app.api.chat.socket.getaddrinfo", side_effect=OSError("dns err")):
            assert is_safe_url("https://example.com") is False
        with patch("app.api.chat.urlparse", side_effect=ValueError("bad url")):
            assert is_safe_url("https://example.com") is False
        with patch("app.api.chat.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("8.8.8.8", 0))]):
            assert is_safe_url("https://example.com") is True

        # _persist_chat_turn: None session_id early return, custom-title else update, and DB exception swallowed
        _persist_chat_turn(None, None, "q", ChatResponse(answer="a"))
        db_p = MagicMock()
        db_p.table.return_value = _q([])
        with patch("app.api.chat.get_supabase_client", return_value=db_p):
            _persist_chat_turn(uuid4(), {"title": "Custom Topic"}, "short q", ChatResponse(answer="ok"))
        db_p.table.side_effect = RuntimeError("db err")
        with patch("app.api.chat.get_supabase_client", return_value=db_p):
            _persist_chat_turn(uuid4(), {"title": "New Chat"}, "long query " * 5, ChatResponse(answer="ok"))

        # _validate_chat_request: private meeting organiser & participant & DB error fallback & blank query
        wid, mid, uid, other_uid = uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        req = ChatRequest(workspace_id=wid, mode="meetings", meeting_id=mid, query="hello")
        db_v = MagicMock()
        db_v.table.side_effect = lambda n: (
            _q([{"id": str(mid), "workspace_id": str(wid), "visibility": "private", "organiser_id": str(uid), "lifecycle": "active"}])
            if n == "meetings" else _q([{"id": "p1"}])
        )
        with patch("app.api.chat.require_role", return_value="member"), \
             patch("app.api.chat.get_supabase_client", return_value=db_v):
            q_out, _ = asyncio.run(_validate_chat_request(req, user))
            assert q_out == "hello"

        db_v.table.side_effect = lambda n: (
            _q([{"id": str(mid), "workspace_id": str(wid), "visibility": "private", "organiser_id": str(other_uid), "lifecycle": "active"}])
            if n == "meetings" else _q([{"id": "p1"}])
        )
        with patch("app.api.chat.require_role", return_value="member"), \
             patch("app.api.chat.get_supabase_client", return_value=db_v):
            q_out, _ = asyncio.run(_validate_chat_request(req, user))
            assert q_out == "hello"

        db_v.table.side_effect = RuntimeError("transient")
        with patch("app.api.chat.require_role", return_value="member"), \
             patch("app.api.chat.get_supabase_client", return_value=db_v):
            with pytest.raises(HTTPException) as unavailable:
                asyncio.run(_validate_chat_request(req, user))
            assert unavailable.value.status_code == 503

        with patch("app.api.chat.require_role", return_value="member"):
            with pytest.raises(HTTPException) as exc_q:
                asyncio.run(_validate_chat_request(SimpleNamespace(workspace_id=wid, meeting_id=None, session_id=None, query="   "), user))
            assert exc_q.value.status_code == 422

        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # /message non-HTTP exception -> 500; /message/stream non-meetings -> 400; stream error event
            with patch("app.api.chat._validate_chat_request", new=AsyncMock(return_value=("hi", None))), \
                 patch("app.api.chat.answer_workspace_chat", side_effect=RuntimeError("llm down")):
                assert client.post("/api/chat/message", json={"workspace_id": str(wid), "mode": "meetings", "query": "hi"}).status_code == 500

            with patch("app.api.chat._validate_chat_request", new=AsyncMock(return_value=("hi", None))):
                assert client.post("/api/chat/message/stream", json={"workspace_id": str(wid), "mode": "workspace", "query": "hi"}).status_code == 400

            def broken_stream(**_kw):
                yield {"type": "token", "text": "a"}
                raise RuntimeError("mid stream error")

            with patch("app.api.chat._validate_chat_request", new=AsyncMock(return_value=("hi", None))), \
                 patch("app.api.chat.stream_workspace_chat", side_effect=broken_stream):
                r_st = client.post("/api/chat/message/stream", json={"workspace_id": str(wid), "mode": "meetings", "query": "hi"})
                assert r_st.status_code == 200 and '"type": "error"' in r_st.text

            # github access, github confirm, slack confirm, list_chat_meetings fallback (dev & prod)
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.chat_access", return_value={"configured": False, "repositories": []}):
                assert client.get(f"/api/chat/workspaces/{wid}/github/access").status_code == 200

            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.confirm_draft", new=AsyncMock(return_value=ChatResponse(answer="ok"))):
                assert client.post(f"/api/chat/workspaces/{wid}/github/drafts/{uuid4()}/confirm").status_code == 200

            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.confirm_slack_draft", return_value=ChatResponse(answer="sl")):
                assert client.post(f"/api/chat/workspaces/{wid}/slack/drafts/{uuid4()}/confirm").status_code == 200

            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", side_effect=RuntimeError("db down")):
                assert client.get(f"/api/chat/workspaces/{wid}/meetings").json() == []

            from app.core.deps import DEV_USER_ID
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=DEV_USER_ID, email="dev@e.com")
            monkeypatch.setattr(settings, "ENVIRONMENT", "development")
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", side_effect=RuntimeError("db down")):
                assert len(client.get(f"/api/chat/workspaces/{wid}/meetings").json()) == 2
            monkeypatch.setattr(settings, "ENVIRONMENT", "production")
            app.dependency_overrides[get_current_user] = lambda: user

            # link-preview rich mode disabled & enabled (redirect without location, loop exhausted, non-200, non-html, iter_bytes + OG tags)
            with patch("app.api.chat.is_safe_url", return_value=True):
                assert client.get("/api/chat/link-preview?url=https://example.com").json()["url"] == "https://example.com"

            fake_http = MagicMock()
            fake_http.__enter__.return_value = fake_http
            with patch("app.api.chat.ENABLE_RICH_LINK_PREVIEWS", True), \
                 patch("app.api.chat.is_safe_url", return_value=True), \
                 patch("app.api.chat.httpx.Client", return_value=fake_http):
                fake_http.get.return_value = MagicMock(status_code=302, headers={})
                assert client.get("/api/chat/link-preview?url=https://example.com").json()["title"] is None

                fake_http.get.return_value = MagicMock(status_code=302, headers={"location": "https://example.com/2"})
                assert client.get("/api/chat/link-preview?url=https://example.com").json()["title"] is None

                with patch("app.api.chat.is_safe_url", side_effect=[True, False]):
                    assert client.get("/api/chat/link-preview?url=https://example.com").status_code == 400

                fake_http.get.return_value = MagicMock(status_code=404, headers={})
                assert client.get("/api/chat/link-preview?url=https://example.com").json()["title"] is None

                fake_http.get.return_value = MagicMock(status_code=200, headers={"content-type": "application/json"})
                assert client.get("/api/chat/link-preview?url=https://example.com").json()["title"] is None

                # iter_bytes path + OG tags
                stream_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
                del stream_resp.text
                stream_resp.iter_bytes.return_value = [
                    b'<html><meta property="og:title" content="T &amp; 1"><meta property="og:description" content="D">'
                    b'<meta property="og:image" content="/og.png"></html>',
                ]
                fake_http.get.return_value = stream_resp
                r_og = client.get("/api/chat/link-preview?url=https://example.com")
                assert r_og.status_code == 200 and r_og.json()["title"] == "T & 1"
        finally:
            app.dependency_overrides.clear()

    def test_sessions_delete_messages_channels_search_groups_and_pins(self):
        wid, cid, mid, sid, uid, other_uid = uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            db = MagicMock()
            # 1. delete_chat_message branches: missing, invalid conv, non-workspace, non-private-member, 403, attachment err/retry
            db.table.return_value = _q([])
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/messages/{mid}").status_code == 404

            db.table.side_effect = lambda n: _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(wid), "sender_id": str(other_uid), "deleted_at": None}]) if n == "messages" else _q([])
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/messages/{mid}").status_code == 404

            db.table.side_effect = lambda n: (
                _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(wid), "sender_id": str(other_uid), "deleted_at": None}]) if n == "messages"
                else (_q([{"id": str(cid), "workspace_id": str(wid), "type": "channel", "is_private": False}]) if n == "conversations" else _q([]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/messages/{mid}").status_code == 404

            db.table.side_effect = lambda n: (
                _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(wid), "sender_id": str(other_uid), "deleted_at": None}]) if n == "messages"
                else (_q([{"id": str(cid), "workspace_id": str(wid), "type": "dm", "is_private": True}]) if n == "conversations"
                      else (_q([{"role": "admin"}]) if n == "workspace_members" else _q([])))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/messages/{mid}").status_code == 404

            db.table.side_effect = lambda n: (
                _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(wid), "sender_id": str(other_uid), "deleted_at": None}]) if n == "messages"
                else (_q([{"id": str(cid), "workspace_id": str(wid), "type": "channel", "is_private": False}]) if n == "conversations"
                      else (_q([{"role": "member"}]) if n == "workspace_members" else _q([])))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/messages/{mid}").status_code == 403

            att_q = MagicMock()
            for m in ("select", "eq", "delete"):
                getattr(att_q, m).return_value = att_q
            att_q.execute.side_effect = [
                MagicMock(data=[{"id": "a1", "storage_path": f"{wid}/{cid}/ok.png"}, {"id": "a2", "storage_path": f"{wid}/{cid}/fail.png"}]),
                RuntimeError("row del err"),
            ]
            db.storage.from_.return_value.remove.side_effect = [{}, {"error": "storage err"}]
            db.table.side_effect = lambda n: (
                _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(wid), "sender_id": str(uid), "deleted_at": "2026-12-01"}]) if n == "messages"
                else (_q([{"id": str(cid), "workspace_id": str(wid), "type": "channel", "is_private": False}]) if n == "conversations"
                      else (_q([{"role": "member"}]) if n == "workspace_members" else att_q))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                r_del = client.delete(f"/api/chat/messages/{mid}")
                assert r_del.status_code == 200 and r_del.json()["pending_storage_cleanup"] is True

            # 2. Sessions CRUD (/sessions, POST, GET/{id}, DELETE/{id})
            db.storage.from_.return_value.remove.side_effect = None
            db.table.side_effect = RuntimeError("db err")
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.get(f"/api/chat/sessions?workspace_id={wid}").json() == []
                assert client.post("/api/chat/sessions", json={"workspace_id": str(wid)}).status_code == 500

            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post("/api/chat/sessions", json={"workspace_id": str(wid)}).status_code == 500
                assert client.get(f"/api/chat/sessions/{sid}").status_code == 404
                assert client.delete(f"/api/chat/sessions/{sid}").status_code == 404

            s_row = {"id": str(sid), "workspace_id": str(wid), "user_id": str(uid), "title": "S", "selected_meeting_id": None, "created_at": "2026-12-01", "updated_at": "2026-12-01"}
            db.table.side_effect = lambda n: _q([s_row]) if n == "chat_sessions" else _q([])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post("/api/chat/sessions", json={"workspace_id": str(wid)}).status_code == 201
                assert client.get(f"/api/chat/sessions/{sid}").status_code == 200
                assert client.delete(f"/api/chat/sessions/{sid}").status_code == 204

            # 3. Discover, update, members, join, remove channel endpoints
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.get(f"/api/chat/workspaces/{wid}/channels/discover").json() == []

            ch_row = {"id": str(cid), "workspace_id": str(wid), "type": "channel", "name": "general", "topic": "Ops", "description": "All", "is_private": False, "created_at": "2026-12-01", "updated_at": "2026-12-01", "created_by": str(uid)}
            db.table.side_effect = lambda n: _q([ch_row]) if n == "conversations" else _q([{"conversation_id": str(cid), "user_id": str(uid)}])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/chat/workspaces/{wid}/channels/discover?q=gen").json()) == 1
                assert client.get(f"/api/chat/workspaces/{wid}/channels/discover?q=nomatch").json() == []

            # Patch #general invalid rules + creator/admin check + private toggle
            db.table.side_effect = lambda n: (
                _q([ch_row]) if n == "conversations"
                else (_q([{"role": "member"}]) if n == "workspace_members" else _q([]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"name": "new-name"}).status_code == 400
                assert client.patch(f"/api/chat/channels/{cid}", json={"is_private": True}).status_code == 400
                assert client.patch(f"/api/chat/channels/{cid}", json={"name": "!!!"}).status_code == 422

            ch_custom = {**ch_row, "name": "eng", "created_by": str(uid)}
            conv_q = MagicMock()
            for m in ("select", "eq", "neq", "update"):
                getattr(conv_q, m).return_value = conv_q
            conv_q.execute.side_effect = [MagicMock(data=[ch_custom]), MagicMock(data=[]), MagicMock(data=[]), MagicMock(data=[ch_custom])]
            db.table.side_effect = lambda n: (
                conv_q if n == "conversations" else (_q([{"role": "admin"}]) if n == "workspace_members" else _q([]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"name": "eng2", "topic": "T", "description": "D", "is_private": True}).status_code == 200

            # Get/Add/Join/Remove channel members
            db.table.side_effect = lambda n: (
                _q([ch_custom]) if n == "conversations"
                else (_q([{"role": "admin"}]) if n == "workspace_members"
                      else (_q([{"conversation_id": str(cid), "user_id": str(uid), "joined_at": "2026-12-01", "last_read_at": "", "profiles": {"display_name": "U", "email": "u@e.com"}}]) if n == "conversation_members" else _q([])))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/chat/channels/{cid}/members").json()) == 1
                assert client.post(f"/api/chat/channels/{cid}/members", json={"user_id": str(other_uid)}).json()["status"] == "already_member"
                assert client.post(f"/api/chat/channels/{cid}/join").json()["joined"] is True
                assert client.delete(f"/api/chat/channels/{cid}/members/{other_uid}").status_code == 200

            # Private sole member cannot leave
            ch_priv = {**ch_custom, "is_private": True}
            db.table.side_effect = lambda n: (
                _q([ch_priv]) if n == "conversations"
                else (_q([{"role": "admin"}]) if n == "workspace_members" else _q([{"user_id": str(uid)}]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post(f"/api/chat/channels/{cid}/join").status_code == 403
                assert client.delete(f"/api/chat/channels/{cid}/members/{uid}").status_code == 400

            # 4. Search, Group conversations, Pin/Unpin/List pins
            db.table.side_effect = lambda n: (
                _q([ch_custom]) if n == "conversations"
                else (_q([{"conversation_id": str(cid)}]) if n == "conversation_members"
                      else (_q([{"id": str(mid), "conversation_id": str(cid), "sender_id": str(uid), "content": "Deploy ready", "created_at": "2026-12-01", "is_sticker": False}]) if n == "messages"
                            else (_q([{"id": str(uid), "display_name": "Alice"}]) if n == "profiles" else _q([]))))
            )
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/chat/workspaces/{wid}/search?q=Deploy").json()) == 1
                assert client.get(f"/api/chat/workspaces/{wid}/search?q=%20").json() == []

            db.table.side_effect = lambda n: _q([{"user_id": str(uid)}, {"user_id": str(other_uid)}]) if n == "workspace_members" else _q([{"id": str(cid), "created_at": "2026-12-01"}])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post(f"/api/chat/workspaces/{wid}/group-conversations", json={"participant_ids": [str(other_uid), str(other_uid)]}).status_code == 400
                assert client.post(f"/api/chat/workspaces/{wid}/group-conversations", json={"participant_ids": [str(other_uid), str(uuid4())]}).status_code == 400

            u3 = uuid4()
            db.table.side_effect = lambda n: (
                _q([{"user_id": str(uid)}, {"user_id": str(other_uid)}, {"user_id": str(u3)}]) if n == "workspace_members"
                else _q([{"id": str(cid), "created_at": "2026-12-01"}])
            )
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post(f"/api/chat/workspaces/{wid}/group-conversations", json={"participant_ids": [str(other_uid), str(u3)], "name": "Squad"}).status_code == 201

            pin_id = uuid4()
            db.table.side_effect = lambda n: (
                _q([{"id": str(mid), "workspace_id": str(wid), "conversation_id": str(cid), "sender_id": str(uid), "content": "Pinned", "created_at": "2026-12-01", "is_sticker": False, "deleted_at": None}]) if n == "messages"
                else (_q([ch_custom]) if n == "conversations"
                      else (_q([{"role": "member"}]) if n == "workspace_members"
                            else (_q([{"user_id": str(uid)}]) if n == "conversation_members"
                                  else (_q([{"id": str(pin_id), "workspace_id": str(wid), "conversation_id": str(cid), "message_id": str(mid), "pinned_by": str(uid), "created_at": "2026-12-01"}]) if n == "conversation_pins"
                                        else _q([{"id": str(uid), "display_name": "Alice"}])))))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post(f"/api/chat/messages/{mid}/pin").status_code == 200
                assert len(client.get(f"/api/chat/conversations/{cid}/pins").json()) == 1
                assert client.delete(f"/api/chat/messages/{mid}/pin").status_code == 200

            # 5. All remaining Chat edge branches (channels 404/400/403/409, search conv scope, pins 404/insert/empty)
            db.table.return_value = _q([])
            db.table.side_effect = None
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"topic": "x"}).status_code == 404
                assert client.post(f"/api/chat/channels/{cid}/join").status_code == 404
                assert client.post(f"/api/chat/messages/{mid}/pin").status_code == 404
                assert client.delete(f"/api/chat/messages/{mid}/pin").status_code == 404
                assert client.get(f"/api/chat/conversations/{cid}/pins").status_code == 404

            # Non-channel type -> 400; non-workspace-member -> 404; non-private-member -> 404
            db.table.side_effect = lambda n: _q([{**ch_custom, "type": "dm"}]) if n == "conversations" else _q([])
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"topic": "x"}).status_code == 400
                assert client.post(f"/api/chat/channels/{cid}/join").status_code == 400
                assert client.get(f"/api/chat/conversations/{cid}/pins").status_code == 404

            db.table.side_effect = lambda n: _q([ch_custom]) if n == "conversations" else _q([])
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"topic": "x"}).status_code == 404
                assert client.post(f"/api/chat/channels/{cid}/join").status_code == 404

            db.table.side_effect = lambda n: _q([{**ch_custom, "is_private": True}]) if n == "conversations" else (_q([{"role": "member"}]) if n == "workspace_members" else _q([]))
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"topic": "x"}).status_code == 404

            # Not creator & not admin on update -> 403; duplicate channel name -> 409; no-op update; insert member; private invite 403; remove non-member 404; leave #general 400; remove self non-admin 403; remove creator 400
            ch_other_creator = {**ch_custom, "created_by": str(other_uid)}
            db.table.side_effect = lambda n: (
                _q([ch_other_creator]) if n == "conversations"
                else (_q([{"role": "member"}]) if n == "workspace_members" else _q([{"user_id": str(uid)}]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"topic": "x"}).status_code == 403
                assert client.delete(f"/api/chat/channels/{cid}/members/{other_uid}").status_code == 403

            db.table.side_effect = lambda n: (
                _q([ch_custom]) if n == "conversations"
                else (_q([{"role": "admin"}]) if n == "workspace_members" else _q([]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.patch(f"/api/chat/channels/{cid}", json={"name": "dup"}).status_code == 409
                assert client.patch(f"/api/chat/channels/{cid}", json={"is_private": False}).status_code == 200
                assert client.post(f"/api/chat/channels/{cid}/members", json={"user_id": str(other_uid)}).status_code == 200
                assert client.post(f"/api/chat/channels/{cid}/join").status_code == 200
                assert client.delete(f"/api/chat/channels/{cid}/members/{other_uid}").status_code == 404

            # Not in workspace on add_channel_member -> 400; cannot leave #general -> 400; cannot remove creator -> 400
            wm_chk = MagicMock()
            for m in ("select", "eq"):
                getattr(wm_chk, m).return_value = wm_chk
            wm_chk.execute.side_effect = [MagicMock(data=[{"role": "admin"}]), MagicMock(data=[])]
            db.table.side_effect = lambda n: _q([ch_custom]) if n == "conversations" else (wm_chk if n == "workspace_members" else _q([]))
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.post(f"/api/chat/channels/{cid}/members", json={"user_id": str(other_uid)}).status_code == 400

            db.table.side_effect = lambda n: _q([ch_row]) if n == "conversations" else (_q([{"role": "member"}]) if n == "workspace_members" else _q([{"user_id": str(uid)}]))
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/channels/{cid}/members/{uid}").status_code == 400

            db.table.side_effect = lambda n: _q([ch_other_creator]) if n == "conversations" else (_q([{"role": "admin"}]) if n == "workspace_members" else _q([{"user_id": str(other_uid)}]))
            with patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.delete(f"/api/chat/channels/{cid}/members/{other_uid}").status_code == 400

            # discover error -> 500; get/delete session error -> 500; search scoped wrong workspace -> 404; search empty messages -> []
            db.table.side_effect = RuntimeError("db boom")
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.get(f"/api/chat/workspaces/{wid}/channels/discover").status_code == 500
                assert client.get(f"/api/chat/sessions/{sid}").status_code == 500
                assert client.delete(f"/api/chat/sessions/{sid}").status_code == 500

            db.table.side_effect = lambda n: _q([ch_custom]) if n == "conversations" else (_q([{"role": "member"}]) if n == "workspace_members" else _q([]))
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.get(f"/api/chat/workspaces/{uuid4()}/search?q=x&conversation_id={cid}").status_code == 404
                assert client.get(f"/api/chat/workspaces/{wid}/search?q=x&conversation_id={cid}").json() == []
                assert client.get(f"/api/chat/workspaces/{wid}/search?q=x").json() == []

            db.table.side_effect = lambda n: _q([]) if n in ("conversations", "conversation_members") else _q([])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db):
                assert client.get(f"/api/chat/workspaces/{wid}/search?q=x").json() == []
        finally:
            app.dependency_overrides.clear()


class TestMeetingAutomationWhiteBox:
    def test_automation_status_ingest_capture_webhooks_and_feed_branches(self, monkeypatch):
        wid, mid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="org@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. automation/status DB lookup error & success with Google Calendar connected
            db = MagicMock()
            db.table.side_effect = lambda n: (
                _q(side_effect=RuntimeError("cal err")) if n == "calendar_connections" else _q([], count=2)
            )
            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db):
                r_st = client.get(f"/api/meetings/automation/status?workspace_id={wid}")
                assert r_st.status_code == 200

            db.table.side_effect = lambda n: (
                _q([{"account_email": "cal@e.com", "sync_enabled": True}]) if n == "calendar_connections"
                else _q(side_effect=RuntimeError("mtg count err"))
            )
            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db):
                assert client.get(f"/api/meetings/automation/status?workspace_id={wid}").status_code == 500

            # 2. _resolve_speaker_name fallback & _build_conference_url variants
            from app.api.meeting_automation import ProviderType, _build_conference_url, _conference_key, _resolve_speaker_name

            db_sp = MagicMock()
            db_sp.table.return_value = _q([{"display_name": "", "email": "alice@e.com"}])
            assert _resolve_speaker_name(db_sp, user) == "alice"
            db_sp.table.side_effect = RuntimeError("fail")
            assert _resolve_speaker_name(db_sp, user) == "org"

            assert "zoom.us/j/" in _build_conference_url(ProviderType.ZOOM, mid, None)
            assert "meet.google.com/" in _build_conference_url(ProviderType.GOOGLE_MEET, mid, None)
            assert "teams.microsoft.com/" in _build_conference_url(ProviderType.TEAMS, mid, None)
            assert _conference_key("https://app.zoom.us/wc/join/123456789?pwd=x") == ("zoom.us", "123456789")
            assert _conference_key("https://teams.live.com/meet/abc")[0] == "teams"

            # 3. _ingest_and_extract_meeting: llm not configured 503, WEBVTT fallback to .txt, DB failures & rollbacks, extraction failed 502
            from app.parsers.clean import TranscriptParseError
            from app.api.meeting_automation import _extract_live_capture, _ingest_and_extract_meeting

            with patch("app.api.meeting_automation.llm_is_configured", return_value=False):
                with pytest.raises(HTTPException) as exc_503:
                    _ingest_and_extract_meeting(
                        client=MagicMock(), user=user, workspace_id=wid, provider=ProviderType.ZOOM,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="A: hi",
                        file_stem="rec", auto_extract=True,
                    )
                assert exc_503.value.status_code == 503

            with patch("app.api.meeting_automation.llm_is_configured", return_value=True), \
                 patch("app.api.meeting_automation.parse_transcript", side_effect=[TranscriptParseError("vtt bad"), TranscriptParseError("txt bad")]):
                with pytest.raises(HTTPException) as exc_422:
                    _ingest_and_extract_meeting(
                        client=MagicMock(), user=user, workspace_id=wid, provider=ProviderType.ZOOM,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="WEBVTT\nbad",
                        file_stem="rec", auto_extract=True,
                    )
                assert exc_422.value.status_code == 422

            # Meeting insert error -> 500; rollback failure -> 500
            db_ins = MagicMock()
            db_ins.table.side_effect = lambda n: _q(side_effect=RuntimeError("ins fail")) if n == "meetings" else _q([])
            with patch("app.api.meeting_automation.llm_is_configured", return_value=True):
                with pytest.raises(HTTPException) as exc_ins:
                    _ingest_and_extract_meeting(
                        client=db_ins, user=user, workspace_id=wid, provider=ProviderType.GOOGLE_MEET,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="Alice: Hi",
                        file_stem="rec", auto_extract=True,
                    )
                assert exc_ins.value.status_code == 500

            db_rb = MagicMock()
            db_rb.table.side_effect = lambda n: _q(side_effect=RuntimeError("tr fail")) if n == "transcripts" else _q([])
            with patch("app.api.meeting_automation.llm_is_configured", return_value=True):
                with pytest.raises(HTTPException):
                    _ingest_and_extract_meeting(
                        client=db_rb, user=user, workspace_id=wid, provider=ProviderType.GOOGLE_MEET,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="Alice: Hi",
                        file_stem="rec", auto_extract=False,
                    )

            # Extraction finishes with status == 'failed' -> 502 with error_code
            db_fail = MagicMock()
            db_fail.table.side_effect = lambda n: (
                _q([{"status": "failed"}]) if n == "meetings"
                else (_q([{"error_code": "BEDROCK_TIMEOUT"}]) if n == "llm_runs" else _q([]))
            )
            with patch("app.api.meeting_automation.llm_is_configured", return_value=True), \
                 patch("app.api.meeting_automation.run_extraction"):
                with pytest.raises(HTTPException) as exc_502:
                    _ingest_and_extract_meeting(
                        client=db_fail, user=user, workspace_id=wid, provider=ProviderType.GOOGLE_MEET,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="Alice: Hi",
                        file_stem="rec", auto_extract=True,
                    )
                assert exc_502.value.status_code == 502 and "BEDROCK_TIMEOUT" in exc_502.value.detail

            # _extract_live_capture branches: missing/non-processing vs permission error -> marks failed
            db_cap = MagicMock()
            db_cap.table.return_value = _q([])
            with patch("app.api.meeting_automation.get_supabase_client", return_value=db_cap), \
                 patch("app.api.meeting_automation.require_role", return_value="organiser"):
                _extract_live_capture(mid, wid, user)

            with patch("app.api.meeting_automation.get_supabase_client", return_value=db_cap), \
                 patch("app.api.meeting_automation.require_role", side_effect=HTTPException(403, "no")):
                _extract_live_capture(mid, wid, user)

            # 4. Webhooks (Zoom invalid JSON + url validation + event, Teams validationToken + normal) & Feed (empty, populated, 500)
            monkeypatch.setattr(settings, "ZOOM_WEBHOOK_SECRET", "zoom-sec", raising=False)
            assert client.post("/api/meetings/automation/webhook/zoom", content=b"not-json").json()["status"] == "ignored"
            val = client.post("/api/meetings/automation/webhook/zoom", json={"event": "endpoint.url_validation", "payload": {"plainToken": "abc"}})
            expected_hmac = hmac.new(b"zoom-sec", b"abc", hashlib.sha256).hexdigest()
            assert val.json()["encryptedToken"] == expected_hmac
            assert client.post("/api/meetings/automation/webhook/zoom", json={"event": "recording.completed"}).json()["status"] == "received"

            assert client.post("/api/meetings/automation/webhook/teams?validationToken=tok123").text == "tok123"
            assert client.post("/api/meetings/automation/webhook/teams").text == "Received"

            db_feed = MagicMock()
            db_feed.table.return_value = _q([])
            with patch("app.api.meeting_automation.require_role", return_value="member"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_feed):
                assert client.get(f"/api/meetings/automation/feed?workspace_id={wid}").json() == []

            db_feed.table.side_effect = RuntimeError("feed err")
            with patch("app.api.meeting_automation.require_role", return_value="member"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_feed):
                assert client.get(f"/api/meetings/automation/feed?workspace_id={wid}").status_code == 500

            # 5. Extension workspaces, capture status 404/200, capture start, upload branches
            db_ext = MagicMock()
            db_ext.table.side_effect = lambda n: (
                _q([{"workspace_id": str(wid), "role": "organiser", "workspaces": {"name": "Beta"}}]) if n == "workspace_members" else _q([])
            )
            with patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext):
                assert len(client.get("/api/meetings/automation/extension-workspaces").json()["workspaces"]) == 1

            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext):
                assert client.get(f"/api/meetings/automation/extension-capture/{mid}?workspace_id={wid}").status_code == 404

            db_ext.table.side_effect = lambda n: _q([{"id": str(mid), "title": "Meet", "starts_at": "2026-12-01T10:00:00Z", "conference_url": "https://meet.google.com/abc-defg-hij", "ai_processing": True, "status": "draft"}]) if n == "meetings" else _q([{"id": "c1"}])
            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext):
                assert client.get(f"/api/meetings/automation/extension-capture/{mid}?workspace_id={wid}").json()["status"] == "draft"
                assert client.post("/api/meetings/automation/extension-capture", json={
                    "workspace_id": str(wid), "capture_id": str(mid), "provider": "google_meet",
                    "title": "Sync", "timezone": "UTC", "conference_url": "https://meet.google.com/abc-defg-hij", "ai_attestation": False,
                }).status_code == 422
                assert client.post("/api/meetings/automation/extension-capture", json={
                    "workspace_id": str(wid), "capture_id": str(mid), "provider": "google_meet",
                    "title": "Sync", "timezone": "UTC", "conference_url": "https://bad.example.com/x", "ai_attestation": True,
                }).status_code == 422
                assert client.post("/api/meetings/automation/extension-capture", json={
                    "workspace_id": str(wid), "capture_id": str(mid), "provider": "google_meet",
                    "title": "Sync", "timezone": "UTC", "conference_url": "https://meet.google.com/abc-defg-hij", "ai_attestation": True,
                }).status_code == 409  # already has transcript because _q returned c1 for transcripts too!

            db_ext2 = MagicMock()
            db_ext2.table.side_effect = lambda n: (
                _q([{"id": str(mid), "title": "Meet", "starts_at": "2026-12-01T10:00:00Z", "conference_url": "https://meet.google.com/abc-defg-hij", "ai_processing": True, "status": "draft"}])
                if n == "meetings" else (_q([{"id": "c1"}]) if n == "consents" else _q([]))
            )
            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext2):
                assert client.post("/api/meetings/automation/extension-capture", json={
                    "workspace_id": str(wid), "capture_id": str(mid), "provider": "google_meet",
                    "title": "Sync", "timezone": "UTC", "conference_url": "https://meet.google.com/abc-defg-hij", "ai_attestation": True,
                }).status_code == 201

            # Missing meetingId in extension-capture -> creates meeting
            db_ext3 = MagicMock()
            db_ext3.table.return_value = _q([])
            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext3), \
                 patch("app.api.meeting_automation._create_meeting", return_value=SimpleNamespace(id=mid, title="New")):
                assert client.post("/api/meetings/automation/extension-capture", json={
                    "workspace_id": str(wid), "capture_id": str(mid), "provider": "google_meet",
                    "title": "Sync", "timezone": "UTC", "conference_url": "https://meet.google.com/abc-defg-hij", "ai_attestation": True,
                }).status_code == 201

            # 6. Additional automation branches: VTT fallback to .txt, live-capture word limit 422 & claim 409,
            # rollback on existing meeting, llm_runs lookup error, _conference_key non-matching zoom path,
            # _scheduled_live_meeting branches, _extract_live_capture consent+extraction, upload segments & errors
            from app.api.meeting_automation import (
                ExtensionMeetingUploadRequest,
                _extract_live_capture,
                _ingest_and_extract_meeting,
                _scheduled_live_meeting,
            )
            with patch("app.api.meeting_automation.llm_is_configured", return_value=True), \
                 patch("app.api.meeting_automation.parse_transcript", side_effect=[TranscriptParseError("bad vtt"), []]):
                db_vtt = MagicMock()
                db_vtt.table.return_value = _q([])
                m_id_vtt, _, _, seg_cnt, _ = _ingest_and_extract_meeting(
                    client=db_vtt, user=user, workspace_id=wid, provider=ProviderType.ZOOM,
                    title="Sync", duration_minutes=30, conference_url="https://zoom.us/j/123",
                    raw_text="WEBVTT\nAlice: hi", file_stem="rec", auto_extract=False,
                )
                assert seg_cnt == 0

            # background_tasks word limit -> 422 & claim failure -> 409 & rollback existing_meeting -> 500
            bt = MagicMock()
            ex_mtg = {"id": str(mid), "starts_at": "2026-12-01T10:00:00Z", "status": "draft"}
            huge_seg = [SimpleNamespace(speaker_name="A", start_ms=0, end_ms=10, text=" ".join(["word"] * 120001))]
            with patch("app.api.meeting_automation.parse_transcript", return_value=huge_seg):
                with pytest.raises(HTTPException) as exc_wl:
                    _ingest_and_extract_meeting(
                        client=MagicMock(), user=user, workspace_id=wid, provider=ProviderType.ZOOM,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="big",
                        file_stem="rec", auto_extract=True, existing_meeting=ex_mtg, background_tasks=bt,
                    )
                assert exc_wl.value.status_code == 422

            small_seg = [SimpleNamespace(speaker_name="A", start_ms=0, end_ms=10, text="hi")]
            db_clm = MagicMock()
            db_clm.table.return_value = _q([])
            with patch("app.api.meeting_automation.parse_transcript", return_value=small_seg):
                with pytest.raises(HTTPException) as exc_409c:
                    _ingest_and_extract_meeting(
                        client=db_clm, user=user, workspace_id=wid, provider=ProviderType.ZOOM,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="hi",
                        file_stem="rec", auto_extract=True, existing_meeting=ex_mtg, background_tasks=bt,
                    )
                assert exc_409c.value.status_code == 409

            # Existing meeting rollback during transcript insert error & nested rollback failure
            db_ex_rb = MagicMock()
            db_ex_rb.table.side_effect = lambda n: (
                _q([ex_mtg]) if n == "meetings"
                else (_q(side_effect=RuntimeError("rb tr err")) if n == "transcripts" else _q([]))
            )
            with patch("app.api.meeting_automation.parse_transcript", return_value=small_seg):
                with pytest.raises(HTTPException) as exc_rb500:
                    _ingest_and_extract_meeting(
                        client=db_ex_rb, user=user, workspace_id=wid, provider=ProviderType.ZOOM,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="hi",
                        file_stem="rec", auto_extract=True, existing_meeting=ex_mtg, background_tasks=bt,
                    )
                assert exc_rb500.value.status_code == 500

            db_rb_fail = MagicMock()
            db_rb_fail.table.side_effect = lambda n: (
                _q(side_effect=RuntimeError("tr fail")) if n == "transcripts"
                else (_q([]) if n == "consents" else (_q([ex_mtg]) if n == "meetings" else _q([])))
            )
            def _rb_side(n):
                if n == "transcripts":
                    return _q(side_effect=RuntimeError("tr fail"))
                m = MagicMock()
                for attr in ("insert", "update", "select", "eq", "delete"):
                    getattr(m, attr).return_value = m
                m.execute.side_effect = [MagicMock(data=[]), MagicMock(data=[]), RuntimeError("del fail")]
                return m
            db_rb_fail.table.side_effect = lambda n: (
                _q(side_effect=RuntimeError("tr fail")) if n == "transcripts" else _q(side_effect=[MagicMock(data=[]), RuntimeError("rollback boom")])
            )
            # llm_runs query error swallowed when extraction fails
            db_llm_err = MagicMock()
            db_llm_err.table.side_effect = lambda n: (
                _q([{"status": "failed"}]) if n == "meetings"
                else (_q(side_effect=RuntimeError("llm_runs fail")) if n == "llm_runs" else _q([]))
            )
            with patch("app.api.meeting_automation.llm_is_configured", return_value=True), \
                 patch("app.api.meeting_automation.run_extraction"):
                with pytest.raises(HTTPException) as exc_lr:
                    _ingest_and_extract_meeting(
                        client=db_llm_err, user=user, workspace_id=wid, provider=ProviderType.GOOGLE_MEET,
                        title="Sync", duration_minutes=30, conference_url=None, raw_text="Alice: Hi",
                        file_stem="rec", auto_extract=True,
                    )
                assert exc_lr.value.status_code == 502

            assert _conference_key("https://zoom.us/about") == ("zoom.us", "/about")
            req_none = ExtensionMeetingUploadRequest(workspace_id=wid, provider=ProviderType.GOOGLE_MEET, title="S", transcript_text="Alice: Hi")
            assert _scheduled_live_meeting(MagicMock(), req_none, user) is None

            # _scheduled_live_meeting ambiguous (>1) -> 409; non-draft status -> 409; existing transcript -> 409
            req_url = ExtensionMeetingUploadRequest(workspace_id=wid, provider=ProviderType.GOOGLE_MEET, title="S", conference_url="https://meet.google.com/a-b-c", transcript_text="Alice: Hi")
            m1_row = {"id": str(uuid4()), "title": "M1", "starts_at": "2026-12-01", "conference_url": "https://meet.google.com/a-b-c", "ai_processing": True, "status": "draft"}
            m2_row = {**m1_row, "id": str(uuid4())}
            db_amb_m = MagicMock()
            db_amb_m.table.side_effect = lambda n: _q([m1_row, m2_row]) if n == "meetings" else _q([])
            with pytest.raises(HTTPException) as exc_amb_m:
                    _scheduled_live_meeting(db_amb_m, req_url, user)
            assert exc_amb_m.value.status_code == 409

            db_nd = MagicMock()
            db_nd.table.side_effect = lambda n: _q([{**m1_row, "status": "approved"}]) if n == "meetings" else _q([{"id": "c1"}])
            with pytest.raises(HTTPException) as exc_nd:
                _scheduled_live_meeting(db_nd, req_url, user)
            assert exc_nd.value.status_code == 409

            db_ht = MagicMock()
            db_ht.table.side_effect = lambda n: (
                _q([m1_row]) if n == "meetings"
                else (_q([{"id": "c1"}]) if n == "consents" else _q([{"id": "t1"}]))
            )
            with pytest.raises(HTTPException) as exc_ht:
                _scheduled_live_meeting(db_ht, req_url, user)
            assert exc_ht.value.status_code == 409

            # _require_capture_consent -> ai_processing False & missing consent; _extract_live_capture happy path
            from app.api.meeting_automation import _require_capture_consent
            with pytest.raises(HTTPException):
                _require_capture_consent(MagicMock(), {"id": str(mid), "ai_processing": False})
            db_nc = MagicMock()
            db_nc.table.return_value = _q([])
            with pytest.raises(HTTPException):
                _require_capture_consent(db_nc, {"id": str(mid), "ai_processing": True})

            db_lc = MagicMock()
            db_lc.table.side_effect = lambda n: _q([{"id": str(mid), "status": "processing", "ai_processing": True}]) if n == "meetings" else _q([{"id": "c1"}])
            with patch("app.api.meeting_automation.get_supabase_client", return_value=db_lc), \
                 patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.run_extraction") as m_ext:
                _extract_live_capture(mid, wid, user)
                assert m_ext.called

            # extension_capture invalid IPv6 URL -> ValueError caught -> 422; upload segments empty / existing transcript / bad status
            with patch("app.api.meeting_automation.require_role", return_value="organiser"):
                assert client.post("/api/meetings/automation/extension-capture", json={
                    "workspace_id": str(wid), "capture_id": str(mid), "provider": "google_meet",
                    "title": "Sync", "timezone": "UTC", "conference_url": "https://[bad", "ai_attestation": True,
                }).status_code == 422

            with patch("app.api.meeting_automation.require_role", return_value="organiser"), \
                 patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext2):
                assert client.post("/api/meetings/automation/extension-upload", json={
                    "workspace_id": str(wid), "provider": "google_meet", "title": "Sync",
                    "segments": [{"speaker": "You", "text": "   ", "start_ms": 0, "end_ms": 1000}],
                }).status_code == 422
                # meeting_id with transcript & no segments -> 409; approved meeting -> 409
                db_ext_s = MagicMock()
                db_ext_s.table.side_effect = lambda n: (
                    _q([{"id": str(mid), "title": "M", "starts_at": "2026-12-01", "conference_url": None, "ai_processing": True, "status": "draft"}]) if n == "meetings"
                    else (_q([{"id": "c1"}]) if n in ("consents", "transcripts") else _q([]))
                )
                with patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext_s):
                    assert client.post("/api/meetings/automation/extension-upload", json={
                        "workspace_id": str(wid), "meeting_id": str(mid), "provider": "google_meet", "title": "Sync", "transcript_text": "Alice: hi",
                    }).status_code == 409

                db_ext_a = MagicMock()
                db_ext_a.table.side_effect = lambda n: (
                    _q([{"id": str(mid), "title": "M", "starts_at": "2026-12-01", "conference_url": None, "ai_processing": True, "status": "approved"}]) if n == "meetings"
                    else (_q([{"id": "c1"}]) if n == "consents" else _q([]))
                )
                with patch("app.api.meeting_automation.get_supabase_client", return_value=db_ext_a):
                    assert client.post("/api/meetings/automation/extension-upload", json={
                        "workspace_id": str(wid), "meeting_id": str(mid), "provider": "google_meet", "title": "Sync", "transcript_text": "Alice: hi",
                    }).status_code == 409

            # zoom webhook non-validation event without plainToken
            assert client.post("/api/meetings/automation/webhook/zoom", json={"event": "endpoint.url_validation", "payload": {}}).json()["status"] == "received"
        finally:
            app.dependency_overrides.clear()

    def test_chat_router_remaining_edge_branches(self):
        from fastapi import HTTPException
        from app.main import app
        from app.core.deps import CurrentUser, get_current_user
        from app.api.chat import (
            CreateGroupConversationRequest,
            UpdateChannelRequest,
            create_group_conversation,
            list_chat_meetings,
            list_chat_sessions,
            pin_chat_message,
            remove_or_leave_channel_member,
            unpin_chat_message,
            update_channel_details,
        )

        client = TestClient(app)
        wid, uid, cid, mid = uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. list_chat_meetings re-raising HTTPException & _check_meeting_access private member ok
            from app.schemas.chat import ChatResponse

            db_cm = MagicMock()
            db_cm.table.side_effect = lambda n: (
                _q([{"id": str(mid), "workspace_id": str(wid), "visibility": "private", "organiser_id": str(uuid4()), "lifecycle": "active"}])
                if n == "meetings" else _q([{"id": "mp1"}])
            )
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db_cm), \
                 patch("app.api.chat.answer_workspace_chat", return_value=ChatResponse(answer="OK")):
                assert client.post("/api/chat/message", json={"mode": "meetings", "workspace_id": str(wid), "meeting_id": str(mid), "query": "hi"}).status_code == 200

            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db_cm), \
                 patch("app.api.chat.answer_workspace_chat", side_effect=HTTPException(429, "Slow down")):
                assert client.post("/api/chat/message", json={"mode": "meetings", "workspace_id": str(wid), "meeting_id": str(mid), "query": "hi"}).status_code == 429

            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", side_effect=HTTPException(403, "Forbidden")):
                with pytest.raises(HTTPException) as exc_403:
                    list_chat_meetings(wid, user)
                assert exc_403.value.status_code == 403

            # 2. link-preview non-HTML content & unexpected RuntimeError fallback
            class _FakeResp:
                def __init__(self, ct):
                    self.status_code = 200
                    self.headers = {"content-type": ct, "location": ""}
                    self.url = "https://93.184.216.34/doc"
                def iter_bytes(self, chunk_size=8192):
                    return iter([b"<html><title>X</title></html>"])
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False

            with patch("app.api.chat.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]), \
                 patch("app.api.chat.httpx.Client") as m_hc:
                m_hc.return_value.__enter__.return_value.stream.return_value = _FakeResp("application/pdf")
                r_pdf = client.get("/api/chat/link-preview?url=https://93.184.216.34/doc.pdf")
                assert r_pdf.status_code == 200 and r_pdf.json()["title"] is None

            with patch("app.api.chat.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]), \
                 patch("app.api.chat.httpx.Client", side_effect=RuntimeError("tls oops")):
                r_err = client.get("/api/chat/link-preview?url=https://93.184.216.34/")
                assert r_err.status_code == 200 and r_err.json()["url"].startswith("https://")

            # 3. list_chat_sessions happy return, discover_channels HTTPException, update_channel same name + private->public, self-leave
            db_ok = MagicMock()
            db_ok.table.return_value = _q([])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db_ok):
                assert list_chat_sessions(wid, user) == []

            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", side_effect=HTTPException(409, "Conflict")):
                assert client.get(f"/api/chat/workspaces/{wid}/channels/discover").status_code == 409

            conv_priv = {"id": str(cid), "workspace_id": str(wid), "type": "channel", "name": "eng", "is_private": True, "created_by": str(uid), "created_at": "2026-12-01"}
            db_upd = MagicMock()
            db_upd.table.side_effect = lambda n: (
                _q([conv_priv]) if n == "conversations"
                else (_q([{"role": "admin"}]) if n == "workspace_members" else _q([{"user_id": str(uid)}, {"user_id": str(uuid4())}]))
            )
            with patch("app.api.chat.get_supabase_client", return_value=db_upd):
                update_channel_details(cid, UpdateChannelRequest(name="eng", is_private=False), user)
                assert remove_or_leave_channel_member(cid, uid, user)["deleted"] is True

            # 4. create_group_conversation 500, pin/unpin workspace mismatch 404, pin insert empty 500
            p1, p2 = uuid4(), uuid4()
            db_grp = MagicMock()
            db_grp.table.side_effect = lambda n: _q([{"user_id": str(uid)}, {"user_id": str(p1)}, {"user_id": str(p2)}]) if n == "workspace_members" else _q([])
            with patch("app.api.chat.require_role", return_value="member"), \
                 patch("app.api.chat.get_supabase_client", return_value=db_grp):
                with pytest.raises(HTTPException) as exc_g500:
                    create_group_conversation(workspace_id=wid, payload=CreateGroupConversationRequest(participant_ids=[p1, p2]), user=user)
                assert exc_g500.value.status_code == 500

            other_ws = uuid4()
            db_pin = MagicMock()
            db_pin.table.side_effect = lambda n: _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(other_ws), "deleted_at": None}]) if n == "messages" else _q([])
            with patch("app.api.chat.get_supabase_client", return_value=db_pin), \
                 patch("app.api.chat._get_conversation_or_404", return_value=({}, wid, "member", True)):
                with pytest.raises(HTTPException):
                    pin_chat_message(mid, user)
                with pytest.raises(HTTPException):
                    unpin_chat_message(mid, user)

            db_pin_ins = MagicMock()
            db_pin_ins.table.side_effect = lambda n: _q([{"id": str(mid), "conversation_id": str(cid), "workspace_id": str(wid), "deleted_at": None}]) if n == "messages" else _q([])
            with patch("app.api.chat.get_supabase_client", return_value=db_pin_ins), \
                 patch("app.api.chat._get_conversation_or_404", return_value=({}, wid, "member", True)):
                with pytest.raises(HTTPException) as exc_p500:
                    pin_chat_message(mid, user)
                assert exc_p500.value.status_code == 500
        finally:
            app.dependency_overrides.clear()
