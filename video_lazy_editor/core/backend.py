from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from video_lazy_editor.ffmpeg.binaries import resolve_ffmpeg_bin, resolve_ffprobe_bin
from video_lazy_editor.ffmpeg.probe import FFprobeService
from video_lazy_editor.models.entities import ExportPlan, ProjectTimeline, StageResult
from video_lazy_editor.pipeline.executor import PipelineExecutor
from video_lazy_editor.pipeline.planner import PipelinePlanner

ProgressCallback = Callable[[str, float, float], None]
StatusCallback = Callable[[str], None]


class EditorBackendService:
    def __init__(
        self,
        ffmpeg_bin: str | None = None,
        ffprobe_bin: str | None = None,
    ) -> None:
        self.ffmpeg_bin = ffmpeg_bin or resolve_ffmpeg_bin()
        self.ffprobe_bin = ffprobe_bin or resolve_ffprobe_bin()

        self.probe = FFprobeService(ffprobe_bin=self.ffprobe_bin)
        self.planner = PipelinePlanner(probe_service=self.probe)
        self.executor = PipelineExecutor(probe_service=self.probe, ffmpeg_bin=self.ffmpeg_bin)

    def build_plan(self, project: ProjectTimeline, output_file: Path) -> ExportPlan:
        temp_dir = output_file.parent / ".newvideolazy_tmp"
        return self.planner.build_plan(project=project, output_file=output_file, temp_dir=temp_dir)

    def run_plan(
        self,
        plan: ExportPlan,
        project: ProjectTimeline,
        progress_cb: ProgressCallback | None = None,
        status_cb: StatusCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[Path, list[StageResult]]:
        return self.executor.execute(
            plan=plan,
            project=project,
            progress_cb=progress_cb,
            status_cb=status_cb,
            cancel_event=cancel_event,
        )
