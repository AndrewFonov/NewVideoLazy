from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from video_lazy_editor.models.entities import TrimRange
from video_lazy_editor.ui.main_window import MainWindow


class DummyPlayer:
    def __init__(self) -> None:
        self.pause_calls = 0
        self.play_calls = 0
        self.sources: list[object] = []
        self.state = 0
        self.PlaybackState = SimpleNamespace(PlayingState=1, PausedState=0)

    def pause(self) -> None:
        self.pause_calls += 1
        self.state = self.PlaybackState.PausedState

    def play(self) -> None:
        self.play_calls += 1
        self.state = self.PlaybackState.PlayingState

    def setSource(self, source: object) -> None:  # noqa: N802
        self.sources.append(source)

    def playbackState(self) -> int:  # noqa: N802
        return self.state


def test_enforce_playback_ranges_resumes_when_skipping_cut() -> None:
    seek_calls: list[tuple[float, bool]] = []
    player = DummyPlayer()
    window = SimpleNamespace(
        player=player,
        _preview_keep_ranges=lambda: [TrimRange(0.0, 4.0), TrimRange(6.0, 8.0)],
        _seek_player=lambda position_s, resume_play=False: seek_calls.append(
            (position_s, resume_play)
        ),
    )

    result = MainWindow._enforce_playback_ranges(window, 4.5)

    assert result == pytest.approx(6.0)
    assert seek_calls == [(6.0, True)]
    assert player.pause_calls == 0


def test_set_active_preview_segment_pauses_before_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "video_lazy_editor.ui.main_window.QUrl",
        type("FakeUrl", (), {"fromLocalFile": staticmethod(lambda raw: raw)}),
    )

    player = DummyPlayer()
    window = SimpleNamespace(
        _preview_segments=[
            (Path("a.mp4"), 0.0, 5.0),
            (Path("b.mp4"), 5.0, 10.0),
        ],
        _active_preview_index=0,
        _pending_local_seek_ms=None,
        _resume_play_after_source_change=False,
        _internal_seek_target_ms=123,
        _internal_seek_watchdog=8,
        player=player,
    )

    MainWindow._set_active_preview_segment(window, index=1, local_s=1.25, resume_play=True)

    assert player.pause_calls == 1
    assert player.sources == [str(Path("b.mp4"))]
    assert window._pending_local_seek_ms == 1250
    assert window._resume_play_after_source_change is True
    assert window._internal_seek_target_ms is None
    assert window._internal_seek_watchdog == 0


def test_activate_preview_cache_replaces_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("video_lazy_editor.ui.main_window.MULTIMEDIA_AVAILABLE", True)

    active_calls: list[tuple[int, float, bool]] = []
    overlay_calls: list[bool] = []
    window = SimpleNamespace(
        _preview_cache_path=Path("cache.mp4"),
        _preview_segments=[
            (Path("a.mp4"), 0.0, 5.0),
            (Path("b.mp4"), 5.0, 10.0),
        ],
        total_duration=10.0,
        _active_preview_index=1,
        _pending_local_seek_ms=150,
        _resume_play_after_source_change=True,
        _internal_seek_target_ms=250,
        _internal_seek_watchdog=4,
        _current_global_position=lambda: 6.5,
        _set_active_preview_segment=lambda index, local_s, resume_play=False: active_calls.append(
            (index, local_s, resume_play)
        ),
        _extract_frame=lambda path, at_seconds: None,
        preview_canvas=SimpleNamespace(set_frame=lambda pixmap: None),
        _update_preview_overlays=lambda: overlay_calls.append(True),
    )

    MainWindow._activate_preview_cache(window)

    assert window._preview_segments == [(Path("cache.mp4"), 0.0, 10.0)]
    assert active_calls == [(0, 6.5, False)]
    assert window._active_preview_index == -1
    assert window._pending_local_seek_ms is None
    assert window._resume_play_after_source_change is False
    assert window._internal_seek_target_ms is None
    assert window._internal_seek_watchdog == 0
    assert overlay_calls == [True]


def test_preview_cache_ready_activates_when_not_playing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("video_lazy_editor.ui.main_window.MULTIMEDIA_AVAILABLE", True)

    cache_file = tmp_path / "preview_cache.mp4"
    cache_file.write_bytes(b"x")

    player = DummyPlayer()
    activations: list[bool] = []
    finished: list[int] = []
    window = SimpleNamespace(
        _preview_build_version=3,
        _preview_cache_path=None,
        player=player,
        _activate_preview_cache=lambda: activations.append(True),
        _on_preview_cache_finished=lambda version: finished.append(version),
    )

    MainWindow._on_preview_cache_ready(window, 3, str(cache_file))

    assert window._preview_cache_path == cache_file
    assert activations == [True]
    assert finished == [3]


def test_load_preview_assets_uses_idle_logo_when_queue_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("video_lazy_editor.ui.main_window.MULTIMEDIA_AVAILABLE", False)

    frames: list[object] = []
    overlays: list[list[tuple[int, int, int, int]]] = []
    placeholder = object()
    window = SimpleNamespace(
        _preview_segments=[],
        preview_canvas=SimpleNamespace(
            set_frame=lambda pixmap: frames.append(pixmap),
            set_overlay_regions=lambda regions: overlays.append(regions),
        ),
        _idle_preview_pixmap=lambda: placeholder,
    )

    MainWindow._load_preview_assets(window)

    assert frames == [placeholder]
    assert overlays == [[]]
