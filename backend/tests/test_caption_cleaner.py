"""Unit tests for caption toolbar filtering and non-destructive deduplication."""

import pytest

from app.services.caption_cleaner import (
    deduplicate_caption_segments,
    is_caption_ui_noise,
    prepare_transcript_for_llm,
)


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("We will ship the beta", "We will ship the release", ["We will ship the release"]),
        ("We should publish the release notes", "We can share the release notes", ["We can share the release notes"]),
        ("We should publish the release notes", "We will share a status update", [
            "We should publish the release notes", "We will share a status update",
        ]),
        ("Today we share plan", "share plan tomorrow", ["Today we share plan", "tomorrow"]),
        ("Today we release plan release plan", "release plan release plan needs review", [
            "Today we release plan release plan", "needs review",
        ]),
        ("Today we ship plan", "ship plan tomorrow", ["Today we ship plan", "ship plan tomorrow"]),
        ("Please review action items", "action items", ["Please review action items"]),
        ("Please review action items", "action items X", ["Please review action items"]),
        ("Please review action items", "action items)]", ["Please review action items"]),
        ("Please review action items", "Please review", ["Please review action items"]),
        ("Please review action items", "...", ["Please review action items"]),
        ("Follow up!", "Follow up", ["Follow up!"]),
        ("Follow up.", "FOLLOW UP!", ["FOLLOW UP!"]),
        ("Ship the build", "Test the build", ["Ship the build", "Test the build"]),
        ("We should publish the release notes", "We the release notes", ["We the release notes"]),
        ("We should publish a release plan", "We can fund the release plan", [
            "We should publish a release plan", "We can fund the release plan",
        ]),
        (
            "We should publish the release notes after the final approval tomorrow",
            "We should publish the release notes after the review",
            ["We should publish the release notes after the review"],
        ),
        (
            "We will send the updated sprint review notes to team after manager approves draft",
            "We will send the updated sprint review notes to team tomorrow",
            [
                "We will send the updated sprint review notes to team after manager approves draft",
                "We will send the updated sprint review notes to team tomorrow",
            ],
        ),
    ],
    ids=[
        "prefix revision", "suffix revision", "distinct turns", "long overlap", "longest repeated overlap",
        "short overlap", "entire cue overlaps", "one-character remainder", "punctuation at end of overlap",
        "stale prefix", "punctuation-only cue", "shorter re-render", "equal length re-render", "different first word",
        "short suffix revision", "insufficient suffix overlap", "short prefix revision", "excessive shortening",
    ],
)
def test_merges_only_matching_caption_revisions(before, after, expected):
    segments = deduplicate_caption_segments([
        {"speaker": "Madhav", "text": before},
        {"speaker": "madhav", "text": after},
    ])
    assert [segment["text"] for segment in segments] == expected
    assert segments[0]["speaker"] == "Madhav"
    assert segments[0]["start_ms"] == 0
    if len(expected) == 2:
        assert segments[1]["start_ms"] == 5000
        assert segments[1]["end_ms"] == 10_000


@pytest.mark.parametrize(("elapsed_ms", "merged"), [(30_000, True), (30_001, False)])
def test_revision_window_with_an_intervening_speaker(elapsed_ms, merged):
    earlier = {"speaker": "Manali", "text": "Share the release", "start_ms": 10_000, "end_ms": 13_500}
    other = {"speaker": "Neel", "text": "Focus on onboarding", "start_ms": 14_000, "end_ms": 14_500}
    later = {
        "speaker": "Manali", "text": "Share the release notes",
        "start_ms": 10_000 + elapsed_ms, "end_ms": 11_000 + elapsed_ms,
    }
    expected = [{**earlier, "text": later["text"], "end_ms": later["end_ms"]}, other] if merged else [
        earlier, other, later,
    ]
    assert deduplicate_caption_segments([earlier, other, later]) == expected


def test_caption_noise_and_short_transcript_fallback():
    assert is_caption_ui_noise("Speaker", "X")
    assert not is_caption_ui_noise("Speaker", "Go")
    assert prepare_transcript_for_llm(" \n") == ""
    assert prepare_transcript_for_llm("Alice: Hi\nsettings: font size") == "Alice: Hi"
    assert prepare_transcript_for_llm("Alice: Hi\nsettings: Hi") == "Alice: Hi"
    assert prepare_transcript_for_llm("Note: Please retain this") == "Note: Please retain this"


def test_caption_revision_updates_only_the_latest_matching_turn():
    segments = deduplicate_caption_segments([
        {"speaker": "Alice", "text": "The release is ready"},
        {"speaker": "Alice", "text": "The onboarding guide needs review"},
        {"speaker": "Alice", "text": "The onboarding guide needs review tomorrow"},
        {"speaker": "Bob", "text": "Send the revised estimate"},
        {"speaker": "Carol", "text": "Review the test plan"},
        {"speaker": "Alice", "text": "The onboarding guide needs review tomorrow morning"},
    ])
    assert [segment["text"] for segment in segments] == [
        "The release is ready",
        "The onboarding guide needs review tomorrow",
        "Send the revised estimate",
        "Review the test plan",
        "The onboarding guide needs review tomorrow morning",
    ]


