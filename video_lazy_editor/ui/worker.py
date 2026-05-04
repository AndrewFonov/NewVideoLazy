from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from video_lazy_editor.core.backend import EditorBackendService
from video_lazy_editor.models.entities import ProjectTimeline
from video_lazy_editor.pipeline.executor import PipelineCancelledError, PipelineExecutionError


class ExportWorker(QObject):
    progress = Signal(str, float, float)
    status = Signal(str)
    finished = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        backend: EditorBackendService,
        project: ProjectTimeline,
        output_file: Path,
    ) -> None:
        super().__init__()
        self.backend = backend
        self.project = project
        self.output_file = output_file
        self.cancel_event = threading.Event()

    @Slot()
    def run(self) -> None:
        try:
            plan = self.backend.build_plan(self.project, self.output_file)
            out, _ = self.backend.run_plan(
                plan=plan,
                project=self.project,
                progress_cb=self._on_progress,
                status_cb=self._on_status,
                cancel_event=self.cancel_event,
            )
            self.finished.emit(str(out))
        except PipelineCancelledError:
            self.cancelled.emit()
        except (PipelineExecutionError, Exception) as exc:
            self.failed.emit(str(exc))

    def _on_progress(self, stage_name: str, stage_percent: float, overall_percent: float) -> None:
        self.progress.emit(stage_name, stage_percent, overall_percent)

    def _on_status(self, text: str) -> None:
        self.status.emit(text)

    def request_cancel(self) -> None:
        self.cancel_event.set()
