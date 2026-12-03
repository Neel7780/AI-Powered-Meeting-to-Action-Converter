import io
import sys
from pathlib import Path

import pytest

from app.parsers import (
    Segment,
    TranscriptParseError,
    clean_text,
    parse_docx,
    parse_pdf,
    parse_srt,
    parse_text,
    parse_transcript,
    parse_vtt,
    to_canonical_text,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class TestCleaning:
    def test_utf8_bom_stripped(self):
        bom_bytes = "\ufeffPriya: Hello team".encode("utf-8-sig")
        result = clean_text(bom_bytes)
        assert result == "Priya: Hello team"
        assert not result.startswith("\ufeff")

    def test_windows_crlf_normalized(self):
        raw = "Line 1\r\nLine 2\rLine 3\nLine 4"
        result = clean_text(raw)
        assert result == "Line 1\nLine 2\nLine 3\nLine 4"

    def test_control_characters_removed_except_newline_and_tab(self):
        # \x00 (NUL), \x07 (BEL), \x1b (ESC) should be removed, \t and \n kept
        raw = "Line 1\x00\x07 with\t tab\nLine \x1b2"
        result = clean_text(raw)
        assert result == "Line 1 with\t tab\nLine 2"

    def test_unicode_nfc_normalization(self):
        # 'e' + combining acute accent -> composed é
        decomposed = "Cafe\u0301: Meeting"
        result = clean_text(decomposed)
        assert result == "Café: Meeting"

    def test_repeated_spaces_collapsed_and_empty_lines_dropped(self):
        raw = "   Priya:    We   ship    Friday.   \n\n\n   \nRahul:  Agreed.   "
        result = clean_text(raw)
        assert result == "Priya: We ship Friday.\nRahul: Agreed."

    def test_invalid_utf8_bytes_raises_transcript_parse_error(self):
        bad_bytes = b"\xff\xfe\x00\x00\x80\x81"
        with pytest.raises(TranscriptParseError, match="File must be UTF-8 text"):
            clean_text(bad_bytes)

    def test_invalid_data_type_raises_transcript_parse_error(self):
        with pytest.raises(TranscriptParseError, match="must be bytes or string"):
            clean_text(12345)  # type: ignore


class TestTextParser:
    def test_speaker_and_text_split(self):
        raw = "Priya: We ship Friday."
        segments = parse_text(raw)
        assert len(segments) == 1
        assert segments[0].speaker_name == "Priya"
        assert segments[0].text == "We ship Friday."
        assert segments[0].start_ms is None
        assert segments[0].end_ms is None

    def test_line_without_speaker(self):
        raw = "This is a general announcement without a speaker."
        segments = parse_text(raw)
        assert len(segments) == 1
        assert segments[0].speaker_name is None
        assert segments[0].text == "This is a general announcement without a speaker."

    def test_colon_in_text_not_treated_as_speaker(self):
        # 'Meeting at 10:30' should NOT treat 'Meeting at 10' as a speaker
        raw = "Meeting at 10:30 will discuss the release plan."
        segments = parse_text(raw)
        assert len(segments) == 1
        assert segments[0].speaker_name is None
        assert segments[0].text == "Meeting at 10:30 will discuss the release plan."

    def test_colon_with_digits_not_treated_as_speaker(self):
        raw = "Review at 10: 30 tomorrow."
        segments = parse_text(raw)
        assert len(segments) == 1
        assert segments[0].speaker_name is None

    def test_speaker_label_length_limit(self):
        # A speaker label exceeding 40 characters should not be parsed as speaker
        long_speaker = "A" * 45
        raw = f"{long_speaker}: Some message."
        segments = parse_text(raw)
        assert len(segments) == 1
        assert segments[0].speaker_name is None

    @pytest.mark.parametrize(
        ("label", "speaker"),
        [("A" * 40, "A" * 40), ("A" * 38 + "[1]", None)],
    )
    def test_speaker_label_length_boundary(self, label, speaker):
        [segment] = parse_text(f"{label}: Boundary check")
        assert segment.speaker_name == speaker
        assert segment.text == ("Boundary check" if speaker else f"{label}: Boundary check")

    def test_interpolates_untimed_lines_and_estimates_trailing_lines(self):
        text = (
            "Alice: First introduction.\n"
            "Bob: Second introduction.\n"
            "[00:10] Alice: First marker.\n"
            "Bob: Between markers.\n"
            "[00:20] Alice: We will review each outstanding action item again on Friday.\n"
            "Bob: First follow-up.\n"
            "Alice: Second follow-up."
        )
        segments = parse_text(text)
        assert [segment.start_ms for segment in segments] == [0, 5000, 10_000, 15_000, 20_000, 24_600, 28_600]
        assert [segment.end_ms for segment in segments] == [5000, 10_000, 15_000, 20_000, 24_600, 28_600, 28_600]

    def test_leading_timestamp_takes_precedence_over_inline_timestamps(self):
        segments = parse_text(
            "[01:02:03.4] Alice [00:02]: [00:03] First\n"
            "[00:01]\n"
            "[00:02.05] Bob: Second"
        )
        assert segments == [
            Segment("Alice", 3_723_400, 3_723_400, "First"),
            Segment("Bob", 2050, 2050, "Second"),
        ]

    def test_zero_timestamp_is_used_as_an_interpolation_anchor(self):
        segments = parse_text("Opening line\n[00:00] Start\nNo explicit timestamp\n[00:02] Next")
        assert [segment.start_ms for segment in segments] == [0, 0, 1000, 2000]
        segments = parse_text("[00:02] Earlier line in the file\nInterpolated\n[00:00] Reset\nUntimed tail")
        assert [segment.start_ms for segment in segments] == [2000, 1000, 0, 4000]

    def test_submillisecond_interpolation_rounds_down_to_whole_milliseconds(self):
        zero_first = parse_text("[00:00] Start\nFirst line\nSecond line\n[00:00.002] End")
        zero_last = parse_text("[00:00.002] Start\nFirst line\nSecond line\n[00:00] Reset")
        assert [segment.start_ms for segment in zero_first] == [0, 0, 1, 2]
        assert [segment.start_ms for segment in zero_last] == [2, 1, 0, 0]

    def test_timestamps_square_and_round_brackets(self):
        raw = (
            "[00:01:00] Alice: Welcome everyone.\n"
            "(01:30) Bob: Status update.\n"
            "[00:02:15.500] Charlie: Done."
        )
        segments = parse_text(raw)
        assert len(segments) == 3

        # [00:01:00] -> 60,000 ms
        assert segments[0].speaker_name == "Alice"
        assert segments[0].start_ms == 60000
        assert segments[0].end_ms == 90000
        assert segments[0].text == "Welcome everyone."

        # (01:30) -> 90,000 ms
        assert segments[1].speaker_name == "Bob"
        assert segments[1].start_ms == 90000
        assert segments[1].end_ms == 135500
        assert segments[1].text == "Status update."

        # [00:02:15.500] -> 135,500 ms (last segment: end_ms equals start_ms)
        assert segments[2].speaker_name == "Charlie"
        assert segments[2].start_ms == 135500
        assert segments[2].end_ms == 135500
        assert segments[2].text == "Done."

    def test_sample_meeting_appendix_a_fixture(self):
        path = FIXTURES_DIR / "sample_meeting.txt"
        content = path.read_text(encoding="utf-8")
        segments = parse_text(content)
        assert len(segments) == 10
        assert segments[0].speaker_name == "Priya"
        assert segments[0].text == "Okay, let's start. The client demo is next Thursday."
        assert segments[1].speaker_name == "Rahul"
        assert segments[1].text == "I will fix the login bug on Safari by Wednesday."
        assert segments[2].speaker_name == "Priya"
        assert segments[3].speaker_name == "Aman"
        assert segments[4].speaker_name == "Rahul"
        assert segments[5].speaker_name == "Priya"
        assert segments[6].speaker_name == "Aman"
        assert segments[7].speaker_name == "Rahul"
        assert segments[8].speaker_name == "Rahul"
        assert segments[9].speaker_name == "Priya"

    def test_empty_text_raises_parse_error(self):
        with pytest.raises(TranscriptParseError, match="no usable text"):
            parse_text("   \n\n\t  ")


class TestVttParser:
    def test_parse_vtt_fixture(self):
        path = FIXTURES_DIR / "sample.vtt"
        content = path.read_text(encoding="utf-8")
        segments = parse_vtt(content)
        assert len(segments) == 3

        # Cue 1: <v Priya Nair>
        assert segments[0].speaker_name == "Priya Nair"
        assert segments[0].start_ms == 10500
        assert segments[0].end_ms == 15000
        assert segments[0].text == "Good morning team, let's review the sprint deliverables."

        # Cue 2: <v Rahul Mehta>
        assert segments[1].speaker_name == "Rahul Mehta"
        assert segments[1].start_ms == 16000
        assert segments[1].end_ms == 22500
        assert segments[1].text == "The frontend dashboard is ready and merged."

        # Cue 3: Aman Shah: ...
        assert segments[2].speaker_name == "Aman Shah"
        assert segments[2].start_ms == 23000
        assert segments[2].end_ms == 28000
        assert segments[2].text == "I will complete the API integration by Thursday."

    def test_missing_webvtt_header_raises_error(self):
        raw = "00:00:01.000 --> 00:00:04.000\nHello"
        with pytest.raises(TranscriptParseError, match="Missing WEBVTT header"):
            parse_vtt(raw)

    def test_vtt_with_cue_tags_and_multi_line_text(self):
        raw = (
            "WEBVTT\n\n"
            "00:01:00.000 --> 00:01:05.000\n"
            "<v.loud Aman>First line of cue.\n"
            "<b>Second line with bold.</b>"
        )
        segments = parse_vtt(raw)
        assert len(segments) == 1
        assert segments[0].speaker_name == "Aman"
        assert segments[0].start_ms == 60000
        assert segments[0].end_ms == 65000
        assert segments[0].text == "First line of cue. Second line with bold."

    def test_metadata_and_notes_are_skipped_without_swallowing_adjacent_cues(self):
        content = (
            "WEBVTT\n"
            "X-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:0\n"
            "NOTE private edit\n"
            "Internal note body must never be imported\n"
            "first cue\n"
            "01:02:03.400 --> 01:02:05.500\n"
            "Alice: First line\n"
            "NOTE between cues\n"
            "02:10.123 --> 02:09.234\n"
            "<i>Second line</i>\n"
            "NOTE trailing metadata"
        )
        assert parse_vtt(content) == [
            Segment("Alice", 3_723_400, 3_725_500, "First line"),
            Segment(None, 130_123, 130_123, "Second line"),
        ]

    @pytest.mark.parametrize(
        ("content", "error"),
        [
            (" ", "no usable text"),
            ("WEBVTT\nNOTE no cues", "No valid cues"),
            ("WEBVTT\norphan header", "No valid cues"),
            ("Line one\nLine two\nLine three\nLine four\nLine five\nWEBVTT", "Missing WEBVTT header"),
        ],
    )
    def test_vtt_requires_subtitle_cues(self, content, error):
        with pytest.raises(TranscriptParseError, match=error):
            parse_vtt(content)

    def test_vtt_cue_identifiers_do_not_eat_multiline_dialogue(self):
        content = (
            "WEBVTT\n"
            "00:01.000 --> 00:02.000\n"
            "First line has words\n"
            "More dialogue here\n"
            "00:02.000 --> 00:03.000\n"
            "Middle line is preserved\n"
            "cue three\n"
            "00:03.000 --> 00:04.000\n"
            "Last line is preserved"
        )
        assert parse_vtt(content) == [
            Segment(None, 1000, 2000, "First line has words More dialogue here"),
            Segment(None, 2000, 3000, "Middle line is preserved"),
            Segment(None, 3000, 4000, "Last line is preserved"),
        ]

    def test_vtt_ignores_an_empty_cue_and_keeps_the_next_cue(self):
        content = "WEBVTT\n00:01.000 --> 00:02.000\n00:02.000 --> 00:03.000\nKeep next cue"
        assert parse_vtt(content) == [Segment(None, 2000, 3000, "Keep next cue")]

    def test_vtt_keeps_a_cue_after_unrecognized_metadata(self):
        content = "WEBVTT\nUnknown legacy export line\n00:01.000 --> 00:02.000\nKeep this cue"
        assert parse_vtt(content) == [Segment(None, 1000, 2000, "Keep this cue")]

    def test_note_can_precede_an_indexless_cue_after_an_empty_cue(self):
        content = (
            "WEBVTT\n"
            "00:01.000 --> 00:02.000\n"
            "NOTE Internal note\n"
            "Keep this note out of the transcript\n"
            "00:02.000 --> 00:03.000\n"
            "Keep this cue"
        )
        assert parse_vtt(content) == [Segment(None, 2000, 3000, "Keep this cue")]


class TestSrtParser:
    def test_parse_srt_fixture(self):
        path = FIXTURES_DIR / "sample.srt"
        content = path.read_text(encoding="utf-8")
        segments = parse_srt(content)
        assert len(segments) == 3

        assert segments[0].speaker_name == "Priya"
        assert segments[0].start_ms == 5250
        assert segments[0].end_ms == 10500
        assert segments[0].text == "The client demo is scheduled for tomorrow."

        assert segments[1].speaker_name == "Rahul"
        assert segments[1].start_ms == 11000
        assert segments[1].end_ms == 16000
        assert segments[1].text == "I will prepare the presentation slides by tonight."

        assert segments[2].speaker_name == "Aman"
        assert segments[2].start_ms == 17000
        assert segments[2].end_ms == 21500
        assert segments[2].text == "I'll test the demo environment."

    def test_srt_without_speaker_and_with_tags(self):
        raw = (
            "1\n"
            "00:00:01,000 --> 00:00:03,500\n"
            "<i>No speaker here, just italics.</i>\n\n"
            "2\n"
            "00:00:04,000 --> 00:00:06,000\n"
            "Plain announcement."
        )
        segments = parse_srt(raw)
        assert len(segments) == 2
        assert segments[0].speaker_name is None
        assert segments[0].text == "No speaker here, just italics."
        assert segments[1].speaker_name is None
        assert segments[1].text == "Plain announcement."

    def test_empty_srt_raises_error(self):
        with pytest.raises(TranscriptParseError, match="No valid subtitle blocks"):
            parse_srt("1\nSome random text without timing")

    def test_indexless_cues_keep_their_own_times_and_dialogue(self):
        content = (
            "01:02:03,400 --> 01:02:05,500\n"
            "Alice: First line\n"
            "02:10,123 --> 02:09,234\n"
            "Review at 10: 30 tomorrow\n"
            "02:11,000 --> 02:12,000\n"
            "<i></i>"
        )
        assert parse_srt(content) == [
            Segment("Alice", 3_723_400, 3_725_500, "First line"),
            Segment(None, 130_123, 130_123, "Review at 10: 30 tomorrow"),
        ]

    def test_cue_without_dialogue_does_not_consume_the_next_timestamp(self):
        content = "01:02:00,000 --> 01:02:02,000\n01:02:03,400 --> 01:02:05,500\nAlice: Keep this"
        assert parse_srt(content) == [Segment("Alice", 3_723_400, 3_725_500, "Keep this")]

    def test_blank_srt_raises_error(self):
        with pytest.raises(TranscriptParseError, match="no usable text"):
            parse_srt(" \n")

    def test_numeric_dialogue_at_end_of_file_is_not_a_cue_index(self):
        content = "1\n00:01,000 --> 00:02,000\n\n2\n00:02,000 --> 00:03,000\n2026"
        assert parse_srt(content) == [Segment(None, 2000, 3000, "2026")]

    def test_empty_final_cue_index_is_not_appended_to_previous_dialogue(self):
        content = "1\n00:01,000 --> 00:02,000\nFirst line\n2\n00:02,000 --> 00:03,000"
        assert parse_srt(content) == [Segment(None, 1000, 2000, "First line")]


class TestDocxParser:
    def test_parse_docx_fixture(self):
        path = FIXTURES_DIR / "sample.docx"
        raw_bytes = path.read_bytes()
        segments = parse_docx(raw_bytes)
        assert len(segments) == 3
        assert segments[0].speaker_name == "Priya"
        assert segments[0].text == "Kickoff meeting notes."
        assert segments[1].speaker_name == "Rahul"
        assert segments[1].text == "I will finalize the backend parsers today."
        assert segments[2].speaker_name == "Aman"
        assert segments[2].text == "Sounds good, I will review the PR."

    def test_parse_docx_bytesio_input(self):
        path = FIXTURES_DIR / "sample.docx"
        raw_bytes = path.read_bytes()
        segments = parse_docx(io.BytesIO(raw_bytes))
        assert len(segments) == 3

    def test_parse_docx_with_standard_library_fallback(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "docx", None)
        [first, second, third] = parse_docx((FIXTURES_DIR / "sample.docx").read_bytes())
        assert [first.speaker_name, second.speaker_name, third.speaker_name] == ["Priya", "Rahul", "Aman"]
        assert first.text == "Kickoff meeting notes."

    def test_parse_docx_invalid_type(self):
        with pytest.raises(TranscriptParseError, match="must be bytes or BytesIO"):
            parse_docx(12345)  # type: ignore

    def test_parse_docx_missing_document_xml(self):
        buf = io.BytesIO()
        import zipfile
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("other.xml", "content")
        with pytest.raises(TranscriptParseError, match="missing word/document.xml"):
            parse_docx(buf.getvalue())

    def test_parse_docx_empty_paragraphs(self):
        buf = io.BytesIO()
        import zipfile
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "word/document.xml",
                "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body></w:body></w:document>"
            )
        with pytest.raises(TranscriptParseError, match="contains no paragraph text"):
            parse_docx(buf.getvalue())

    def test_parse_docx_with_python_docx_mock(self, monkeypatch):
        import sys
        class MockParagraph:
            def __init__(self, text):
                self.text = text

        class MockDocument:
            def __init__(self, stream):
                self.paragraphs = [
                    MockParagraph("Aman: Test from mock python-docx."),
                    MockParagraph("Priya: Verified.")
                ]

        class MockDocxModule:
            Document = MockDocument

        monkeypatch.setitem(sys.modules, "docx", MockDocxModule)
        segments = parse_docx(b"dummy_bytes")
        assert len(segments) == 2
        assert segments[0].speaker_name == "Aman"

    def test_corrupt_docx_raises_error(self):
        with pytest.raises(TranscriptParseError):
            parse_docx(b"not a valid zip file")


