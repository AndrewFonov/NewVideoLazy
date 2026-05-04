from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

from video_lazy_editor.core.logging_config import configure_logging
from video_lazy_editor.core.paths import app_root, bundle_root, resource_path
from video_lazy_editor.core.service import BackendServiceProtocol


def test_configure_logging_smoke(tmp_path) -> None:
    configure_logging(log_dir=tmp_path, level=logging.INFO)
    assert (tmp_path / "newvideolazy.log").exists()


def test_backend_service_protocol_is_importable() -> None:
    assert BackendServiceProtocol is not None


def test_paths_use_repo_root_when_not_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    root = Path(__file__).resolve().parents[2]

    assert app_root() == root
    assert bundle_root() == root
    assert resource_path("icon.ico") == root / "icon.ico"


def test_paths_use_frozen_bundle_and_executable_dirs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    exe_dir = tmp_path / "dist" / "NewVideoLazy"
    exe_dir.mkdir(parents=True)
    internal_dir = exe_dir / "_internal"
    internal_dir.mkdir(parents=True)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal_dir), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "NewVideoLazy.exe"), raising=False)

    assert app_root() == exe_dir
    assert bundle_root() == internal_dir
    assert resource_path("logoMontaZhora.png") == internal_dir / "logoMontaZhora.png"
