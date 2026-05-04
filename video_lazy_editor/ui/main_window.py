from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from video_lazy_editor.core.backend import EditorBackendService
from video_lazy_editor.core.paths import resource_path
from video_lazy_editor.core.validators import ValidationError, validate_effect
from video_lazy_editor.models.entities import (
    ClipItem,
    EffectRegion,
    EffectType,
    ProjectTimeline,
    TrimRange,
)
from video_lazy_editor.ui.widgets.frame_markup_widget import FrameMarkupWidget
from video_lazy_editor.ui.widgets.timeline_widget import TimelineWidget
from video_lazy_editor.ui.worker import ExportWorker

try:
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

    MULTIMEDIA_AVAILABLE = True
except Exception:
    MULTIMEDIA_AVAILABLE = False


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()

        self.backend = EditorBackendService()
        self._idle_preview_logo = resource_path("logoMontaZhora.png")
        self.clip_map: dict[str, ClipItem] = {}
        self.effects: list[EffectRegion] = []

        self.total_duration = 1.0
        self.keep_ranges: list[TrimRange] = [TrimRange(0.0, 1.0)]
        self._internal_seek_target_ms: int | None = None
        self._internal_seek_watchdog = 0
        self._preview_segments: list[tuple[Path, float, float]] = []
        self._preview_cache_path: Path | None = None
        self._preview_build_version = 0
        self._active_preview_index = -1
        self._pending_local_seek_ms: int | None = None
        self._resume_play_after_source_change = False

        self.export_thread: QThread | None = None
        self.export_worker: ExportWorker | None = None
        self._preview_build_jobs: dict[int, tuple[QThread, ExportWorker]] = {}

        self.setWindowTitle("NewVideoLazy")
        self.resize(1380, 860)
        self._build_ui()
        self._load_preview_assets()

    def _build_ui(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)

        page = QVBoxLayout(root)
        page.setContentsMargins(10, 10, 10, 10)
        page.setSpacing(8)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        page.addWidget(self.main_splitter)

        self.left_panel = self._build_left_panel()
        self.right_panel = self._build_right_panel()

        self.main_splitter.addWidget(self.left_panel)
        self.main_splitter.addWidget(self.right_panel)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 7)
        self.main_splitter.setSizes([280, 1100])

        self._apply_style()

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(self._build_clips_group())
        layout.addWidget(self._build_effects_group())
        layout.addWidget(self._build_export_group())

        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QGroupBox("Прев'ю")
        layout = QVBoxLayout(panel)

        self.preview_canvas = FrameMarkupWidget()
        self.preview_canvas.regionChanged.connect(self._on_preview_region_changed)
        self.preview_canvas.regionDeleteRequested.connect(self._on_preview_region_delete_requested)
        layout.addWidget(self.preview_canvas)

        controls = QHBoxLayout()
        self.play_btn = QPushButton("Пуск/Пауза")
        self.play_btn.clicked.connect(self._toggle_play)
        self.stop_btn = QPushButton("Стоп")
        self.stop_btn.clicked.connect(self._on_stop_preview)
        controls.addWidget(self.play_btn)
        controls.addWidget(self.stop_btn)

        self.position_label = QLabel("00:00 / 00:00")
        controls.addStretch()
        controls.addWidget(self.position_label)
        layout.addLayout(controls)

        self.timeline = TimelineWidget()
        self.timeline.rangesChanged.connect(self._on_timeline_ranges_changed)
        self.timeline.positionChanged.connect(self._on_timeline_position_changed)
        layout.addWidget(self.timeline)

        self.timeline_hint = QLabel(
            "Наведи на червону лінію + ЛКМ: перемотка | "
            "ЛКМ на шкалі: додати трім-блок | ПКМ клік: видалити блок"
        )
        self.timeline_hint.setStyleSheet("color: #576a7e;")
        layout.addWidget(self.timeline_hint)

        layout.setStretch(0, 1)
        layout.setStretch(1, 0)
        layout.setStretch(2, 0)
        layout.setStretch(3, 0)

        if MULTIMEDIA_AVAILABLE:
            self.player = QMediaPlayer(self)
            self.audio_out = QAudioOutput(self)
            self.player.setAudioOutput(self.audio_out)

            self.video_sink = QVideoSink(self)
            self.video_sink.videoFrameChanged.connect(self._on_video_frame_changed)
            self.player.setVideoSink(self.video_sink)

            self.player.positionChanged.connect(self._on_player_position_changed)
            self.player.durationChanged.connect(self._on_player_duration_changed)
            self.player.mediaStatusChanged.connect(self._on_player_media_status_changed)
        else:
            self.play_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            fallback = QLabel("Qt multimedia недоступний. Прев'ю буде статичним.")
            fallback.setStyleSheet("color: #b00020;")
            layout.addWidget(fallback)

        return panel

    def _build_clips_group(self) -> QWidget:
        panel = QGroupBox("Кліпи")
        layout = QVBoxLayout(panel)

        buttons = QHBoxLayout()
        self.add_btn = QPushButton("Додати")
        self.add_btn.clicked.connect(self._on_add_video)
        self.remove_btn = QPushButton("Видалити")
        self.remove_btn.clicked.connect(self._on_remove_clip)
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.remove_btn)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.queue = QListWidget()
        self.queue.setMaximumHeight(150)
        self.queue.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.queue.currentItemChanged.connect(self._on_queue_selection_changed)
        self.queue.model().rowsMoved.connect(lambda *_: self._sync_after_queue_change())
        layout.addWidget(self.queue)

        help_label = QLabel("Перетягуй кліпи мишкою для зміни порядку")
        help_label.setStyleSheet("color: #576a7e;")
        layout.addWidget(help_label)

        return panel

    def _build_effects_group(self) -> QWidget:
        panel = QGroupBox("Ефекти")
        layout = QVBoxLayout(panel)

        row = QHBoxLayout()
        row.addWidget(QLabel("Тип"))
        self.effect_type = QComboBox()
        self.effect_type.addItems([x.value for x in EffectType])
        self.effect_type.currentTextChanged.connect(self._on_effect_type_changed)
        row.addWidget(self.effect_type)

        row.addWidget(QLabel("Сила"))
        self.effect_strength = QSpinBox()
        self.effect_strength.setRange(4, 50)
        self.effect_strength.setValue(12)
        self.effect_strength.valueChanged.connect(self._on_effect_strength_changed)
        row.addWidget(self.effect_strength)
        layout.addLayout(row)

        self.effect_hint = QLabel("ЛКМ на прев'ю: намалювати ефект | ПКМ: видалити ефект")
        self.effect_hint.setStyleSheet("color: #576a7e;")
        layout.addWidget(self.effect_hint)

        self.effect_list = QListWidget()
        layout.addWidget(self.effect_list)

        return panel

    def _build_export_group(self) -> QWidget:
        panel = QGroupBox("Експорт")
        layout = QVBoxLayout(panel)

        actions = QHBoxLayout()
        self.remove_audio = QCheckBox("Видалити аудіо")
        actions.addWidget(self.remove_audio)

        self.export_btn = QPushButton("Експорт")
        self.export_btn.clicked.connect(self._on_export)
        actions.addWidget(self.export_btn)

        self.cancel_btn = QPushButton("Скасувати")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._on_cancel_export)
        actions.addWidget(self.cancel_btn)
        actions.addStretch()

        layout.addLayout(actions)

        self.stage_label = QLabel("Готово")
        layout.addWidget(self.stage_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        return panel

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QWidget {
                background: #f2f5f9;
                color: #1e2c3a;
                font-family: 'Segoe UI';
                font-size: 10pt;
            }
            QGroupBox {
                background: #ffffff;
                border: 1px solid #d4dde7;
                border-radius: 8px;
                margin-top: 10px;
                font-weight: 600;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 8px;
                padding: 0 4px;
            }
            QSplitter::handle {
                background: #d0d9e4;
            }
            QPushButton {
                background: #1f7fd6;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 6px 10px;
            }
            QPushButton:disabled {
                background: #b2bdc9;
                color: #e8edf3;
            }
            QListWidget, QSpinBox, QComboBox {
                background: #ffffff;
                border: 1px solid #c9d3df;
                border-radius: 6px;
                padding: 4px;
            }
            """)

    @Slot()
    def _on_add_video(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Додати відео",
            "",
            "Відеофайли (*.mp4 *.mov *.mkv *.avi *.webm)",
        )
        if not files:
            return

        errors: list[str] = []
        for raw in files:
            path = Path(raw)
            try:
                meta = self.backend.probe.probe(path)
                self.clip_map[str(path)] = ClipItem(path=path, metadata=meta)
                item = QListWidgetItem(path.name)
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                self.queue.addItem(item)
            except Exception as exc:
                errors.append(f"{path}: {exc}")

        self._sync_after_queue_change()
        if errors:
            QMessageBox.warning(self, "Частину файлів пропущено", "\n".join(errors))

    @Slot()
    def _on_remove_clip(self) -> None:
        row = self.queue.currentRow()
        if row < 0:
            return
        self.queue.takeItem(row)
        self._sync_after_queue_change()

    @Slot()
    def _on_queue_selection_changed(self) -> None:
        return

    def _sync_after_queue_change(self) -> None:
        self.total_duration = self._queue_duration()
        self.keep_ranges = [TrimRange(0.0, self.total_duration)]
        self.timeline.set_duration(self.total_duration)
        self.timeline.set_ranges(self.keep_ranges)
        self.timeline.set_position(0.0)
        self._rebuild_preview_segments()

        self._normalize_effect_times()
        self._refresh_effect_list()
        self._load_preview_assets()
        self._schedule_preview_cache_build()

    def _queue_duration(self) -> float:
        total = 0.0
        for path in self._queue_paths():
            clip = self.clip_map.get(path)
            if clip and clip.metadata:
                total += clip.metadata.duration
        return max(total, 0.1)

    def _queue_paths(self) -> list[str]:
        out: list[str] = []
        for i in range(self.queue.count()):
            item = self.queue.item(i)
            out.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return out

    def _rebuild_preview_segments(self) -> None:
        segments: list[tuple[Path, float, float]] = []
        cursor = 0.0
        for raw_path in self._queue_paths():
            clip = self.clip_map.get(raw_path)
            if not clip or not clip.metadata:
                continue
            duration = max(0.0, clip.metadata.duration)
            if duration <= 0.0:
                continue
            path = Path(raw_path)
            start = cursor
            end = start + duration
            segments.append((path, start, end))
            cursor = end

        self._preview_segments = segments
        self._preview_cache_path = None
        self._active_preview_index = -1
        self._pending_local_seek_ms = None
        self._resume_play_after_source_change = False
        self._internal_seek_target_ms = None
        self._internal_seek_watchdog = 0

    def _schedule_preview_cache_build(self) -> None:
        for _version, (_thread, worker) in list(self._preview_build_jobs.items()):
            worker.request_cancel()

        self._preview_build_version += 1
        build_version = self._preview_build_version

        paths = self._queue_paths()
        if len(paths) <= 1:
            return

        clips = [self.clip_map[path] for path in paths if path in self.clip_map]
        if len(clips) <= 1:
            return

        preview_dir = Path(tempfile.gettempdir()) / "newvideolazy"
        preview_dir.mkdir(parents=True, exist_ok=True)
        output = preview_dir / f"preview_cache_{build_version:04d}.mp4"

        project = ProjectTimeline(clips=clips)
        thread = QThread(self)
        worker = ExportWorker(self.backend, project, output)
        worker.moveToThread(thread)
        self._preview_build_jobs[build_version] = (thread, worker)

        thread.started.connect(worker.run)
        worker.finished.connect(
            lambda out_path, version=build_version: self._on_preview_cache_ready(version, out_path)
        )
        worker.failed.connect(
            lambda _error, version=build_version: self._on_preview_cache_finished(version)
        )
        worker.cancelled.connect(
            lambda version=build_version: self._on_preview_cache_finished(version)
        )
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_preview_cache_ready(self, build_version: int, out_path: str) -> None:
        if build_version != self._preview_build_version:
            return

        cache_path = Path(out_path)
        if not cache_path.exists():
            self._on_preview_cache_finished(build_version)
            return

        self._preview_cache_path = cache_path
        if not MULTIMEDIA_AVAILABLE or (
            self.player.playbackState() != self.player.PlaybackState.PlayingState
        ):
            self._activate_preview_cache()
        self._on_preview_cache_finished(build_version)

    def _on_preview_cache_finished(self, build_version: int) -> None:
        job = self._preview_build_jobs.pop(build_version, None)
        if job is None:
            return

    def _activate_preview_cache(self) -> None:
        if self._preview_cache_path is None:
            return

        current_position = 0.0
        if MULTIMEDIA_AVAILABLE and self._preview_segments:
            current_position = self._current_global_position()

        self._preview_segments = [(self._preview_cache_path, 0.0, self.total_duration)]
        self._active_preview_index = -1
        self._pending_local_seek_ms = None
        self._resume_play_after_source_change = False
        self._internal_seek_target_ms = None
        self._internal_seek_watchdog = 0

        if MULTIMEDIA_AVAILABLE:
            self._set_active_preview_segment(0, current_position, resume_play=False)

        frame = self._extract_frame(self._preview_cache_path, current_position)
        if frame and frame.exists():
            pix = QPixmap(str(frame))
            if not pix.isNull():
                self.preview_canvas.set_frame(pix)
        self._update_preview_overlays()

    def _segment_for_global(self, position_s: float) -> tuple[int, Path, float, float] | None:
        if not self._preview_segments:
            return None

        target = max(0.0, position_s)
        for idx, (path, start, end) in enumerate(self._preview_segments):
            is_last = idx == len(self._preview_segments) - 1
            if start <= target < end or (is_last and target <= end):
                return idx, path, start, end
        return None

    def _global_from_local(self, index: int, local_s: float) -> float:
        if index < 0 or index >= len(self._preview_segments):
            return max(0.0, local_s)

        _path, start, end = self._preview_segments[index]
        duration = max(0.0, end - start)
        clipped_local = max(0.0, min(local_s, duration))
        return start + clipped_local

    def _current_global_position(self) -> float:
        if not MULTIMEDIA_AVAILABLE:
            return 0.0
        local_s = max(0.0, self.player.position() / 1000.0)
        return self._global_from_local(self._active_preview_index, local_s)

    def _set_active_preview_segment(self, index: int, local_s: float, resume_play: bool) -> None:
        if not MULTIMEDIA_AVAILABLE:
            return
        if index < 0 or index >= len(self._preview_segments):
            return

        path, start, end = self._preview_segments[index]
        duration = max(0.0, end - start)
        clipped_local = max(0.0, min(local_s, duration))
        target_ms = int(clipped_local * 1000)

        if self._active_preview_index != index:
            self._active_preview_index = index
            self._pending_local_seek_ms = target_ms
            self._resume_play_after_source_change = resume_play
            self._internal_seek_target_ms = None
            self._internal_seek_watchdog = 0
            self.player.pause()
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            return

        self._pending_local_seek_ms = None
        self._resume_play_after_source_change = False
        self._internal_seek_target_ms = target_ms
        self._internal_seek_watchdog = 18
        self.player.setPosition(target_ms)
        if resume_play:
            self.player.play()

    @Slot(object)
    def _on_timeline_ranges_changed(self, ranges_payload: object) -> None:
        parsed: list[TrimRange] = []
        if isinstance(ranges_payload, list):
            for item in ranges_payload:
                if not isinstance(item, tuple) or len(item) != 2:
                    continue
                start, end = item
                if float(end) <= float(start):
                    continue
                parsed.append(TrimRange(float(start), float(end)))

        if parsed:
            self.keep_ranges = parsed
        else:
            self.keep_ranges = [TrimRange(0.0, self.total_duration)]

        self._normalize_effect_times()
        self._refresh_effect_list()

    @Slot(float)
    def _on_timeline_position_changed(self, position: float) -> None:
        if MULTIMEDIA_AVAILABLE:
            if self._preview_cache_path is not None and len(self._preview_segments) > 1:
                self._activate_preview_cache()
            self._seek_player(position)

    @Slot(int, int, int, int)
    def _on_preview_region_changed(self, x: int, y: int, w: int, h: int) -> None:
        duration = self._effective_output_duration()
        frame_w, frame_h = self.preview_canvas.frame_size()
        region = EffectRegion(
            start_time=0.0,
            end_time=duration,
            x=x,
            y=y,
            width=w,
            height=h,
            effect_type=EffectType(self.effect_type.currentText()),
            strength=self.effect_strength.value(),
            ref_width=frame_w if frame_w > 0 else None,
            ref_height=frame_h if frame_h > 0 else None,
        )

        try:
            validate_effect(region, duration=duration)
        except (ValidationError, ValueError) as exc:
            QMessageBox.warning(self, "Помилка ефекту", str(exc))
            return

        self.effects.append(region)
        self._refresh_effect_list()
        self._update_preview_overlays()

    @Slot(str)
    def _on_effect_type_changed(self, value: str) -> None:
        if not self.effects:
            return

        try:
            selected = EffectType(value)
        except ValueError:
            return

        for region in self.effects:
            region.effect_type = selected
        self._refresh_effect_list()

    @Slot(int)
    def _on_effect_strength_changed(self, value: int) -> None:
        if not self.effects:
            return

        for region in self.effects:
            region.strength = value

    @Slot(int, int)
    def _on_preview_region_delete_requested(self, x: int, y: int) -> None:
        hit_index: int | None = None
        for idx in range(len(self.effects) - 1, -1, -1):
            reg = self.effects[idx]
            inside = reg.x <= x <= reg.x + reg.width and reg.y <= y <= reg.y + reg.height
            if inside:
                hit_index = idx
                break

        if hit_index is None:
            return

        del self.effects[hit_index]
        self._refresh_effect_list()
        self._update_preview_overlays()

    def _normalize_effect_times(self) -> None:
        duration = self._effective_output_duration()
        for reg in self.effects:
            reg.start_time = 0.0
            reg.end_time = duration

    def _effective_output_duration(self) -> float:
        total = sum(item.duration() for item in self.keep_ranges)
        if total > 0.05:
            return total
        return max(0.1, self.total_duration)

    def _refresh_effect_list(self) -> None:
        self.effect_list.clear()
        for reg in self.effects:
            self.effect_list.addItem(
                f"{reg.effect_type.value} | {reg.width}x{reg.height} @ {reg.x},{reg.y}"
            )

    def _idle_preview_pixmap(self) -> QPixmap:
        if not self._idle_preview_logo.exists():
            return QPixmap()

        pixmap = QPixmap(str(self._idle_preview_logo))
        if pixmap.isNull():
            return QPixmap()
        return pixmap

    def _load_preview_assets(self) -> None:
        if not self._preview_segments:
            self.preview_canvas.set_frame(self._idle_preview_pixmap())
            self.preview_canvas.set_overlay_regions([])
            if MULTIMEDIA_AVAILABLE:
                self.player.stop()
                self.player.setSource(QUrl())
            return

        first_path = self._preview_segments[0][0]
        if MULTIMEDIA_AVAILABLE:
            self.player.pause()
            self._set_active_preview_segment(0, 0.0, resume_play=False)

        frame = self._extract_frame(first_path, 0.0)
        if frame and frame.exists():
            pix = QPixmap(str(frame))
            if not pix.isNull():
                self.preview_canvas.set_frame(pix)

        self._update_preview_overlays()

    def _extract_frame(self, path: Path, at_seconds: float) -> Path | None:
        tmp_dir = Path(tempfile.gettempdir()) / "newvideolazy"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        out = tmp_dir / f"preview_{int(at_seconds * 1000):08d}.jpg"

        cmd = [
            self.backend.ffmpeg_bin,
            "-y",
            "-ss",
            f"{max(0.0, at_seconds):.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            str(out),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return None
        return out

    @Slot()
    def _toggle_play(self) -> None:
        if not MULTIMEDIA_AVAILABLE:
            return
        if not self._preview_segments:
            return
        if self._preview_cache_path is not None and len(self._preview_segments) > 1:
            self._activate_preview_cache()
        if self.player.playbackState() == self.player.PlaybackState.PlayingState:
            self.player.pause()
        else:
            ranges = self._preview_keep_ranges()
            current_pos = self._current_global_position()
            if not self._is_position_in_ranges(current_pos, ranges):
                next_start = self._next_range_start(current_pos, ranges)
                target = next_start if next_start is not None else ranges[0].start
                self._seek_player(target, resume_play=True)
                return
            self.player.play()

    @Slot()
    def _on_stop_preview(self) -> None:
        if not MULTIMEDIA_AVAILABLE:
            return
        self.player.pause()
        self._seek_player(0.0, resume_play=False)

    @Slot("QVideoFrame")
    def _on_video_frame_changed(self, frame) -> None:
        if not MULTIMEDIA_AVAILABLE:
            return
        if frame is None or not frame.isValid():
            return

        image = frame.toImage()
        if image.isNull():
            return

        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            return

        self.preview_canvas.set_frame(pixmap)
        self._update_preview_overlays()

    @Slot(int)
    def _on_player_position_changed(self, position_ms: int) -> None:
        if self._internal_seek_target_ms is not None:
            self._internal_seek_watchdog = max(0, self._internal_seek_watchdog - 1)
            if abs(position_ms - self._internal_seek_target_ms) <= 80:
                self._internal_seek_target_ms = None
                self._internal_seek_watchdog = 0
            elif self._internal_seek_watchdog == 0:
                self._internal_seek_target_ms = None

        local_position_s = max(0.0, position_ms / 1000.0)
        position_s = self._global_from_local(self._active_preview_index, local_position_s)

        if (
            MULTIMEDIA_AVAILABLE
            and self._active_preview_index >= 0
            and self.player.playbackState() == self.player.PlaybackState.PlayingState
            and self._internal_seek_target_ms is None
        ):
            _path, seg_start, seg_end = self._preview_segments[self._active_preview_index]
            seg_local_end = max(0.0, seg_end - seg_start)
            if local_position_s >= seg_local_end - 0.03:
                next_idx = self._active_preview_index + 1
                if next_idx < len(self._preview_segments):
                    next_global = self._preview_segments[next_idx][1]
                    self._seek_player(next_global, resume_play=True)
                    position_s = next_global

        if (
            MULTIMEDIA_AVAILABLE
            and self._internal_seek_target_ms is None
            and self.player.playbackState() == self.player.PlaybackState.PlayingState
        ):
            position_s = self._enforce_playback_ranges(position_s)

        self.timeline.set_position(position_s)
        self.position_label.setText(
            f"{self._fmt_time(position_s)} / {self._fmt_time(self.total_duration)}"
        )

    @Slot(int)
    def _on_player_duration_changed(self, duration_ms: int) -> None:
        _ = duration_ms

    @Slot(int)
    def _on_player_media_status_changed(self, status: int) -> None:
        if not MULTIMEDIA_AVAILABLE:
            return

        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            if self._pending_local_seek_ms is not None:
                target = self._pending_local_seek_ms
                self._pending_local_seek_ms = None
                self._internal_seek_target_ms = target
                self._internal_seek_watchdog = 24
                self.player.setPosition(target)
            if self._resume_play_after_source_change:
                self.player.play()
                self._resume_play_after_source_change = False

    def _update_preview_overlays(self) -> None:
        frame_w, frame_h = self.preview_canvas.frame_size()
        overlays: list[tuple[int, int, int, int]] = []
        for e in self.effects:
            x, y, w, h = e.x, e.y, e.width, e.height
            if (
                e.ref_width
                and e.ref_height
                and e.ref_width > 0
                and e.ref_height > 0
                and frame_w > 0
                and frame_h > 0
            ):
                x = int(round(e.x * frame_w / e.ref_width))
                y = int(round(e.y * frame_h / e.ref_height))
                w = int(round(e.width * frame_w / e.ref_width))
                h = int(round(e.height * frame_h / e.ref_height))
            overlays.append((x, y, max(1, w), max(1, h)))
        self.preview_canvas.set_overlay_regions(overlays)

    def _seek_player(self, position_s: float, resume_play: bool = False) -> None:
        if not MULTIMEDIA_AVAILABLE:
            return
        if not self._preview_segments:
            return

        target_global = max(0.0, min(position_s, self.total_duration))
        segment = self._segment_for_global(target_global)
        if not segment:
            return

        index, _path, seg_start, _seg_end = segment
        self._set_active_preview_segment(index, target_global - seg_start, resume_play=resume_play)

    def _preview_keep_ranges(self) -> list[TrimRange]:
        preview_duration = self.total_duration
        preview_duration = max(0.1, preview_duration)

        clipped: list[TrimRange] = []
        for item in self.keep_ranges:
            start = max(0.0, min(item.start, preview_duration))
            end = max(0.0, min(item.end, preview_duration))
            if end - start >= 0.05:
                clipped.append(TrimRange(start, end))

        if not clipped:
            return [TrimRange(0.0, preview_duration)]

        clipped.sort(key=lambda x: x.start)
        merged: list[TrimRange] = [TrimRange(clipped[0].start, clipped[0].end)]
        for item in clipped[1:]:
            last = merged[-1]
            if item.start <= last.end:
                last.end = max(last.end, item.end)
            else:
                merged.append(TrimRange(item.start, item.end))
        return merged

    @staticmethod
    def _is_position_in_ranges(
        position_s: float,
        ranges: list[TrimRange],
        eps: float = 0.03,
    ) -> bool:
        for item in ranges:
            if (item.start - eps) <= position_s <= (item.end - eps):
                return True
        return False

    @staticmethod
    def _next_range_start(
        position_s: float,
        ranges: list[TrimRange],
        eps: float = 0.03,
    ) -> float | None:
        for item in ranges:
            if position_s < (item.start - eps):
                return item.start
        return None

    def _enforce_playback_ranges(self, position_s: float) -> float:
        ranges = self._preview_keep_ranges()
        if not ranges:
            return position_s

        for idx, item in enumerate(ranges):
            if position_s < item.start:
                self._seek_player(item.start, resume_play=True)
                return item.start

            if item.start <= position_s <= item.end:
                if position_s >= item.end - 0.03:
                    if idx + 1 < len(ranges):
                        next_start = ranges[idx + 1].start
                        self._seek_player(next_start, resume_play=True)
                        return next_start

                    self.player.pause()
                    self._seek_player(item.end)
                    return item.end

                return position_s

        self.player.pause()
        end_pos = ranges[-1].end
        self._seek_player(end_pos)
        return end_pos

    @staticmethod
    def _fmt_time(value: float) -> str:
        total = int(max(0, round(value)))
        minutes = total // 60
        seconds = total % 60
        return f"{minutes:02d}:{seconds:02d}"

    def _build_project(self) -> ProjectTimeline:
        paths = self._queue_paths()
        clips = [self.clip_map[p] for p in paths if p in self.clip_map]

        trim_ranges = [TrimRange(item.start, item.end) for item in self.keep_ranges]
        trim = trim_ranges[0] if len(trim_ranges) == 1 else None
        effects = [
            EffectRegion(
                start_time=0.0,
                end_time=self._effective_output_duration(),
                x=e.x,
                y=e.y,
                width=e.width,
                height=e.height,
                effect_type=e.effect_type,
                strength=e.strength,
                ref_width=e.ref_width,
                ref_height=e.ref_height,
            )
            for e in self.effects
        ]

        return ProjectTimeline(
            clips=clips,
            trim_range=trim,
            trim_ranges=trim_ranges,
            effects=effects,
            remove_audio=self.remove_audio.isChecked(),
        )

    @Slot()
    def _on_export(self) -> None:
        if self.queue.count() == 0:
            QMessageBox.information(self, "Немає кліпів", "Додай хоча б один відеофайл")
            return

        out, _ = QFileDialog.getSaveFileName(
            self,
            "Експорт відео",
            "output.mp4",
            "MP4 відео (*.mp4)",
        )
        if not out:
            return

        project = self._build_project()
        self.export_thread = QThread(self)
        self.export_worker = ExportWorker(self.backend, project, Path(out))
        self.export_worker.moveToThread(self.export_thread)

        self.export_thread.started.connect(self.export_worker.run)
        self.export_worker.progress.connect(self._on_export_progress)
        self.export_worker.status.connect(self._on_export_status)
        self.export_worker.finished.connect(self._on_export_finished)
        self.export_worker.failed.connect(self._on_export_failed)
        self.export_worker.cancelled.connect(self._on_export_cancelled)
        self.export_worker.finished.connect(self.export_thread.quit)
        self.export_worker.failed.connect(self.export_thread.quit)
        self.export_worker.cancelled.connect(self.export_thread.quit)
        self.export_thread.finished.connect(self.export_thread.deleteLater)

        self._set_busy(True)
        self.stage_label.setText("Підготовка експорту...")
        self.progress_bar.setValue(0)
        self.export_thread.start()

    @Slot()
    def _on_cancel_export(self) -> None:
        if self.export_worker:
            self.export_worker.request_cancel()
            self.stage_label.setText("Скасування...")

    @Slot(str, float, float)
    def _on_export_progress(
        self,
        stage_name: str,
        stage_percent: float,
        overall_percent: float,
    ) -> None:
        self.stage_label.setText(f"{stage_name}: {stage_percent:.1f}%")
        self.progress_bar.setValue(int(overall_percent))

    @Slot(str)
    def _on_export_status(self, text: str) -> None:
        self.stage_label.setText(text)

    @Slot(str)
    def _on_export_finished(self, out_path: str) -> None:
        self._set_busy(False)
        self.progress_bar.setValue(100)
        self.stage_label.setText("Готово")
        QMessageBox.information(self, "Експорт завершено", f"Збережено:\n{out_path}")

    @Slot(str)
    def _on_export_failed(self, error_text: str) -> None:
        self._set_busy(False)
        QMessageBox.critical(self, "Помилка експорту", error_text)

    @Slot()
    def _on_export_cancelled(self) -> None:
        self._set_busy(False)
        self.stage_label.setText("Скасовано")
        QMessageBox.information(self, "Скасовано", "Експорт скасовано")

    def _set_busy(self, busy: bool) -> None:
        self.export_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        self.add_btn.setEnabled(not busy)
        self.remove_btn.setEnabled(not busy)