class TestDispatcherAndCanonicalText:
    def test_dispatcher_pasted_text_when_filename_is_none(self):
        segments = parse_transcript(None, "Priya: Ready.")
        assert len(segments) == 1
        assert segments[0].speaker_name == "Priya"

    def test_dispatcher_pasted_text_when_filename_empty(self):
        segments = parse_transcript("", "Aman: Done.")
        assert len(segments) == 1
        assert segments[0].speaker_name == "Aman"

    def test_dispatcher_case_insensitive_extensions(self):
        raw = "Rahul: Agreed."
        for fn in ["test.txt", "TEST.TXT"]:
            segs = parse_transcript(fn, raw)
            assert segs[0].speaker_name == "Rahul"

        vtt_path = FIXTURES_DIR / "sample.vtt"
        vtt_data = vtt_path.read_bytes()
        assert len(parse_transcript("notes.VTT", vtt_data)) == 3

        srt_path = FIXTURES_DIR / "sample.srt"
        srt_data = srt_path.read_bytes()
        assert len(parse_transcript("notes.SRT", srt_data)) == 3

        docx_path = FIXTURES_DIR / "sample.docx"
        docx_data = docx_path.read_bytes()
        assert len(parse_transcript("notes.DOCX", docx_data)) == 3

    def test_dispatcher_unsupported_extension_raises_error(self):
        with pytest.raises(TranscriptParseError, match=r"Unsupported file format '\.xlsx'"):
            parse_transcript("meeting.xlsx", b"spreadsheet binary content")

    def test_to_canonical_text(self):
        segments = [
            Segment(speaker_name="Priya", start_ms=0, end_ms=1000, text="First statement."),
            Segment(speaker_name=None, start_ms=1000, end_ms=2000, text="System notification."),
            Segment(speaker_name="Aman", start_ms=2000, end_ms=3000, text="Third statement."),
        ]
        canonical = to_canonical_text(segments)
        expected = (
            "Priya: First statement.\n"
            "System notification.\n"
            "Aman: Third statement."
        )
        assert canonical == expected


