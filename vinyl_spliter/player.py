from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QWidget,
)

from .core import fmt_ms

if os.name == "nt":
    os.environ.setdefault("QT_MEDIA_BACKEND", "windows")

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtCore import QUrl
    MULTIMEDIA_AVAILABLE = True
except (ImportError, OSError):
    QAudioOutput = None
    QMediaPlayer = None
    QUrl = None
    MULTIMEDIA_AVAILABLE = False


class PlayerBar(QWidget):
    trackStepRequested = Signal(int)
    positionChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.total_ms = 0
        self.loop_start = 0
        self.loop_end: int | None = None
        self.loop_enabled = False
        self.ab_start: int | None = None
        self.ab_end: int | None = None
        self._updating_slider = False
        self._pending_position_ms: int | None = None
        self._play_when_ready = False

        self.play_button = QPushButton("Play")
        self.stop_button = QPushButton("Stop")
        self.previous_button = QPushButton("Prev")
        self.next_button = QPushButton("Next")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 0)
        self.time_label = QLabel("0:00.000 / 0:00.000")
        self.loop_checkbox = QCheckBox("Track loop")
        self.ab_button = QPushButton("A setzen")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        for widget in (
            self.previous_button,
            self.play_button,
            self.stop_button,
            self.next_button,
            self.slider,
            self.time_label,
            self.loop_checkbox,
            self.ab_button,
        ):
            layout.addWidget(widget)
        layout.setStretchFactor(self.slider, 1)

        self.play_button.clicked.connect(self.toggle_playback)
        self.stop_button.clicked.connect(self.stop)
        self.previous_button.clicked.connect(lambda: self.trackStepRequested.emit(-1))
        self.next_button.clicked.connect(lambda: self.trackStepRequested.emit(1))
        self.slider.sliderMoved.connect(self.set_position)
        self.loop_checkbox.toggled.connect(self._loop_toggled)
        self.ab_button.clicked.connect(self._ab_clicked)

        self.media = None
        self.audio_output = None
        if MULTIMEDIA_AVAILABLE:
            self.media = QMediaPlayer(self)
            self.audio_output = QAudioOutput(self)
            self.media.setAudioOutput(self.audio_output)
            self.media.positionChanged.connect(self._on_position)
            self.media.durationChanged.connect(self._on_duration)
            self.media.playbackStateChanged.connect(self._on_state)
            self.media.mediaStatusChanged.connect(self._on_media_status)
        else:
            self.time_label.setText("QtMultimedia is unavailable")
        self.set_audio_loaded(False)

    def set_audio_loaded(self, loaded: bool) -> None:
        self.play_button.setEnabled(bool(loaded and self.media is not None))
        self.stop_button.setEnabled(bool(loaded))

    def load(self, path: Path, total_ms: int, start_ms: int | None = None) -> None:
        self.total_ms = max(0, int(total_ms))
        self.slider.setRange(0, self.total_ms)
        self._pending_position_ms = (
            None if start_ms is None else max(0, min(int(start_ms), self.total_ms))
        )
        self._play_when_ready = False
        self.clear_loop()
        self.set_audio_loaded(True)
        if self.media is not None:
            self.media.setSource(QUrl.fromLocalFile(str(Path(path).expanduser().resolve())))
            if self._pending_position_ms is not None:
                self._apply_pending_position()
            if self._pending_position_ms is not None:
                position = self._pending_position_ms
                self._updating_slider = True
                self.slider.setValue(position)
                self._updating_slider = False
                self.positionChanged.emit(position)
                self._update_label(position)

    def set_total_duration(self, total_ms: int) -> None:
        self.total_ms = max(0, int(total_ms))
        self.slider.setRange(0, self.total_ms)
        if self.total_ms == 0:
            self.set_audio_loaded(False)
        self._update_label(self.slider.value())

    def toggle_playback(self) -> None:
        if self.media is None:
            return
        if self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media.pause()
        else:
            self.play()

    def play(self) -> None:
        if self.media is None:
            return
        if self._pending_position_ms is not None:
            self._play_when_ready = True
            self._apply_pending_position()
            return
        if not self.is_playing():
            self.media.play()

    def is_playing(self) -> bool:
        return (
            self.media is not None
            and self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        )

    def _apply_pending_position(self) -> None:
        if self.media is None or self._pending_position_ms is None:
            return
        ready_states = (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        )
        if self.media.mediaStatus() not in ready_states:
            return
        position = self._pending_position_ms
        self._pending_position_ms = None
        self.set_position(position)
        if self._play_when_ready:
            self._play_when_ready = False
            self.media.play()

    def _on_media_status(self, _status) -> None:
        self._apply_pending_position()

    def stop(self) -> None:
        self._pending_position_ms = None
        self._play_when_ready = False
        if self.media is not None:
            self.media.stop()
        self._updating_slider = True
        self.slider.setValue(0)
        self._updating_slider = False
        self.positionChanged.emit(0)
        self._update_label(0)

    def unload(self) -> None:
        self.stop()
        media = self.media
        audio_output = self.audio_output
        self.media = None
        self.audio_output = None
        for obj in (media, audio_output):
            if obj is not None:
                obj.deleteLater()
                QCoreApplication.sendPostedEvents(obj, QEvent.DeferredDelete)
        self.clear_loop()
        self.set_total_duration(0)

    def set_position(self, position_ms: int) -> None:
        position_ms = max(0, min(int(position_ms), self.total_ms))
        self._pending_position_ms = position_ms
        if self.media is not None:
            self.media.setPosition(position_ms)
            ready_states = (
                QMediaPlayer.MediaStatus.LoadedMedia,
                QMediaPlayer.MediaStatus.BufferedMedia,
            )
            if self.media.mediaStatus() in ready_states:
                self._pending_position_ms = None
        self._updating_slider = True
        self.slider.setValue(position_ms)
        self._updating_slider = False
        self.positionChanged.emit(position_ms)
        self._update_label(position_ms)

    def set_loop_bounds(self, start_ms: int, end_ms: int, enabled: bool = True) -> None:
        self.loop_start = max(0, int(start_ms))
        self.loop_end = max(self.loop_start + 1, int(end_ms))
        self.loop_enabled = bool(enabled)
        self.loop_checkbox.setChecked(bool(enabled))

    def clear_loop(self) -> None:
        self.loop_enabled = False
        self.loop_end = None
        self.ab_start = None
        self.ab_end = None
        self.loop_checkbox.setChecked(False)
        self.ab_button.setText("A setzen")

    def _loop_toggled(self, enabled: bool) -> None:
        self.loop_enabled = bool(enabled and self.loop_end is not None)
        if enabled and self.loop_end is None:
            self.loop_start = 0
            self.loop_end = self.total_ms
            self.loop_enabled = True

    def _ab_clicked(self) -> None:
        position = self.slider.value()
        if self.ab_start is None or self.ab_end is not None:
            self.ab_start = position
            self.ab_end = None
            self.ab_button.setText("B setzen")
            return
        self.ab_end = position
        if self.ab_end <= self.ab_start:
            self.ab_start, self.ab_end = self.ab_end, self.ab_start
        self.set_loop_bounds(self.ab_start, self.ab_end)
        self.ab_button.setText("Reset A/B")

    def _on_position(self, position_ms: int) -> None:
        if not self._updating_slider:
            self._updating_slider = True
            self.slider.setValue(position_ms)
            self._updating_slider = False
        self._update_label(position_ms)
        self.positionChanged.emit(position_ms)
        if (
            self.loop_enabled
            and self.loop_end is not None
            and position_ms >= self.loop_end
            and self.media is not None
        ):
            self.media.setPosition(self.loop_start)
            self.media.play()

    def _on_duration(self, duration_ms: int) -> None:
        if duration_ms > 0 and self.total_ms <= 0:
            self.set_total_duration(duration_ms)

    def _on_state(self, _state) -> None:
        if self.media is None:
            return
        playing = self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText("Pause" if playing else "Play")

    def _update_label(self, position_ms: int) -> None:
        self.time_label.setText(f"{fmt_ms(position_ms)} / {fmt_ms(self.total_ms)}")
