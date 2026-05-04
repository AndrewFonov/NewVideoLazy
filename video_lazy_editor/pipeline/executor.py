from __future__ import annotations

import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from video_lazy_editor.core.validators import ValidationError, validate_artifact
from video_lazy_editor.ffmpeg.commands import (
    build_concat_copy_command,
    build_concat_transcode_command,
    build_effects_command,
    build_normalize_command,
    build_remove_audio_command,
    build_trim_command,
    create_concat_file,
)
from video_lazy_editor.ffmpeg.probe import FFprobeService
from video_lazy_editor.ffmpeg.runner import FFmpegRunError, run_ffmpeg
from video_lazy_editor.models.entities import (
    EffectRegion,
    EffectType,
    ExportPlan,
    PipelineStage,
    PipelineStageType,
    ProjectTimeline,
    StageResult,
    TrimRange,
)

LOGGER = logging.getLogger(__name__)


class PipelineExecutionError(RuntimeError):
    pass


class PipelineCancelledError(RuntimeError):
    pass


ProgressCallback = Callable[[str, float, float], None]
StatusCallback = Callable[[str], None]


class PipelineExecutor:
    def __init__(self, probe_service: FFprobeService, ffmpeg_bin: str = "ffmpeg") -> None:
        self.probe_service = probe_service
        self.ffmpeg_bin = ffmpeg_bin

    def execute(
        self,
        plan: ExportPlan,
        project: ProjectTimeline,
        progress_cb: ProgressCallback | None = None,
        status_cb: StatusCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[Path, list[StageResult]]:
        results: list[StageResult] = []
        stage_count = len(plan.stages)

        current_file = plan.input_files[0]
        current_inputs = list(plan.input_files)

        for index, stage in enumerate(plan.stages):
            self._ensure_not_cancelled(cancel_event)
            stage_name = f"{index + 1}/{stage_count} {stage.name}"

            if status_cb:
                status_cb(stage_name)

            def on_stage_progress(
                stage_percent: float,
                index_value: int = index,
                stage_value: PipelineStage = stage,
            ) -> None:
                overall = ((index_value + stage_percent / 100.0) / stage_count) * 100.0
                if progress_cb:
                    progress_cb(stage_value.name, stage_percent, overall)

            if stage.stage_type == PipelineStageType.FINALIZE:
                current_file = self._finalize(stage, current_file, plan.output_file)
                results.append(
                    StageResult(
                        stage_name=stage.name,
                        output_file=current_file,
                        success=True,
                        used_fallback=False,
                        logs="Finalized",
                    )
                )
                on_stage_progress(100.0)
                continue

            try:
                output, logs = self._run_stage_fast(
                    stage=stage,
                    current_file=current_file,
                    current_inputs=current_inputs,
                    project=project,
                    progress_cb=on_stage_progress,
                    cancel_event=cancel_event,
                )
                used_fallback = False
            except (FFmpegRunError, ValidationError) as exc:
                LOGGER.warning("Fast path failed for stage %s: %s", stage.name, exc)
                try:
                    output, logs = self._run_stage_fallback(
                        stage=stage,
                        current_file=current_file,
                        current_inputs=current_inputs,
                        project=project,
                        progress_cb=on_stage_progress,
                        cancel_event=cancel_event,
                        reason=str(exc),
                    )
                    used_fallback = True
                except (FFmpegRunError, ValidationError) as fallback_exc:
                    raise PipelineExecutionError(
                        f"Stage '{stage.name}' failed on fallback path: {fallback_exc}"
                    ) from fallback_exc

            self._validate_output(output)
            current_file = output
            current_inputs = [current_file]
            results.append(
                StageResult(
                    stage_name=stage.name,
                    output_file=output,
                    success=True,
                    used_fallback=used_fallback,
                    logs=logs,
                    details={"stage_type": stage.stage_type.value},
                )
            )

        return plan.output_file, results

    def _run_stage_fast(
        self,
        stage: PipelineStage,
        current_file: Path,
        current_inputs: list[Path],
        project: ProjectTimeline,
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
    ) -> tuple[Path, str]:
        if stage.stage_type == PipelineStageType.JOIN:
            return self._run_join_fast(
                stage,
                current_inputs,
                progress_cb,
                cancel_event,
                transcode=bool(project.effects),
            )

        if stage.stage_type == PipelineStageType.TRIM:
            trim_ranges = self._resolve_trim_ranges(stage=stage, project=project)
            if not trim_ranges:
                return current_file, "Trim skipped"

            joined_source = stage.metadata.get("source") == "joined"

            if len(trim_ranges) > 1:
                # Multi-trim with effects is timestamp-sensitive for enable='between(t,...)'.
                # Use transcode trims to keep timeline monotonic and effect timing stable.
                use_stream_copy = not bool(project.effects) and not joined_source
                return self._run_multi_trim(
                    stage=stage,
                    current_file=current_file,
                    trim_ranges=trim_ranges,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                    stream_copy=use_stream_copy,
                )

            trim_range = trim_ranges[0]
            cmd = build_trim_command(
                current_file,
                stage.expected_output,
                trim_range,
                stream_copy=(not joined_source and not bool(project.effects)),
                ffmpeg_bin=self.ffmpeg_bin,
            )
            result = run_ffmpeg(
                cmd,
                duration_hint=trim_range.duration(),
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            return stage.expected_output, result.log

        if stage.stage_type == PipelineStageType.EFFECTS:
            if not project.effects:
                return current_file, "Effects skipped"

            effective_regions = self._prepare_effects(project, current_file)
            if not effective_regions:
                return current_file, "Effects skipped after trim overlap"

            if stage.metadata.get("sparse_effects_mode", False):
                return self._run_sparse_effects(
                    stage=stage,
                    current_file=current_file,
                    regions=effective_regions,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                )

            return self._run_effects_chain(
                input_file=current_file,
                output_file=stage.expected_output,
                regions=effective_regions,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )

        if stage.stage_type == PipelineStageType.AUDIO:
            cmd = build_remove_audio_command(
                current_file,
                stage.expected_output,
                stream_copy=True,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            result = run_ffmpeg(cmd, progress_cb=progress_cb, cancel_event=cancel_event)
            return stage.expected_output, result.log

        raise PipelineExecutionError(f"Unsupported stage for fast path: {stage.stage_type}")

    def _run_stage_fallback(
        self,
        stage: PipelineStage,
        current_file: Path,
        current_inputs: list[Path],
        project: ProjectTimeline,
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
        reason: str,
    ) -> tuple[Path, str]:
        if stage.stage_type == PipelineStageType.JOIN:
            out, log = self._run_join_fallback(stage, current_inputs, progress_cb, cancel_event)
            return out, f"Fallback reason: {reason}\n{log}"

        if stage.stage_type == PipelineStageType.TRIM:
            trim_ranges = self._resolve_trim_ranges(stage=stage, project=project)
            if not trim_ranges:
                return current_file, "Trim skipped"

            if len(trim_ranges) > 1:
                out, log = self._run_multi_trim(
                    stage=stage,
                    current_file=current_file,
                    trim_ranges=trim_ranges,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                    stream_copy=False,
                )
                return out, f"Fallback reason: {reason}\n{log}"

            trim_range = trim_ranges[0]
            cmd = build_trim_command(
                current_file,
                stage.expected_output,
                trim_range,
                stream_copy=False,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            result = run_ffmpeg(
                cmd,
                duration_hint=trim_range.duration(),
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            return stage.expected_output, f"Fallback reason: {reason}\n{result.log}"

        if stage.stage_type == PipelineStageType.EFFECTS:
            effective_regions = self._prepare_effects(project, current_file)
            if not effective_regions:
                return current_file, "Effects skipped after trim overlap"

            out, log = self._run_effects_chain(
                input_file=current_file,
                output_file=stage.expected_output,
                regions=effective_regions,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            return out, f"Fallback reason: {reason}\n{log}"

        if stage.stage_type == PipelineStageType.AUDIO:
            cmd = build_remove_audio_command(
                current_file,
                stage.expected_output,
                stream_copy=False,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            result = run_ffmpeg(cmd, progress_cb=progress_cb, cancel_event=cancel_event)
            return stage.expected_output, f"Fallback reason: {reason}\n{result.log}"

        raise PipelineExecutionError(f"No fallback path for stage: {stage.stage_type}")

    def _run_effects_chain(
        self,
        input_file: Path,
        output_file: Path,
        regions: list[EffectRegion],
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
        temp_prefix: str = "effects_chain",
    ) -> tuple[Path, str]:
        if not regions:
            return input_file, "Effects skipped"

        logs: list[str] = []
        current = input_file
        total = max(1, len(regions))

        for idx, region in enumerate(regions):
            step_out = (
                output_file
                if idx == len(regions) - 1
                else output_file.parent / f"{temp_prefix}_{idx:03d}.mp4"
            )

            step_start = 100.0 * (idx / total)
            step_span = 100.0 / total

            def step_progress(
                value: float,
                start: float = step_start,
                span: float = step_span,
            ) -> None:
                if progress_cb:
                    progress_cb(start + span * (value / 100.0))

            cmd = build_effects_command(
                current,
                step_out,
                [region],
                ffmpeg_bin=self.ffmpeg_bin,
            )
            result = run_ffmpeg(
                cmd,
                duration_hint=max(0.01, region.duration()),
                progress_cb=step_progress,
                cancel_event=cancel_event,
            )
            logs.append(result.log)
            self._validate_output(step_out)
            current = step_out

        if progress_cb:
            progress_cb(100.0)
        return output_file, "\n".join(logs)

    def _resolve_trim_ranges(
        self,
        stage: PipelineStage,
        project: ProjectTimeline,
    ) -> list[TrimRange]:
        meta_ranges = stage.metadata.get("trim_ranges")
        if isinstance(meta_ranges, list) and meta_ranges:
            ranges: list[TrimRange] = []
            for item in meta_ranges:
                if not isinstance(item, dict):
                    continue
                if "start" not in item or "end" not in item:
                    continue
                ranges.append(TrimRange(float(item["start"]), float(item["end"])))
            if ranges:
                return ranges

        if project.trim_ranges:
            return list(project.trim_ranges)
        if project.trim_range:
            return [project.trim_range]
        return []

    def _run_multi_trim(
        self,
        stage: PipelineStage,
        current_file: Path,
        trim_ranges: list[TrimRange],
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
        stream_copy: bool,
    ) -> tuple[Path, str]:
        logs: list[str] = []
        segments: list[Path] = []
        total = max(1, len(trim_ranges))

        for idx, trim_range in enumerate(trim_ranges):
            seg_out = stage.expected_output.parent / f"trim_part_{idx:03d}.mp4"
            cmd = build_trim_command(
                current_file,
                seg_out,
                trim_range,
                stream_copy=stream_copy,
                ffmpeg_bin=self.ffmpeg_bin,
            )

            part_start = 90.0 * (idx / total)
            part_span = 90.0 / total

            def part_progress(
                value: float,
                start: float = part_start,
                span: float = part_span,
            ) -> None:
                if progress_cb:
                    progress_cb(start + span * (value / 100.0))

            result = run_ffmpeg(
                cmd,
                duration_hint=trim_range.duration(),
                progress_cb=part_progress,
                cancel_event=cancel_event,
            )
            logs.append(result.log)
            self._validate_output(seg_out)
            segments.append(seg_out)

        concat_file = stage.expected_output.parent / "trim_multi.ffconcat"
        create_concat_file(concat_file, segments)

        try:
            join_cmd = build_concat_copy_command(
                concat_file,
                stage.expected_output,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            join_result = run_ffmpeg(join_cmd, progress_cb=progress_cb, cancel_event=cancel_event)
        except FFmpegRunError:
            join_cmd = build_concat_transcode_command(
                concat_file,
                stage.expected_output,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            join_result = run_ffmpeg(join_cmd, progress_cb=progress_cb, cancel_event=cancel_event)

        logs.append(join_result.log)
        if progress_cb:
            progress_cb(100.0)
        return stage.expected_output, "\n".join(logs)

    def _run_join_fast(
        self,
        stage: PipelineStage,
        inputs: list[Path],
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
        transcode: bool = False,
    ) -> tuple[Path, str]:
        if not stage.metadata.get("compatible", False):
            raise FFmpegRunError("Input clips are not join-compatible")

        concat_file = stage.expected_output.parent / "join_fast.ffconcat"
        create_concat_file(concat_file, inputs)
        if transcode:
            cmd = build_concat_transcode_command(
                concat_file,
                stage.expected_output,
                ffmpeg_bin=self.ffmpeg_bin,
            )
        else:
            cmd = build_concat_copy_command(
                concat_file,
                stage.expected_output,
                ffmpeg_bin=self.ffmpeg_bin,
            )
        result = run_ffmpeg(cmd, progress_cb=progress_cb, cancel_event=cancel_event)
        return stage.expected_output, result.log

    def _run_join_fallback(
        self,
        stage: PipelineStage,
        inputs: list[Path],
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
    ) -> tuple[Path, str]:
        normalized: list[Path] = []
        logs: list[str] = []

        for idx, path in enumerate(inputs):
            norm_out = stage.expected_output.parent / f"join_norm_{idx:02d}.mp4"
            cmd = build_normalize_command(path, norm_out, ffmpeg_bin=self.ffmpeg_bin)
            result = run_ffmpeg(cmd, progress_cb=progress_cb, cancel_event=cancel_event)
            logs.append(result.log)
            self._validate_output(norm_out)
            normalized.append(norm_out)

        concat_file = stage.expected_output.parent / "join_fallback.ffconcat"
        create_concat_file(concat_file, normalized)
        join_cmd = build_concat_copy_command(
            concat_file,
            stage.expected_output,
            ffmpeg_bin=self.ffmpeg_bin,
        )
        join_result = run_ffmpeg(join_cmd, progress_cb=progress_cb, cancel_event=cancel_event)
        logs.append(join_result.log)
        return stage.expected_output, "\n".join(logs)

    def _prepare_effects(self, project: ProjectTimeline, current_file: Path) -> list[EffectRegion]:
        if not project.effects:
            return []

        media_info = self.probe_service.probe(current_file)
        current_duration = media_info.duration
        current_duration = max(current_duration, 0.01)
        expected_duration = self._project_output_duration(project, fallback=current_duration)
        effect_window_duration = max(current_duration, expected_duration)
        output_width = None
        output_height = None
        pix_fmt = None
        if hasattr(media_info, "video_stream") and media_info.video_stream is not None:
            output_width = getattr(media_info.video_stream, "width", None)
            output_height = getattr(media_info.video_stream, "height", None)
            pix_fmt = getattr(media_info.video_stream, "pix_fmt", None)

        if not project.trim_range:
            clipped = self._clip_effects(
                project.effects,
                offset=0.0,
                max_duration=effect_window_duration,
            )
            adapted = self._adapt_effect_geometry(clipped, output_width, output_height)
            return self._adapt_effect_strengths(adapted, pix_fmt)

        no_shift = self._clip_effects(
            project.effects,
            offset=0.0,
            max_duration=effect_window_duration,
        )
        shifted = self._clip_effects(
            project.effects,
            offset=project.trim_range.start,
            max_duration=effect_window_duration,
        )

        no_shift_covered = sum(x.duration() for x in no_shift)
        shifted_covered = sum(x.duration() for x in shifted)
        preferred = shifted if shifted_covered > no_shift_covered else no_shift
        adapted = self._adapt_effect_geometry(preferred, output_width, output_height)
        return self._adapt_effect_strengths(adapted, pix_fmt)

    @staticmethod
    def _project_output_duration(project: ProjectTimeline, fallback: float) -> float:
        if project.trim_ranges:
            total = sum(max(0.0, item.duration()) for item in project.trim_ranges)
            if total > 0.0:
                return total

        if project.trim_range:
            duration = max(0.0, project.trim_range.duration())
            if duration > 0.0:
                return duration

        clip_total = sum(
            clip.metadata.duration
            for clip in project.clips
            if clip.metadata is not None and clip.metadata.duration > 0.0
        )
        if clip_total > 0.0:
            return clip_total

        return max(0.01, fallback)

    @classmethod
    def _adapt_effect_strengths(
        cls,
        regions: list[EffectRegion],
        pix_fmt: str | None,
    ) -> list[EffectRegion]:
        adapted: list[EffectRegion] = []
        for region in regions:
            if region.effect_type != EffectType.BLUR:
                adapted.append(region)
                continue

            safe_strength = cls._max_safe_blur_strength(
                width=region.width,
                height=region.height,
                pix_fmt=pix_fmt,
            )
            adapted.append(replace(region, strength=min(region.strength, safe_strength)))

        return adapted

    @staticmethod
    def _max_safe_blur_strength(width: int, height: int, pix_fmt: str | None) -> int:
        safe_width = max(1, width)
        safe_height = max(1, height)
        h_sub, v_sub = PipelineExecutor._chroma_subsampling(pix_fmt)

        chroma_width = max(1, (safe_width + h_sub - 1) // h_sub)
        chroma_height = max(1, (safe_height + v_sub - 1) // v_sub)

        luma_limit = min(safe_width, safe_height) // 2
        chroma_limit = min(chroma_width, chroma_height) // 2
        return max(0, min(luma_limit, chroma_limit))

    @staticmethod
    def _chroma_subsampling(pix_fmt: str | None) -> tuple[int, int]:
        if not pix_fmt:
            return (2, 2)

        normalized = pix_fmt.lower()
        if "444" in normalized:
            return (1, 1)
        if "422" in normalized:
            return (2, 1)
        if "440" in normalized:
            return (1, 2)
        if "411" in normalized:
            return (4, 1)
        if "410" in normalized:
            return (4, 4)
        if "420" in normalized or normalized in {"nv12", "nv21", "p010le", "p016le"}:
            return (2, 2)
        if any(token in normalized for token in ("rgb", "bgr", "gbr", "gray", "mono")):
            return (1, 1)
        return (2, 2)

    @staticmethod
    def _adapt_effect_geometry(
        regions: list[EffectRegion],
        output_width: int | None,
        output_height: int | None,
    ) -> list[EffectRegion]:
        if not output_width or not output_height:
            return list(regions)

        adapted: list[EffectRegion] = []
        for region in regions:
            x = region.x
            y = region.y
            width = region.width
            height = region.height

            if (
                region.ref_width
                and region.ref_height
                and region.ref_width > 0
                and region.ref_height > 0
            ):
                x = int(round(region.x * output_width / region.ref_width))
                y = int(round(region.y * output_height / region.ref_height))
                width = int(round(region.width * output_width / region.ref_width))
                height = int(round(region.height * output_height / region.ref_height))

            x = max(0, min(output_width - 1, x))
            y = max(0, min(output_height - 1, y))
            width = max(1, min(output_width - x, width))
            height = max(1, min(output_height - y, height))

            adapted.append(replace(region, x=x, y=y, width=width, height=height))

        return adapted

    @staticmethod
    def _clip_effects(
        regions: list[EffectRegion],
        offset: float,
        max_duration: float,
    ) -> list[EffectRegion]:
        clipped: list[EffectRegion] = []
        tail_tolerance = 0.35
        for region in regions:
            start = max(0.0, region.start_time - offset)
            target_end = region.end_time - offset
            if max_duration - target_end <= tail_tolerance:
                end = max_duration
            else:
                end = min(max_duration, target_end)
            if end <= start:
                continue
            clipped.append(replace(region, start_time=start, end_time=end))
        return clipped

    def _run_sparse_effects(
        self,
        stage: PipelineStage,
        current_file: Path,
        regions: list[EffectRegion],
        progress_cb: Callable[[float], None] | None,
        cancel_event: threading.Event | None,
    ) -> tuple[Path, str]:
        duration = max(self.probe_service.probe(current_file).duration, 0.01)
        intervals = self._merge_intervals(
            [(x.start_time, x.end_time) for x in regions],
            total_duration=duration,
        )
        if not intervals:
            return current_file, "Effects skipped after interval merge"

        segments = self._build_segments(intervals, duration)
        logs: list[str] = []
        segment_outputs: list[Path] = []

        for idx, (seg_start, seg_end, has_effects) in enumerate(segments):
            seg_duration = seg_end - seg_start
            seg_trim = stage.expected_output.parent / f"sfx_{idx:03d}_trim.mp4"
            trim_range = TrimRange(seg_start, seg_end)
            stage_progress_start = 90.0 * (idx / len(segments))
            stage_progress_span = 90.0 / len(segments)

            def seg_progress(
                value: float, start: float = stage_progress_start, span: float = stage_progress_span
            ) -> None:
                if progress_cb:
                    progress_cb(start + span * (value / 100.0))

            trim_cmd = build_trim_command(
                current_file,
                seg_trim,
                trim_range,
                stream_copy=True,
                ffmpeg_bin=self.ffmpeg_bin,
            )

            try:
                trim_result = run_ffmpeg(
                    trim_cmd,
                    duration_hint=seg_duration,
                    progress_cb=seg_progress,
                    cancel_event=cancel_event,
                )
            except FFmpegRunError:
                trim_cmd = build_trim_command(
                    current_file,
                    seg_trim,
                    trim_range,
                    stream_copy=False,
                    ffmpeg_bin=self.ffmpeg_bin,
                )
                trim_result = run_ffmpeg(
                    trim_cmd,
                    duration_hint=seg_duration,
                    progress_cb=seg_progress,
                    cancel_event=cancel_event,
                )

            logs.append(trim_result.log)
            self._validate_output(seg_trim)

            if not has_effects:
                segment_outputs.append(seg_trim)
                continue

            seg_regions = self._clip_effects(regions, offset=seg_start, max_duration=seg_duration)
            if not seg_regions:
                segment_outputs.append(seg_trim)
                continue

            seg_effect_out = stage.expected_output.parent / f"sfx_{idx:03d}_effects.mp4"
            _seg_out, effect_log = self._run_effects_chain(
                input_file=seg_trim,
                output_file=seg_effect_out,
                regions=seg_regions,
                progress_cb=seg_progress,
                cancel_event=cancel_event,
                temp_prefix=f"sfx_{idx:03d}_chain",
            )
            logs.append(effect_log)
            self._validate_output(seg_effect_out)
            segment_outputs.append(seg_effect_out)

        concat_file = stage.expected_output.parent / "sparse_effects.ffconcat"
        create_concat_file(concat_file, segment_outputs)

        try:
            join_cmd = build_concat_copy_command(
                concat_file,
                stage.expected_output,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            join_result = run_ffmpeg(join_cmd, progress_cb=progress_cb, cancel_event=cancel_event)
        except FFmpegRunError as exc:
            LOGGER.warning("Sparse effects concat copy failed: %s", exc)
            join_cmd = build_concat_transcode_command(
                concat_file,
                stage.expected_output,
                ffmpeg_bin=self.ffmpeg_bin,
            )
            join_result = run_ffmpeg(join_cmd, progress_cb=progress_cb, cancel_event=cancel_event)

        logs.append(join_result.log)
        if progress_cb:
            progress_cb(100.0)
        return stage.expected_output, "\n".join(logs)

    @staticmethod
    def _merge_intervals(
        intervals: list[tuple[float, float]],
        total_duration: float,
    ) -> list[tuple[float, float]]:
        clipped = [
            (max(0.0, start), min(total_duration, end)) for start, end in intervals if end > start
        ]
        if not clipped:
            return []

        clipped.sort(key=lambda item: item[0])
        merged: list[tuple[float, float]] = []
        cur_start, cur_end = clipped[0]

        for start, end in clipped[1:]:
            if start <= cur_end:
                cur_end = max(cur_end, end)
            else:
                merged.append((cur_start, cur_end))
                cur_start, cur_end = start, end

        merged.append((cur_start, cur_end))
        return merged

    @staticmethod
    def _build_segments(
        affected: list[tuple[float, float]],
        total_duration: float,
        min_segment: float = 0.02,
    ) -> list[tuple[float, float, bool]]:
        segments: list[tuple[float, float, bool]] = []
        cursor = 0.0

        for start, end in affected:
            if start - cursor > min_segment:
                segments.append((cursor, start, False))
            if end - start > min_segment:
                segments.append((start, end, True))
            cursor = end

        if total_duration - cursor > min_segment:
            segments.append((cursor, total_duration, False))

        if not segments:
            return [(0.0, total_duration, True)]
        return segments

    def _finalize(self, stage: PipelineStage, current_file: Path, output_file: Path) -> Path:
        stage.expected_output.parent.mkdir(parents=True, exist_ok=True)
        if current_file.resolve() != stage.expected_output.resolve():
            shutil.copy2(current_file, stage.expected_output)
        validate_artifact(stage.expected_output)

        output_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stage.expected_output, output_file)
        validate_artifact(output_file)
        return output_file

    def _validate_output(self, output: Path) -> None:
        validate_artifact(output)
        _ = self.probe_service.probe(output)

    @staticmethod
    def _ensure_not_cancelled(cancel_event: threading.Event | None) -> None:
        if cancel_event and cancel_event.is_set():
            raise PipelineCancelledError("Export was cancelled")
