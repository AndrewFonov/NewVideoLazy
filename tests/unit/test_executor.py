from __future__ import annotations

import threading
from pathlib import Path

import pytest

from video_lazy_editor.ffmpeg.runner import FFmpegRunError, RunResult
from video_lazy_editor.models.entities import (
    AudioStreamInfo,
    ClipItem,
    EffectRegion,
    EffectType,
    ExportPlan,
    PipelineStage,
    PipelineStageType,
    ProjectTimeline,
    TrimRange,
    VideoMetadata,
    VideoStreamInfo,
)
from video_lazy_editor.pipeline.executor import (
    PipelineCancelledError,
    PipelineExecutionError,
    PipelineExecutor,
)


class DummyProbe:
    def probe(self, path: Path) -> dict[str, str]:
        return {"ok": str(path)}


def _make_plan(tmp_path: Path, stages: list[PipelineStage]) -> ExportPlan:
    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"x")
    return ExportPlan(
        stages=stages,
        input_files=[input_file],
        output_file=tmp_path / "output.mp4",
        temp_dir=tmp_path / "tmp",
    )


def test_execute_uses_fallback_when_fast_path_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())

    trim_stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim.mp4",
        prefer_fast_path=True,
    )
    finalize_stage = PipelineStage(
        stage_type=PipelineStageType.FINALIZE,
        name="Finalize",
        expected_output=tmp_path / "final.mp4",
        prefer_fast_path=True,
    )
    plan = _make_plan(tmp_path, [trim_stage, finalize_stage])
    project = ProjectTimeline(
        clips=[ClipItem(path=plan.input_files[0])],
        trim_range=TrimRange(0.1, 0.9),
    )

    def fake_fast(*args, **kwargs):
        raise FFmpegRunError("fast failed")

    def fake_fallback(*args, **kwargs):
        out = trim_stage.expected_output
        out.write_bytes(b"trim")
        return out, "fallback ok"

    def fake_finalize(stage: PipelineStage, current_file: Path, output_file: Path) -> Path:
        output_file.write_bytes(current_file.read_bytes())
        return output_file

    monkeypatch.setattr(executor, "_run_stage_fast", fake_fast)
    monkeypatch.setattr(executor, "_run_stage_fallback", fake_fallback)
    monkeypatch.setattr(executor, "_finalize", fake_finalize)
    monkeypatch.setattr(executor, "_validate_output", lambda output: None)

    out, results = executor.execute(plan, project)
    assert out.exists()
    assert results[0].used_fallback is True


def test_execute_raises_when_fallback_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())

    stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim.mp4",
        prefer_fast_path=True,
    )
    finalize_stage = PipelineStage(
        stage_type=PipelineStageType.FINALIZE,
        name="Finalize",
        expected_output=tmp_path / "final.mp4",
        prefer_fast_path=True,
    )
    plan = _make_plan(tmp_path, [stage, finalize_stage])
    project = ProjectTimeline(
        clips=[ClipItem(path=plan.input_files[0])],
        trim_range=TrimRange(0.2, 0.7),
    )

    monkeypatch.setattr(
        executor,
        "_run_stage_fast",
        lambda *a, **k: (_ for _ in ()).throw(FFmpegRunError("x")),
    )
    monkeypatch.setattr(
        executor,
        "_run_stage_fallback",
        lambda *a, **k: (_ for _ in ()).throw(FFmpegRunError("y")),
    )

    with pytest.raises(PipelineExecutionError):
        executor.execute(plan, project)


def test_run_stage_fast_skip_branches(tmp_path: Path) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    trim_stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim.mp4",
        prefer_fast_path=True,
    )
    out, log = executor._run_stage_fast(
        trim_stage,
        current_file=source,
        current_inputs=[source],
        project=ProjectTimeline(clips=[ClipItem(path=source)], trim_range=None),
        progress_cb=None,
        cancel_event=None,
    )
    assert out == source
    assert log == "Trim skipped"

    effects_stage = PipelineStage(
        stage_type=PipelineStageType.EFFECTS,
        name="Effects",
        expected_output=tmp_path / "fx.mp4",
        prefer_fast_path=False,
    )
    out, log = executor._run_stage_fast(
        effects_stage,
        current_file=source,
        current_inputs=[source],
        project=ProjectTimeline(clips=[ClipItem(path=source)], effects=[]),
        progress_cb=None,
        cancel_event=None,
    )
    assert out == source
    assert log == "Effects skipped"


