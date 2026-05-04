from __future__ import annotations

from pathlib import Path

from video_lazy_editor.models.entities import (
    AudioStreamInfo,
    ClipItem,
    EffectRegion,
    EffectType,
    ProjectTimeline,
    TrimRange,
    VideoMetadata,
    VideoStreamInfo,
)
from video_lazy_editor.pipeline.planner import PipelinePlanner


class FakeProbe:
    def __init__(self, duration: float = 10.0, compatible: bool = True) -> None:
        self.duration = duration
        self.compatible = compatible

    def probe(self, path: Path) -> VideoMetadata:
        return VideoMetadata(
            path=path,
            duration=self.duration,
            has_audio=True,
            video_stream=VideoStreamInfo("h264", 320, 240, "yuv420p", "30/1"),
            audio_stream=AudioStreamInfo("aac", 48000, 2),
        )

    def are_join_compatible(self, items: list[VideoMetadata]) -> bool:
        return self.compatible


def test_planner_stage_order(tmp_path: Path) -> None:
    probe = FakeProbe(duration=60.0)
    planner = PipelinePlanner(probe_service=probe)

    p = ProjectTimeline(
        clips=[ClipItem(path=tmp_path / "a.mp4"), ClipItem(path=tmp_path / "b.mp4")],
        trim_range=TrimRange(1.0, 4.0),
        effects=[EffectRegion(0.2, 0.8, 10, 10, 50, 50, EffectType.BLUR)],
        remove_audio=True,
    )

    for clip in p.clips:
        clip.path.write_bytes(b"x")

    plan = planner.build_plan(p, tmp_path / "out.mp4", tmp_path / "tmp")
    assert [s.stage_type.value for s in plan.stages] == [
        "join",
        "trim",
        "effects",
        "audio",
        "finalize",
    ]


def test_planner_keep_ratio_heuristic(tmp_path: Path) -> None:
    probe = FakeProbe(duration=3600.0)
    planner = PipelinePlanner(probe_service=probe, keep_ratio_threshold=0.15)

    clip = tmp_path / "long.mp4"
    clip.write_bytes(b"x")

    p = ProjectTimeline(
        clips=[ClipItem(path=clip)],
        trim_range=TrimRange(10.0, 190.0),
        effects=[EffectRegion(0.0, 10.0, 0, 0, 20, 20, EffectType.BLACK_BOX)],
    )

    plan = planner.build_plan(p, tmp_path / "out.mp4", tmp_path / "tmp")
    trim_stage = next(s for s in plan.stages if s.stage_type.value == "trim")
    assert trim_stage.metadata["trim_first_for_effects"] is True


def test_planner_join_compatibility_metadata(tmp_path: Path) -> None:
    probe = FakeProbe(duration=10.0, compatible=False)
    planner = PipelinePlanner(probe_service=probe)

    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    p = ProjectTimeline(clips=[ClipItem(path=a), ClipItem(path=b)])

    plan = planner.build_plan(p, tmp_path / "o.mp4", tmp_path / "t")
    join_stage = next(s for s in plan.stages if s.stage_type.value == "join")
    assert join_stage.metadata["compatible"] is False


def test_planner_effects_ratio_uses_trimmed_timeline_duration(tmp_path: Path) -> None:
    probe = FakeProbe(duration=100.0)
    planner = PipelinePlanner(probe_service=probe)

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")

    project = ProjectTimeline(
        clips=[ClipItem(path=clip)],
        trim_range=TrimRange(10.0, 20.0),
        effects=[EffectRegion(0.0, 10.0, 0, 0, 20, 20, EffectType.BLUR)],
    )

    plan = planner.build_plan(project, tmp_path / "out.mp4", tmp_path / "tmp")
    effects_stage = next(s for s in plan.stages if s.stage_type.value == "effects")

    assert effects_stage.metadata["effects_ratio"] == 1.0
    assert effects_stage.metadata["sparse_effects_mode"] is False
