from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4


class EffectType(StrEnum):
    BLUR = "blur"
    PIXELATE = "pixelate"
    BLACK_BOX = "black_box"


class PipelineStageType(StrEnum):
    JOIN = "join"
    TRIM = "trim"
    EFFECTS = "effects"
    AUDIO = "audio"
    FINALIZE = "finalize"


@dataclass(slots=True)
class TrimRange:
    start: float
    end: float

    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass(slots=True)
class EffectRegion:
    start_time: float
    end_time: float
    x: int
    y: int
    width: int
    height: int
    effect_type: EffectType
    strength: int = 12
    ref_width: int | None = None
    ref_height: int | None = None

    def duration(self) -> float:
        return max(0.0, self.end_time - self.start_time)


@dataclass(slots=True)
class VideoStreamInfo:
    codec_name: str
    width: int
    height: int
    pix_fmt: str
    avg_frame_rate: str


@dataclass(slots=True)
class AudioStreamInfo:
    codec_name: str
    sample_rate: int
    channels: int


@dataclass(slots=True)
class VideoMetadata:
    path: Path
    duration: float
    has_audio: bool
    video_stream: VideoStreamInfo
    audio_stream: AudioStreamInfo | None = None


@dataclass(slots=True)
class ClipItem:
    path: Path
    trim_range: TrimRange | None = None
    clip_id: str = field(default_factory=lambda: str(uuid4()))
    metadata: VideoMetadata | None = None


@dataclass(slots=True)
class ProjectTimeline:
    clips: list[ClipItem] = field(default_factory=list)
    trim_range: TrimRange | None = None
    trim_ranges: list[TrimRange] = field(default_factory=list)
    effects: list[EffectRegion] = field(default_factory=list)
    remove_audio: bool = False


@dataclass(slots=True)
class PipelineStage:
    stage_type: PipelineStageType
    name: str
    expected_output: Path
    prefer_fast_path: bool
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExportPlan:
    stages: list[PipelineStage]
    input_files: list[Path]
    output_file: Path
    temp_dir: Path
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class StageResult:
    stage_name: str
    output_file: Path
    success: bool
    used_fallback: bool
    logs: str
    details: dict[str, Any] = field(default_factory=dict)
