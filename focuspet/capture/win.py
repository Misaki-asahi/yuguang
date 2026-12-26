# -*- coding: utf-8 -*-
"""前台窗口探针与空闲检测（设计方案 10.1 / 10.4）。

只用 ctypes，不引 pywin32：零依赖，且这几个 API 十年来没变过。
三个已知坑都在这里处理掉了：
  * 管理员权限窗口读不到标题 → 降级用进程名；
  * psutil 每 5 秒查一次进程名会吃 CPU → LRU 缓存；
  * 中文标题乱码 → 全部走 W 版 API + create_unicode_buffer。
"""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    _u = ctypes.windll.user32
else:  # pragma: no cover - 仅非 Windows 开发环境兜底
    _u = None


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    pid: int
    proc: str
    parent: str = ""        # 父进程名：Steam/Epic 启动的游戏只能靠它认

    def key(self) -> tuple:
        return (self.proc, self.title)


def enable_dpi_awareness() -> None:
    """不声明 DPI 感知的话，125% 缩放下截图会偏移或模糊（10.2）。"""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # PER_MONITOR_AWARE
    except Exception:
        try:
            _u.SetProcessDPIAware()
        except Exception:
            pass


_PROC_CACHE_LOCK = threading.Lock()
_PROC_CACHE_MAX = 512
# 缓存键带进程 create_time，彻底防止长跑数天后 Windows PID 复用导致敏感进程漏判
_PROC_INFO_CACHE: dict[int, tuple[float, str, str]] = {}


def _clear_proc_cache() -> None:
    with _PROC_CACHE_LOCK:
        _PROC_INFO_CACHE.clear()


def _proc_pair(pid: int) -> tuple[str, str]:
    """查询 (进程名, 父进程名)，校验 create_time 避免 PID 复用张冠李戴。

    若目标进程为提权窗口（如管理员运行的密码管理器）导致 create_time 报 AccessDenied，
    仍尽量直接读取进程名而不缓存，确保敏感进程拦截不会静默失效。
    """
    if pid <= 0:
        return "", ""
    try:
        import psutil
        p = psutil.Process(pid)
    except Exception:
        with _PROC_CACHE_LOCK:
            _PROC_INFO_CACHE.pop(pid, None)
        return "", ""

    ct: float | None = None
    try:
        ct = float(p.create_time())
    except Exception:
        with _PROC_CACHE_LOCK:
            _PROC_INFO_CACHE.pop(pid, None)

    if ct is not None:
        with _PROC_CACHE_LOCK:
            cached = _PROC_INFO_CACHE.get(pid)
            if cached is not None and cached[0] == ct:
                return cached[1], cached[2]

    try:
        name = p.name() or ""
    except Exception:
        name = ""
    try:
        par = p.parent()
        parent = (par.name() or "") if par else ""
    except Exception:
        parent = ""

    # 仅在拿到 create_time 且成功读到进程名时写入缓存，防止瞬时异常或提权进程污染缓存
    if ct is not None and name:
        with _PROC_CACHE_LOCK:
            if len(_PROC_INFO_CACHE) >= _PROC_CACHE_MAX:
                _PROC_INFO_CACHE.clear()
            _PROC_INFO_CACHE[pid] = (ct, name, parent)
    return name, parent


def _proc_name(pid: int) -> str:
    """进程名查询（按 PID + create_time 缓存，防 PID 复用）。"""
    return _proc_pair(pid)[0]


def foreground() -> WindowInfo | None:
    """当前前台窗口。失败返回 None，调用方继续记时间戳即可。"""
    if not IS_WINDOWS:
        return None
    try:
        hwnd = _u.GetForegroundWindow()
        if not hwnd:
            return None
        buf = ctypes.create_unicode_buffer(512)
        _u.GetWindowTextW(hwnd, buf, 512)
        pid = wintypes.DWORD()
        _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc, parent = _proc_pair(pid.value)
        return WindowInfo(hwnd=hwnd, title=buf.value or "",
                          pid=pid.value, proc=proc, parent=parent)
    except Exception:
        return None


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    """键鼠无输入的秒数。用 GetLastInputInfo 而不是装钩子，轻得多。"""
    if not IS_WINDOWS:
        return 0.0
    try:
        li = _LASTINPUTINFO()
        li.cbSize = ctypes.sizeof(li)
        if not _u.GetLastInputInfo(ctypes.byref(li)):
            return 0.0
        tick = _u.GetTickCount() & 0xFFFFFFFF
        delta = (tick - li.dwTime) & 0xFFFFFFFF
        return delta / 1000.0
    except Exception:
        return 0.0


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """窗口在屏幕坐标系里的矩形（物理像素），截图裁剪用。拿不到返回 None。"""
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        rect = _RECT()
        if not _u.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        if rect.right - rect.left < 160 or rect.bottom - rect.top < 120:
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def is_fullscreen(hwnd: int) -> bool:
    """窗口外框是否等于所在显示器外框。

    用途只有两个：全屏视频/游戏时跳过截图（DRM 会截出黑屏），
    以及桌宠自动隐藏（13.3）。判错了也只是少截一张，不影响元数据。
    """
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        # 关键：最大化窗口的 GetWindowRect 返回的也是整屏矩形（Windows 的隐形边框），
        # 不排除掉的话，日常所有最大化的窗口都会被当成全屏，截图就永远不截了。
        style = _u.GetWindowLongW(hwnd, -16)            # GWL_STYLE
        if style & 0x01000000:                          # WS_MAXIMIZE
            return False
        rect = _RECT()
        if not _u.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        monitor = _u.MonitorFromWindow(hwnd, 2)             # MONITOR_DEFAULTTONEAREST
        if not monitor:
            return False

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if not _u.GetMonitorInfoW(monitor, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return (abs(rect.left - m.left) <= 2 and abs(rect.top - m.top) <= 2
                and abs(rect.right - m.right) <= 2 and abs(rect.bottom - m.bottom) <= 2)
    except Exception:
        return False


def masked_title(title: str, keywords: list[str]) -> str:
    """标题脱敏：命中敏感关键词的标题不落库（10.4）。

    只记元数据还不够——标题本身就是敏感信息，必须替换掉。
    """
    low = (title or "").lower()
    for kw in keywords:
        if kw and kw.lower() in low:
            return "<sensitive>"
    return title


def is_sensitive_proc(proc: str, names: list[str]) -> bool:
    p = (proc or "").lower()
    return any(p == n.lower() for n in names if n)
