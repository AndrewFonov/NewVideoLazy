from __future__ import annotations

from pathlib import Path

from video_lazy_editor.models.entities import EffectRegion, EffectType, TrimRange


def build_trim_command(
    input_file: Path,
    output_file: Path,
    trim_range: TrimRange,
    stream_copy: bool,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-ss",
        f"{trim_range.start:.3f}",
        "-to",
        f"{trim_range.end:.3f}",
        "-i",
        str(input_file),
    ]
    if stream_copy:
        cmd.extend(["-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero"])
    else:
        cmd.extend(
            [
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
            ]
        )
    cmd.append(str(output_file))
    return cmd


def build_concat_copy_command(
    concat_file: Path,
    output_file: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    return [
        ffmpeg_bin,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-c",
        "copy",
        str(output_file),
    ]


def build_normalize_command(
    input_file: Path,
    output_file: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    return [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_file),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-vf",
        "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black,fps=30",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(output_file),
    ]


def build_remove_audio_command(
    input_file: Path,
    output_file: Path,
    stream_copy: bool,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    cmd = [ffmpeg_bin, "-y", "-i", str(input_file)]
    if stream_copy:
        cmd.extend(["-c:v", "copy", "-an"])
    else:
        cmd.extend(["-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18"])
    cmd.append(str(output_file))
    return cmd


def _effect_graph(regions: list[EffectRegion]) -> tuple[str, str]:
    lines: list[str] = []
    current = "[0:v]"

    for idx, reg in enumerate(regions):
        src = f"v{idx}"
        dst = f"v{idx + 1}"
        start = f"{reg.start_time:.3f}"
        end = f"{reg.end_time:.3f}"
        x = reg.x
        y = reg.y
        w = reg.width
        h = reg.height

        if idx == 0:
            lines.append(f"{current}null[{src}]")

        if reg.effect_type == EffectType.BLACK_BOX:
            lines.append(
                f"[{src}]drawbox=x={x}:y={y}:w={w}:h={h}:color=black@1:t=fill:enable='between(t,{start},{end})'[{dst}]"
            )
        elif reg.effect_type == EffectType.BLUR:
            blur = max(3, reg.strength)
            crop_label = f"b{idx}"
            lines.append(f"[{src}]crop={w}:{h}:{x}:{y},boxblur={blur}:{blur}[{crop_label}]")
            lines.append(
                f"[{src}][{crop_label}]overlay={x}:{y}:enable='between(t,{start},{end})'[{dst}]"
            )
        else:
            pix_factor = max(4, reg.strength)
            crop_label = f"p{idx}"
            lines.append(
                f"[{src}]crop={w}:{h}:{x}:{y},scale=iw/{pix_factor}:ih/{pix_factor}:flags=neighbor,scale={w}:{h}:flags=neighbor[{crop_label}]"
            )
            lines.append(
                f"[{src}][{crop_label}]overlay={x}:{y}:enable='between(t,{start},{end})'[{dst}]"
            )

    return ";".join(lines), f"[v{len(regions)}]"


def build_effects_command(
    input_file: Path,
    output_file: Path,
    regions: list[EffectRegion],
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    filter_graph, output_label = _effect_graph(regions)
    return [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_file),
        "-filter_complex",
        filter_graph,
        "-map",
        output_label,
        "-map",
        "0:a?",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-c:a",
        "copy",
        str(output_file),
    ]


def build_concat_transcode_command(
    concat_file: Path,
    output_file: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    return [
        ffmpeg_bin,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(output_file),
    ]


def create_concat_file(list_file: Path, items: list[Path]) -> None:
    def esc(path: Path) -> str:
        raw = str(path).replace("\\", "/")
        return raw.replace("'", "'\\''")

    lines = ["ffconcat version 1.0"]
    lines.extend(f"file '{esc(p)}'" for p in items)
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