def test_run_stage_fast_unsupported_raises(tmp_path: Path) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    stage = PipelineStage(
        stage_type=PipelineStageType.FINALIZE,
        name="Finalize",
        expected_output=tmp_path / "final.mp4",
        prefer_fast_path=True,
    )

    with pytest.raises(PipelineExecutionError):
        executor._run_stage_fast(
            stage,
            current_file=source,
            current_inputs=[source],
            project=ProjectTimeline(clips=[ClipItem(path=source)]),
            progress_cb=None,
            cancel_event=None,
        )


def test_run_stage_fallback_unsupported_raises(tmp_path: Path) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    stage = PipelineStage(
        stage_type=PipelineStageType.FINALIZE,
        name="Finalize",
        expected_output=tmp_path / "fx.mp4",
        prefer_fast_path=False,
    )

    with pytest.raises(PipelineExecutionError):
        executor._run_stage_fallback(
            stage,
            current_file=source,
            current_inputs=[source],
            project=ProjectTimeline(clips=[ClipItem(path=source)]),
            progress_cb=None,
            cancel_event=None,
            reason="boom",
        )


def test_join_fast_incompatible_raises(tmp_path: Path) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    stage = PipelineStage(
        stage_type=PipelineStageType.JOIN,
        name="Join",
        expected_output=tmp_path / "join.mp4",
        prefer_fast_path=True,
        metadata={"compatible": False},
    )

    with pytest.raises(FFmpegRunError):
        executor._run_join_fast(stage, [tmp_path / "a.mp4"], progress_cb=None, cancel_event=None)


def test_join_fallback_runs_normalize_and_concat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())

    stage = PipelineStage(
        stage_type=PipelineStageType.JOIN,
        name="Join",
        expected_output=tmp_path / "join.mp4",
        prefer_fast_path=True,
    )

    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    a.write_bytes(b"a")
    b.write_bytes(b"b")

    def fake_run(cmd: list[str], **kwargs):
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"out")
        return RunResult(command=cmd, return_code=0, log="ok")

    monkeypatch.setattr("video_lazy_editor.pipeline.executor.run_ffmpeg", fake_run)
    monkeypatch.setattr(executor, "_validate_output", lambda out: None)

    output, logs = executor._run_join_fallback(stage, [a, b], progress_cb=None, cancel_event=None)
    assert output.exists()
    assert "ok" in logs


def test_run_join_fast_transcodes_when_effects_follow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    stage = PipelineStage(
        stage_type=PipelineStageType.JOIN,
        name="Join",
        expected_output=tmp_path / "join.mp4",
        prefer_fast_path=True,
        metadata={"compatible": True},
    )
    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    a.write_bytes(b"a")
    b.write_bytes(b"b")

    seen_commands: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs):
        seen_commands.append(cmd)
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"out")
        return RunResult(command=cmd, return_code=0, log="ok")

    monkeypatch.setattr("video_lazy_editor.pipeline.executor.run_ffmpeg", fake_run)

    output, logs = executor._run_join_fast(
        stage,
        [a, b],
        progress_cb=None,
        cancel_event=None,
        transcode=True,
    )

    assert output.exists()
    assert "ok" in logs
    assert seen_commands
    assert "libx264" in seen_commands[0]
    assert "copy" not in seen_commands[0]


def test_finalize_and_cancel_guard(tmp_path: Path) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())

    current = tmp_path / "c.mp4"
    current.write_bytes(b"video")
    stage = PipelineStage(
        stage_type=PipelineStageType.FINALIZE,
        name="Finalize",
        expected_output=tmp_path / "final_work.mp4",
        prefer_fast_path=True,
    )
    output = tmp_path / "final.mp4"

    out = executor._finalize(stage, current, output)
    assert out.exists()
    assert out.read_bytes() == b"video"

    event = threading.Event()
    event.set()
    with pytest.raises(PipelineCancelledError):
        executor._ensure_not_cancelled(event)


