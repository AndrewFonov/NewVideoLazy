from __future__ import annotations

from pathlib import Path

import pytest

from video_lazy_editor.core.backend import EditorBackendService
from video_lazy_editor.models.entities import (
    ClipItem,
    EffectRegion,
    EffectType,
    ProjectTimeline,
    TrimRange,
)


@pytest.mark.parametrize(
    (
        "name",
        "clip_count",
        "trim_range",
        "effects",
        "remove_audio",
        "long_case",
    ),
    [
        ("trim_only", 1, TrimRange(0.5, 1.8), [], False, False),
        ("join_only", 2, None, [], False, False),
        ("remove_audio_only", 1, None, [], True, False),
        (
            "effects_only",
            1,
            None,
            [EffectRegion(0.2, 1.4, 20, 20, 80, 60, EffectType.BLUR)],
            False,
            False,
        ),
        ("join_trim", 2, TrimRange(0.4, 2.2), [], False, False),
        (
            "trim_effects",
            1,
            TrimRange(0.2, 2.0),
            [EffectRegion(0.5, 1.0, 10, 10, 60, 40, EffectType.PIXELATE)],
            False,
            False,
        ),
        (
            "join_trim_effects",
            2,
            TrimRange(0.3, 2.4),
            [EffectRegion(0.7, 1.5, 15, 15, 75, 55, EffectType.BLACK_BOX)],
            False,
            False,
        ),
        (
            "long_small_keep_effects",
            1,
            TrimRange(1.0, 4.0),
            [EffectRegion(0.4, 1.0, 20, 20, 100, 80, EffectType.BLUR)],
            False,
            True,
        ),
    ],
)
def test_pipeline_required_scenarios(
    name: str,
    clip_count: int,
    trim_range: TrimRange | None,
    effects: list[EffectRegion],
    remove_audio: bool,
    long_case: bool,
    tmp_path: Path,
    require_ffmpeg: None,
    make_test_video: callable,
) -> None:
    backend = EditorBackendService()

    duration = 16.0 if long_case else 3.0
    clips: list[ClipItem] = []
    for idx in range(clip_count):
        clip_path = make_test_video(f"{name}_{idx}.mp4", duration=duration, with_audio=True)
        metadata = backend.probe.probe(clip_path)
        clips.append(ClipItem(path=clip_path, metadata=metadata))

    project = ProjectTimeline(
        clips=clips,
        trim_range=trim_range,
        effects=effects,
        remove_audio=remove_audio,
    )

    output = tmp_path / f"{name}_out.mp4"
    plan = backend.build_plan(project, output)
    stage_types = [stage.stage_type.value for stage in plan.stages]

    expected: list[str] = []
    if clip_count > 1:
        expected.append("join")
    if trim_range:
        expected.append("trim")
    if effects:
        expected.append("effects")
    if remove_audio:
        expected.append("audio")
    expected.append("finalize")

    assert stage_types == expected

    if long_case:
        trim_stage = next(stage for stage in plan.stages if stage.stage_type.value == "trim")
        assert trim_stage.metadata["trim_first_for_effects"] is True

    out_path, stage_results = backend.run_plan(plan, project)
    assert out_path.exists()
    assert out_path.stat().st_size > 0

    meta = backend.probe.probe(out_path)
    assert meta.video_stream.width > 0
    assert meta.video_stream.height > 0

    if name == "join_only":
        join_result = next(result for result in stage_results if result.stage_name == "Join clips")
        assert join_result.used_fallback is False

    if name == "remove_audio_only":
        audio_result = next(
            result for result in stage_results if result.stage_name == "Remove audio"
        )
        assert audio_result.used_fallback is False


def test_join_multi_trim_with_effects_uses_combined_timeline(
    tmp_path: Path,
    require_ffmpeg: None,
    make_test_video: callable,
) -> None:
    backend = EditorBackendService()

    clip_a = make_test_video("combo_a.mp4", duration=3.0, with_audio=True)
    clip_b = make_test_video("combo_b.mp4", duration=3.0, with_audio=True)

    meta_a = backend.probe.probe(clip_a)
    meta_b = backend.probe.probe(clip_b)

    clips = [
        ClipItem(path=clip_a, metadata=meta_a),
        ClipItem(path=clip_b, metadata=meta_b),
    ]

    # First keep range is in clip A, second keep range is in clip B (global joined timeline).
    project = ProjectTimeline(
        clips=clips,
        trim_ranges=[TrimRange(0.2, 1.0), TrimRange(3.4, 4.2)],
        effects=[
            EffectRegion(
                0.0,
                1.6,
                24,
                24,
                120,
                80,
                EffectType.BLUR,
                strength=10,
                ref_width=meta_a.video_stream.width,
                ref_height=meta_a.video_stream.height,
            )
        ],
    )

    output = tmp_path / "join_multi_trim_effects.mp4"
    plan = backend.build_plan(project, output)
    assert [stage.stage_type.value for stage in plan.stages] == [
        "join",
        "trim",
        "effects",
        "finalize",
    ]

    out, _results = backend.run_plan(plan, project)
    result_meta = backend.probe.probe(out)

    assert out.exists()
    assert out.stat().st_size > 0
    # Concat/timestamp behavior can vary slightly by codec and GOP alignment.
    assert 1.0 <= result_meta.duration <= 3.5
