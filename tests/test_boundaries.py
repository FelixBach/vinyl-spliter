import os
import shutil
from pathlib import Path

import pytest
from pydub import AudioSegment

from vinyl_spliter.core import (
    AlbumMeta,
    Track,
    apply_cuts,
    export_tracks,
)


def test_manual_table_times_create_persistent_gap(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from vinyl_spliter.gui import MainWindow

    application = QApplication.instance() or QApplication([])
    audio_path = tmp_path / "side.wav"
    AudioSegment.silent(duration=8000, frame_rate=8000).export(audio_path, format="wav")
    window = MainWindow()
    window._load_audio(audio_path)
    window.project.tracks = [
        Track("A", 2500, 1, "A"),
        Track("B", 3000, 2, "A"),
        Track("C", 2500, 3, "A"),
    ]
    window.project.cuts = [2500, 5500]
    apply_cuts(window.project.tracks, window.project.cuts, 8000)
    window._after_change()

    window.table.item(0, 3).setText("0:02.000")
    assert window.project.tracks[0].end_ms == 2000
    assert window.project.tracks[1].start_ms == 2500

    window.table.item(1, 2).setText("0:03.000")
    window._refresh_all()
    assert window.project.tracks[0].end_ms == 2000
    assert window.project.tracks[1].start_ms == 3000
    assert window.project.tracks[1].start_ms - window.project.tracks[0].end_ms == 1000
    assert window.table.item(0, 3).text() == "0:02.000"
    assert window.table.item(1, 2).text() == "0:03.000"
    from vinyl_spliter.project import load_project
    window.project_path = tmp_path / "gap.vsplit.json"
    window.save_current_project()
    loaded = load_project(window.project_path)
    assert loaded.tracks[0].end_ms == 2000
    assert loaded.tracks[1].start_ms == 3000
    window.close()
    application.processEvents()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the export test")
def test_export_uses_independent_track_intervals(tmp_path: Path) -> None:
    audio = AudioSegment.silent(duration=8000, frame_rate=8000)
    tracks = [
        Track("A", 2000, 1, start_ms=0, end_ms=2000),
        Track("B", 2500, 2, start_ms=3000, end_ms=5500),
        Track("C", 2500, 3, start_ms=5500, end_ms=8000),
    ]
    paths = export_tracks(
        audio,
        tracks,
        [2000, 5500],
        meta=AlbumMeta(),
        output_dir=tmp_path,
        output_format="wav",
    )
    lengths = [len(AudioSegment.from_file(path)) for path in paths]
    assert lengths == [2000, 2500, 2500]
