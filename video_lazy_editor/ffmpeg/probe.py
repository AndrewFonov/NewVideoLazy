from __future__ import annotations

import json
import subprocess
from pathlib import Path

from video_lazy_editor.models.entities import AudioStreamInfo, VideoMetadata, VideoStreamInfo


class FFprobeError(RuntimeError):
    pass


class FFprobeService:
    def __init__(self, ffprobe_bin: str = "ffprobe") -> None:
        self.ffprobe_bin = ffprobe_bin

    def probe(self, path: Path) -> VideoMetadata:
        cmd = [
            self.ffprobe_bin,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise FFprobeError(proc.stderr.strip() or proc.stdout.strip() or "ffprobe failed")

        payload = json.loads(proc.stdout)
        streams = payload.get("streams", [])
        if not streams:
            raise FFprobeError(f"No streams in media: {path}")

        video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        if not video_stream:
            raise FFprobeError(f"No video stream in media: {path}")

        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        duration = float(payload.get("format", {}).get("duration", 0.0) or 0.0)

        metadata = VideoMetadata(
            path=path,
            duration=duration,
            has_audio=audio_stream is not None,
            video_stream=VideoStreamInfo(
                codec_name=video_stream.get("codec_name", "unknown"),
                width=int(video_stream.get("width", 0) or 0),
                height=int(video_stream.get("height", 0) or 0),
                pix_fmt=video_stream.get("pix_fmt", "unknown"),
                avg_frame_rate=video_stream.get("avg_frame_rate", "0/0"),
            ),
            audio_stream=(
                AudioStreamInfo(
                    codec_name=audio_stream.get("codec_name", "unknown"),
                    sample_rate=int(audio_stream.get("sample_rate", 0) or 0),
                    channels=int(audio_stream.get("channels", 0) or 0),
                )
                if audio_stream
                else None
            ),
        )
        return metadata

    def are_join_compatible(self, items: list[VideoMetadata]) -> bool:
        if len(items) < 2:
            return True

        first = items[0]
        for item in items[1:]:
            if item.video_stream.codec_name != first.video_stream.codec_name:
                return False
            if item.video_stream.width != first.video_stream.width:
                return False
            if item.video_stream.height != first.video_stream.height:
                return False
            if item.video_stream.pix_fmt != first.video_stream.pix_fmt:
                return False
            if item.video_stream.avg_frame_rate != first.video_stream.avg_frame_rate:
                return False

            if first.has_audio != item.has_audio:
                return False
            if first.has_audio and first.audio_stream and item.audio_stream:
                if item.audio_stream.codec_name != first.audio_stream.codec_name:
                    return False
                if item.audio_stream.sample_rate != first.audio_stream.sample_rate:
                    return False
                if item.audio_stream.channels != first.audio_stream.channels:
                    return False

        return True
