from __future__ import annotations

from pathlib import Path

import pytest

from video_lazy_editor.core.validators import (
    ValidationError,
    validate_artifact,
    validate_effect,
    validate_project_timeline,
    validate_trim_range,
)
from video_lazy_editor.models.entities import (
    ClipItem,
    EffectRegion,
    EffectType,
    ProjectTimeline,
    TrimRange,
)


def test_validate_trim_range_ok() -> None:
    validate_trim_range(TrimRange(1.0, 2.5))


@pytest.mark.parametrize(
    ("start", "end"),
    [(-1.0, 1.0), (2.0, 1.5), (1.0, 1.0)],
)
def test_validate_trim_range_error(start: float, end: float) -> None:
    with pytest.raises(ValidationError):
        validate_trim_range(TrimRange(start, end))


def test_validate_effect_ok() -> None:
    region = EffectRegion(0.5, 1.2, 10, 10, 50, 50, EffectType.BLUR)
    validate_effect(region, duration=5.0)


def test_validate_effect_error() -> None:
    with pytest.raises(ValidationError):
        validate_effect(EffectRegion(0.7, 0.6, 0, 0, 10, 10, EffectType.BLACK_BOX), duration=5.0)


def test_validate_project_timeline(tmp_path: Path) -> None:
    media = tmp_path / "a.mp4"
    media.write_bytes(b"x")
    project = ProjectTimeline(clips=[ClipItem(path=media)])
    validate_project_timeline(project)


def test_validate_project_timeline_missing_file(tmp_path: Path) -> None:
    project = ProjectTimeline(clips=[ClipItem(path=tmp_path / "missing.mp4")])
    with pytest.raises(ValidationError):
        validate_project_timeline(project)


def test_validate_artifact(tmp_path: Path) -> None:
    missing = tmp_path / "missing.mp4"
    with pytest.raises(ValidationError):
        validate_artifact(missing)

    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(ValidationError):
        validate_artifact(empty)

    good = tmp_path / "good.mp4"
    good.write_bytes(b"x")
    validate_artifact(good)
