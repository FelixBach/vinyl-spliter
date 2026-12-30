import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vinyl_spliter.comparison import RestorationComparisonWidget


def test_comparison_widget_scales_traces_and_seeks() -> None:
    application = QApplication.instance() or QApplication([])
    widget = RestorationComparisonWidget()
    widget.resize(400, 200)
    widget.show()
    widget.set_audio(
        np.array([1.0, 0.5, 0.25], dtype=np.float32),
        np.array([0.2, 0.1, 0.05], dtype=np.float32),
        4000,
    )
    assert widget.original_peaks.max() == pytest.approx(1.0)
    assert widget.restored_peaks is not None
    assert widget.restored_peaks.max() == pytest.approx(0.2)

    positions: list[int] = []
    widget.seekRequested.connect(positions.append)
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(200, 100))
    application.processEvents()
    assert positions
    assert positions[-1] == 2000
    assert widget.cursor_ms == 2000

    widget.set_cursor(9999)
    assert widget.cursor_ms == 4000
    widget.clear_restored()
    assert widget.restored_peaks is None
    widget.close()
    application.processEvents()
