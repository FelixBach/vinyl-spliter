import shutil
from pathlib import Path

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from vinyl_spliter.cli import _write_track_csv, main, process_seite
from vinyl_spliter.core import AlbumMeta, Track, parse_csv
from vinyl_spliter.project import ProjectData, load_project, save_project


ffmpeg_required = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg is required for CLI integration tests"
)


def _make_side(path: Path, frequency: int = 440, track_count: int = 3) -> None:
    tone = (
        Sine(frequency)
        .to_audio_segment(duration=1000)
        .set_frame_rate(8000)
        .set_channels(1)
    )
    silence = AudioSegment.silent(duration=200, frame_rate=8000)
    audio = tone
    for _ in range(track_count - 1):
        audio += silence + tone
    audio.export(path, format="wav")


def _write_track_list(path: Path, sides: tuple[str, ...] = ("A",), track_count: int = 3) -> None:
    lines = [
        "#Artist: Test Artist",
        "#Album: Test Album",
        "#Year: 2024",
        "#",
        "Title,Length,TrackNumber,Side",
    ]
    for side in sides:
        for number in range(1, track_count + 1):
            lines.append(f"{side} title {number},0:01,{number},{side}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _batch_args() -> list[str]:
    return [
        "--no-review",
        "--no-plot",
        "--min-silence",
        "100",
        "--seek-step",
        "50",
    ]


@pytest.mark.parametrize("output_format", ["mp3", "flac", "wav"])
@ffmpeg_required
def test_cli_exports_formats_and_writes_reloadable_csv(
    tmp_path: Path, output_format: str
) -> None:
    source = tmp_path / "side_a.wav"
    csv_path = tmp_path / "tracks.csv"
    _make_side(source)
    _write_track_list(csv_path)
    output_dir = tmp_path / f"out-{output_format}"
    csv_output = tmp_path / f"tracks-{output_format}.csv"

    status = main(
        [
            str(source),
            str(csv_path),
            "--side",
            "A",
            *_batch_args(),
            "--format",
            output_format,
            "--output-dir",
            str(output_dir),
            "--naming",
            "number_title",
            "--bitrate",
            "128k",
            "--export-csv",
            str(csv_output),
        ]
    )

    files = sorted(output_dir.glob(f"*.{output_format}"))
    assert status == 0
    assert len(files) == 3
    assert all(len(AudioSegment.from_file(path)) > 0 for path in files)
    _meta, tracks = parse_csv(csv_output)
    assert [track.title for track in tracks] == [
        "A title 1",
        "A title 2",
        "A title 3",
    ]


@ffmpeg_required
def test_cli_restoration_and_project_roundtrip(tmp_path: Path) -> None:
    source = tmp_path / "side_a.wav"
    csv_path = tmp_path / "tracks.csv"
    _make_side(source)
    _write_track_list(csv_path)
    project_path = tmp_path / "album.vsplit.json"
    output_dir = tmp_path / "restored"

    status = main(
        [
            str(source),
            str(csv_path),
            "--side",
            "A",
            *_batch_args(),
            "--format",
            "wav",
            "--output-dir",
            str(output_dir),
            "--restore-noise",
            "--restore-declick",
            "--artist",
            "CLI Artist",
            "--save-project",
            str(project_path),
        ]
    )

    assert status == 0
    assert len(list(output_dir.glob("*.wav"))) == 3
    project = load_project(project_path)
    assert project.meta.artist == "CLI Artist"
    assert project.restoration.noise_reduction_enabled is True
    assert project.restoration.declick_enabled is True

    roundtrip_dir = tmp_path / "roundtrip"
    status = main(
        [
            "--project",
            str(project_path),
            "--no-review",
            "--no-plot",
            "--no-restore",
            "--format",
            "wav",
            "--output-dir",
            str(roundtrip_dir),
        ]
    )
    assert status == 0
    assert len(list(roundtrip_dir.glob("*.wav"))) == 3


@ffmpeg_required
def test_cli_all_sides_saves_and_loads_project_states(tmp_path: Path) -> None:
    _make_side(tmp_path / "side_a.wav", frequency=440, track_count=2)
    _make_side(tmp_path / "side_b.wav", frequency=660, track_count=2)
    csv_path = tmp_path / "tracks.csv"
    _write_track_list(csv_path, sides=("A", "B"), track_count=2)
    project_path = tmp_path / "album.vsplit.json"
    output_dir = tmp_path / "all-out"

    status = main(
        [
            "--all",
            str(csv_path),
            *_batch_args(),
            "--format",
            "wav",
            "--output-dir",
            str(output_dir),
            "--export-csv",
            str(tmp_path / "all.csv"),
            "--save-project",
            str(project_path),
        ]
    )

    assert status == 0
    assert set(load_project(project_path).side_states) == {"A", "B"}
    assert len(list(output_dir.glob("*.wav"))) == 4
    assert (tmp_path / "all_A.csv").is_file()
    assert (tmp_path / "all_B.csv").is_file()

    roundtrip_dir = tmp_path / "all-roundtrip"
    status = main(
        [
            "--project",
            str(project_path),
            "--all",
            "--no-review",
            "--no-plot",
            "--no-restore",
            "--format",
            "wav",
            "--output-dir",
            str(roundtrip_dir),
        ]
    )
    assert status == 0
    assert len(list(roundtrip_dir.glob("*.wav"))) == 4


@ffmpeg_required
def test_cli_project_preserves_independent_track_gaps(tmp_path: Path) -> None:
    source = tmp_path / "gap.wav"
    _make_side(source, track_count=2)
    tracks = [
        Track("Gap one", 1000, 1, "A", 0, 1000),
        Track("Gap two", 1000, 2, "A", 1200, 2200),
    ]
    project_path = tmp_path / "gap.vsplit.json"
    save_project(
        project_path,
        ProjectData(
            audio_path=source,
            meta=AlbumMeta(artist="Gap Artist"),
            tracks=tracks,
            cuts=[1000],
            side="A",
        ),
    )
    output_dir = tmp_path / "gap-out"
    saved_path = tmp_path / "gap-saved.vsplit.json"

    status = main(
        [
            "--project",
            str(project_path),
            "--no-review",
            "--no-plot",
            "--no-restore",
            "--format",
            "wav",
            "--output-dir",
            str(output_dir),
            "--save-project",
            str(saved_path),
        ]
    )

    assert status == 0
    durations = sorted(len(AudioSegment.from_file(path)) for path in output_dir.glob("*.wav"))
    assert durations == [1000, 1000]
    saved = load_project(saved_path)
    assert [(track.start_ms, track.end_ms) for track in saved.tracks] == [
        (0, 1000),
        (1200, 2200),
    ]


def test_csv_export_preserves_commas_in_titles(tmp_path: Path) -> None:
    path = tmp_path / "tracks.csv"
    _write_track_csv(
        path,
        AlbumMeta(artist="Artist"),
        [Track("Hello, world", 1000, 1, "A")],
        [],
        1000,
        "A",
    )

    _meta, tracks = parse_csv(path)
    assert tracks[0].title == "Hello, world"


def test_process_seite_returns_boolean(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("vinyl_spliter.cli._run_with_restart", lambda *args: {"side": "A"})
    assert process_seite(tmp_path / "audio.wav", [], AlbumMeta(), "A", False) is True

    monkeypatch.setattr("vinyl_spliter.cli._run_with_restart", lambda *args: None)
    assert process_seite(tmp_path / "audio.wav", [], AlbumMeta(), "A", False) is False
