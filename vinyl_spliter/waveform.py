from __future__ import annotations

from typing import Sequence

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from .core import Track, track_bounds


class WaveformWidget(QWidget):
    cutsChanged = Signal(list)
    editStarted = Signal()
    editFinished = Signal()
    seekRequested = Signal(int)
    viewChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._peaks = np.zeros(1, dtype=np.float32)
        self.total_ms = 0
        self.cuts: list[int] = []
        self.candidates: list[int] = []
        self.targets: list[int] = []
        self.tracks: list[Track] = []
        self.cursor_ms = 0
        self.zoom = 1.0
        self.amplitude_zoom = 1.0
        self.offset_ms = 0.0
        self.snap_enabled = True
        self._drag_index: int | None = None
        self._pan_start_x: float | None = None
        self._pan_start_offset = 0.0
        self.setMinimumHeight(220)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)

    def set_audio(self, peaks: np.ndarray, total_ms: int) -> None:
        self._peaks = np.asarray(peaks, dtype=np.float32)
        self.total_ms = max(0, int(total_ms))
        self.zoom = 1.0
        self.amplitude_zoom = 1.0
        self.offset_ms = 0.0
        self.cursor_ms = 0
        self.update()
        self.viewChanged.emit()

    def set_data(
        self,
        candidates: Sequence[int],
        cuts: Sequence[int],
        targets: Sequence[int],
        tracks: Sequence[Track],
    ) -> None:
        self.candidates = [int(value) for value in candidates]
        self.cuts = [int(value) for value in cuts]
        self.targets = [int(value) for value in targets]
        self.tracks = list(tracks)
        self._clamp_view()
        self.update()

    def set_cursor(self, position_ms: int) -> None:
        self.cursor_ms = max(0, min(int(position_ms), self.total_ms))
        self.update()

    @property
    def first_track_start_ms(self) -> int | None:
        if not self.tracks or self.total_ms <= 0:
            return None
        return track_bounds(self.tracks, self.cuts, self.total_ms)[0][0]

    def set_snap_enabled(self, enabled: bool) -> None:
        self.snap_enabled = bool(enabled)

    def visible_range(self) -> tuple[float, float]:
        if self.total_ms <= 0:
            return 0.0, 0.0
        visible = self.total_ms / max(1.0, self.zoom)
        visible = min(float(self.total_ms), visible)
        offset = max(0.0, min(self.offset_ms, self.total_ms - visible))
        return offset, offset + visible

    def set_offset_ms(self, offset_ms: float) -> None:
        if self.total_ms <= 0:
            return
        visible = min(float(self.total_ms), self.total_ms / max(1.0, self.zoom))
        self.offset_ms = max(0.0, min(float(offset_ms), self.total_ms - visible))
        self.update()
        self.viewChanged.emit()

    def set_zoom(self, zoom: float) -> None:
        self.zoom = max(1.0, min(100.0, float(zoom)))
        self._clamp_view()
        self.update()
        self.viewChanged.emit()

    def set_amplitude_zoom(self, zoom: float) -> None:
        self.amplitude_zoom = max(0.1, min(10.0, float(zoom)))
        self.update()

    def zoom_to(self, position_ms: int) -> None:
        if self.total_ms <= 0:
            return
        self.set_zoom(max(self.zoom, 8.0))
        visible = self.total_ms / self.zoom
        self.set_offset_ms(position_ms - visible / 2)
        self.set_cursor(position_ms)

    def _clamp_view(self) -> None:
        start, end = self.visible_range()
        self.offset_ms = start
        if end <= start:
            self.offset_ms = 0.0

    def _ms_to_x(self, position_ms: float) -> float:
        start, end = self.visible_range()
        if end <= start or self.width() <= 0:
            return 0.0
        return (position_ms - start) / (end - start) * self.width()

    def _x_to_ms(self, x: float) -> int:
        start, end = self.visible_range()
        if self.width() <= 0:
            return 0
        ratio = max(0.0, min(1.0, x / max(1, self.width())))
        return int(round(start + ratio * (end - start)))

    def _cut_at(self, x: float) -> int | None:
        for index, cut in enumerate(self.cuts):
            if abs(self._ms_to_x(cut) - x) <= 8:
                return index
        return None

    def _nearest_candidate(self, position_ms: int, tolerance: float | None = None) -> int | None:
        if not self.candidates:
            return None
        candidate = min(self.candidates, key=lambda value: abs(value - position_ms))
        if tolerance is not None and abs(candidate - position_ms) > tolerance:
            return None
        return candidate

    def _clamped_cut(self, index: int, value: int) -> int:
        if not self.cuts or self.total_ms <= 0:
            return max(0, value)
        lower = 1 if index == 0 else self.cuts[index - 1] + 1
        upper = self.total_ms - 1 if index == len(self.cuts) - 1 else self.cuts[index + 1] - 1
        if upper < lower:
            return self.cuts[index]
        return max(lower, min(int(value), upper))

    def _replace_cuts(self, cuts: Sequence[int], start_edit: bool = False) -> None:
        if start_edit:
            self.editStarted.emit()
        self.cuts = [int(value) for value in cuts]
        self.cutsChanged.emit(list(self.cuts))
        self.update()
        if start_edit:
            self.editFinished.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#202124"))
        width = max(1, self.width())
        height = max(1, self.height())
        if self.total_ms <= 0 or self._peaks.size == 0:
            painter.setPen(QColor("#bbbbbb"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No audio file loaded")
            return

        start, end = self.visible_range()
        center = height * 0.43
        amplitude = height * 0.30 * self.amplitude_zoom
        first = max(0, int(start / self.total_ms * len(self._peaks)))
        last = min(len(self._peaks), max(first + 1, int(end / self.total_ms * len(self._peaks)) + 1))
        values = self._peaks[first:last]
        max_points = max(2, width * 2)
        if len(values) > max_points:
            indices = np.linspace(0, len(values) - 1, max_points).astype(int)
            values = values[indices]
            first = int(first + indices[0])
        upper = QPolygonF()
        lower = QPolygonF()
        for index, value in enumerate(values):
            ratio = index / max(1, len(values) - 1)
            x = ratio * width
            y = abs(float(value)) * amplitude
            upper.append(QPointF(x, center - y))
            lower.append(QPointF(x, center + y))
        if len(upper):
            polygon = QPolygonF(upper)
            for point in reversed(lower):
                polygon.append(point)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#7f8c8d"))
            painter.drawPolygon(polygon)
        painter.setPen(QPen(QColor("#555555"), 1))
        painter.drawLine(QPointF(0, center), QPointF(width, center))

        for candidate in self.candidates:
            if start <= candidate <= end:
                x = self._ms_to_x(candidate)
                painter.setPen(QPen(QColor("#35a853"), 2))
                painter.drawLine(QPointF(x, height - 20), QPointF(x, height - 5))
        for target in self.targets:
            if start <= target <= end:
                x = self._ms_to_x(target)
                pen = QPen(QColor("#4285f4"), 1, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(x, 22), QPointF(x, height - 24))
        for cut in self.cuts:
            if start - 1000 <= cut <= end + 1000:
                x = self._ms_to_x(cut)
                painter.setPen(QPen(QColor("#ea4335"), 2))
                painter.drawLine(QPointF(x, 20), QPointF(x, height - 22))
                painter.setBrush(QColor("#ea4335"))
                painter.drawPolygon(QPolygonF([
                    QPointF(x - 5, 20), QPointF(x + 5, 20), QPointF(x, 29)
                ]))

        for index in range(1, len(self.tracks)):
            previous_end = self.tracks[index - 1].end_ms
            start = self.tracks[index].start_ms
            if previous_end is not None and start is not None and start > previous_end:
                x1 = self._ms_to_x(previous_end)
                x2 = self._ms_to_x(start)
                painter.fillRect(
                    QRectF(x1, 20, max(1, x2 - x1), height - 42),
                    QColor(255, 193, 7, 45),
                )
        bounds = track_bounds(self.tracks, self.cuts, self.total_ms)
        for index, track in enumerate(self.tracks):
            if index >= len(bounds):
                break
            start, end = bounds[index]
            midpoint = (start + end) / 2
            if start <= midpoint <= end:
                x = self._ms_to_x(midpoint)
                painter.setPen(QColor("#ffffff"))
                painter.drawText(
                    QRectF(max(0, x - 130), 3, min(260, width), 18),
                    Qt.AlignmentFlag.AlignCenter,
                    track.title,
                )
        start, end = self.visible_range()
        if start <= self.cursor_ms <= end:
            x = self._ms_to_x(self.cursor_ms)
            painter.setPen(QPen(QColor("#f9ab00"), 1))
            painter.drawLine(QPointF(x, 0), QPointF(x, height))
        first_start = self.first_track_start_ms
        if first_start is not None and start <= first_start <= end:
            x = self._ms_to_x(first_start)
            painter.setPen(QPen(QColor("#f9ab00"), 3))
            painter.drawLine(QPointF(x, 20), QPointF(x, height - 20))
            label_x = x + 5 if x < width - 100 else x - 95
            painter.setPen(QColor("#f9ab00"))
            painter.drawText(
                QRectF(max(0, label_x), 22, 90, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                "Track 1",
            )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            index = self._cut_at(x)
            if index is not None:
                self._drag_index = index
                self.editStarted.emit()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
            position = self._x_to_ms(x)
            self.set_cursor(position)
            self.seekRequested.emit(position)
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_start_x = event.position().x()
            self._pan_start_offset = self.offset_ms
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_index is not None:
            position = self._x_to_ms(event.position().x())
            index = self._drag_index
            position = self._clamped_cut(index, position)
            if self.snap_enabled:
                candidate = self._nearest_candidate(position, tolerance=300)
                if candidate is not None:
                    position = self._clamped_cut(index, candidate)
            if position != self.cuts[index]:
                self.cuts[index] = position
                self.cutsChanged.emit(list(self.cuts))
                self.update()
            event.accept()
            return
        if self._pan_start_x is not None and self.total_ms > 0:
            start, end = self.visible_range()
            delta = (event.position().x() - self._pan_start_x) / max(1, self.width()) * (end - start)
            self.set_offset_ms(self._pan_start_offset - delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_index is not None:
            self._drag_index = None
            self.unsetCursor()
            self.editFinished.emit()
            event.accept()
            return
        self._pan_start_x = None
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self.total_ms <= 0:
            return
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.set_amplitude_zoom(self.amplitude_zoom * factor)
            event.accept()
            return
        old_position = self._x_to_ms(event.position().x())
        self.set_zoom(self.zoom * factor)
        visible = self.total_ms / self.zoom
        ratio = event.position().x() / max(1, self.width())
        self.set_offset_ms(old_position - ratio * visible)
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.set_zoom(self.zoom * 1.25)
            return
        if event.key() == Qt.Key.Key_Minus:
            self.set_zoom(self.zoom / 1.25)
            return
        start, end = self.visible_range()
        if event.key() == Qt.Key.Key_Left:
            self.set_offset_ms(start - (end - start) * 0.1)
            return
        if event.key() == Qt.Key.Key_Right:
            self.set_offset_ms(start + (end - start) * 0.1)
            return
        if event.key() == Qt.Key.Key_Home:
            self.set_offset_ms(0)
            return
        if event.key() == Qt.Key.Key_End:
            self.set_offset_ms(self.total_ms)
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if self.total_ms <= 0:
            return
        menu = QMenu(self)
        index = self._cut_at(event.pos().x())
        if index is not None:
            menu.addAction("Delete cut", lambda: self._delete_cut(index))
            menu.addAction("Snap to next silence", lambda: self._snap_cut(index))
        else:
            position = self._x_to_ms(event.pos().x())
            menu.addAction("Set cut at cursor", lambda: self._add_cut(position))
        menu.exec(event.globalPos())

    def _delete_cut(self, index: int) -> None:
        if not 0 <= index < len(self.cuts):
            return
        cuts = list(self.cuts)
        del cuts[index]
        self._replace_cuts(cuts, start_edit=True)

    def _snap_cut(self, index: int) -> None:
        if not 0 <= index < len(self.cuts):
            return
        candidate = self._nearest_candidate(self.cuts[index])
        if candidate is None:
            return
        cuts = list(self.cuts)
        cuts[index] = self._clamped_cut(index, candidate)
        self._replace_cuts(cuts, start_edit=True)

    def _add_cut(self, position: int) -> None:
        if self.cuts and min(abs(position - cut) for cut in self.cuts) < 2:
            return
        cuts = sorted([*self.cuts, max(1, min(position, self.total_ms - 1))])
        self._replace_cuts(cuts, start_edit=True)
