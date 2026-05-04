from __future__ import annotations

import time
from itertools import product
from pathlib import Path

from video_lazy_editor.core.backend import EditorBackendService
from video_lazy_editor.models.entities import (
    ClipItem,
    EffectRegion,
    EffectType,
    ProjectTimeline,
    TrimRange,
)


def _safe_trim(total_duration: float) -> TrimRange:
    start = min(0.6, total_duration * 0.15)
    end = min(total_duration - 0.05, start + min(3.0, total_duration * 0.45))
    if end <= start + 0.05:
        end = min(total_duration, start + 0.2)
    return TrimRange(start=max(0.0, start), end=max(start + 0.05, end))


def _safe_effect(duration: float, width: int, height: int) -> EffectRegion:
    start = min(0.4, duration * 0.1)
    end = min(duration, start + min(1.2, duration * 0.35))
    if end <= start + 0.02:
        end = min(duration, start + 0.1)

    w = max(16, min(180, width // 2))
    h = max(16, min(140, height // 2))
    x = max(0, (width - w) // 4)
    y = max(0, (height - h) // 4)

    return EffectRegion(
        start_time=start,
        end_time=end,
        x=x,
        y=y,
        width=w,
        height=h,
        effect_type=EffectType.BLUR,
        strength=10,
    )


def _build_clips(service: EditorBackendService, files: list[Path]) -> list[ClipItem]:
    clips: list[ClipItem] = []
    for path in files:
        metadata = service.probe.probe(path)
        clips.append(ClipItem(path=path, metadata=metadata))
    return clips


def _safe_multi_trim(total_duration: float) -> list[TrimRange]:
    if total_duration <= 0.2:
        return [TrimRange(0.0, max(0.1, total_duration))]

    start_a = min(0.4, total_duration * 0.08)
    end_a = min(total_duration - 0.08, start_a + min(1.0, total_duration * 0.2))
    if end_a <= start_a + 0.05:
        end_a = min(total_duration, start_a + 0.2)

    start_b = max(end_a + 0.35, total_duration * 0.55)
    start_b = min(total_duration - 0.08, start_b)
    end_b = min(total_duration - 0.02, start_b + min(1.0, total_duration * 0.2))

    ranges = [TrimRange(max(0.0, start_a), max(start_a + 0.05, end_a))]
    if end_b > start_b + 0.05:
        ranges.append(TrimRange(start_b, end_b))
    return ranges


def _build_effects_for_mode(
    mode: str,
    duration: float,
    width: int,
    height: int,
    variant: int,
) -> list[EffectRegion]:
    if mode == "none":
        return []

    types = [EffectType.BLUR, EffectType.PIXELATE, EffectType.BLACK_BOX]
    safe_duration = max(0.12, duration)

    def region_at(
        start: float,
        end: float,
        x_ratio: float,
        y_ratio: float,
        w_ratio: float,
        h_ratio: float,
        effect_type: EffectType,
        strength: int,
    ) -> EffectRegion:
        w = max(16, min(width - 1, int(width * w_ratio)))
        h = max(16, min(height - 1, int(height * h_ratio)))
        x = max(0, min(width - w, int(width * x_ratio)))
        y = max(0, min(height - h, int(height * y_ratio)))
        return EffectRegion(
            start_time=max(0.0, start),
            end_time=max(start + 0.05, min(safe_duration, end)),
            x=x,
            y=y,
            width=w,
            height=h,
            effect_type=effect_type,
            strength=strength,
            ref_width=width,
            ref_height=height,
        )

    if mode == "single":
        t = types[variant % len(types)]
        return [
            region_at(
                start=min(0.25, safe_duration * 0.1),
                end=min(safe_duration, max(0.4, safe_duration * 0.85)),
                x_ratio=0.2,
                y_ratio=0.2,
                w_ratio=0.35,
                h_ratio=0.35,
                effect_type=t,
                strength=10 + (variant % 6),
            )
        ]

    # "multi": draw three zones with all supported effect types.
    cut = max(0.12, safe_duration / 3)
    return [
        region_at(
            start=0.0,
            end=min(safe_duration, cut * 1.2),
            x_ratio=0.08,
            y_ratio=0.1,
            w_ratio=0.28,
            h_ratio=0.28,
            effect_type=EffectType.BLUR,
            strength=11,
        ),
        region_at(
            start=min(safe_duration * 0.25, cut * 0.7),
            end=min(safe_duration, safe_duration * 0.75),
            x_ratio=0.46,
            y_ratio=0.12,
            w_ratio=0.28,
            h_ratio=0.32,
            effect_type=EffectType.PIXELATE,
            strength=12,
        ),
        region_at(
            start=min(safe_duration * 0.5, cut * 1.6),
            end=safe_duration,
            x_ratio=0.26,
            y_ratio=0.5,
            w_ratio=0.34,
            h_ratio=0.3,
            effect_type=EffectType.BLACK_BOX,
            strength=12,
        ),
    ]


def _expected_stage_order(project: ProjectTimeline) -> list[str]:
    order: list[str] = []
    if len(project.clips) > 1:
        order.append("join")
    if project.trim_range:
        order.append("trim")
    if project.effects:
        order.append("effects")
    if project.remove_audio:
        order.append("audio")
    order.append("finalize")
    return order


def test_real_videos_full_functional_matrix_with_timings(
    tmp_path: Path,
    require_ffmpeg: None,
    ffmpeg_bin: str,
    ffprobe_bin: str,
    real_video_files: list[Path],
) -> None:
    backend = EditorBackendService(ffmpeg_bin=ffmpeg_bin, ffprobe_bin=ffprobe_bin)

    first_two = real_video_files[:2]
    base_clips = _build_clips(backend, first_two)
    single_duration = base_clips[0].metadata.duration if base_clips[0].metadata else 2.0
    total_duration = sum(x.metadata.duration for x in base_clips if x.metadata)

    stream = base_clips[0].metadata.video_stream if base_clips[0].metadata else None
    width = stream.width if stream else 320
    height = stream.height if stream else 240

    scenarios: list[tuple[str, ProjectTimeline]] = []
    scenarios.append(
        (
            "trim_only_real",
            ProjectTimeline(
                clips=[base_clips[0]],
                trim_range=_safe_trim(single_duration),
            ),
        )
    )
    scenarios.append(("join_only_real", ProjectTimeline(clips=list(base_clips))))
    scenarios.append(
        (
            "remove_audio_only_real",
            ProjectTimeline(
                clips=[base_clips[0]],
                remove_audio=True,
            ),
        )
    )
    scenarios.append(
        (
            "effects_only_real",
            ProjectTimeline(
                clips=[base_clips[0]],
                effects=[_safe_effect(single_duration, width, height)],
            ),
        )
    )
    scenarios.append(
        (
            "join_trim_real",
            ProjectTimeline(
                clips=list(base_clips),
                trim_range=_safe_trim(total_duration),
            ),
        )
    )
    scenarios.append(
        (
            "trim_effects_real",
            ProjectTimeline(
                clips=[base_clips[0]],
                trim_range=_safe_trim(single_duration),
                effects=[_safe_effect(single_duration, width, height)],
            ),
        )
    )
    scenarios.append(
        (
            "join_trim_effects_real",
            ProjectTimeline(
                clips=list(base_clips),
                trim_range=_safe_trim(total_duration),
                effects=[_safe_effect(total_duration, width, height)],
            ),
        )
    )

    long_project = ProjectTimeline(
        clips=[base_clips[0], base_clips[0], base_clips[0], base_clips[0]],
    )
    long_output = tmp_path / "long_built.mp4"
    long_plan = backend.build_plan(long_project, long_output)
    long_joined, _ = backend.run_plan(long_plan, long_project)
    long_clip = ClipItem(path=long_joined, metadata=backend.probe.probe(long_joined))
    long_keep = (
        min(3.0, max(1.0, long_clip.metadata.duration * 0.18)) if long_clip.metadata else 2.0
    )
    scenarios.append(
        (
            "long_small_keep_effects_real",
            ProjectTimeline(
                clips=[long_clip],
                trim_range=TrimRange(0.5, 0.5 + long_keep),
                effects=[_safe_effect(long_keep, width, height)],
            ),
        )
    )

    timing_report: list[tuple[str, float]] = []

    for idx, (name, project) in enumerate(scenarios):
        output = tmp_path / f"real_{idx:02d}_{name}.mp4"
        started = time.perf_counter()
        plan = backend.build_plan(project, output)

        stage_types = [stage.stage_type.value for stage in plan.stages]
        assert stage_types == _expected_stage_order(project)

        if name == "long_small_keep_effects_real":
            effects_stage = next(
                stage for stage in plan.stages if stage.stage_type.value == "effects"
            )
            assert effects_stage.metadata["sparse_effects_mode"] is True

        out, stage_results = backend.run_plan(plan, project)
        elapsed = time.perf_counter() - started
        timing_report.append((name, elapsed))

        assert out.exists()
        assert out.stat().st_size > 0

        result_meta = backend.probe.probe(out)
        assert result_meta.video_stream.width > 0
        assert result_meta.video_stream.height > 0

        if name == "join_only_real":
            join_stage = next(s for s in plan.stages if s.stage_type.value == "join")
            if join_stage.metadata.get("compatible", False):
                join_result = next(r for r in stage_results if r.stage_name == "Join clips")
                assert join_result.used_fallback is False

        if name == "remove_audio_only_real":
            audio_result = next(r for r in stage_results if r.stage_name == "Remove audio")
            assert audio_result.used_fallback is False

    print("\n[real-video-benchmark]")
    for scenario_name, elapsed in timing_report:
        print(f"{scenario_name}: {elapsed:.2f}s")


def test_real_video_full_duration_effect_after_trim(
    tmp_path: Path,
    require_ffmpeg: None,
    ffmpeg_bin: str,
    ffprobe_bin: str,
    real_video_files: list[Path],
) -> None:
    backend = EditorBackendService(ffmpeg_bin=ffmpeg_bin, ffprobe_bin=ffprobe_bin)

    clip_path = real_video_files[0]
    metadata = backend.probe.probe(clip_path)
    clip = ClipItem(path=clip_path, metadata=metadata)

    trim = _safe_trim(metadata.duration)

    effect = EffectRegion(
        start_time=0.0,
        end_time=trim.duration(),
        x=max(0, metadata.video_stream.width // 6),
        y=max(0, metadata.video_stream.height // 6),
        width=max(16, metadata.video_stream.width // 3),
        height=max(16, metadata.video_stream.height // 3),
        effect_type=EffectType.PIXELATE,
        strength=9,
    )

    project = ProjectTimeline(
        clips=[clip],
        trim_range=trim,
        effects=[effect],
        remove_audio=False,
    )

    output = tmp_path / "real_full_duration_effect_after_trim.mp4"
    plan = backend.build_plan(project, output)
    stage_types = [stage.stage_type.value for stage in plan.stages]
    assert stage_types == ["trim", "effects", "finalize"]

    out_path, _ = backend.run_plan(plan, project)
    out_meta = backend.probe.probe(out_path)

    assert out_path.exists()
    assert out_path.stat().st_size > 0
    assert out_meta.duration > 0.05
    assert out_meta.video_stream.width > 0
    assert out_meta.video_stream.height > 0


def test_real_videos_exhaustive_feature_matrix(
    tmp_path: Path,
    require_ffmpeg: None,
    ffmpeg_bin: str,
    ffprobe_bin: str,
    real_video_files: list[Path],
) -> None:
    backend = EditorBackendService(ffmpeg_bin=ffmpeg_bin, ffprobe_bin=ffprobe_bin)

    files = real_video_files[:2]
    clips = _build_clips(backend, files)
    single_clip = clips[0]
    joined_clips = [clips[0], clips[1]]

    single_duration = single_clip.metadata.duration if single_clip.metadata else 2.0
    joined_duration = sum(x.metadata.duration for x in joined_clips if x.metadata)

    stream = single_clip.metadata.video_stream if single_clip.metadata else None
    width = stream.width if stream else 320
    height = stream.height if stream else 240

    trim_modes = ("none", "single", "multi")
    effect_modes = ("none", "single", "multi")
    clip_modes = ("single", "join")
    audio_modes = (False, True)

    scenario_index = 0

    for clip_mode, trim_mode, effect_mode, remove_audio in product(
        clip_modes,
        trim_modes,
        effect_modes,
        audio_modes,
    ):
        active_clips = [single_clip] if clip_mode == "single" else list(joined_clips)
        source_duration = single_duration if clip_mode == "single" else joined_duration

        trim_range: TrimRange | None = None
        trim_ranges: list[TrimRange] = []
        if trim_mode == "single":
            trim_range = _safe_trim(source_duration)
        elif trim_mode == "multi":
            trim_ranges = _safe_multi_trim(source_duration)

        kept_duration = source_duration
        if trim_ranges:
            kept_duration = sum(x.duration() for x in trim_ranges)
        elif trim_range is not None:
            kept_duration = trim_range.duration()

        effects = _build_effects_for_mode(
            mode=effect_mode,
            duration=kept_duration,
            width=width,
            height=height,
            variant=scenario_index,
        )

        project = ProjectTimeline(
            clips=active_clips,
            trim_range=trim_range,
            trim_ranges=trim_ranges,
            effects=effects,
            remove_audio=remove_audio,
        )

        expected_stages: list[str] = []
        if len(active_clips) > 1:
            expected_stages.append("join")
        if trim_range is not None or trim_ranges:
            expected_stages.append("trim")
        if effects:
            expected_stages.append("effects")
        if remove_audio:
            expected_stages.append("audio")
        expected_stages.append("finalize")

        output = tmp_path / (
            f"real_exhaustive_{scenario_index:02d}_{clip_mode}_{trim_mode}_{effect_mode}"
            f"_audio_{int(remove_audio)}.mp4"
        )
        scenario_index += 1

        plan = backend.build_plan(project, output)
        assert [stage.stage_type.value for stage in plan.stages] == expected_stages

        out, stage_results = backend.run_plan(plan, project)
        assert all(result.success for result in stage_results)

        assert out.exists()
        assert out.stat().st_size > 0
        out_meta = backend.probe.probe(out)
        assert out_meta.duration > 0.05
        assert out_meta.video_stream.width > 0
        assert out_meta.video_stream.height > 0

        # ffprobe duration on compressed + concatenated content can drift,
        # but trimmed outputs should still be shorter than full-source duration.
        if trim_mode != "none" and source_duration > 0.2:
            assert out_meta.duration < source_duration

        if remove_audio:
            assert out_meta.has_audio is False
