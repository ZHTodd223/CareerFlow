"""设置存储路径：默认 .runtime/settings.json，可用 CAREERFLOW_SETTINGS_FILE 指向隔离文件。"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def settings_file_path() -> Path:
    """解析持久化设置路径；相对路径按项目根目录解析，不依赖当前工作目录。"""
    override = os.environ.get("CAREERFLOW_SETTINGS_FILE", "").strip()
    path = Path(override).expanduser() if override else ROOT / ".runtime" / "settings.json"
    if not path.is_absolute():
        path = ROOT / path
    return path


def display_path(path: Path | str) -> str:
    """状态展示用：项目内路径显示为相对项目根目录的形式。"""
    candidate = Path(path).expanduser()
    try:
        relative = candidate.resolve().relative_to(ROOT)
        return relative.as_posix()
    except (OSError, ValueError):
        return str(candidate)


__all__ = ["ROOT", "settings_file_path", "display_path"]