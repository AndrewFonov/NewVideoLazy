from __future__ import annotations

from pathlib import Path

from video_lazy_editor.core.validators import validate_project_timeline
from video_lazy_editor.ffmpeg.probe import FFprobeService
from video_lazy_editor.models.entities import (
    ExportPlan,
    PipelineStage,
    PipelineStageType,
    ProjectTimeline,
)


class PipelinePlanner:
    """Builds deterministic stages: Join -> Trim -> Effects -> Audio -> Finalize."""

    def __init__(self, probe_service: FFprobeService, keep_ratio_threshold: float = 0.45) -> None:
        self.probe_service = probe_service
        self.keep_ratio_threshold = keep_ratio_threshold

    def build_plan(self, project: ProjectTimeline, output_file: Path, temp_dir: Path) -> ExportPlan:
        validate_project_timeline(project)
        temp_dir.mkdir(parents=True, exist_ok=True)

        staged_files: list[Path] = []
        stages: list[PipelineStage] = []
        input_files = [clip.path for clip in project.clips]

        clip_meta = [self.probe_service.probe(clip.path) for clip in project.clips]
        source_duration = sum(meta.duration for meta in clip_meta)
        join_compatible = self.probe_service.are_join_compatible(clip_meta)

        work_input_label = "joined" if len(input_files) > 1 else "input"

        if len(input_files) > 1:
            join_out = temp_dir / "01_join.mp4"
            staged_files.append(join_out)
            stages.append(
                PipelineStage(
                    stage_type=PipelineStageType.JOIN,
                    name="Join clips",
                    expected_output=join_out,
                    prefer_fast_path=True,
                    metadata={
                        "compatible": join_compatible,
                        "input_count": len(input_files),
                    },
                )
            )

        trim_ranges = list(project.trim_ranges)
        if not trim_ranges and project.trim_range:
            trim_ranges = [project.trim_range]

        output_timeline_duration = source_duration

        if trim_ranges:
            trim_duration = sum(item.duration() for item in trim_ranges)
            keep_ratio = trim_duration / source_duration if source_duration > 0 else 1.0
            output_timeline_duration = trim_duration
            trim_out = temp_dir / "02_trim.mp4"
            staged_files.append(trim_out)

            trim_metadata: dict[str, object] = {
                "keep_ratio": keep_ratio,
                "trim_first_for_effects": bool(
                    project.effects and keep_ratio <= self.keep_ratio_threshold
                ),
                "source": work_input_label,
            }
            if len(trim_ranges) == 1:
                trim_metadata["trim_range"] = {
                    "start": trim_ranges[0].start,
                    "end": trim_ranges[0].end,
                }
            else:
                trim_metadata["trim_ranges"] = [
                    {"start": item.start, "end": item.end} for item in trim_ranges
                ]

            stages.append(
                PipelineStage(
                    stage_type=PipelineStageType.TRIM,
                    name="Trim",
                    expected_output=trim_out,
                    prefer_fast_path=True,
                    metadata=trim_metadata,
                )
            )

        if project.effects:
            effects_duration = sum(x.duration() for x in project.effects)
            effects_ratio = (
                effects_duration / output_timeline_duration if output_timeline_duration > 0 else 1.0
            )
            expected_decode_saving = max(0.0, 1.0 - min(1.0, effects_ratio))
            effects_out = temp_dir / "03_effects.mp4"
            staged_files.append(effects_out)
            stages.append(
                PipelineStage(
                    stage_type=PipelineStageType.EFFECTS,
                    name="Apply effects",
                    expected_output=effects_out,
                    prefer_fast_path=False,
                    metadata={
                        "effects_ratio": effects_ratio,
                        "effect_count": len(project.effects),
                        "sparse_effects_mode": effects_ratio <= 0.45,
                        "expected_decode_saving": expected_decode_saving,
                    },
                )
            )

        if project.remove_audio:
            audio_out = temp_dir / "04_audio.mp4"
            staged_files.append(audio_out)
            stages.append(
                PipelineStage(
                    stage_type=PipelineStageType.AUDIO,
                    name="Remove audio",
                    expected_output=audio_out,
                    prefer_fast_path=True,
                    metadata={"strategy": "an+copy"},
                )
            )

        final_out = temp_dir / "99_finalize.mp4"
        staged_files.append(final_out)
        stages.append(
            PipelineStage(
                stage_type=PipelineStageType.FINALIZE,
                name="Finalize",
                expected_output=final_out,
                prefer_fast_path=True,
                metadata={"target": str(output_file)},
            )
        )

        return ExportPlan(
            stages=stages,
            input_files=input_files,
            output_file=output_file,
            temp_dir=temp_dir,
            metadata={
                "source_duration": source_duration,
                "join_compatible": join_compatible,
                "staged_files": [str(x) for x in staged_files],
            },
        )
