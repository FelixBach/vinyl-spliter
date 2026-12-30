from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QSignalBlocker, QThread, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenuBar,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSpinBox,
    QSplitter as QSpliter,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from pydub import AudioSegment

from .comparison import RestorationComparisonWidget
from .core import (
    AlbumMeta,
    Track,
    apply_cuts,
    cuts_from_tracks,
    build_tracks_from_silence,
    choose_cuts,
    cumulative_targets,
    export_tracks,
    find_audio_for_seite,
    find_silence_centers,
    fmt_ms,
    group_by_seite,
    parse_csv,
    parse_duration_input,
    peak_envelope,
    require_ffmpeg,
    sanitize,
    track_bounds,
    validate_track_bounds,
)
from .player import PlayerBar
from .project import ProjectData, load_project, save_project
from .restoration import RestorationSettings, restore_audio
from .waveform import WaveformWidget


ALL_SIDES = "__all__"


class RestorationWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(str)
    progress = Signal(int)

    def __init__(
        self,
        input_path: Path,
        output_path: Path,
        settings: RestorationSettings,
        parent: QWidget | None = None,
        *,
        total_ms: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.input_path = input_path
        self.output_path = output_path
        self.settings = settings
        self.total_ms = total_ms

    def run(self) -> None:
        try:
            restore_audio(
                self.input_path,
                self.output_path,
                self.settings,
                total_ms=self.total_ms,
                progress_callback=self.progress.emit,
            )
            self.succeeded.emit(str(self.output_path))
        except Exception as error:
            self.failed.emit(str(error))


class SilenceAnalysisWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    progress = Signal(int)

    def __init__(
        self,
        audio: AudioSegment,
        threshold_db: float,
        min_silence_len_ms: int,
        seek_step_ms: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.audio = audio
        self.threshold_db = threshold_db
        self.min_silence_len_ms = min_silence_len_ms
        self.seek_step_ms = seek_step_ms

    def run(self) -> None:
        try:
            candidates = find_silence_centers(
                self.audio,
                threshold_db=self.threshold_db,
                min_silence_len_ms=self.min_silence_len_ms,
                seek_step_ms=self.seek_step_ms,
                progress_callback=self.progress.emit,
            )
            self.succeeded.emit(candidates)
        except Exception as error:
            self.failed.emit(str(error))


class ExportDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        audio_path: Path,
        tracks: Sequence[Track],
        cuts: Sequence[int],
        restoration_enabled: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export tracks")
        self.resize(560, 440)
        self.options: dict[str, object] | None = None
        self.tracks = list(tracks)
        self.cuts = list(cuts)
        default_folder = audio_path.parent / f"{audio_path.stem}_tracks"

        self.format_combo = QComboBox()
        self.format_combo.addItems(["mp3", "flac", "wav"])
        self.bitrate_combo = QComboBox()
        self.bitrate_combo.setEditable(True)
        self.bitrate_combo.addItems(["128k", "192k", "256k", "320k"])
        self.bitrate_combo.setCurrentText("320k")
        self.folder_edit = QLineEdit(str(default_folder))
        self.folder_button = QPushButton("Browse")
        self.naming_combo = QComboBox()
        self.naming_combo.addItem("Title only", "title")
        self.naming_combo.addItem("Track number - title", "number_title")
        self.restore_checkbox = QCheckBox("Export with restoration")
        self.restore_checkbox.setChecked(restoration_enabled)
        self.preview = QListWidget()

        form = QFormLayout()
        form.addRow("Format", self.format_combo)
        form.addRow("MP3 bitrate", self.bitrate_combo)
        form.addRow("Naming scheme", self.naming_combo)
        form.addRow(self.restore_checkbox)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit)
        folder_row.addWidget(self.folder_button)
        form.addRow("Output folder", folder_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel("The following files will be written:"))
        layout.addWidget(self.preview)
        layout.addWidget(buttons)
        self.folder_button.clicked.connect(self._choose_folder)
        self.format_combo.currentTextChanged.connect(self._update_preview)
        self.naming_combo.currentIndexChanged.connect(self._update_preview)
        self.folder_edit.textChanged.connect(self._update_preview)
        self._update_preview()

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Output folder", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def _update_preview(self) -> None:
        self.preview.clear()
        extension = self.format_combo.currentText().lower()
        naming = self.naming_combo.currentData()
        used: set[str] = set()
        for track in self.tracks:
            base = sanitize(track.title)
            if naming == "number_title":
                base = sanitize(f"{track.number:02d} - {track.title}")
            candidate = base
            index = 2
            while candidate.casefold() in used:
                candidate = f"{base} ({index})"
                index += 1
            used.add(candidate.casefold())
            self.preview.addItem(f"{candidate}.{extension}")

    def _accept(self) -> None:
        folder = self.folder_edit.text().strip()
        if not folder:
            QMessageBox.warning(self, "Export", "Please select an output folder.")
            return
        self.options = {
            "output_dir": Path(folder).expanduser(),
            "output_format": self.format_combo.currentText().lower(),
            "bitrate": self.bitrate_combo.currentText().strip() or "320k",
            "naming": self.naming_combo.currentData(),
            "restore": self.restore_checkbox.isChecked(),
        }
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Vinyl Spliter")
        self.resize(1400, 900)
        self.project = ProjectData()
        self.project_path: Path | None = None
        self.album_tracks: list[Track] = []
        self.audio: AudioSegment | None = None
        self._undo_stack: list[tuple[ProjectData, list[Track]]] = []
        self._redo_stack: list[tuple[ProjectData, list[Track]]] = []
        self._updating_table = False
        self._updating_side = False
        self._updating_parameters = False
        self._updating_restoration = False
        self._restoration_thread: RestorationWorker | None = None
        self._analysis_thread: SilenceAnalysisWorker | None = None
        self._analysis_create_if_empty = False
        self._preview_tempdir: tempfile.TemporaryDirectory | None = None
        self._preview_path: Path | None = None
        self._preview_settings: RestorationSettings | None = None
        self._pending_preview_settings: RestorationSettings | None = None
        self._preview_position_ms = 0
        self._original_comparison_peaks = None
        self._build_ui()
        self._refresh_all()

    def _build_ui(self) -> None:
        self.open_audio_action = QAction("Open audio...", self)
        self.open_audio_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_audio_action.triggered.connect(self.open_audio)
        self.open_csv_action = QAction("Load CSV...", self)
        self.open_csv_action.triggered.connect(self.open_csv)
        self.export_csv_action = QAction("Export CSV...", self)
        self.export_csv_action.triggered.connect(self.export_csv)
        self.open_project_action = QAction("Open project...", self)
        self.open_project_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_project_action.triggered.connect(self.open_project)
        self.save_project_action = QAction("Save project", self)
        self.save_project_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_project_action.triggered.connect(self.save_current_project)
        self.save_project_as_action = QAction("Save project as...", self)
        self.save_project_as_action.triggered.connect(self.save_project_as)
        self.export_action = QAction("Export...", self)
        self.export_action.setShortcut("Ctrl+E")
        self.export_action.triggered.connect(self.export)
        self.restoration_action = QAction("Restoration...", self)
        self.restoration_action.triggered.connect(self.open_restoration)
        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self.undo)
        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.redo_action.triggered.connect(self.redo)

        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("File")
        for action in (
            self.open_audio_action,
            self.open_csv_action,
            self.export_csv_action,
            self.open_project_action,
            self.save_project_action,
            self.save_project_as_action,
            self.export_action,
        ):
            file_menu.addAction(action)
        edit_menu = menu_bar.addMenu("Edit")
        edit_menu.addAction(self.restoration_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)

        toolbar = QToolBar("Main tools")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        for action in (
            self.open_audio_action,
            self.open_csv_action,
            self.export_csv_action,
            self.save_project_action,
            self.export_action,
            self.restoration_action,
            self.undo_action,
            self.redo_action,
        ):
            toolbar.addAction(action)

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        self.main_scroll = QScrollArea()
        self.main_scroll.setWidgetResizable(True)
        self.main_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.main_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        top_spliter = QSpliter(Qt.Orientation.Horizontal)
        metadata_group = QGroupBox("Album and analysis")
        metadata_form = QFormLayout(metadata_group)
        self.artist_edit = QLineEdit()
        self.album_artist_edit = QLineEdit()
        self.album_edit = QLineEdit()
        self.year_edit = QLineEdit()
        self.side_combo = QComboBox()
        self.side_combo.setEditable(True)
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(-100.0, 0.0)
        self.threshold_spin.setValue(-40.0)
        self.threshold_spin.setSuffix(" dB")
        self.min_silence_spin = QSpinBox()
        self.min_silence_spin.setRange(50, 60000)
        self.min_silence_spin.setValue(400)
        self.min_silence_spin.setSuffix(" ms")
        self.detect_button = QPushButton("Detect silence / create tracks")
        self.recalculate_button = QPushButton("Recalculate automatic split")
        self.snap_checkbox = QCheckBox("Snap-to-Silence")
        self.snap_checkbox.setChecked(True)
        self.auto_save_checkbox = QCheckBox("Auto-save project")
        metadata_form.addRow("Artist", self.artist_edit)
        metadata_form.addRow("Album Artist", self.album_artist_edit)
        metadata_form.addRow("Album", self.album_edit)
        metadata_form.addRow("Year", self.year_edit)
        metadata_form.addRow("Side", self.side_combo)
        metadata_form.addRow("Threshold", self.threshold_spin)
        metadata_form.addRow("Minimum silence", self.min_silence_spin)
        metadata_form.addRow(self.detect_button)
        metadata_form.addRow(self.recalculate_button)
        self.analysis_progress = QProgressBar()
        self.analysis_progress.setRange(0, 100)
        self.analysis_progress.setValue(0)
        self.analysis_progress.setFormat("Silence analysis: %p%")
        self.analysis_progress.setVisible(False)
        metadata_form.addRow(self.analysis_progress)
        metadata_form.addRow(self.snap_checkbox)
        metadata_form.addRow(self.auto_save_checkbox)
        metadata_group.setMaximumWidth(310)
        top_spliter.addWidget(metadata_group)

        table_group = QGroupBox("Tracks")
        table_layout = QVBoxLayout(table_group)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["#", "Title", "Start", "End", "Length", "Side"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        table_layout.addWidget(self.table)
        table_buttons = QHBoxLayout()
        self.add_track_button = QPushButton("+ Track")
        self.remove_track_button = QPushButton("- Track")
        self.split_track_button = QPushButton("Split at cursor")
        self.merge_track_button = QPushButton("Merge selection")
        self.duplicate_track_button = QPushButton("Duplicate")
        self.move_up_button = QPushButton("Move up")
        self.move_down_button = QPushButton("Move down")
        for button in (
            self.add_track_button,
            self.remove_track_button,
            self.split_track_button,
            self.merge_track_button,
            self.duplicate_track_button,
            self.move_up_button,
            self.move_down_button,
        ):
            table_buttons.addWidget(button)
        table_layout.addLayout(table_buttons)
        top_spliter.addWidget(table_group)
        top_spliter.setSizes([310, 1000])
        scroll_layout.addWidget(top_spliter, 1)

        self.waveform = WaveformWidget()
        scroll_layout.addWidget(self.waveform, 2)
        self.waveform_time_label = QLabel("Position: 0:00.000 / 0:00.000")
        scroll_layout.addWidget(self.waveform_time_label)
        self.wave_scroll = QScrollBar(Qt.Orientation.Horizontal)
        scroll_layout.addWidget(self.wave_scroll)

        self.warning_list = QListWidget()
        self.warning_list.setMaximumHeight(110)
        scroll_layout.addWidget(self.warning_list)
        self.main_scroll.setWidget(scroll_content)
        root.addWidget(self.main_scroll, 1)

        self.player = PlayerBar()
        root.addWidget(self.player)
        self.status_label = QLabel()
        root.addWidget(self.status_label)

        self.restoration_dialog = QDialog(self)
        self.restoration_dialog.setWindowTitle("Restoration: noise and clicks")
        self.restoration_dialog.setModal(False)
        self.restoration_dialog.resize(820, 650)
        restoration_layout = QVBoxLayout(self.restoration_dialog)
        restoration_group = QGroupBox("Noise and clicks")
        restoration_form = QFormLayout(restoration_group)
        self.noise_enabled_checkbox = QCheckBox("Reduce noise")
        self.noise_strength_spin = QDoubleSpinBox()
        self.noise_strength_spin.setRange(0.01, 97.0)
        self.noise_strength_spin.setValue(12.0)
        self.noise_strength_spin.setSingleStep(1.0)
        self.noise_floor_spin = QDoubleSpinBox()
        self.noise_floor_spin.setRange(-80.0, -20.0)
        self.noise_floor_spin.setValue(-50.0)
        self.noise_floor_spin.setSuffix(" dB")
        self.declick_enabled_checkbox = QCheckBox("Remove clicks")
        self.declick_threshold_spin = QDoubleSpinBox()
        self.declick_threshold_spin.setRange(1.0, 100.0)
        self.declick_threshold_spin.setValue(2.0)
        self.declick_threshold_spin.setSingleStep(0.1)
        self.declick_window_spin = QDoubleSpinBox()
        self.declick_window_spin.setRange(10.0, 100.0)
        self.declick_window_spin.setValue(55.0)
        self.declick_window_spin.setSuffix(" ms")
        self.declick_overlap_spin = QDoubleSpinBox()
        self.declick_overlap_spin.setRange(50.0, 95.0)
        self.declick_overlap_spin.setValue(75.0)
        self.declick_overlap_spin.setSuffix(" %")
        self.start_restoration_button = QPushButton("Start restoration")
        self.preview_restoration_button = QPushButton("Play restored track")
        self.original_audio_button = QPushButton("Play original")
        self.start_restoration_button.setEnabled(False)
        self.preview_restoration_button.setEnabled(False)
        self.original_audio_button.setEnabled(False)
        restoration_form.addRow(self.noise_enabled_checkbox, self.noise_strength_spin)
        restoration_form.addRow("Noise floor", self.noise_floor_spin)
        restoration_form.addRow(self.declick_enabled_checkbox, self.declick_threshold_spin)
        restoration_form.addRow("Window", self.declick_window_spin)
        restoration_form.addRow("Overlap", self.declick_overlap_spin)
        restoration_form.addRow(self.start_restoration_button, self.preview_restoration_button)
        restoration_form.addRow(self.original_audio_button)
        restoration_layout.addWidget(restoration_group)

        self.restoration_progress = QProgressBar()
        self.restoration_progress.setRange(0, 100)
        self.restoration_progress.setValue(0)
        self.restoration_progress.setFormat("Restoration: %p%")
        restoration_layout.addWidget(self.restoration_progress)

        restoration_layout.addWidget(QLabel("Position / seek"))
        self.restoration_seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.restoration_seek_slider.setRange(0, 0)
        self.restoration_seek_slider.setEnabled(False)
        self.restoration_seek_slider.setToolTip(
            "Select a position; the restored track starts there."
        )
        restoration_layout.addWidget(self.restoration_seek_slider)
        self.restoration_seek_label = QLabel("Position: 0:00.000")
        restoration_layout.addWidget(self.restoration_seek_label)
        self.restoration_play_position_button = QPushButton(
            "Play current track from position"
        )
        self.restoration_play_position_button.setEnabled(False)
        restoration_layout.addWidget(self.restoration_play_position_button)

        restoration_layout.addWidget(
            QLabel("Original and restored – click or drag to seek")
        )
        self.comparison_waveform = RestorationComparisonWidget()
        restoration_layout.addWidget(self.comparison_waveform, 1)

        restoration_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        restoration_buttons.rejected.connect(self.restoration_dialog.close)
        restoration_layout.addWidget(restoration_buttons)

        self.add_track_button.clicked.connect(self.add_track)
        self.remove_track_button.clicked.connect(self.remove_selected_tracks)
        self.split_track_button.clicked.connect(self.split_selected_track)
        self.merge_track_button.clicked.connect(self.merge_selected_tracks)
        self.duplicate_track_button.clicked.connect(self.duplicate_selected_track)
        self.move_up_button.clicked.connect(lambda: self.move_selected_track(-1))
        self.move_down_button.clicked.connect(lambda: self.move_selected_track(1))
        self.detect_button.clicked.connect(lambda: self.auto_analyze(create_if_empty=True))
        self.recalculate_button.clicked.connect(lambda: self.auto_analyze(create_if_empty=False))
        self.table.itemChanged.connect(self._table_item_changed)
        self.table.itemSelectionChanged.connect(self._table_selection_changed)
        self.side_combo.currentIndexChanged.connect(self._side_changed)
        self.threshold_spin.valueChanged.connect(self._parameters_changed)
        self.min_silence_spin.valueChanged.connect(self._parameters_changed)
        self.noise_enabled_checkbox.toggled.connect(self._restoration_settings_changed)
        self.noise_strength_spin.valueChanged.connect(self._restoration_settings_changed)
        self.noise_floor_spin.valueChanged.connect(self._restoration_settings_changed)
        self.declick_enabled_checkbox.toggled.connect(self._restoration_settings_changed)
        self.declick_threshold_spin.valueChanged.connect(self._restoration_settings_changed)
        self.declick_window_spin.valueChanged.connect(self._restoration_settings_changed)
        self.declick_overlap_spin.valueChanged.connect(self._restoration_settings_changed)
        self.start_restoration_button.clicked.connect(self.start_restoration)
        self.preview_restoration_button.clicked.connect(self.preview_restoration)
        self.original_audio_button.clicked.connect(self.play_original)
        self.restoration_seek_slider.sliderMoved.connect(self._seek_restoration_position)
        self.restoration_play_position_button.clicked.connect(self.play_restoration_position)
        self.comparison_waveform.seekRequested.connect(self._seek_restoration_position)
        self.snap_checkbox.toggled.connect(self.waveform.set_snap_enabled)
        self.waveform.cutsChanged.connect(self._waveform_cuts_changed)
        self.waveform.editStarted.connect(self._push_undo)
        self.waveform.seekRequested.connect(self.player.set_position)
        self.waveform.viewChanged.connect(self._sync_wave_scroll)
        self.wave_scroll.valueChanged.connect(self._scroll_waveform)
        self.player.positionChanged.connect(self._on_player_position_changed)
        self.player.trackStepRequested.connect(self._step_track)
        self.warning_list.itemDoubleClicked.connect(self._warning_activated)
        for edit in (
            self.artist_edit,
            self.album_artist_edit,
            self.album_edit,
            self.year_edit,
        ):
            edit.editingFinished.connect(self._metadata_changed)

    def _snapshot(self) -> tuple[ProjectData, list[Track]]:
        return copy.deepcopy(self.project), copy.deepcopy(self.album_tracks)

    def _push_undo(self) -> None:
        self._undo_stack.append(self._snapshot())
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def _restore_snapshot(self, snapshot: tuple[ProjectData, list[Track]]) -> None:
        project, album_tracks = copy.deepcopy(snapshot)
        self.project = project
        self.album_tracks = album_tracks
        self._refresh_all()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        self._restore_snapshot(self._undo_stack.pop())

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        self._restore_snapshot(self._redo_stack.pop())

    def _current_side(self) -> str:
        if self.side_combo.count() == 0:
            return self.project.side
        value = self.side_combo.currentData()
        return "" if value is None else str(value)

    def _set_sides(self, sides: Sequence[str], selected: str = "") -> None:
        options = [ALL_SIDES, *(sides or [""])]
        self._updating_side = True
        self.side_combo.clear()
        for side in options:
            if side == ALL_SIDES:
                self.side_combo.addItem("All sides", side)
            else:
                self.side_combo.addItem(side if side else "(no side)", side)
        index = self.side_combo.findData(selected)
        self.side_combo.setCurrentIndex(max(0, index))
        self._updating_side = False
        self.project.side = selected if selected in options else ALL_SIDES

    def _store_side_state(self, side: str | None = None) -> None:
        side = self.project.side if side is None else side
        self.project.side_states[side] = {
            "audio_path": self.project.audio_path,
            "tracks": copy.deepcopy(self.project.tracks),
            "cuts": list(self.project.cuts),
            "candidates": list(self.project.candidates),
        }

    def _set_audio(self, path: Path | None, reset_analysis: bool) -> bool:
        self._preview_path = None
        self._preview_settings = None
        self._preview_position_ms = 0
        self._original_comparison_peaks = None
        if path is None:
            self.audio = None
            self.project.audio_path = None
            self.waveform.set_audio([], 0)
            self.comparison_waveform.set_audio([], None, 0)
            self.restoration_seek_slider.setRange(0, 0)
            self.restoration_seek_slider.setValue(0)
            self.restoration_seek_slider.setEnabled(False)
            self.restoration_seek_label.setText("Position: 0:00.000")
            self.waveform_time_label.setText("Position: 0:00.000 / 0:00.000")
            self.restoration_play_position_button.setEnabled(False)
            self.start_restoration_button.setEnabled(False)
            self.preview_restoration_button.setEnabled(False)
            self.original_audio_button.setEnabled(False)
            self.restoration_progress.setRange(0, 100)
            self.restoration_progress.setValue(0)
            self.player.clear_loop()
            self.player.set_total_duration(0)
            return True
        try:
            require_ffmpeg()
            audio = AudioSegment.from_file(path)
        except Exception as error:
            QMessageBox.warning(self, "Audio error", str(error))
            return False
        self.audio = audio
        self.project.audio_path = path.expanduser().resolve()
        if reset_analysis:
            self.project.cuts = []
            self.project.candidates = []
            for track in self.project.tracks:
                track.start_ms = None
                track.end_ms = None
        self._original_comparison_peaks = peak_envelope(audio, normalize=False)
        self.comparison_waveform.set_audio(
            self._original_comparison_peaks, None, len(audio)
        )
        self.restoration_seek_slider.setRange(0, len(audio))
        self.restoration_seek_slider.setValue(0)
        self.restoration_seek_slider.setEnabled(True)
        self.restoration_seek_label.setText("Position: 0:00.000")
        self.waveform_time_label.setText(
            f"Position: 0:00.000 / {fmt_ms(len(audio))}"
        )
        self.restoration_play_position_button.setEnabled(True)
        self.start_restoration_button.setEnabled(True)
        self.preview_restoration_button.setEnabled(False)
        self.original_audio_button.setEnabled(True)
        self.restoration_progress.setRange(0, 100)
        self.restoration_progress.setValue(0)
        self.waveform.set_audio(peak_envelope(audio), len(audio))
        self.player.load(path, len(audio))
        return True

    def _side_changed(self, _index: int = 0) -> None:
        if self._updating_side:
            return
        self._store_side_state(self.project.side)
        side = self._current_side()
        self.project.side = side
        if not self.album_tracks:
            return
        if side == ALL_SIDES:
            self.project.tracks = copy.deepcopy(self.album_tracks)
            self.project.cuts = []
            self.project.candidates = []
            self._set_audio(None, reset_analysis=False)
            self._after_change()
            return
        groups = group_by_seite(self.album_tracks)
        state = self.project.side_states.get(side)
        if state is not None:
            self.project.tracks = copy.deepcopy(state["tracks"])
            self.project.cuts = list(state["cuts"])
            self.project.candidates = list(state["candidates"])
            audio_path = state.get("audio_path")
        else:
            self.project.tracks = copy.deepcopy(groups.get(side, []))
            self.project.cuts = []
            self.project.candidates = []
            audio_path = None
        self._set_audio(audio_path, reset_analysis=False)
        self._after_change()

    def _metadata_changed(self) -> None:
        self._push_undo()
        self.project.meta = AlbumMeta(
            artist=self.artist_edit.text().strip() or None,
            album_artist=self.album_artist_edit.text().strip() or None,
            album=self.album_edit.text().strip() or None,
            year=self.year_edit.text().strip() or None,
        )
        self._after_change()

    def _parameters_changed(self, _value: object = None) -> None:
        if self._updating_parameters:
            return
        self.project.threshold_db = self.threshold_spin.value()
        self.project.min_silence_len_ms = self.min_silence_spin.value()

    def _refresh_restoration_controls(self) -> None:
        settings = self.project.restoration
        self._updating_restoration = True
        self.noise_enabled_checkbox.setChecked(settings.noise_reduction_enabled)
        self.noise_strength_spin.setValue(settings.noise_reduction)
        self.noise_floor_spin.setValue(settings.noise_floor)
        self.declick_enabled_checkbox.setChecked(settings.declick_enabled)
        self.declick_threshold_spin.setValue(settings.declick_threshold)
        self.declick_window_spin.setValue(settings.declick_window)
        self.declick_overlap_spin.setValue(settings.declick_overlap)
        self.noise_strength_spin.setEnabled(settings.noise_reduction_enabled)
        self.noise_floor_spin.setEnabled(settings.noise_reduction_enabled)
        self.declick_threshold_spin.setEnabled(settings.declick_enabled)
        self.declick_window_spin.setEnabled(settings.declick_enabled)
        self.declick_overlap_spin.setEnabled(settings.declick_enabled)
        self._updating_restoration = False

    def _restoration_settings_changed(self, _value: object = None) -> None:
        if self._updating_restoration:
            return
        settings = self.project.restoration
        settings.noise_reduction_enabled = self.noise_enabled_checkbox.isChecked()
        settings.noise_reduction = self.noise_strength_spin.value()
        settings.noise_floor = self.noise_floor_spin.value()
        settings.declick_enabled = self.declick_enabled_checkbox.isChecked()
        settings.declick_threshold = self.declick_threshold_spin.value()
        settings.declick_window = self.declick_window_spin.value()
        settings.declick_overlap = self.declick_overlap_spin.value()
        self.noise_strength_spin.setEnabled(settings.noise_reduction_enabled)
        self.noise_floor_spin.setEnabled(settings.noise_reduction_enabled)
        self.declick_threshold_spin.setEnabled(settings.declick_enabled)
        self.declick_window_spin.setEnabled(settings.declick_enabled)
        self.declick_overlap_spin.setEnabled(settings.declick_enabled)
        if self._preview_settings != settings:
            self.comparison_waveform.clear_restored()
            self.preview_restoration_button.setEnabled(False)
        else:
            self.preview_restoration_button.setEnabled(
                self._preview_path is not None and self._preview_path.is_file()
            )
        self.status_label.setText("Restoration settings changed.")

    def start_restoration(self) -> None:
        if self.audio is None or self.project.audio_path is None:
            QMessageBox.information(self, "Restoration", "Please load an audio file first.")
            return
        if self._restoration_thread is not None and self._restoration_thread.isRunning():
            return
        settings = copy.deepcopy(self.project.restoration)
        try:
            settings.filter_chain()
        except ValueError as error:
            QMessageBox.information(self, "Restoration", str(error))
            return
        self._preview_position_ms = self.restoration_seek_slider.value()
        self._preview_path = None
        self._preview_settings = None
        self.comparison_waveform.clear_restored()
        self._preview_tempdir = tempfile.TemporaryDirectory(prefix="vinyl-spliter-")
        output_path = Path(self._preview_tempdir.name) / "restored.wav"
        self._pending_preview_settings = settings
        self.start_restoration_button.setEnabled(False)
        self.preview_restoration_button.setEnabled(False)
        self.original_audio_button.setEnabled(False)
        self.restoration_progress.setRange(0, 0)
        self.restoration_progress.setValue(0)
        self.restoration_progress.setFormat("Restoration running ...")
        self.status_label.setText("Restoration running in the background ...")
        worker = RestorationWorker(
            self.project.audio_path,
            output_path,
            settings,
            self,
            total_ms=len(self.audio),
        )
        self._restoration_thread = worker
        worker.progress.connect(self._restoration_progress_changed)
        worker.succeeded.connect(self._restoration_preview_ready)
        worker.failed.connect(self._restoration_preview_failed)
        worker.finished.connect(self._restoration_thread_finished)
        worker.start()

    def preview_restoration(self) -> None:
        if self.audio is None or self.project.audio_path is None:
            QMessageBox.information(self, "Restoration", "Please load an audio file first.")
            return
        if self._restoration_thread is not None and self._restoration_thread.isRunning():
            return
        if (
            self._preview_path is None
            or not self._preview_path.is_file()
            or self._preview_settings != self.project.restoration
        ):
            QMessageBox.information(
                self, "Restoration", "Please use “Start restoration” first."
            )
            return
        position = self.restoration_seek_slider.value()
        self.player.load(self._preview_path, len(self.audio), start_ms=position)
        self.player.play()
        self.status_label.setText(
            "The restored track is playing from the selected position."
        )

    def _restoration_progress_changed(self, value: int) -> None:
        if self.restoration_progress.maximum() == 0:
            self.restoration_progress.setRange(0, 100)
            self.restoration_progress.setFormat("Restoration: %p%")
        self.restoration_progress.setValue(value)
        self.status_label.setText(
            f"Restoration running in the background ... {value} %"
        )

    def _restoration_preview_ready(self, path: str) -> None:
        if self.audio is None:
            return
        self._preview_path = Path(path)
        self._preview_settings = self._pending_preview_settings
        self._pending_preview_settings = None
        try:
            restored_audio = AudioSegment.from_file(self._preview_path)
            restored_peaks = peak_envelope(restored_audio, normalize=False)
        except Exception as error:
            self._restoration_preview_failed(str(error))
            return
        self.comparison_waveform.set_audio(
            self._original_comparison_peaks, restored_peaks, len(self.audio)
        )
        self.restoration_progress.setRange(0, 100)
        self.restoration_progress.setFormat("Restoration: %p%")
        self.restoration_progress.setValue(100)
        self.player.load(
            self._preview_path, len(self.audio), start_ms=self._preview_position_ms
        )
        self.preview_restoration_button.setEnabled(True)
        self.status_label.setText(
            "Restoration complete. Choose “Play restored track” to listen."
        )

    def _restoration_preview_failed(self, message: str) -> None:
        self.restoration_progress.setRange(0, 100)
        self.restoration_progress.setFormat("Restoration failed")
        self.status_label.setText("Restoration failed.")
        QMessageBox.warning(self, "Restoration", message)

    def _restoration_thread_finished(self) -> None:
        self.start_restoration_button.setEnabled(self.audio is not None)
        self.preview_restoration_button.setEnabled(
            self._preview_path is not None
            and self._preview_path.is_file()
            and self._preview_settings == self.project.restoration
        )
        self.original_audio_button.setEnabled(self.audio is not None)
        self.restoration_play_position_button.setEnabled(self.audio is not None)
        thread = self.sender()
        self._restoration_thread = None
        if thread is not None:
            thread.deleteLater()

    def play_original(self) -> None:
        if self.audio is None or self.project.audio_path is None:
            return
        position = self.restoration_seek_slider.value()
        was_playing = self.player.is_playing()
        self.player.load(
            self.project.audio_path, len(self.audio), start_ms=position
        )
        if was_playing:
            self.player.play()
        self.status_label.setText(f"Original track active at position {fmt_ms(position)}.")

    def _on_player_position_changed(self, position_ms: int) -> None:
        self._preview_position_ms = position_ms
        self.waveform.set_cursor(position_ms)
        self.waveform_time_label.setText(
            f"Position: {fmt_ms(position_ms)} / {fmt_ms(self.player.total_ms)}"
        )
        self.comparison_waveform.set_cursor(position_ms)
        blocker = QSignalBlocker(self.restoration_seek_slider)
        self.restoration_seek_slider.setValue(position_ms)
        self.restoration_seek_label.setText(f"Position: {fmt_ms(position_ms)}")

    def _seek_restoration_position(self, position_ms: int) -> None:
        if self.audio is None:
            return
        position = max(0, min(int(position_ms), len(self.audio)))
        self._preview_position_ms = position
        self.player.set_position(position)
        self._on_player_position_changed(position)

    def play_restoration_position(self) -> None:
        if self.audio is None:
            return
        self._seek_restoration_position(self.restoration_seek_slider.value())
        self.player.play()

    def _refresh_metadata(self) -> None:
        meta = self.project.meta
        self.artist_edit.setText(meta.artist or "")
        self.album_artist_edit.setText(meta.album_artist or "")
        self.album_edit.setText(meta.album or "")
        self.year_edit.setText(meta.year or "")
        self._updating_parameters = True
        self.threshold_spin.setValue(self.project.threshold_db)
        self.min_silence_spin.setValue(self.project.min_silence_len_ms)
        self._updating_parameters = False
        self._refresh_restoration_controls()

    def _track_bounds(self) -> list[tuple[int, int]]:
        total = len(self.audio) if self.audio is not None else 0
        return track_bounds(self.project.tracks, self.project.cuts, total)

    def _materialize_bounds(self) -> list[tuple[int, int]]:
        bounds = self._track_bounds()
        for track, (start, end) in zip(self.project.tracks, bounds):
            track.start_ms = start
            track.end_ms = end
        return bounds

    def _refresh_table(self) -> None:
        self._updating_table = True
        tracks = self.project.tracks
        bounds = self._track_bounds()
        has_complete_bounds = (
            self.audio is not None and len(self.project.cuts) == len(tracks) - 1
        )
        self.table.setRowCount(len(tracks))
        for row, track in enumerate(tracks):
            if row < len(bounds):
                start, end = bounds[row]
            else:
                start = track.start_ms or 0
                end = track.end_ms or start
            if has_complete_bounds:
                length = end - start if end >= start else track.duration_ms or 0
            else:
                length = track.duration_ms or 0
            values = [
                str(track.number or row + 1),
                track.title,
                fmt_ms(start) if has_complete_bounds else "--:--",
                fmt_ms(end) if has_complete_bounds else "--:--",
                fmt_ms(length),
                track.seite or "",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, column, item)
        self._updating_table = False

    def _refresh_waveform(self) -> None:
        try:
            targets = cumulative_targets(self.project.tracks)
        except RuntimeError:
            targets = []
        self.waveform.set_data(
            self.project.candidates,
            self.project.cuts,
            targets,
            self.project.tracks,
        )
        self.waveform.set_snap_enabled(self.snap_checkbox.isChecked())

    def _refresh_warnings(self) -> None:
        self.warning_list.clear()
        if self.audio is None:
            return
        tracks = self.project.tracks
        if self.audio is not None and tracks and len(self.project.cuts) != len(tracks) - 1:
            self.warning_list.addItem("The number of cuts does not match the track list.")
        bounds = self._track_bounds()
        for index, track in enumerate(tracks):
            if track.duration_ms is None or index >= len(bounds):
                continue
            start, end = bounds[index]
            actual = end - start
            difference = actual - track.duration_ms
            if abs(difference) > 1500:
                item = QListWidgetItem(
                    f"Track {index + 1}: length differs by {difference / 1000:+.1f} s from target."
                )
                item.setData(Qt.ItemDataRole.UserRole, end)
                self.warning_list.addItem(item)
        if self.audio is not None and len(self.project.candidates) < max(0, len(tracks) - 1):
            self.warning_list.addItem("Not enough silence candidates for the current cuts.")

    def _refresh_status(self) -> None:
        has_tracks = bool(self.project.tracks)
        self.player.previous_button.setEnabled(has_tracks)
        self.player.next_button.setEnabled(has_tracks)
        self.status_label.setText(
            f"{len(self.project.tracks)} tracks | {len(self.project.cuts)} cuts | "
            f"{self.warning_list.count()} warnings"
        )

    def _refresh_all(self) -> None:
        self._refresh_metadata()
        self._refresh_table()
        self._refresh_waveform()
        self._refresh_warnings()
        self._refresh_status()
        self._sync_wave_scroll()

    def _after_change(self) -> None:
        self._store_side_state()
        self._refresh_table()
        self._refresh_waveform()
        self._refresh_warnings()
        self._refresh_status()
        if self.auto_save_checkbox.isChecked() and self.project_path is not None:
            try:
                save_project(self.project_path, self.project)
            except OSError as error:
                self.status_label.setText(f"Auto-save failed: {error}")

    def _sync_wave_scroll(self) -> None:
        start, end = self.waveform.visible_range()
        maximum = max(0, int(self.waveform.total_ms - (end - start)))
        blocker = QSignalBlocker(self.wave_scroll)
        self.wave_scroll.setMaximum(maximum)
        self.wave_scroll.setValue(int(start))

    def _scroll_waveform(self, value: int) -> None:
        self.waveform.set_offset_ms(value)

    def open_restoration(self) -> None:
        self.restoration_dialog.show()
        self.restoration_dialog.raise_()
        self.restoration_dialog.activateWindow()

    def open_audio(self) -> None:
        filename, _filter = QFileDialog.getOpenFileName(
            self,
            "Open audio file",
            "",
            "Audio (*.mp3 *.wav *.flac *.m4a *.ogg *.aiff *.aif);;All files (*)",
        )
        if not filename:
            return
        self._load_audio(Path(filename))

    def _load_audio(self, path: Path) -> None:
        if self._set_audio(path, reset_analysis=True):
            self._store_side_state()
            self._after_change()

    def open_csv(self) -> None:
        filename, _filter = QFileDialog.getOpenFileName(
            self, "Open CSV track list", "", "CSV (*.csv);;All files (*)"
        )
        if filename:
            self._load_csv(Path(filename))

    def _side_for_loaded_audio(self, sides: Sequence[str]) -> str:
        audio_path = self.project.audio_path
        if audio_path is not None:
            for side in sides:
                if not side:
                    continue
                candidate = find_audio_for_seite(audio_path.parent, side)
                if candidate is not None and candidate.resolve() == audio_path.resolve():
                    return side
            if self.project.side in sides:
                return self.project.side
        return sides[0] if sides else ALL_SIDES

    def _load_csv(self, path: Path) -> None:
        try:
            meta, tracks = parse_csv(path)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "CSV error", str(error))
            return
        loaded_audio = self.audio is not None and self.project.audio_path is not None
        self._push_undo()
        self.project.meta = meta
        self.project.side_states = {}
        self.album_tracks = tracks
        groups = group_by_seite(tracks)
        sides = list(groups)
        if len(sides) == 1:
            selected = sides[0]
        elif loaded_audio:
            selected = self._side_for_loaded_audio(sides)
        else:
            selected = ALL_SIDES
        self._set_sides(sides, selected)
        self.project.tracks = copy.deepcopy(
            tracks if selected == ALL_SIDES else groups.get(selected, [])
        )
        self.project.cuts = []
        self.project.candidates = []
        if selected == ALL_SIDES and not loaded_audio:
            self._set_audio(None, reset_analysis=False)
        self._refresh_metadata()
        self._after_change()

    def export_csv(self) -> None:
        filename, _filter = QFileDialog.getSaveFileName(
            self, "Export CSV", "tracks.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        path = Path(filename)
        meta = self.project.meta
        lines = []
        for key, value in (
            ("Artist", meta.artist),
            ("Album Artist", meta.album_artist),
            ("Album", meta.album),
            ("Year", meta.year),
        ):
            if value:
                lines.append(f"#{key}: {value}")
        lines.append("#")
        bounds = self._track_bounds()
        has_sides = any(track.seite is not None for track in self.project.tracks)
        for index, track in enumerate(self.project.tracks):
            duration = track.duration_ms
            if self.audio is not None and index < len(bounds):
                start, end = bounds[index]
                duration = end - start
            fields = [track.title]
            if duration is not None:
                fields.append(fmt_ms(duration))
            fields.append(str(track.number or index + 1))
            if has_sides:
                fields.append(track.seite or "")
            lines.append(",".join(fields))
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as error:
            QMessageBox.critical(self, "CSV error", str(error))
            return
        self.status_label.setText(f"CSV saved: {path}")

    def open_project(self) -> None:
        filename, _filter = QFileDialog.getOpenFileName(
            self, "Open project", "", "Vinyl project (*.vsplit.json);;JSON (*.json)"
        )
        if filename:
            self._open_project_path(Path(filename))

    def _open_project_path(self, path: Path) -> None:
        try:
            project = load_project(path)
        except (OSError, ValueError, TypeError) as error:
            QMessageBox.critical(self, "Project error", str(error))
            return
        self.project = project
        self.project_path = path.expanduser().resolve()
        all_tracks = copy.deepcopy(project.tracks)
        for side, state in project.side_states.items():
            if side == project.side:
                continue
            for track in state["tracks"]:
                if track not in all_tracks:
                    all_tracks.append(copy.deepcopy(track))
        self.album_tracks = all_tracks
        sides = list(group_by_seite(self.album_tracks))
        sides.extend(
            side for side in project.side_states
            if side != ALL_SIDES and side not in sides
        )
        self._set_sides(sides, project.side)
        if not self.project.tracks and project.side in project.side_states:
            self.project.tracks = copy.deepcopy(project.side_states[project.side]["tracks"])
        self.audio = None
        self._set_audio(project.audio_path, reset_analysis=False)
        self._refresh_all()

    def save_current_project(self) -> None:
        if self.project_path is None:
            self.save_project_as()
            return
        try:
            self._store_side_state()
            save_project(self.project_path, self.project)
            self.status_label.setText(f"Project saved: {self.project_path}")
        except OSError as error:
            QMessageBox.critical(self, "Save error", str(error))

    def save_project_as(self) -> None:
        filename, _filter = QFileDialog.getSaveFileName(
            self,
            "Save project",
            str(self.project_path or Path("album.vsplit.json")),
            "Vinyl project (*.vsplit.json)",
        )
        if not filename:
            return
        path = Path(filename)
        if not path.name.endswith(".vsplit.json"):
            path = path.with_name(path.name + ".vsplit.json")
        self.project_path = path.expanduser().resolve()
        self.save_current_project()

    def _table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table:
            return
        row = item.row()
        column = item.column()
        if not 0 <= row < len(self.project.tracks):
            return
        track = self.project.tracks[row]
        self._push_undo()
        before_project = copy.deepcopy(self.project)
        before_album = copy.deepcopy(self.album_tracks)
        try:
            if column == 1:
                track.title = item.text()
            elif column in (2, 3) and self.audio is not None:
                value = parse_duration_input(item.text())
                start, end = self._track_bounds()[row]
                if column == 2:
                    start = value
                else:
                    end = value
                track.start_ms = start
                track.end_ms = end
            elif column == 4:
                duration = parse_duration_input(item.text())
                track.duration_ms = duration
                if self.audio is not None:
                    start, _end = self._track_bounds()[row]
                    track.start_ms = start
                    track.end_ms = start + duration
            elif column == 5:
                track.seite = item.text().strip() or None
            if self.audio is not None and column in (2, 3, 4):
                self._materialize_bounds()
                bounds = self._track_bounds()
                validate_track_bounds(self.project.tracks, bounds, len(self.audio))
                self.project.cuts = cuts_from_tracks(self.project.tracks)
        except (ValueError, RuntimeError) as error:
            self.project = before_project
            self.album_tracks = before_album
            QMessageBox.warning(self, "Input error", str(error))
        self._after_change()

    def _rebuild_cuts_evenly(self) -> None:
        if self.audio is None:
            self.project.cuts = []
            return
        count = len(self.project.tracks)
        total = len(self.audio)
        if count <= 1:
            self.project.cuts = []
        else:
            self.project.cuts = [round(total * index / count) for index in range(1, count)]
            self.project.cuts = apply_cuts(self.project.tracks, self.project.cuts, total)

    def add_track(self) -> None:
        self._push_undo()
        old_count = len(self.project.tracks)
        old_bounds = self._track_bounds() if self.audio is not None and old_count else []
        if old_bounds:
            self._materialize_bounds()
        number = max((track.number for track in self.project.tracks), default=0) + 1
        side = self._current_side()
        new_track = Track(
            title=f"Track {number}",
            number=number,
            seite=None if side == ALL_SIDES else side or None,
        )
        self.project.tracks.append(new_track)
        if self.audio is not None and old_count == 0:
            new_track.start_ms = 0
            new_track.end_ms = len(self.audio)
            new_track.duration_ms = len(self.audio)
        elif self.audio is not None and old_bounds:
            start, end = old_bounds[-1]
            midpoint = (start + end) // 2
            if start < midpoint < end:
                previous = self.project.tracks[old_count - 1]
                previous.end_ms = midpoint
                previous.duration_ms = midpoint - start
                new_track.start_ms = midpoint
                new_track.end_ms = end
                new_track.duration_ms = end - midpoint
                self.project.cuts = cuts_from_tracks(self.project.tracks)
                validate_track_bounds(
                    self.project.tracks, self._track_bounds(), len(self.audio)
                )
            else:
                self._rebuild_cuts_evenly()
        self._after_change()

    def remove_selected_tracks(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        self._push_undo()
        for row in rows:
            if 0 <= row < len(self.project.tracks):
                del self.project.tracks[row]
        for index, track in enumerate(self.project.tracks, start=1):
            track.number = index
        self._rebuild_cuts_evenly()
        self._after_change()

    def duplicate_selected_track(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if not rows:
            return
        row = rows[0]
        self._push_undo()
        original = copy.deepcopy(self.project.tracks[row])
        original.title = f"{original.title} (2)"
        original.start_ms = None
        original.end_ms = None
        self.project.tracks.insert(row + 1, original)
        for index, track in enumerate(self.project.tracks, start=1):
            track.number = index
        self._rebuild_cuts_evenly()
        self._after_change()

    def move_selected_track(self, direction: int) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if len(rows) != 1:
            return
        row = rows[0]
        target = row + direction
        if not 0 <= target < len(self.project.tracks):
            return
        self._push_undo()
        track = self.project.tracks.pop(row)
        self.project.tracks.insert(target, track)
        for index, item in enumerate(self.project.tracks, start=1):
            item.number = index
        if self.audio is not None and len(self.project.cuts) == len(self.project.tracks) - 1:
            self.project.cuts = apply_cuts(self.project.tracks, self.project.cuts, len(self.audio))
        self._after_change()

    def _table_selection_changed(self) -> None:
        if self._updating_table or self.audio is None or self.player.ab_end is not None:
            return
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        bounds = self._track_bounds()
        if len(rows) == 1 and rows[0] < len(bounds):
            start, end = bounds[rows[0]]
        else:
            start, end = 0, len(self.audio)
        self.player.set_loop_bounds(start, end, enabled=self.player.loop_enabled)

    def _split_track_at(self, row: int, position: int, record_undo: bool = True) -> None:
        if self.audio is None or not 0 <= row < len(self.project.tracks):
            return
        bounds = self._track_bounds()
        if row >= len(bounds):
            return
        start, end = bounds[row]
        position = max(start + 1, min(position, end - 1))
        if position <= start or position >= end:
            return
        if record_undo:
            self._push_undo()
        self._materialize_bounds()
        original = self.project.tracks[row]
        original.start_ms = start
        original.end_ms = position
        original.duration_ms = position - start
        new_track = Track(
            title=f"{original.title} (2)",
            duration_ms=end - position,
            number=original.number + 1,
            seite=original.seite,
            start_ms=position,
            end_ms=end,
        )
        self.project.tracks.insert(row + 1, new_track)
        for index, track in enumerate(self.project.tracks, start=1):
            track.number = index
        self.project.cuts = cuts_from_tracks(self.project.tracks)
        validate_track_bounds(self.project.tracks, self._track_bounds(), len(self.audio))
        if record_undo:
            self._after_change()

    def split_selected_track(self) -> None:
        rows = self.table.selectedIndexes()
        row = min({index.row() for index in rows}) if rows else 0
        if self.audio is None:
            QMessageBox.information(self, "Split", "Please load an audio file first.")
            return
        bounds = self._track_bounds()
        if not 0 <= row < len(bounds):
            return
        start, end = bounds[row]
        position = self.waveform.cursor_ms
        if not start < position < end:
            position = (start + end) // 2
        self._split_track_at(row, position)

    def _merge_pair(self, first_row: int, record_undo: bool = True) -> None:
        if not 0 <= first_row < len(self.project.tracks) - 1:
            return
        if record_undo:
            self._push_undo()
        first = self.project.tracks[first_row]
        second = self.project.tracks[first_row + 1]
        first_duration = first.actual_duration_ms or first.duration_ms or 0
        second_duration = second.actual_duration_ms or second.duration_ms or 0
        first.title = f"{first.title} / {second.title}"
        if self.audio is not None:
            self._materialize_bounds()
            bounds = self._track_bounds()
            start = bounds[first_row][0]
            end = bounds[first_row + 1][1]
            first.start_ms = start
            first.end_ms = end
            first.duration_ms = end - start
        else:
            first.duration_ms = first_duration + second_duration
        del self.project.tracks[first_row + 1]
        for index, track in enumerate(self.project.tracks, start=1):
            track.number = index
        if self.audio is not None:
            self.project.cuts = cuts_from_tracks(self.project.tracks)
            validate_track_bounds(self.project.tracks, self._track_bounds(), len(self.audio))
        else:
            self.project.cuts = []
        if record_undo:
            self._after_change()

    def merge_selected_tracks(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if len(rows) != 2 or rows[1] != rows[0] + 1:
            QMessageBox.information(self, "Merge", "Please select two adjacent tracks.")
            return
        self._merge_pair(rows[0])

    def auto_analyze(self, create_if_empty: bool) -> None:
        if self.audio is None:
            QMessageBox.information(self, "Analysis", "Please load an audio file first.")
            return
        if self._analysis_thread is not None and self._analysis_thread.isRunning():
            return
        self._push_undo()
        self.project.threshold_db = self.threshold_spin.value()
        self.project.min_silence_len_ms = self.min_silence_spin.value()
        self._analysis_create_if_empty = create_if_empty
        self.analysis_progress.setVisible(True)
        self.analysis_progress.setRange(0, 0)
        self.analysis_progress.setValue(0)
        self.analysis_progress.setFormat("Silence analysis running ...")
        self.detect_button.setEnabled(False)
        self.recalculate_button.setEnabled(False)
        self.status_label.setText("Silence analysis running ...")
        worker = SilenceAnalysisWorker(
            self.audio,
            self.project.threshold_db,
            self.project.min_silence_len_ms,
            self.project.seek_step_ms,
            self,
        )
        self._analysis_thread = worker
        worker.progress.connect(self._analysis_progress_changed)
        worker.succeeded.connect(self._analysis_succeeded)
        worker.failed.connect(self._analysis_failed)
        worker.finished.connect(self._analysis_finished)
        worker.start()

    def _analysis_progress_changed(self, value: int) -> None:
        if self.analysis_progress.maximum() == 0:
            self.analysis_progress.setRange(0, 100)
            self.analysis_progress.setFormat("Silence analysis: %p%")
        self.analysis_progress.setValue(value)
        self.status_label.setText(f"Silence analysis running ... {value} %")

    def _analysis_succeeded(self, candidates: list[int]) -> None:
        try:
            self.project.candidates = candidates
            if not self.project.tracks and self._analysis_create_if_empty:
                if not candidates:
                    raise RuntimeError("No silence candidates were found.")
                side = self._current_side() or None
                self.project.tracks = [
                    Track(title=f"Track {index + 1}", number=index + 1, seite=side)
                    for index in range(len(candidates) + 1)
                ]
            if not self.project.tracks:
                raise RuntimeError("The track list is empty.")
            self.project.tracks = build_tracks_from_silence(
                self.project.tracks, candidates, len(self.audio)
            )
            self.project.cuts = choose_cuts(
                candidates, self.project.tracks, len(self.audio)
            )
            self.project.cuts = apply_cuts(
                self.project.tracks, self.project.cuts, len(self.audio)
            )
        except (RuntimeError, ValueError) as error:
            self._analysis_failed(str(error))
            return
        self.analysis_progress.setRange(0, 100)
        self.analysis_progress.setFormat("Silence analysis: %p%")
        self.analysis_progress.setValue(100)
        self._after_change()
        self.status_label.setText(
            f"Silence analysis complete: {len(candidates)} candidates."
        )

    def _analysis_failed(self, message: str) -> None:
        if self._undo_stack:
            self._undo_stack.pop()
        self.analysis_progress.setRange(0, 100)
        self.analysis_progress.setFormat("Silence analysis failed")
        self._refresh_all()
        self.status_label.setText("Silence analysis failed.")
        QMessageBox.warning(self, "Analysis error", message)

    def _analysis_finished(self) -> None:
        self.detect_button.setEnabled(True)
        self.recalculate_button.setEnabled(True)
        thread = self.sender()
        self._analysis_thread = None
        if thread is not None:
            thread.deleteLater()

    def _waveform_cuts_changed(self, cuts: list[int]) -> None:
        if self.audio is None:
            self.project.cuts = cuts
            self._after_change()
            return
        before_project = copy.deepcopy(self.project)
        before_album = copy.deepcopy(self.album_tracks)
        old_cuts = list(self.project.cuts)
        try:
            self._materialize_bounds()
            if not self.project.tracks:
                self.project.cuts = []
            elif len(cuts) == len(self.project.tracks) - 1:
                for index, (old_cut, new_cut) in enumerate(zip(old_cuts, cuts)):
                    if old_cut == new_cut:
                        continue
                    delta = new_cut - old_cut
                    self.project.tracks[index].end_ms = new_cut
                    next_track = self.project.tracks[index + 1]
                    next_start = next_track.start_ms or old_cut
                    next_track.start_ms = next_start + delta
            elif len(cuts) < len(old_cuts):
                removed = len(cuts)
                for index in range(min(len(cuts), len(old_cuts))):
                    if cuts[index] != old_cuts[index]:
                        removed = index
                        break
                if removed >= len(self.project.tracks) - 1:
                    raise ValueError("The cut cannot be removed.")
                self._merge_pair(removed, record_undo=False)
            elif len(cuts) > len(old_cuts):
                added = next(
                    (cut for cut in cuts if all(abs(cut - old) > 1 for old in old_cuts)),
                    cuts[-1],
                )
                bounds = self._track_bounds()
                row = next(
                    (
                        index for index, (start, end) in enumerate(bounds)
                        if start < added < end
                    ),
                    len(self.project.tracks) - 1,
                )
                self._split_track_at(row, added, record_undo=False)
            self.project.cuts = cuts_from_tracks(self.project.tracks)
            validate_track_bounds(
                self.project.tracks, self._track_bounds(), len(self.audio)
            )
        except (ValueError, RuntimeError) as error:
            self.project = before_project
            self.album_tracks = before_album
            QMessageBox.warning(self, "Cut error", str(error))
        self._after_change()

    def _step_track(self, direction: int) -> None:
        if not self.project.tracks or self.audio is None:
            return
        bounds = self._track_bounds()
        position = self.player.slider.value()
        current = next(
            (
                index for index, (start, end) in enumerate(bounds)
                if start <= position < end
            ),
            0,
        )
        target = max(0, min(len(self.project.tracks) - 1, current + direction))
        self.table.selectRow(target)
        self.player.set_position(bounds[target][0])

    def _warning_activated(self, item: QListWidgetItem) -> None:
        position = item.data(Qt.ItemDataRole.UserRole)
        if position is not None:
            self.waveform.zoom_to(int(position))
            self.player.set_position(int(position))

    def export(self) -> None:
        if self.audio is None or self.project.audio_path is None:
            QMessageBox.information(self, "Export", "Please load an audio file first.")
            return
        if not self.project.tracks or len(self.project.cuts) != len(self.project.tracks) - 1:
            QMessageBox.warning(self, "Export", "The track list and cuts are incomplete.")
            return
        dialog = ExportDialog(
            self,
            self.project.audio_path,
            self.project.tracks,
            self.project.cuts,
            restoration_enabled=self.project.restoration.any_enabled(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.options is None:
            return
        options = dialog.options
        progress = QProgressDialog("Exporting tracks...", "Cancel", 0, len(self.project.tracks), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)

        def callback(done: int, _total: int, _path: Path) -> None:
            progress.setValue(done)
            QApplication.processEvents()
            if progress.wasCanceled():
                raise RuntimeError("Export cancelled.")

        try:
            export_audio = self.audio
            if options["restore"]:
                if not self.project.restoration.any_enabled():
                    raise ValueError("Enable at least one restoration function.")
                if (
                    self._preview_path is not None
                    and self._preview_path.is_file()
                    and self._preview_settings == self.project.restoration
                ):
                    export_audio = AudioSegment.from_file(self._preview_path)
                else:
                    with tempfile.TemporaryDirectory(prefix="vinyl-spliter-export-") as tempdir:
                        restored_path = Path(tempdir) / "restored.wav"
                        progress.setLabelText("Restoring audio track ...")
                        QApplication.processEvents()
                        restore_audio(
                            self.project.audio_path,
                            restored_path,
                            self.project.restoration,
                        )
                        export_audio = AudioSegment.from_file(restored_path)
                target_length = len(self.audio)
                if len(export_audio) < target_length:
                    export_audio += AudioSegment.silent(
                        duration=target_length - len(export_audio),
                        frame_rate=export_audio.frame_rate,
                        channels=export_audio.channels,
                    )
                elif len(export_audio) > target_length:
                    export_audio = export_audio[:target_length]
            export_tracks(
                export_audio,
                self.project.tracks,
                self.project.cuts,
                self.project.meta,
                options["output_dir"],
                output_format=options["output_format"],
                bitrate=options["bitrate"],
                naming=options["naming"],
                progress_callback=callback,
            )
        except Exception as error:
            QMessageBox.critical(self, "Export error", str(error))
            return
        finally:
            progress.close()
        QMessageBox.information(self, "Export complete", "The tracks were written and tagged.")

    def closeEvent(self, event) -> None:
        if self._analysis_thread is not None and self._analysis_thread.isRunning():
            event.ignore()
            self.status_label.setText("Please wait for the ongoing silence analysis.")
            return
        if self._restoration_thread is not None and self._restoration_thread.isRunning():
            event.ignore()
            self.status_label.setText("Please wait for the ongoing restoration.")
            return
        self.restoration_dialog.close()
        self.player.unload()
        QApplication.processEvents()
        if self._preview_tempdir is not None:
            self._preview_tempdir.cleanup()
            self._preview_tempdir = None
        super().closeEvent(event)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    application = QApplication.instance() or QApplication([sys.argv[0], *args])
    application.setApplicationName("Vinyl Spliter")
    window = MainWindow()
    if args:
        path = Path(args[0])
        if path.suffix.lower() == ".json":
            window._open_project_path(path)
        else:
            window._load_audio(path)
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
