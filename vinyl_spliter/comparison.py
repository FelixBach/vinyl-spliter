from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


class RestorationComparisonWidget(QWidget):
    seekRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.original_peaks = np.zeros(1, dtype=np.float32)
        self.restored_peaks: np.ndarray | None = None
        self.total_ms = 0
        self.cursor_ms = 0
        self._seeking = False
        self.setMinimumHeight(180)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Click or drag to seek in the audio.")

    def set_audio(
        self,
        original_peaks: np.ndarray,
        restored_peaks: np.ndarray | None,
        total_ms: int,
    ) -> None:
        original = np.asarray(original_peaks, dtype=np.float32)
        restored = (
            None
            if restored_peaks is None
            else np.asarray(restored_peaks, dtype=np.float32)
        )
        original_maximum = float(original.max()) if original.size else 0.0
        restored_maximum = float(restored.max()) if restored is not None and restored.size else 0.0
        scale = max(original_maximum, restored_maximum, 1.0)
        self.original_peaks = original / scale
        self.restored_peaks = None if restored is None else restored / scale
        self.total_ms = max(0, int(total_ms))
        self.cursor_ms = min(self.cursor_ms, self.total_ms)
        self.update()

    def clear_restored(self) -> None:
        self.restored_peaks = None
        self.update()

    def set_cursor(self, position_ms: int) -> None:
        self.cursor_ms = max(0, min(int(position_ms), self.total_ms))
        self.update()

    def _position_at_x(self, x: float) -> int:
        if self.total_ms <= 0 or self.width() <= 1:
            return 0
        ratio = max(0.0, min(1.0, x / self.width()))
        return round(ratio * self.total_ms)

    @staticmethod
    def _values_for_width(peaks: np.ndarray, width: int) -> np.ndarray:
        if peaks.size == 0:
            return np.zeros(width, dtype=np.float32)
        edges = np.linspace(0, peaks.size, width + 1).astype(int)
        values = np.zeros(width, dtype=np.float32)
        for index in range(width):
            start = min(edges[index], peaks.size - 1)
            end = min(max(start + 1, edges[index + 1]), peaks.size)
            values[index] = peaks[start:end].max()
        return values

    def _draw_lane(
        self,
        painter: QPainter,
        peaks: np.ndarray | None,
        rect: QRectF,
        label: str,
        color: str,
        empty_text: str,
    ) -> None:
        painter.setPen(QColor("#dddddd"))
        painter.drawText(
            QRectF(rect.left(), rect.top(), rect.width(), 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            label,
        )
        lane = QRectF(rect.left(), rect.top() + 20, rect.width(), max(1, rect.height() - 20))
        if peaks is None or peaks.size == 0:
            painter.setPen(QColor("#aaaaaa"))
            painter.drawText(lane, Qt.AlignmentFlag.AlignCenter, empty_text)
            return
        values = self._values_for_width(peaks, max(1, round(lane.width())))
        center = lane.center().y()
        amplitude = lane.height() * 0.38
        upper = QPolygonF()
        lower = QPolygonF()
        for index, value in enumerate(values):
            ratio = index / max(1, len(values) - 1)
            x = lane.left() + ratio * lane.width()
            y = abs(float(value)) * amplitude
            upper.append(QPointF(x, center - y))
            lower.append(QPointF(x, center + y))
        polygon = QPolygonF(upper)
        for point in reversed(lower):
            polygon.append(point)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawPolygon(polygon)
        painter.setPen(QPen(QColor("#555555"), 1))
        painter.drawLine(QPointF(lane.left(), center), QPointF(lane.right(), center))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#202124"))
        if self.total_ms <= 0:
            painter.setPen(QColor("#bbbbbb"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Load an audio file")
            return
        margin = 8
        lane_height = max(70, (self.height() - 16) / 2)
        self._draw_lane(
            painter,
            self.original_peaks,
            QRectF(margin, 4, max(1, self.width() - 2 * margin), lane_height),
            "Original",
            "#a0a0a0",
            "No audio data",
        )
        self._draw_lane(
            painter,
            self.restored_peaks,
            QRectF(margin, 4 + lane_height, max(1, self.width() - 2 * margin), lane_height),
            "Restored",
            "#35a853",
            "Restoration has not been calculated",
        )
        if self.total_ms > 0:
            x = self.width() * self.cursor_ms / self.total_ms
            painter.setPen(QPen(QColor("#f9ab00"), 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.end()

    def _emit_seek(self, x: float) -> None:
        position = self._position_at_x(x)
        self.set_cursor(position)
        self.seekRequested.emit(position)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._seeking = True
            self._emit_seek(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._seeking and event.buttons() & Qt.MouseButton.LeftButton:
            self._emit_seek(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._seeking:
            self._seeking = False
            self._emit_seek(event.position().x())
            event.accept()
            return
        super().mouseReleaseEvent(event)
