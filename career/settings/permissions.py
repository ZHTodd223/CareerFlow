"""本地设置文件的最小权限保护：POSIX chmod，Windows 使用 icacls ACL。

Windows 下 os.chmod 只影响只读位，不能把 0600 当成 ACL；这里显式移除继承并只授予
当前用户 SID 完全控制。若平台 ACL 工具不可用，写入应失败而不是假装已保护。
"""
from __future__ import annotations

from functools import lru_cache
import csv
import io
import os
from pathlib import Path
import shutil
import subprocess


class PermissionHardeningError(OSError):
    """无法把设置文件限制为当前用户可读写的本地文件。"""


@lru_cache(maxsize=1)
def _windows_current_user_sid() -> str:
    executable = shutil.which("whoami") or "whoami"
    completed = subprocess.run(
        [executable, "/user", "/fo", "csv", "/nh"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    line = next((item for item in completed.stdout.splitlines() if item.strip()), "")
    row = next(csv.reader(io.StringIO(line)), [])
    if len(row) < 2 or not row[1].startswith("S-1-"):
        raise PermissionHardeningError("无法确定当前 Windows 用户 SID")
    return row[1].strip()


def secure_local_file(path: str | Path) -> None:
    """把设置文件/临时文件/锁文件限制为当前用户可读写；失败抛 PermissionHardeningError。"""
    target = Path(path)
    try:
        if os.name == "nt":
            icacls = shutil.which("icacls") or "icacls"
            sid = _windows_current_user_sid()
            completed = subprocess.run(
                [
                    icacls,
                    str(target),
                    "/inheritance:r",
                    "/grant:r",
                    f"*{sid}:(F)",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if completed.returncode != 0:
                raise PermissionHardeningError("Windows ACL 权限收紧失败")
        else:
            os.chmod(target, 0o600)
    except PermissionHardeningError:
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionHardeningError("本地设置文件权限收紧失败") from exc


def describe_permission_model() -> str:
    """供文档与状态说明使用的准确描述，不夸大 Windows chmod 的效果。"""
    if os.name == "nt":
        return "Windows：通过 icacls 移除继承并仅授予当前用户 SID；os.chmod 0600 不等同于 ACL 隔离。"
    return "POSIX：设置文件/临时文件/锁文件使用 0600 权限。"


__all__ = [
    "PermissionHardeningError",
    "secure_local_file",
    "describe_permission_model",
]