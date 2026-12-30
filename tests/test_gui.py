import faulthandler
import os
import shutil
import time
import wave

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vinyl_spliter.core import Track
from vinyl_spliter.gui import ALL_SIDES, MainWindow
from vinyl_spliter.player import PlayerBar
from vinyl_spliter.waveform import WaveformWidget


def test_waveform_and_main_window_smoke() -> None:
    application = QApplication.instance() or QApplication([])
    waveform = WaveformWidget()
    waveform.set_audio([0.0, 0.5, 1.0, 0.5], 4000)
    waveform.set_data([1000, 3000], [2000], [2000], [])
    assert waveform.visible_range()[1] == 4000
    window = MainWindow()
    assert window.table.columnCount() == 6
    window.close()
    waveform.close()
    application.processEvents()


def test_first_track_start_marker_uses_manual_bounds() -> None:
    application = QApplication.instance() or QApplication([])
    waveform = WaveformWidget()
    waveform.set_audio([0.0, 0.5, 1.0, 0.5], 4000)
    waveform.set_data(
        [], [], [], [Track("A", 1000, start_ms=500, end_ms=1500)]
    )
    assert waveform.first_track_start_ms == 500
    waveform.set_data([], [], [], [Track("A", 1000)])
    assert waveform.first_track_start_ms == 0
    waveform.close()
    application.processEvents()


def test_first_track_marker_uses_visible_range_after_tracks() -> None:
    application = QApplication.instance() or QApplication([])
    waveform = WaveformWidget()
    waveform.resize(400, 220)
    waveform.set_audio([0.0, 0.5, 1.0, 0.5], 4000)
    waveform.set_data(
        [],
        [],
        [],
        [
            Track("A", 1000, start_ms=500, end_ms=1500),
            Track("B", 1000, start_ms=3000, end_ms=4000),
        ],
    )
    waveform.set_cursor(0)
    waveform.show()
    application.processEvents()
    image = waveform.grab().toImage()
    assert image.pixelColor(50, 100).name() == "#f9ab00"
    assert image.pixelColor(300, 100).name() != "#f9ab00"
    waveform.close()
    application.processEvents()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the waveform test")
