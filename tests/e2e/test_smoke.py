from __future__ import annotations

from pathlib import Path

from video_lazy_editor.core.backend import EditorBackendService
from video_lazy_editor.models.entities import (
    ClipItem,
    EffectRegion,
    EffectType,
    ProjectTimeline,
    TrimRange,
)


def test_e2e_export_smoke(
    tmp_path: Path,
    require_ffmpeg: None,
    make_test_video: callable,
) -> None:
    backend = EditorBackendService()

    first = make_test_video("e2e_a.mp4", duration=3.5, with_audio=True)
    second = make_test_video("e2e_b.mp4", duration=3.5, with_audio=True)

    clips = [
        ClipItem(path=first, metadata=backend.probe.probe(first)),
        ClipItem(path=second, metadata=backend.probe.probe(second)),
    ]

    project = ProjectTimeline(
        clips=clips,
        trim_range=TrimRange(0.4, 4.8),
        effects=[EffectRegion(0.8, 2.0, 25, 25, 100, 80, EffectType.PIXELATE)],
        remove_audio=True,
    )

    output = tmp_path / "smoke_output.mp4"
    plan = backend.build_plan(project, output)
    out_path, _ = backend.run_plan(plan, project)

    assert out_path.exists()
    assert out_path.stat().st_size > 0

    metadata = backend.probe.probe(out_path)
    assert metadata.has_audio is False
    assert metadata.duration > 0.1
