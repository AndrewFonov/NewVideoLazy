from __future__ import annotations

import os
import shutil
from pathlib import Path

from video_lazy_editor.core.paths import app_root, bundle_root


def _project_root() -> Path:
    return bundle_root()


def _search_roots() -> list[Path]:
    roots = [bundle_root(), app_root()]
    unique: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        resolved = root.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(root)
    return unique


def _candidate_bin_dirs() -> list[Path]:
    candidates: list[Path] = []
    env_path = os.environ.get("NEWVIDEOLAZY_FFMPEG_BIN")
    if env_path:
        candidates.append(Path(env_path))

    for root in _search_roots():
        ffmpeg_root = root / "ffmpeg"
        marker = ffmpeg_root / ".ffmpeg_bin_path.txt"
        if marker.exists():
            marker_path = marker.read_text(encoding="utf-8").strip()
            if marker_path:
                candidates.append(Path(marker_path))

        if ffmpeg_root.exists():
            candidates.extend(sorted(ffmpeg_root.glob("**/bin")))

    return candidates


def _resolve_from_candidates(exe_name: str) -> Path | None:
    for directory in _candidate_bin_dirs():
        target = directory / exe_name
        if target.exists():
            return target

    found = shutil.which(exe_name)
    return Path(found) if found else None


def resolve_ffmpeg_bin() -> str:
    bin_path = _resolve_from_candidates("ffmpeg.exe") or _resolve_from_candidates("ffmpeg")
    if not bin_path:
        raise FileNotFoundError(
            "FFmpeg executable was not found. "
            "Put it in project ffmpeg/**/bin or install system ffmpeg."
        )
    return str(bin_path)


def resolve_ffprobe_bin() -> str:
    bin_path = _resolve_from_candidates("ffprobe.exe") or _resolve_from_candidates("ffprobe")
    if not bin_path:
        raise FileNotFoundError(
            "FFprobe executable was not found. "
            "Put it in project ffmpeg/**/bin or install system ffprobe."
        )
    return str(bin_path)
