from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass


class FFmpegRunError(RuntimeError):
    pass


@dataclass(slots=True)
class RunResult:
    command: list[str]
    return_code: int
    log: str


def _try_parse_progress(line: str) -> float | None:
    if not line.startswith("out_time_ms="):
        return None
    raw = line.split("=", 1)[1].strip()
    if not raw.isdigit():
        return None
    return float(raw) / 1_000_000.0


def run_ffmpeg(
    cmd: list[str],
    duration_hint: float | None = None,
    progress_cb: Callable[[float], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> RunResult:
    cmd_with_progress = [*cmd[:-1], "-progress", "pipe:1", "-nostats", cmd[-1]]

    proc = subprocess.Popen(
        cmd_with_progress,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    logs: list[str] = []

    assert proc.stdout is not None
    for line in proc.stdout:
        clean = line.rstrip()
        logs.append(clean)

        parsed = _try_parse_progress(clean)
        if parsed is not None and duration_hint and duration_hint > 0 and progress_cb:
            progress = max(0.0, min(100.0, parsed / duration_hint * 100.0))
            progress_cb(progress)

        if cancel_event and cancel_event.is_set():
            proc.terminate()
            proc.wait(timeout=5)
            raise FFmpegRunError("Operation cancelled")

    ret = proc.wait()
    log_text = "\n".join(logs)

    if ret != 0:
        raise FFmpegRunError(log_text)

    if progress_cb:
        progress_cb(100.0)

    return RunResult(command=cmd, return_code=ret, log=log_text)
