# -*- coding: utf-8 -*-
"""开机自启：启动文件夹 + pythonw，不改注册表，卸载等于删快捷方式。

放在包里（而不是 scripts/ 下）是为了让设置面板能直接调用。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]      # 含 focuspet/ 的目录
LNK_NAME = "FocusPet.lnk"


def icon_path() -> Path | None:
    """快捷方式能用的图标路径。

    Windows Shell 在部分区域设置下无法读取含非 ASCII 字符的 .ico 路径
    （快捷方式可能显示白纸），将其复制到纯英文的 %LOCALAPPDATA%\\FocusPet\\icon.ico 后即可正常显示。
    如果该路径本身也含非 ASCII，就退回原始路径（显示不出来也不影响启动）。
    """
    src = PROJECT_ROOT / "focuspet" / "assets" / "icon.ico"
    if not src.exists():
        return None
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "FocusPet"
    dst = base / "icon.ico"
    try:
        if str(dst).isascii():
            base.mkdir(parents=True, exist_ok=True)
            if (not dst.exists()) or dst.stat().st_mtime < src.stat().st_mtime:
                shutil.copy2(src, dst)
            return dst
    except OSError:
        pass
    return src


def startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("找不到 %APPDATA%")
    return Path(appdata) / "Microsoft/Windows/Start Menu/Programs/Startup"


def pythonw() -> Path:
    """优先寻找纯 ASCII 路径的虚拟环境，避免项目放在中文目录时外部浏览器与托盘异常。"""
    ascii_venv = (Path(os.environ.get("LOCALAPPDATA") or Path.home())
                  / "FocusPet" / "venv" / "Scripts" / "pythonw.exe")
    if ascii_venv.exists():
        return ascii_venv
    venv = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if venv.exists():
        return venv
    exe = Path(sys.executable)
    cand = exe.with_name("pythonw.exe")
    return cand if cand.exists() else exe


def lnk_path() -> Path:
    return startup_dir() / LNK_NAME


def is_installed() -> bool:
    return lnk_path().exists()


def _run_ps(script: str):
    """写成带 BOM 的 .ps1 再执行（路径含中文时 -Command 会按代码页重新解码）。"""
    tmp_dir = PROJECT_ROOT / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    ps1 = tmp_dir / f"autostart_task.{os.getpid()}.{uuid.uuid4().hex[:8]}.ps1"
    ps1.write_text(script, encoding="utf-8-sig")
    try:
        # 必须捕获输出：继承父进程 stdio 时 WScript.Shell 的 Save() 会抛 UnauthorizedAccess
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
            capture_output=True,
            timeout=15,
        )
    finally:
        try:
            ps1.unlink()
        except OSError:
            pass


def _ps_quote(value: str | Path) -> str:
    """PowerShell 单引号字面量转义（单引号翻倍）。"""
    return str(value).replace("'", "''")


def install(with_panel: bool = False) -> Path:
    """创建/覆盖启动文件夹里的快捷方式。

    with_panel=True 时带 --panel，适合手动双击的那个快捷方式；
    开机自启用 False，不然每次开机都弹面板。
    """
    lnk = lnk_path()
    tmp_lnk = lnk.with_name(f".{lnk.stem}.{os.getpid()}.tmp.lnk")
    target = pythonw()
    args = "-m focuspet --panel" if with_panel else "-m focuspet"
    icon = icon_path()
    icon_arg = str(icon) if icon else str(target)
    ps = (
        f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{_ps_quote(tmp_lnk)}');"
        f"$s.TargetPath='{_ps_quote(target)}';"
        f"$s.Arguments='{_ps_quote(args)}';"
        f"$s.WorkingDirectory='{_ps_quote(PROJECT_ROOT)}';"
        f"$s.IconLocation='{_ps_quote(icon_arg)}';"
        f"$s.Save()"
    )
    try:
        res = _run_ps(ps)
        if not tmp_lnk.exists():
            err = (res.stderr or b"").decode("gbk", "replace").strip() or "未知错误"
            raise RuntimeError("快捷方式没写成。" + err[:300])
        os.replace(tmp_lnk, lnk)
        return lnk
    finally:
        try:
            tmp_lnk.unlink()
        except OSError:
            pass


def uninstall() -> bool:
    lnk = lnk_path()
    if lnk.exists():
        try:
            lnk.unlink()
            return True
        except OSError:
            return False
    return False
