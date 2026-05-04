from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from video_lazy_editor.ffmpeg.binaries import resolve_ffmpeg_bin, resolve_ffprobe_bin


def ffmpeg_exists() -> bool:
    try:
        _ = resolve_ffmpeg_bin()
        _ = resolve_ffprobe_bin()
        return True
    except FileNotFoundError:
        return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@pytest.fixture(scope="session")
def ffmpeg_bin() -> str:
    return resolve_ffmpeg_bin()


@pytest.fixture(scope="session")
def ffprobe_bin() -> str:
    return resolve_ffprobe_bin()


@pytest.fixture(scope="session")
def require_ffmpeg() -> None:
    if not ffmpeg_exists():
        pytest.skip("ffmpeg/ffprobe are required for integration tests")


@pytest.fixture
def run_cmd() -> callable:
    def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{proc.stderr}\n{proc.stdout}")
        return proc

    return _run


@pytest.fixture
def make_test_video(tmp_path: Path, run_cmd: callable, ffmpeg_bin: str) -> callable:
    def _make(
        name: str,
        duration: float,
        size: str = "320x240",
        fps: int = 30,
        with_audio: bool = True,
    ) -> Path:
        output = tmp_path / name
        cmd = [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={size}:rate={fps}",
        ]
        if with_audio:
            cmd.extend(["-f", "lavfi", "-i", "sine=frequency=800:sample_rate=48000"])
        cmd.extend(["-t", f"{duration:.3f}"])

        if with_audio:
            cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])
        else:
            cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])

        cmd.append(str(output))
        run_cmd(cmd)
        return output

    return _make


@pytest.fixture(scope="session")
def real_video_files() -> list[Path]:
    root = Path(__file__).resolve().parents[1]
    source_dir = root / "відео Для тестів"
    if not source_dir.exists():
        pytest.skip("Folder with real videos is missing: 'відео Для тестів'")

    files = sorted(source_dir.glob("*.mp4"))
    if len(files) < 2:
        pytest.skip("Need at least two real video files in 'відео Для тестів'")
    return files