def test_execute_reports_status_callback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())

    trim_stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim.mp4",
        prefer_fast_path=True,
    )
    finalize_stage = PipelineStage(
        stage_type=PipelineStageType.FINALIZE,
        name="Finalize",
        expected_output=tmp_path / "final.mp4",
        prefer_fast_path=True,
    )
    plan = _make_plan(tmp_path, [trim_stage, finalize_stage])
    project = ProjectTimeline(
        clips=[ClipItem(path=plan.input_files[0])],
        trim_range=TrimRange(0.1, 0.8),
    )

    def fake_fast(*args, **kwargs):
        out = trim_stage.expected_output
        out.write_bytes(b"trim")
        return out, "ok"

    def fake_finalize(stage: PipelineStage, current_file: Path, output_file: Path) -> Path:
        output_file.write_bytes(current_file.read_bytes())
        return output_file

    statuses: list[str] = []
    monkeypatch.setattr(executor, "_run_stage_fast", fake_fast)
    monkeypatch.setattr(executor, "_validate_output", lambda output: None)
    monkeypatch.setattr(executor, "_finalize", fake_finalize)

    _out, _results = executor.execute(plan, project, status_cb=statuses.append)
    assert statuses[0].startswith("1/2")
    assert statuses[1].startswith("2/2")


def test_resolve_trim_ranges_prefers_stage_metadata(tmp_path: Path) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim.mp4",
        prefer_fast_path=True,
        metadata={
            "trim_ranges": [
                {"start": 0.1, "end": 0.4},
                {"start": 0.6, "end": 0.9},
            ]
        },
    )
    project = ProjectTimeline(
        clips=[ClipItem(path=source)],
        trim_range=TrimRange(0.0, 0.2),
        trim_ranges=[TrimRange(0.0, 0.2)],
    )

    ranges = executor._resolve_trim_ranges(stage=stage, project=project)
    assert len(ranges) == 2
    assert ranges[0].start == pytest.approx(0.1)
    assert ranges[1].end == pytest.approx(0.9)


def test_run_multi_trim_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim_out.mp4",
        prefer_fast_path=True,
    )

    def fake_run(cmd: list[str], **kwargs):
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"part")
        return RunResult(command=cmd, return_code=0, log="ok")

    monkeypatch.setattr("video_lazy_editor.pipeline.executor.run_ffmpeg", fake_run)
    monkeypatch.setattr(executor, "_validate_output", lambda out: None)

    out, log = executor._run_multi_trim(
        stage=stage,
        current_file=source,
        trim_ranges=[TrimRange(0.0, 0.4), TrimRange(0.6, 1.0)],
        progress_cb=None,
        cancel_event=None,
        stream_copy=True,
    )

    assert out.exists()
    assert "ok" in log


def test_run_multi_trim_concat_copy_fallbacks_to_transcode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim_out.mp4",
        prefer_fast_path=True,
    )

    def fake_run(cmd: list[str], **kwargs):
        cmd_text = " ".join(cmd)
        if "trim_multi.ffconcat" in cmd_text and "-c copy" in cmd_text:
            raise FFmpegRunError("copy concat failed")
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"part")
        return RunResult(command=cmd, return_code=0, log="ok")

    monkeypatch.setattr("video_lazy_editor.pipeline.executor.run_ffmpeg", fake_run)
    monkeypatch.setattr(executor, "_validate_output", lambda out: None)

    out, log = executor._run_multi_trim(
        stage=stage,
        current_file=source,
        trim_ranges=[TrimRange(0.0, 0.5), TrimRange(0.7, 1.0)],
        progress_cb=None,
        cancel_event=None,
        stream_copy=False,
    )

    assert out.exists()
    assert "ok" in log


def test_trim_stage_uses_transcode_for_multi_trim_with_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    stage = PipelineStage(
        stage_type=PipelineStageType.TRIM,
        name="Trim",
        expected_output=tmp_path / "trim.mp4",
        prefer_fast_path=True,
        metadata={
            "trim_ranges": [
                {"start": 0.0, "end": 0.5},
                {"start": 0.7, "end": 1.0},
            ]
        },
    )
    project = ProjectTimeline(
        clips=[ClipItem(path=source)],
        trim_ranges=[TrimRange(0.0, 0.5), TrimRange(0.7, 1.0)],
        effects=[EffectRegion(0.0, 0.7, 10, 10, 20, 20, EffectType.BLUR)],
    )

    seen_stream_copy: list[bool] = []

    def fake_multi_trim(**kwargs):
        seen_stream_copy.append(bool(kwargs["stream_copy"]))
        out = stage.expected_output
        out.write_bytes(b"x")
        return out, "ok"

    monkeypatch.setattr(executor, "_run_multi_trim", fake_multi_trim)

    out, log = executor._run_stage_fast(
        stage=stage,
        current_file=source,
        current_inputs=[source],
        project=project,
        progress_cb=None,
        cancel_event=None,
    )

    assert out == stage.expected_output
    assert log == "ok"
    assert seen_stream_copy == [False]


