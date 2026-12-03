"""White-box unit tests for app/services/diarization.py."""

from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.core.config import settings
from app.services.diarization import (
    DiarizationError,
    default_speaker_names,
    diarize_audio,
    is_configured,
)


def test_is_configured_decision_conditions(monkeypatch):
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_URL", "")
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_SECRET", "")
    assert is_configured() is False

    monkeypatch.setattr(settings, "DIARIZATION_WORKER_URL", "https://worker.example.com")
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_SECRET", "")
    assert is_configured() is False

    monkeypatch.setattr(settings, "DIARIZATION_WORKER_URL", "")
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_SECRET", "secret")
    assert is_configured() is False

    monkeypatch.setattr(settings, "DIARIZATION_WORKER_URL", "https://worker.example.com")
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_SECRET", "secret")
    assert is_configured() is True


def test_diarize_audio_http_and_status_errors(monkeypatch):
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_URL", "https://worker.example.com")
    monkeypatch.setattr(settings, "DIARIZATION_WORKER_SECRET", "sec")

    with patch("app.services.diarization.httpx.post", side_effect=httpx.ConnectError("down")):
        with pytest.raises(DiarizationError, match="unreachable"):
            diarize_audio(b"audio", "a.wav", "audio/wav", 2)

    bad_resp = MagicMock(status_code=502, text="bad gateway")
    with patch("app.services.diarization.httpx.post", return_value=bad_resp):
        with pytest.raises(DiarizationError, match="returned 502"):
            diarize_audio(b"audio", "a.wav", "audio/wav", 2)


def test_diarize_audio_empty_or_whitespace_only_segments_raises():
    empty_resp = MagicMock(status_code=200)
    empty_resp.json.return_value = {"segments": [{"start_ms": 0, "end_ms": 100, "text": "   "}]}
    with patch("app.services.diarization.httpx.post", return_value=empty_resp):
        with pytest.raises(DiarizationError, match="No speech detected"):
            diarize_audio(b"audio", "a.wav", "audio/wav", 1)


def test_diarize_audio_normalizes_clamps_and_sorts_segments():
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {
        "segments": [
            {"start_ms": 2000, "end_ms": 1000, "speaker": "", "text": " Second line "},
            {"start_ms": None, "end_ms": None, "speaker": "SPEAKER_02", "text": ""},
            {"start_ms": -50, "end_ms": 500, "speaker": "SPEAKER_01", "text": "First line"},
        ]
    }
    with patch("app.services.diarization.httpx.post", return_value=ok_resp):
        result = diarize_audio(b"audio", "a.wav", "audio/wav", 2)

    assert result == [
        {"start_ms": 0, "end_ms": 500, "speaker": "SPEAKER_01", "text": "First line"},
        {"start_ms": 2000, "end_ms": 2000, "speaker": "SPEAKER_00", "text": "Second line"},
    ]


def test_default_speaker_names_orders_by_first_appearance():
    assert default_speaker_names([]) == {}
    names = default_speaker_names([
        {"speaker": "SPEAKER_03"},
        {"speaker": "SPEAKER_01"},
        {"speaker": "SPEAKER_03"},
    ])
    assert names == {"SPEAKER_03": "Speaker 1", "SPEAKER_01": "Speaker 2"}
