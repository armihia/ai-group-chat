"""统一比较本地项目目录和客户端返回的工作区路径。"""

from __future__ import annotations

import os
from pathlib import Path
import re


def local_path(value: str | Path) -> Path:
    path = Path(value)
    raw = str(path)
    # Windows 的长路径前缀不改变盘符路径指向。只处理本机盘符，不接纳 UNC 或设备路径。
    if raw.startswith("\\\\?\\") and re.match(r"^[A-Za-z]:\\", raw[4:]):
        path = Path(raw[4:])
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")) or ":" in str(path)[len(path.drive) :]:
        raise ValueError("请指定本机项目文件夹的完整路径")
    resolved = path.resolve()
    if str(resolved).startswith("\\\\"):
        raise ValueError("请指定本机项目文件夹的完整路径")
    return resolved


def same_directory(value: str, cwd: Path) -> bool:
    try:
        return bool(value) and local_path(value) == local_path(cwd)
    except (TypeError, ValueError, OSError, RuntimeError):
        return False


def codex_write_root(value: str, cwd: Path, thread_id: str) -> bool:
    try:
        root = local_path(value)
        if root.is_relative_to(local_path(cwd)):
            return True
        # 按解析链接后的实际位置判断，只接受 Codex 为本线程分配的可视化目录及其子目录。
        home = local_path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        parts = root.relative_to(home / "visualizations").parts
        return (
            len(parts) >= 4
            and parts[3] == thread_id
            and bool(re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", "/".join(parts[:3])))
        )
    except (TypeError, ValueError, OSError, RuntimeError):
        return False