def test_main_waveform_click_updates_timestamp(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    audio_path = tmp_path / "side.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 32000)
    window = MainWindow()
    window._load_audio(audio_path)
    window.show()
    application.processEvents()
    QTest.mouseClick(
        window.waveform,
        Qt.MouseButton.LeftButton,
        pos=QPoint(window.waveform.width() // 2, window.waveform.height() // 2),
    )
    application.processEvents()
    assert window.player.slider.value() == 2000
    assert "0:02.000" in window.waveform_time_label.text()
    window.player.stop()
    window.close()
    application.processEvents()


def test_csv_import_shows_all_sides(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    csv_path = tmp_path / "album.csv"
    csv_path.write_text(
        "#Artist: Example\n#Album Artist: Example Band\n#Album: Example Album\n#Year: 2024\n#\n"
        "Title,Length,TrackNumber,Side\n"
        "A,0:01,1,A\n"
        "B,0:01,2,A\n"
        "C,0:01,1,B\n",
        encoding="utf-8",
    )
    window = MainWindow()
    window._load_csv(csv_path)
    assert window.table.rowCount() == 3
    assert window.table.item(0, 4).text() == "0:01.000"
    assert window.warning_list.count() == 0
    assert window.project.side == ALL_SIDES
    assert window.side_combo.currentData() == ALL_SIDES
    assert window.artist_edit.text() == "Example"
    assert window.album_artist_edit.text() == "Example Band"
    assert window.album_edit.text() == "Example Album"
    assert window.year_edit.text() == "2024"
    assert window.player.previous_button.isEnabled()
    assert window.player.next_button.isEnabled()
    window.close()
    application.processEvents()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the CSV test")
def test_csv_import_keeps_preloaded_audio(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    audio_path = tmp_path / "side_a.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 8000)
    csv_path = tmp_path / "album.csv"
    csv_path.write_text(
        "#Artist: Example\n#\n"
        "Title,Length,TrackNumber,Side\n"
        "A1,0:01,1,A\n"
        "A2,0:01,2,A\n"
        "B1,0:01,1,B\n",
        encoding="utf-8",
    )
    window = MainWindow()
    window._load_audio(audio_path)
    window._load_csv(csv_path)
    assert window.audio is not None
    assert window.project.audio_path == audio_path.resolve()
    assert window.project.side == "A"
    assert window.table.rowCount() == 2
    window.close()
    application.processEvents()


def test_player_buttons_follow_audio(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    player = PlayerBar()
    audio_path = tmp_path / "side.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 800)
    player.load(audio_path, 1000)
    assert player.stop_button.isEnabled()
    if player.media is not None:
        assert player.play_button.isEnabled()
    player.set_total_duration(0)
    assert not player.stop_button.isEnabled()
    player.close()
    application.processEvents()


def test_restoration_controls_update_project() -> None:
    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.noise_enabled_checkbox.setChecked(True)
    window.noise_strength_spin.setValue(20.0)
    window.declick_enabled_checkbox.setChecked(True)
    window.declick_threshold_spin.setValue(1.8)
    assert window.project.restoration.noise_reduction_enabled is True
    assert window.project.restoration.noise_reduction == 20.0
    assert window.project.restoration.declick_enabled is True
    assert window.project.restoration.declick_threshold == 1.8
    assert window.noise_strength_spin.isEnabled()
    assert window.declick_threshold_spin.isEnabled()
    window.close()
    application.processEvents()


def test_restoration_dialog_opens_from_menu_and_player_stays_visible() -> None:
    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    assert not window.restoration_dialog.isVisible()
    assert window.main_scroll.widgetResizable()
    assert window.centralWidget().isAncestorOf(window.table)
    assert window.centralWidget().isAncestorOf(window.waveform)

    window.restoration_action.trigger()
    application.processEvents()
    assert window.restoration_dialog.isVisible()
    assert window.restoration_dialog.isAncestorOf(window.noise_enabled_checkbox)
    assert window.restoration_dialog.isAncestorOf(window.declick_enabled_checkbox)

    window.resize(900, 600)
    application.processEvents()
    assert window.player.isVisible()
    assert window.player.geometry().bottom() < window.centralWidget().height()

    window.restoration_dialog.close()
    window.close()
    application.processEvents()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the GUI test")
def test_restoration_seek_and_comparison_are_connected(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    audio_path = tmp_path / "side.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 16000)

    window = MainWindow()
    window._load_audio(audio_path)
    window._seek_restoration_position(750)
    assert window.player.slider.value() == 750
    assert window.restoration_seek_slider.value() == 750
    assert window.comparison_waveform.cursor_ms == 750

    window.comparison_waveform.seekRequested.emit(1250)
    assert window.player.slider.value() == 1250
    assert window.restoration_seek_slider.value() == 1250
    assert window.comparison_waveform.cursor_ms == 1250
    assert window.restoration_progress.maximum() == 100

    window.restoration_dialog.close()
    window.close()
    application.processEvents()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the analysis test")
def test_silence_analysis_runs_in_background_with_progress(tmp_path, monkeypatch) -> None:
    application = QApplication.instance() or QApplication([])
    audio_path = tmp_path / "side.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 16000)

    def fake_find_silence_centers(*_args, **kwargs):
        callback = kwargs.get("progress_callback")
        if callback is not None:
            callback(50)
        return [1000]

    monkeypatch.setattr("vinyl_spliter.gui.find_silence_centers", fake_find_silence_centers)
    window = MainWindow()
    window._load_audio(audio_path)
    window.project.tracks = [Track("A", 1000, 1), Track("B", 1000, 2)]
    window.auto_analyze(create_if_empty=False)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and window._analysis_thread is not None:
        application.processEvents()
        time.sleep(0.01)
    application.processEvents()
    assert window._analysis_thread is None
    assert window.analysis_progress.value() == 100
    assert window.project.candidates == [1000]
    assert window.detect_button.isEnabled()
    window.player.stop()
    window.close()
    application.processEvents()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required for the restoration test")
def test_restoration_requires_explicit_start_and_play(tmp_path, monkeypatch) -> None:
    application = QApplication.instance() or QApplication([])
    audio_path = tmp_path / "side.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 16000)

    messages = []
    monkeypatch.setattr(
        "vinyl_spliter.gui.QMessageBox.information",
        lambda *args: messages.append(args),
    )
    faulthandler.dump_traceback_later(30)
    window = MainWindow()
    try:
        window._load_audio(audio_path)
        window.preview_restoration()
        assert window._restoration_thread is None
        assert messages

        window.noise_enabled_checkbox.setChecked(True)
        window.start_restoration_button.click()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and (
            window._restoration_thread is not None or window._preview_path is None
        ):
            application.processEvents()
            time.sleep(0.05)
        application.processEvents()
        assert window._preview_path is not None
        assert not window.player.is_playing()
        assert window.preview_restoration_button.isEnabled()

        window.preview_restoration_button.click()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not window.player.is_playing():
            application.processEvents()
            time.sleep(0.05)
        assert window.player.is_playing()
    finally:
        window.player.stop()
        window.restoration_dialog.close()
        window.close()
        application.processEvents()
        faulthandler.cancel_dump_traceback_later()
    assert window.player.media is None
    assert window.player.audio_output is None
