import shutil
from pathlib import Path

import pytest
from pydub import AudioSegment

from vinyl_spliter.core import AlbumMeta, Track, export_tracks


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the export test")
def test_mp3_export_contains_title_tag(tmp_path: Path) -> None:
    audio = AudioSegment.silent(duration=1000, frame_rate=8000)
    tracks = [Track("Test title", 1000, 1)]
    paths = export_tracks(
        audio,
        tracks,
        [],
        AlbumMeta(artist="Artist", album="Album"),
        tmp_path,
    )
    assert paths[0].name == "Test title.mp3"
    from mutagen.id3 import ID3
    tags = ID3(paths[0])
    assert str(tags["TIT2"]) == "Test title"
    assert str(tags["TPE1"]) == "Artist"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the export test")
@pytest.mark.parametrize("format_name", ["flac", "wav"])
def test_flac_and_wav_export(tmp_path: Path, format_name: str) -> None:
    audio = AudioSegment.silent(duration=500, frame_rate=8000)
    paths = export_tracks(
        audio,
        [Track("Test title", 500, 1)],
        [],
        AlbumMeta(artist="Artist"),
        tmp_path,
        output_format=format_name,
    )
    assert paths[0].suffix == f".{format_name}"
    assert paths[0].stat().st_size > 0
