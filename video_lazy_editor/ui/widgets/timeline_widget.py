from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from video_lazy_editor.models.entities import TrimRange


class TimelineWidget(QWidget):
    positionChanged = Signal(float)
    rangesChanged = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(96)
        self.setMaximumHeight(120)

        self._duration = 1.0
        self._position = 0.0
        self._zoom = 1.0

        self._ranges: list[TrimRange] = [TrimRange(0.0, 1.0)]

        self.setMouseTracking(True)
        self._playhead_hovered = False
        self._left_scrubbing = False
        self._left_creating = False
        self._left_start_time = 0.0
        self._left_current_time = 0.0

        self._remove_candidate: int | None = None

    def set_duration(self, duration: float) -> None:
        self._duration = max(0.1, duration)
        self._position = min(self._position, self._duration)
        self._ranges = [TrimRange(0.0, self._duration)]
        self.update()

    def set_position(self, position: float) -> None:
        self._position = max(0.0, min(position, self._duration))
        self.update()

    def set_ranges(self, ranges: list[TrimRange]) -> None:
        if not ranges:
            self._ranges = [TrimRange(0.0, self._duration)]
        else:
            cleaned = [
                TrimRange(
                    start=max(0.0, min(item.start, self._duration)),
                    end=max(0.0, min(item.end, self._duration)),
                )
                for item in ranges
                if item.end > item.start
            ]
            self._ranges = (
                self._merge_ranges(cleaned) if cleaned else [TrimRange(0.0, self._duration)]
            )
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#f5f7fa"))

        left = 14
        right = self.width() - 14
        base_y = 42

        painter.setPen(QPen(QColor("#607d8b"), 2))
        painter.drawLine(left, base_y, right, base_y)

        self._draw_ticks(painter, left, right, base_y)
        self._draw_ranges(painter, left, right, base_y)
        self._draw_pending_range(painter, left, right, base_y)
        self._draw_playhead(painter, left, right)

    def _draw_ticks(self, painter: QPainter, left: int, right: int, base_y: int) -> None:
        view_start, view_end = self._view_window()
        view_duration = max(0.01, view_end - view_start)
        step = self._major_tick_step(view_duration)

        painter.setPen(QPen(QColor("#78909c"), 1))
        t = (int(view_start // step)) * step
        while t <= view_end + step:
            if t < view_start:
                t += step
                continue
            x = self._time_to_x(t, left, right)
            painter.drawLine(x, base_y - 10, x, base_y + 10)
            painter.drawText(x - 18, base_y + 26, self._format_time(t))
            t += step

    def _draw_ranges(self, painter: QPainter, left: int, right: int, base_y: int) -> None:
        if self._has_only_full_range():
            return

        painter.setPen(QPen(QColor("#1f6fb6"), 2))
        painter.setBrush(QColor(52, 152, 219, 90))

        for item in self._ranges:
            x1 = self._time_to_x(item.start, left, right)
            x2 = self._time_to_x(item.end, left, right)
            rect = QRectF(x1, base_y - 13, max(2.0, x2 - x1), 26)
            painter.drawRect(rect)

    def _draw_pending_range(self, painter: QPainter, left: int, right: int, base_y: int) -> None:
        if not self._left_creating:
            return

        start = min(self._left_start_time, self._left_current_time)
        end = max(self._left_start_time, self._left_current_time)
        if end - start < 0.02:
            return
        x1 = self._time_to_x(start, left, right)
        x2 = self._time_to_x(end, left, right)

        painter.setPen(QPen(QColor("#2ecc71"), 2, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(46, 204, 113, 70))
        painter.drawRect(QRectF(x1, base_y - 13, max(2.0, x2 - x1), 26))

    def _draw_playhead(self, painter: QPainter, left: int, right: int) -> None:
        x = self._time_to_x(self._position, left, right)
        width = 2.0
        if self._playhead_hovered or self._left_scrubbing:
            width *= 1.15
        painter.setPen(QPen(QColor("#ef5350"), width))
        painter.drawLine(x, 8, x, self.height() - 8)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            y = event.position().y()
            t = self._x_to_time(x)
            self._update_playhead_hover(x, y)
            if self._playhead_hovered:
                self._left_scrubbing = True
                self._position = t
                self.positionChanged.emit(t)
            else:
                self._left_creating = True
                self._left_start_time = t
                self._left_current_time = t
            self.update()
            return

        if event.button() == Qt.MouseButton.RightButton:
            at_time = self._x_to_time(event.position().x())
            self._remove_candidate = self._range_index_at_time(at_time)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        x = event.position().x()
        y = event.position().y()
        self._update_playhead_hover(x, y)

        if self._left_scrubbing:
            t = self._x_to_time(x)
            self._position = t
            self.positionChanged.emit(t)
            self.update()
            return

        if self._left_creating:
            self._left_current_time = self._x_to_time(x)
            self.update()
            return

        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._left_creating:
                start = min(self._left_start_time, self._left_current_time)
                end = max(self._left_start_time, self._left_current_time)
                if end - start >= 0.05:
                    if self._has_only_full_range():
                        self._ranges = [TrimRange(start, end)]
                    else:
                        self._ranges.append(TrimRange(start, end))
                        self._ranges = self._merge_ranges(self._ranges)
                    self.rangesChanged.emit([(r.start, r.end) for r in self._ranges])

            self._left_creating = False
            self._left_scrubbing = False
            self.update()
            return

        if event.button() != Qt.MouseButton.RightButton:
            return

        if self._remove_candidate is not None:
            del self._ranges[self._remove_candidate]
            if not self._ranges:
                self._ranges = [TrimRange(0.0, self._duration)]
            self.rangesChanged.emit([(r.start, r.end) for r in self._ranges])

        self._remove_candidate = None
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        _ = event
        if not self._left_scrubbing:
            self._playhead_hovered = False
            self.unsetCursor()
            self.update()

    def _update_playhead_hover(self, x: float, y: float) -> None:
        hovered = self._is_over_playhead(x, y)
        if hovered == self._playhead_hovered:
            return

        self._playhead_hovered = hovered
        if hovered:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.unsetCursor()

    def _is_over_playhead(self, x: float, y: float) -> bool:
        left = 14
        right = self.width() - 14
        line_x = self._time_to_x(self._position, left, right)
        hit_half_width = 7.0
        within_x = abs(x - line_x) <= hit_half_width
        within_y = 8 <= y <= (self.height() - 8)
        return within_x and within_y

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta > 0:
            self._zoom = min(8.0, self._zoom * 1.12)
        elif delta < 0:
            self._zoom = max(1.0, self._zoom / 1.12)
        self.update()

    def _range_index_at_time(self, time_s: float) -> int | None:
        if self._has_only_full_range():
            return None

        for idx in range(len(self._ranges) - 1, -1, -1):
            item = self._ranges[idx]
            if item.start <= time_s <= item.end:
                return idx
        return None

    def _has_only_full_range(self) -> bool:
        if len(self._ranges) != 1:
            return False

        item = self._ranges[0]
        epsilon = 0.01
        return abs(item.start) <= epsilon and abs(item.end - self._duration) <= epsilon

    def _view_window(self) -> tuple[float, float]:
        visible_duration = self._duration / self._zoom
        visible_duration = max(0.1, min(self._duration, visible_duration))

        center = self._position
        start = max(0.0, center - visible_duration / 2)
        end = start + visible_duration

        if end > self._duration:
            end = self._duration
            start = max(0.0, end - visible_duration)

        if end - start < 0.1:
            end = min(self._duration, start + 0.1)
        return start, end

    def _time_to_x(self, time_s: float, left: int, right: int) -> float:
        start, end = self._view_window()
        span = max(1.0, right - left)
        ratio = (time_s - start) / max(0.001, end - start)
        ratio = min(1.0, max(0.0, ratio))
        return left + ratio * span

    def _x_to_time(self, x: float) -> float:
        left = 14
        right = self.width() - 14
        span = max(1.0, right - left)
        ratio = (x - left) / span
        ratio = min(1.0, max(0.0, ratio))

        start, end = self._view_window()
        return start + ratio * (end - start)

    def _merge_ranges(self, ranges: list[TrimRange]) -> list[TrimRange]:
        if not ranges:
            return []

        sorted_ranges = sorted(ranges, key=lambda item: item.start)
        merged: list[TrimRange] = []
        cur = TrimRange(sorted_ranges[0].start, sorted_ranges[0].end)

        for item in sorted_ranges[1:]:
            if item.start <= cur.end:
                cur.end = max(cur.end, item.end)
            else:
                merged.append(cur)
                cur = TrimRange(item.start, item.end)
        merged.append(cur)
        return merged

    @staticmethod
    def _major_tick_step(duration: float) -> float:
        if duration <= 12:
            return 1.0
        if duration <= 60:
            return 5.0
        if duration <= 5 * 60:
            return 15.0
        if duration <= 20 * 60:
            return 60.0
        return 5 * 60.0

    @staticmethod
    def _format_time(value: float) -> str:
        total = int(max(0, round(value)))
        h = total // 3600
        m = (total % 3600) // 60
        s = total % 60
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"
