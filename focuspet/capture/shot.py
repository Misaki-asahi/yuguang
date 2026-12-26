# -*- coding: utf-8 -*-
"""截图、缩放、去重（设计方案 10.2 / 10.3）。

三个数字是这套设计的性价比所在：
  max_side=1280、quality=70 —— 模型输入侧本来就会缩到 1024~1536，再大纯属浪费 token；
  dHash 汉明距离 <= 6 视为同一画面 —— 打字场景下约一半的帧可以当场丢掉。
"""
from __future__ import annotations

import time

from PIL import Image, ImageStat

from .. import config

try:
    import mss
except Exception:            # pragma: no cover
    mss = None


def dhash(img: Image.Image, size: int = 8) -> int:
    """差分哈希：比 pHash 快约 3 倍，且对打字时的小变化更敏感。"""
    g = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(g.get_flattened_data() if hasattr(g, "get_flattened_data") else g.getdata())
    bits = 0
    row = size + 1
    for r in range(size):
        base = r * row
        for c in range(size):
            bits = (bits << 1) | int(px[base + c] < px[base + c + 1])
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def is_black(img: Image.Image, threshold: float = 8.0) -> bool:
    """DRM 视频（Netflix 等）截出来是纯黑，模型看不懂，直接跳过（4 节降级表）。"""
    try:
        return ImageStat.Stat(img.convert("L")).mean[0] < threshold
    except Exception:
        return False


def _pick_monitor(
    monitors: list[dict],
    rect: tuple[int, int, int, int] | None,
    default_idx: int = 1,
) -> dict:
    """根据前台窗口矩形挑所在物理显示器；拿不到或无重叠时回退 default_idx。"""
    if not monitors:
        return {"left": 0, "top": 0, "width": 1920, "height": 1080}
    idx = default_idx if 0 < default_idx < len(monitors) else (1 if len(monitors) > 1 else 0)
    fallback = monitors[idx]
    phys = monitors[1:] if len(monitors) > 1 else monitors
    if not rect:
        return fallback

    l, t, r, b = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    cx, cy = (l + r) // 2, (t + b) // 2
    for m in phys:
        ml, mt = int(m.get("left", 0)), int(m.get("top", 0))
        mr, mb = ml + int(m.get("width", 0)), mt + int(m.get("height", 0))
        if ml <= cx < mr and mt <= cy < mb:
            return m

    best, best_area = None, 0
    for m in phys:
        ml, mt = int(m.get("left", 0)), int(m.get("top", 0))
        mr, mb = ml + int(m.get("width", 0)), mt + int(m.get("height", 0))
        area = max(0, min(r, mr) - max(l, ml)) * max(0, min(b, mb) - max(t, mt))
        if area > best_area:
            best_area = area
            best = m
    return best if best is not None else fallback


class Capturer:
    """一次采集会话持有同一个 mss 实例：反复创建开销明显。"""

    def __init__(self, cfg: dict):
        cap = cfg["capture"]
        self.max_side = int(cap.get("max_shot_side", 1280))
        self.quality = int(cap.get("jpeg_quality", 70))
        self.screens = cap.get("screens") or [1]
        strip = cfg["privacy"].get("strip_crop") or [0, 0, 1.0, 1.0]
        self.strip = tuple(float(x) for x in strip)
        self._sct = None
        self._origin = (0, 0)
        self._last_hash: int | None = None

    # ---------------------------------------------------------------- 底层
    def _ensure(self):
        if self._sct is None:
            if mss is None:
                raise RuntimeError("缺少 mss 依赖：pip install mss")
            self._sct = mss.mss()
        return self._sct

    def grab(self, rect: tuple[int, int, int, int] | None = None) -> Image.Image | None:
        try:
            sct = self._ensure()
            mon = _pick_monitor(sct.monitors, rect, int(self.screens[0]))
            self._origin = (int(mon.get("left", 0)), int(mon.get("top", 0)))
            raw = sct.grab(mon)
            return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except Exception:
            return None

    # ---------------------------------------------------------------- 主路径
    def shot(
        self,
        now: float | None = None,
        rect: tuple[int, int, int, int] | None = None,
        before_save=None,
        require_crop: bool = False,
    ) -> tuple[str, int] | None:
        """截一张、先裁剪、再去重并存下来，返回 (相对路径, dhash)。

        先按前台窗口裁剪（或裁掉任务栏）再算 dHash 与黑屏检测，避免小窗口翻页被全屏背景吞掉；
        require_crop=True 时若窗口矩形缺失或过小无法裁剪，直接返回 None，绝不退回整屏抓取；
        传入 before_save 回调时在内存阶段先复核前台窗口，不通过则直接放弃，绝不落盘、不污染 _last_hash。
        """
        if require_crop and not rect:
            return None
        img = self.grab(rect=rect)
        if img is None:
            return None

        cropped = False
        if rect:
            ox, oy = getattr(self, "_origin", (0, 0))
            l = max(0, int(rect[0]) - ox)
            t = max(0, int(rect[1]) - oy)
            r = min(img.width, int(rect[2]) - ox)
            b = min(img.height, int(rect[3]) - oy)
            if r - l >= 160 and b - t >= 120:
                img = img.crop((l, t, r, b))
                cropped = True
            elif require_crop:
                return None

        if not cropped:
            # 没裁窗口时才需要手工裁任务栏和通知区（16.2 的脱敏定义）
            w, hgt = img.size
            l, t, r, b = self.strip
            box = (int(w * l), int(hgt * t), int(w * r), int(hgt * b))
            if box != (0, 0, w, hgt):
                img = img.crop(box)

        if is_black(img):
            return None

        h = dhash(img)
        if self._last_hash is not None and hamming(h, self._last_hash) <= 6:
            return None

        if before_save is not None and not before_save():
            return None

        img.thumbnail((self.max_side, self.max_side))

        now = now or time.time()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        folder = config.day_dir(day)
        name = time.strftime("%H%M%S", time.localtime(now)) + f"_{int(now * 1000) % 1000:03d}.jpg"
        path = folder / name
        try:
            img.save(path, "JPEG", quality=self.quality, optimize=True)
        except Exception:
            return None
        self._last_hash = h
        rel = path.relative_to(config.DATA).as_posix()
        return rel, h

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None


# 过期清理搬到了 maintenance.py（要同时处理日志和明细，也需要统计释放空间）