class TestSpeakerAndTimestampVariations:
    def test_timestamp_after_speaker_and_unbracketed(self):
        raw = (
            "Krishna [00:15]: Welcome everyone to the sprint review.\n"
            "Neel (01:20): The backend endpoints are ready.\n"
            "02:00 - Bhagy: Routing the research tasks.\n"
            "Manali: [02:45] Verifying email notifications dispatch."
        )
        segments = parse_text(raw)
        assert len(segments) == 4

        assert segments[0].speaker_name == "Krishna"
        assert segments[0].start_ms == 15000
        assert segments[0].text == "Welcome everyone to the sprint review."

        assert segments[1].speaker_name == "Neel"
        assert segments[1].start_ms == 80000
        assert segments[1].text == "The backend endpoints are ready."

        assert segments[2].speaker_name == "Bhagy"
        assert segments[2].start_ms == 120000
        assert segments[2].text == "Routing the research tasks."

        assert segments[3].speaker_name == "Manali"
        assert segments[3].start_ms == 165000
        assert segments[3].text == "Verifying email notifications dispatch."


class TestParserEdgeBranches:
    def test_parse_transcript_raises_when_parser_returns_empty(self, monkeypatch):
        import app.parsers as parsers_pkg
        monkeypatch.setattr(parsers_pkg, "parse_text", lambda _data: [])
        with pytest.raises(TranscriptParseError, match="No valid segments"):
            parse_transcript("notes.txt", "anything")

    def test_parse_docx_accepts_str_and_skips_empty_xml_paragraphs(self):
        import io
        import zipfile
        from app.parsers.docx import _extract_docx_paragraphs_zip, parse_docx

        buf = io.BytesIO()
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t></w:t></w:r></w:p><w:p><w:r><w:t>Alice: Hello</w:t></w:r></w:p></w:body>'
            '</w:document>'
        )
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", xml)
        assert _extract_docx_paragraphs_zip(buf.getvalue()) == ["Alice: Hello"]

        with pytest.raises(TranscriptParseError):
            parse_docx("not-a-zip-string")

    def test_parse_text_only_timestamps_raises_no_segments(self):
        with pytest.raises(TranscriptParseError, match="No segments found"):
            parse_text("[00:10]\n[00:20]")

    def test_parse_text_skips_blank_lines_from_cleaned_output(self, monkeypatch):
        import app.parsers.text as text_mod
        monkeypatch.setattr(text_mod, "clean_text", lambda _d: "Alice: First\n\nBob: Second")
        segs = text_mod.parse_text("ignored")
        assert len(segs) == 2

    def test_parse_srt_stops_block_on_blank_line_from_cleaned_output(self, monkeypatch):
        import app.parsers.srt as srt_mod
        monkeypatch.setattr(srt_mod, "clean_text", lambda _d: "1\n00:00:01,000 --> 00:00:02,000\nAlice: Hi\n\n2\n00:00:03,000 --> 00:00:04,000\nBob: Yo")
        segs = srt_mod.parse_srt("ignored")
        assert [s.text for s in segs] == ["Hi", "Yo"]

    def test_parse_vtt_edge_branches(self):
        from app.parsers.vtt import _is_cue_start, parse_vtt
        assert _is_cue_start(["a"], 1) is False

        vtt = (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:02.000\n"
            "<b></b> <i></i> <u></u>\n\n"
            "00:00:03.000 --> 00:00:04.000\n"
            "Room 1: Please join now\n"
        )
        segs = parse_vtt(vtt)
        assert len(segs) == 1
        assert segs[0].speaker_name is None
        assert segs[0].text == "Room 1: Please join now"


