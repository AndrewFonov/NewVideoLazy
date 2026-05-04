from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "NewVideoLazy"
ROOT = Path(__file__).resolve().parent
ENTRYPOINT = ROOT / "main.py"
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build" / "pyinstaller"
SPEC_DIR = ROOT


def _add_data_separator() -> str:
    return ";" if os.name == "nt" else ":"


def _format_add_data(source: Path, target: str) -> str:
    return f"{source}{_add_data_separator()}{target}"


def _resource_entries() -> list[tuple[Path, str]]:
    entries: list[tuple[Path, str]] = []

    logo = ROOT / "logoMontaZhora.png"
    if logo.exists():
        entries.append((logo, "."))

    icon = ROOT / "icon.ico"
    if icon.exists():
        entries.append((icon, "."))

    ffmpeg_dir = ROOT / "ffmpeg"
    if ffmpeg_dir.exists():
        entries.append((ffmpeg_dir, "ffmpeg"))

    return entries


def _pyinstaller_command(windowed: bool) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        APP_NAME,
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(SPEC_DIR),
        "--hidden-import",
        "PySide6.QtMultimedia",
    ]

    if windowed:
        cmd.append("--noconsole")
    else:
        cmd.append("--console")

    icon = ROOT / "icon.ico"
    if icon.exists():
        cmd.extend(["--icon", str(icon)])

    for source, target in _resource_entries():
        cmd.extend(["--add-data", _format_add_data(source, target)])

    cmd.append(str(ENTRYPOINT))
    return cmd


def _ensure_pyinstaller() -> bool:
    proc = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _run(command: list[str]) -> int:
    print()
    print("Executing:")
    print(" ".join(f'"{part}"' if " " in part else part for part in command))
    print()
    proc = subprocess.run(command, check=False)
    return proc.returncode


def install_pyinstaller() -> None:
    code = _run([sys.executable, "-m", "pip", "install", "pyinstaller"])
    if code == 0:
        print("PyInstaller installed.")
    else:
        print(f"PyInstaller install failed with code {code}.")


def clean_build_artifacts() -> None:
    targets = [DIST_DIR, BUILD_DIR, ROOT / f"{APP_NAME}.spec"]
    for target in targets:
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            print(f"Removed directory: {target}")
        elif target.exists():
            target.unlink()
            print(f"Removed file: {target}")


def build_release(windowed: bool) -> None:
    if not ENTRYPOINT.exists():
        print(f"Entrypoint not found: {ENTRYPOINT}")
        return

    if not _ensure_pyinstaller():
        print("PyInstaller is not installed. Choose menu item 3 first.")
        return

    code = _run(_pyinstaller_command(windowed=windowed))
    if code != 0:
        print(f"Build failed with code {code}.")
        return

    exe_path = DIST_DIR / APP_NAME / f"{APP_NAME}.exe"
    print()
    print("Build complete.")
    print(f"Output folder: {DIST_DIR / APP_NAME}")
    print(f"Executable: {exe_path}")


def print_menu() -> None:
    print()
    print("=== NewVideoLazy Build Menu ===")
    print("1. Build release (onedir + no console)")
    print("2. Build debug   (onedir + console)")
    print("3. Install/upgrade PyInstaller")
    print("4. Clean build artifacts")
    print("5. Show build command")
    print("0. Exit")


def show_build_command() -> None:
    command = _pyinstaller_command(windowed=True)
    print()
    print("Release build command:")
    print(" ".join(f'"{part}"' if " " in part else part for part in command))


def main() -> int:
    while True:
        print_menu()
        choice = input("Select an option: ").strip()

        if choice == "1":
            build_release(windowed=True)
        elif choice == "2":
            build_release(windowed=False)
        elif choice == "3":
            install_pyinstaller()
        elif choice == "4":
            clean_build_artifacts()
        elif choice == "5":
            show_build_command()
        elif choice == "0":
            return 0
        else:
            print("Unknown option.")


if __name__ == "__main__":
    raise SystemExit(main())
