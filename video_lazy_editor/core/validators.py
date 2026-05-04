from __future__ import annotations

from pathlib import Path

from video_lazy_editor.models.entities import EffectRegion, ProjectTimeline, TrimRange


class ValidationError(ValueError):
    pass


def validate_trim_range(trim_range: TrimRange) -> None:
    if trim_range.start < 0:
        raise ValidationError("Trim start must be >= 0")
    if trim_range.end <= trim_range.start:
        raise ValidationError("Trim end must be greater than start")


def validate_effect(region: EffectRegion, duration: float | None = None) -> None:
    if region.start_time < 0 or region.end_time <= region.start_time:
        raise ValidationError("Invalid effect time range")
    if min(region.width, region.height) <= 0:
        raise ValidationError("Effect region width and height must be positive")
    if min(region.x, region.y) < 0:
        raise ValidationError("Effect region x/y must be >= 0")
    if region.ref_width is not None and region.ref_width <= 0:
        raise ValidationError("Effect ref_width must be positive")
    if region.ref_height is not None and region.ref_height <= 0:
        raise ValidationError("Effect ref_height must be positive")
    if duration is not None and region.end_time > duration:
        raise ValidationError("Effect end time exceeds media duration")


def validate_project_timeline(project: ProjectTimeline) -> None:
    if not project.clips:
        raise ValidationError("Project has no input clips")

    for clip in project.clips:
        if not clip.path.exists():
            raise ValidationError(f"Input clip does not exist: {clip.path}")

    if project.trim_range:
        validate_trim_range(project.trim_range)

    for trim in project.trim_ranges:
        validate_trim_range(trim)


def validate_artifact(path: Path) -> None:
    if not path.exists():
        raise ValidationError(f"Artifact does not exist: {path}")
    if path.stat().st_size <= 0:
        raise ValidationError(f"Artifact is empty: {path}")
