from pathlib import Path
import sys

import numpy as np
import pytest
from pydub import AudioSegment

from vinyl_spliter.core import (
    Track,
    apply_cuts,
    build_tracks_from_silence,
    choose_cuts,
    configure_ffmpeg,
    find_silence_ranges,
    parse_csv,
    parse_duration_input,
    peak_envelope,
    sanitize,
)


def test_parse_csv_supports_commas_and_numeric_sides(tmp_path: Path) -> None:
    csv_path = tmp_path / "tracks.csv"
    csv_path.write_text(
        "#Artist: Example\n"
        "#Album: Test album\n"
        "#\n"
        "Title,Length,TrackNumber,Side\n"
        "Another Brick in the Wall Pt. 1,3:42,1,A\n"
        "Atom Heart Mother, Suite,23:44,2,A\n"
        "Numeric side,1:00,3,1\n",
        encoding="utf-8",
    )
    meta, tracks = parse_csv(csv_path)
    assert meta.artist == "Example"
    assert meta.album == "Test album"
    by_title = {track.title: track for track in tracks}
    assert by_title["Atom Heart Mother, Suite"].duration_ms == 23 * 60 * 1000 + 44 * 1000
    assert by_title["Numeric side"].seite == "1"
    assert by_title["Numeric side"].number == 3


def test_parse_csv_without_side_and_optional_durations(tmp_path: Path) -> None:
    csv_path = tmp_path / "tracks.csv"
    csv_path.write_text("First,3:42,1\nSecond,1:02:03,2\nThird,4\n", encoding="utf-8")
    _meta, tracks = parse_csv(csv_path)
    assert [track.title for track in tracks] == ["First", "Second", "Third"]
    assert tracks[0].duration_ms == 222000
    assert tracks[1].duration_ms == 3723000
    assert tracks[2].duration_ms is None
    assert all(track.seite is None for track in tracks)


def test_duration_parser_accepts_milliseconds_and_fractional_seconds() -> None:
    assert parse_duration_input("222000") == 222000
    assert parse_duration_input("3:42.5") == 222500
    with pytest.raises(ValueError):
        parse_duration_input("not a duration")


def test_build_tracks_from_silence_handles_all_unknown() -> None:
    tracks = [Track("A"), Track("B"), Track("C")]
    build_tracks_from_silence(tracks, [1000, 2000], 3000)
    assert [track.duration_ms for track in tracks] == [1000, 1000, 1000]


def test_build_tracks_from_silence_handles_mixed_lengths() -> None:
    tracks = [Track("A", 1000, 1), Track("B", None, 2), Track("C", 1000, 3)]
    build_tracks_from_silence(tracks, [], 4000)
    assert [track.duration_ms for track in tracks] == [1000, 2000, 1000]


def test_choose_cuts_uses_ordered_candidates() -> None:
    tracks = [Track("A", 1000, 1), Track("B", 1000, 2), Track("C", 1000, 3)]
    cuts = choose_cuts([900, 1100, 1900, 2100], tracks, 3000)
    assert cuts == sorted(cuts)
    assert all(cut in {900, 1100, 1900, 2100} for cut in cuts)
    with pytest.raises(RuntimeError):
        choose_cuts([1000], tracks, 3000)


def test_apply_cuts_and_windows_safe_names(tmp_path: Path) -> None:
    tracks = [Track("A", 1000, 1), Track("B", 1000, 2)]
    assert apply_cuts(tracks, [1000], 2000) == [1000]
    assert tracks[0].end_ms == 1000
    assert sanitize('a/b:c*?"') == "a_b_c___"
    assert sanitize("CON").startswith("_")
    assert sanitize("...") == "Track"


def test_peak_envelope_has_bounded_size() -> None:
    audio = AudioSegment.silent(duration=1000, frame_rate=8000)
    envelope = peak_envelope(audio, buckets=100)
    assert 0 < len(envelope) <= 100
    assert float(envelope.max()) == 0.0


def test_silence_progress_matches_default_detection() -> None:
    samples = np.zeros(16000, dtype=np.int16)
    samples[8000:] = 1000
    audio = AudioSegment(
        samples.tobytes(), frame_rate=8000, sample_width=2, channels=1
    )
    expected = find_silence_ranges(
        audio, threshold_db=-40, min_silence_len_ms=400, seek_step_ms=10
    )
    progress: list[int] = []
    actual = find_silence_ranges(
        audio,
        threshold_db=-40,
        min_silence_len_ms=400,
        seek_step_ms=10,
        progress_callback=progress.append,
    )
    assert actual == expected
    assert progress[-1] == 100
    assert progress == sorted(progress)


def test_configure_ffmpeg_sets_absolute_pydub_converter(tmp_path, monkeypatch) -> None:
    executable = tmp_path / "ffmpeg.exe"
    executable.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "VinylSpliter.exe"))
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr("vinyl_spliter.core.shutil.which", lambda _name: None)
    monkeypatch.setattr(AudioSegment, "converter", AudioSegment.converter)

    assert configure_ffmpeg() == str(executable)
    assert AudioSegment.converter == str(executable)
