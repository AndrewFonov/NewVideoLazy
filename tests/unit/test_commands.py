from __future__ import annotations

from pathlib import Path

from video_lazy_editor.ffmpeg.commands import (
    build_concat_copy_command,
    build_effects_command,
    build_remove_audio_command,
    build_trim_command,
    create_concat_file,
)
from video_lazy_editor.models.entities import EffectRegion, EffectType, TrimRange


def test_trim_command_stream_copy() -> None:
    cmd = build_trim_command(Path("in.mp4"), Path("out.mp4"), TrimRange(1.0, 2.0), stream_copy=True)
    assert "-c" in cmd
    assert "copy" in cmd


def test_concat_command() -> None:
    cmd = build_concat_copy_command(Path("files.ffconcat"), Path("out.mp4"))
    assert cmd[:4] == ["ffmpeg", "-y", "-f", "concat"]


def test_remove_audio_command() -> None:
    cmd = build_remove_audio_command(Path("in.mp4"), Path("out.mp4"), stream_copy=True)
    assert "-an" in cmd
    assert "copy" in cmd


def test_effects_command_contains_filter() -> None:
    reg = EffectRegion(0.2, 1.0, 10, 20, 100, 80, EffectType.PIXELATE, strength=8)
    cmd = build_effects_command(Path("a.mp4"), Path("b.mp4"), [reg])
    assert "-filter_complex" in cmd
    payload = cmd[cmd.index("-filter_complex") + 1]
    assert "overlay" in payload
    assert "between(t,0.200,1.000)" in payload


def test_concat_file_escaping(tmp_path: Path) -> None:
    out = tmp_path / "list.ffconcat"
    paths = [Path("C:/tmp/with space.mp4"), Path("C:/tmp/o'hara.mp4")]
    create_concat_file(out, paths)
    content = out.read_text(encoding="utf-8")
    assert "ffconcat version 1.0" in content
    assert "with space.mp4" in content
    assert "o'\\''hara.mp4" in content