def test_separate_meet_turns_keep_similarly_worded_commitments():
    segments = deduplicate_caption_segments([
        {"cue_id": "first", "speaker": "Alice", "text": "I will test login before the release"},
        {"cue_id": "second", "speaker": "Alice", "text": "I will test signup before the release"},
    ])
    assert [segment["text"] for segment in segments] == [
        "I will test login before the release",
        "I will test signup before the release",
    ]


@pytest.mark.parametrize("prefix", ["Alice: ", ""])
def test_prepare_keeps_speaker_label_only_if_originally_present_after_trimming(prefix):
    transcript = f"{prefix}Today we share plan\n{prefix}share plan Go"
    assert prepare_transcript_for_llm(transcript) == f"{prefix}Today we share plan\n{prefix}Go"


@pytest.mark.parametrize("intervening_greetings", [5, 6])
def test_filtered_greetings_do_not_compress_caption_revision_time(intervening_greetings):
    first = "Alice: Share the release"
    latest = "Alice: Share the release notes"
    transcript = "\n".join([first, *(["Bob: Hi"] * intervening_greetings), latest])
    assert prepare_transcript_for_llm(transcript) == (
        latest if intervening_greetings == 5 else f"{first}\n{latest}"
    )


def test_drops_meet_caption_settings_toolbar_noise():
    assert is_caption_ui_noise(
        "language",
        "English format_size Font size circle Font color settings Open caption settings",
    ) is True
    assert is_caption_ui_noise("Madhav", "I will fix the webhook headers by Friday.") is False

    cleaned = deduplicate_caption_segments([
        {
            "speaker": "language",
            "text": "English format_size Font size circle Font color settings Open caption settings",
            "start_ms": 0,
            "end_ms": 5000,
        },
        {
            "speaker": "Madhav",
            "text": "I will fix the webhook headers by Friday.",
            "start_ms": 5000,
            "end_ms": 10000,
        },
    ])
    assert len(cleaned) == 1
    assert cleaned[0]["speaker"] == "Madhav"
    assert cleaned[0]["text"] == "I will fix the webhook headers by Friday."


def test_merges_progressive_stt_revision_like_thank_to_thank_you():
    seg_a = (
        "Hello, hello. My audible. Let's quickly align on the release checklist. "
        "I will fix the supervised webhook course headers by this Friday. "
        "Also, we need to test the Chrome extension review flow before Monday morning. "
        "Let's keep the staging development blog until the webhook test pass. Okay, thank."
    )
    seg_b = (
        "Hello, hello. My audible. Let's quickly align on the release checklist. "
        "I will fix the supervised webhook course headers by this Friday. "
        "Also, we need to test the Chrome extension review flow before Monday morning. "
        "Let's keep the staging development blog until the webhook test pass. Okay, thank you."
    )
    cleaned = deduplicate_caption_segments([
        {"speaker": "Madhav", "text": seg_a, "start_ms": 10000, "end_ms": 14000},
        {"speaker": "Madhav", "text": seg_b, "start_ms": 15000, "end_ms": 19000},
    ])
    assert len(cleaned) == 1
    assert cleaned[0]["text"].endswith("Okay, thank you.")
    assert cleaned[0]["end_ms"] == 19000


def test_preserves_same_speaker_distinct_topics_above_and_below():
    cleaned = deduplicate_caption_segments([
        {
            "speaker": "Madhav",
            "text": "First, I will fix the supervised webhook course headers by this Friday.",
            "start_ms": 5000,
            "end_ms": 12000,
        },
        {
            "speaker": "Madhav",
            "text": "Second, Priya needs to rotate the staging GitHub OAuth secret before Tuesday.",
            "start_ms": 40000,
            "end_ms": 48000,
        },
    ])
    assert len(cleaned) == 2
    assert "webhook course headers" in cleaned[0]["text"]
    assert "OAuth secret" in cleaned[1]["text"]


def test_trims_rolling_caption_overlap_without_dropping_new_topic():
    cleaned = deduplicate_caption_segments([
        {
            "speaker": "Madhav",
            "text": "Let's keep the staging development build until the webhook tests pass cleanly.",
            "start_ms": 10000,
            "end_ms": 16000,
        },
        {
            "speaker": "Madhav",
            "text": "until the webhook tests pass cleanly. Also deploy the worker service on Monday morning.",
            "start_ms": 17000,
            "end_ms": 23000,
        },
    ])
    assert len(cleaned) == 2
    assert cleaned[0]["text"] == "Let's keep the staging development build until the webhook tests pass cleanly."
    assert cleaned[1]["text"] == "Also deploy the worker service on Monday morning."


def test_prepare_transcript_for_llm_strips_standalone_greetings_but_keeps_mixed_lines():
    raw = "\n".join([
        "language: English format_size Font size circle Font color settings Open caption settings",
        "Madhav: Hello, hello.",
        "Madhav: Am I audible?",
        "Madhav: Hello, hello. I will fix the webhook headers by this Friday.",
        "Madhav: Okay, thank you.",
    ])
    prepared = prepare_transcript_for_llm(raw)
    assert "format_size" not in prepared
    assert "Am I audible" not in prepared
    assert prepared == "Madhav: Hello, hello. I will fix the webhook headers by this Friday."

