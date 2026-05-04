# NewVideoLazy

NewVideoLazy is a fast, FFmpeg-first desktop video editor for Windows built with Python + PySide6.
It focuses on quick trim, join, audio remove, and timeline-based effect regions (blur, pixelate, black box) with an optimizer that minimizes unnecessary heavy processing.

## Features

- Open one or many clips
- Reorder/remove clip queue for join
- Timeline with zoom and trim range selection
- Effect regions by time and frame coordinates
- Effect types: `blur`, `pixelate`, `black_box`
- Remove audio track
- Asynchronous export with stage/progress/cancel/status
- Fast path and fallback path execution with transparent logging
- Artifact validation after each stage
- Bundled FFmpeg/FFprobe auto-detection from project `ffmpeg` folder

## Architecture

- `video_lazy_editor/ui`: PySide6 UI (timeline, frame markup, worker)
- `video_lazy_editor/core`: validation, logging, backend facade
- `video_lazy_editor/ffmpeg`: command builder, ffprobe analyzer, ffmpeg runner
- `video_lazy_editor/pipeline`: planner/orchestrator and executor
- `video_lazy_editor/models`: data contracts
- `tests`: unit, integration, and smoke tests

Deterministic stage order:

1. Join
2. Trim
3. Effects
4. Audio operations
5. Finalize

## Requirements

- Windows 10/11
- Python 3.11+
- Local bundled FFmpeg in project `ffmpeg` folder (preferred), or system FFmpeg in `PATH`

## Install

```powershell
python -m pip install --upgrade pip
python -m pip install -e .[dev]
```

## Run GUI

```powershell
python main.py
```

Legacy entrypoint still works:

```powershell
python video_editor_ui.py
```

## Lint / Format / Test

```powershell
ruff check .
black .
pytest
```

## Build Release (example)

```powershell
python -m pip install pyinstaller
pyinstaller --noconfirm --windowed --name NewVideoLazy video_editor_ui.py
```

## Notes on performance

- Planner computes keep ratio for trim and prioritizes trim before effects.
- Join uses concat demuxer + stream copy when compatible.
- If join fast path fails, fallback normalizes clips minimally, then concatenates.
- Remove audio uses `-an` with video stream copy where possible.
- Effects stage supports sparse segment mode: only affected time segments are processed with effects, then merged.
- Every stage validates output artifacts and probes streams.
- If sparse concat copy fails, pipeline transparently falls back to robust transcode concat with logged reason.

## Real-Video Functional Tests

`tests/integration/test_pipeline_real_videos.py` runs the full functional matrix on real videos from `відео Для тестів`:

- Trim only
- Join only
- Remove audio only
- Effects only
- Join + Trim
- Trim + Effects
- Join + Trim + Effects
- Long input + small kept segment + effects

During test run, each scenario prints elapsed execution time.
