import shutil
import sys
from pathlib import Path

import pytest
from pydub import AudioSegment

from vinyl_spliter.core import AlbumMeta
from vinyl_spliter.project import ProjectData, load_project, save_project
from vinyl_spliter.restoration import RestorationSettings, _run_with_progress, restore_audio


def test_restoration_filter_chain_and_defaults() -> None:
    settings = RestorationSettings()
    with pytest.raises(ValueError):
        settings.filter_chain()
    settings.noise_reduction_enabled = True
    assert settings.filter_chain() == "afftdn=nr=12:nf=-50:nt=vinyl"
    settings.declick_enabled = True
    settings.declick_threshold = 1.8
    chain = settings.filter_chain()
    assert chain.startswith("adeclick=t=1.8:w=55:o=75:a=2:b=2,")
    assert chain.endswith("afftdn=nr=12:nf=-50:nt=vinyl")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the restoration test")
def test_restore_audio_creates_playable_wav(tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    source_audio = AudioSegment.silent(duration=500, frame_rate=8000)
    source_audio.export(source, format="wav")
    settings = RestorationSettings(
        noise_reduction_enabled=True,
        declick_enabled=True,
    )
    progress: list[int] = []
    output = restore_audio(
        source,
        tmp_path / "restored.wav",
        settings,
        total_ms=len(source_audio),
        progress_callback=progress.append,
    )
    restored = AudioSegment.from_file(output)
    assert output.is_file()
    assert len(restored) == 500
    assert progress[-1] == 100
    assert all(0 <= value <= 100 for value in progress)


def test_progress_parser_reports_intermediate_positions() -> None:
    progress: list[int] = []
    command = [
        sys.executable,
        "-c",
        "print('out_time_ms=500000'); print('out_time_ms=1000000')",
    ]
    result = _run_with_progress(command, 1000, progress.append)
    assert result.returncode == 0
    assert progress == [50, 100]


def test_restoration_settings_project_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "album.vsplit.json"
    project = ProjectData(
        meta=AlbumMeta(artist="Artist"),
        restoration=RestorationSettings(
            noise_reduction_enabled=True,
            declick_enabled=True,
            noise_reduction=18.0,
            noise_floor=-45.0,
            declick_threshold=1.7,
        ),
    )
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.restoration.noise_reduction_enabled is True
    assert loaded.restoration.declick_enabled is True
    assert loaded.restoration.noise_reduction == 18.0
    assert loaded.restoration.noise_floor == -45.0
    assert loaded.restoration.declick_threshold == 1.7
