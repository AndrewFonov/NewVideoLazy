from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel


class FrameMarkupWidget(QLabel):
    regionChanged = Signal(int, int, int, int)
    regionDeleteRequested = Signal(int, int)

    def __init__(self, parent: QLabel | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 240)
        self.setStyleSheet("background: #080a0c; border: 1px solid #3d4a57;")
        self.setScaledContents(False)

        self._pixmap = QPixmap()
        self._overlay_regions: list[tuple[int, int, int, int]] = []

        self._display_rect = QRect(0, 0, 0, 0)
        self._selecting = False
        self._start = QPoint(0, 0)
        self._selection = QRect(0, 0, 0, 0)

    def set_frame(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    def set_overlay_regions(self, regions: list[tuple[int, int, int, int]]) -> None:
        self._overlay_regions = regions
        self.update()

    def frame_size(self) -> tuple[int, int]:
        return self._pixmap.width(), self._pixmap.height()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#080a0c"))

        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            self._display_rect = QRect(x, y, scaled.width(), scaled.height())
            painter.drawPixmap(self._display_rect, scaled)
        else:
            self._display_rect = QRect(0, 0, 0, 0)

        self._draw_overlay_regions(painter)
        self._draw_selection(painter)

    def _draw_overlay_regions(self, painter: QPainter) -> None:
        if self._pixmap.isNull() or not self._overlay_regions:
            return

        painter.setPen(QPen(QColor("#ffca28"), 2))
        painter.setBrush(QColor(255, 202, 40, 35))

        for x, y, w, h in self._overlay_regions:
            src_rect = QRect(x, y, w, h)
            dst = self._source_to_display(src_rect)
            if dst.width() > 1 and dst.height() > 1:
                painter.drawRect(dst)

    def _draw_selection(self, painter: QPainter) -> None:
        rect = self._selection_rect()
        if rect.width() < 2 or rect.height() < 2:
            return

        painter.setPen(QPen(QColor("#1e88e5"), 2))
        painter.setBrush(QColor(30, 136, 229, 45))
        painter.drawRect(rect)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._display_rect.width() <= 0 or self._display_rect.height() <= 0:
            return

        click = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton:
            if not self._display_rect.contains(click):
                return
            src = self._display_to_source(QRect(click, click))
            self.regionDeleteRequested.emit(src.x(), src.y())
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return
        if not self._display_rect.contains(click):
            return

        self._selecting = True
        self._start = click
        self._selection = QRect(click, click)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._selecting:
            return
        self._selection = QRect(self._start, event.position().toPoint())
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._selecting:
            return

        self._selecting = False
        rect = self._selection_rect()
        src = self._display_to_source(rect)
        if src.width() >= 8 and src.height() >= 8:
            self.regionChanged.emit(src.x(), src.y(), src.width(), src.height())
        self.update()

    def _selection_rect(self) -> QRect:
        rect = self._selection.normalized()
        if (
            self._pixmap.isNull()
            or self._display_rect.width() <= 0
            or self._display_rect.height() <= 0
        ):
            return rect
        return rect.intersected(self._display_rect)

    def _display_to_source(self, rect: QRect) -> QRect:
        if (
            self._pixmap.isNull()
            or self._display_rect.width() <= 0
            or self._display_rect.height() <= 0
        ):
            return rect

        src_w = self._pixmap.width()
        src_h = self._pixmap.height()
        if src_w <= 0 or src_h <= 0:
            return rect

        clipped = rect.intersected(self._display_rect)
        rel_x = clipped.x() - self._display_rect.x()
        rel_y = clipped.y() - self._display_rect.y()

        x = int(rel_x * src_w / self._display_rect.width())
        y = int(rel_y * src_h / self._display_rect.height())
        w = int(clipped.width() * src_w / self._display_rect.width())
        h = int(clipped.height() * src_h / self._display_rect.height())

        x = max(0, min(src_w - 1, x))
        y = max(0, min(src_h - 1, y))
        w = max(0, min(src_w - x, w))
        h = max(0, min(src_h - y, h))
        return QRect(x, y, w, h)

    def _source_to_display(self, rect: QRect) -> QRect:
        if (
            self._pixmap.isNull()
            or self._display_rect.width() <= 0
            or self._display_rect.height() <= 0
        ):
            return rect

        src_w = self._pixmap.width()
        src_h = self._pixmap.height()
        if src_w <= 0 or src_h <= 0:
            return rect

        x = int(self._display_rect.x() + rect.x() * self._display_rect.width() / src_w)
        y = int(self._display_rect.y() + rect.y() * self._display_rect.height() / src_h)
        w = int(rect.width() * self._display_rect.width() / src_w)
        h = int(rect.height() * self._display_rect.height() / src_h)
        return QRect(x, y, w, h)