def test_run_effects_chain_applies_every_region(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = PipelineExecutor(probe_service=DummyProbe())
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")
    output = tmp_path / "effects.mp4"

    regions = [
        EffectRegion(0.0, 1.0, 10, 10, 40, 40, EffectType.BLUR, strength=8),
        EffectRegion(0.0, 1.0, 60, 20, 30, 30, EffectType.BLACK_BOX, strength=12),
    ]

    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs):
        calls.append(cmd)
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"out")
        return RunResult(command=cmd, return_code=0, log="ok")

    monkeypatch.setattr("video_lazy_editor.pipeline.executor.run_ffmpeg", fake_run)
    monkeypatch.setattr(executor, "_validate_output", lambda out: None)

    out, log = executor._run_effects_chain(
        input_file=source,
        output_file=output,
        regions=regions,
        progress_cb=None,
        cancel_event=None,
    )

    assert out == output
    assert output.exists()
    assert "ok" in log
    assert len(calls) == 2

    payload_1 = calls[0][calls[0].index("-filter_complex") + 1]
    payload_2 = calls[1][calls[1].index("-filter_complex") + 1]
    assert "boxblur" in payload_1
    assert "drawbox" in payload_2


def test_clip_effects_snaps_tail_to_media_end() -> None:
    region = EffectRegion(
        start_time=0.0,
        end_time=9.85,
        x=10,
        y=10,
        width=40,
        height=40,
        effect_type=EffectType.BLUR,
        strength=10,
    )

    clipped = PipelineExecutor._clip_effects([region], offset=0.0, max_duration=10.0)
    assert len(clipped) == 1
    assert clipped[0].end_time == pytest.approx(10.0)


def test_prepare_effects_uses_project_timeline_duration_when_probe_is_shorter(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    project_meta = VideoMetadata(
        path=source,
        duration=10.0,
        has_audio=True,
        video_stream=VideoStreamInfo("h264", 320, 240, "yuv420p", "30/1"),
        audio_stream=AudioStreamInfo("aac", 48000, 2),
    )

    class DriftProbe:
        def probe(self, path: Path) -> VideoMetadata:
            return VideoMetadata(
                path=path,
                duration=9.6,
                has_audio=True,
                video_stream=VideoStreamInfo("h264", 320, 240, "yuv420p", "30/1"),
                audio_stream=AudioStreamInfo("aac", 48000, 2),
            )

    executor = PipelineExecutor(probe_service=DriftProbe())
    project = ProjectTimeline(
        clips=[ClipItem(path=source, metadata=project_meta)],
        effects=[EffectRegion(0.0, 10.0, 10, 10, 40, 40, EffectType.BLUR, strength=10)],
    )

    prepared = executor._prepare_effects(project, source)

    assert len(prepared) == 1
    assert prepared[0].end_time == pytest.approx(10.0)


def test_prepare_effects_softens_blur_to_safe_strength_for_small_yuv420_box(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")

    class SmallBoxProbe:
        def probe(self, path: Path) -> VideoMetadata:
            return VideoMetadata(
                path=path,
                duration=5.0,
                has_audio=True,
                video_stream=VideoStreamInfo("h264", 1280, 720, "yuv420p", "30/1"),
                audio_stream=AudioStreamInfo("aac", 48000, 2),
            )

    executor = PipelineExecutor(probe_service=SmallBoxProbe())
    project = ProjectTimeline(
        clips=[
            ClipItem(
                path=source,
                metadata=VideoMetadata(
                    path=source,
                    duration=5.0,
                    has_audio=True,
                    video_stream=VideoStreamInfo("h264", 1280, 720, "yuv420p", "30/1"),
                    audio_stream=AudioStreamInfo("aac", 48000, 2),
                ),
            )
        ],
        effects=[EffectRegion(0.0, 5.0, 10, 10, 46, 46, EffectType.BLUR, strength=12)],
    )

    prepared = executor._prepare_effects(project, source)

    assert len(prepared) == 1
    assert prepared[0].strength == 11
