from __future__ import annotations

from pathlib import Path
from typing import Protocol

from video_lazy_editor.models.entities import ExportPlan, ProjectTimeline, StageResult


class BackendServiceProtocol(Protocol):
    def build_plan(self, project: ProjectTimeline, output_file: Path) -> ExportPlan: ...

    def run_plan(
        self,
        plan: ExportPlan,
        project: ProjectTimeline,
    ) -> tuple[Path, list[StageResult]]: ...