def _build_minimal_pdf(lines: list[str]) -> bytes:
    """Build a valid minimal PDF 1.4 containing the given text lines without external deps."""
    text_ops = ["BT", "/F1 12 Tf", "72 720 Td"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx > 0:
            text_ops.append("0 -16 Td")
        text_ops.append(f"({escaped}) Tj")
    text_ops.append("ET")
    stream_data = "\n".join(text_ops).encode("latin-1")

    page_obj = (
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
    )
    stream_obj = (
        f"4 0 obj\n<< /Length {len(stream_data)} >>\nstream\n".encode("latin-1")
        + stream_data
        + b"\nendstream\nendobj\n"
    )
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        page_obj,
        stream_obj,
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


class TestPdfParser:
    def test_parse_pdf_extracts_speakers_and_text(self):
        pdf_bytes = _build_minimal_pdf([
            "Priya: Deploy the backend by Friday.",
            "Aman: Update the frontend upload modal.",
        ])
        segments = parse_pdf(pdf_bytes)
        assert len(segments) == 2
        assert segments[0].speaker_name == "Priya"
        assert "Deploy the backend" in segments[0].text
        assert segments[1].speaker_name == "Aman"

    def test_parse_transcript_dispatches_pdf(self):
        pdf_bytes = _build_minimal_pdf(["Bharat: Add PDF transcript support."])
        segments = parse_transcript("notes.PDF", pdf_bytes)
        assert len(segments) == 1
        assert segments[0].speaker_name == "Bharat"
        assert "PDF transcript support" in segments[0].text

    def test_parse_pdf_invalid_bytes_raises(self):
        with pytest.raises(TranscriptParseError, match="Could not parse PDF"):
            parse_pdf(b"not a valid pdf")

    def test_parse_pdf_empty_text_raises(self):
        pdf_bytes = _build_minimal_pdf([])
        with pytest.raises(TranscriptParseError, match="no extractable text"):
            parse_pdf(pdf_bytes)
