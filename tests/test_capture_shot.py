# -*- coding: utf-8 -*-
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from focuspet import config
from focuspet.capture.shot import Capturer, _pick_monitor


class _FakeCapturer(Capturer):
    def __init__(self, cfg: dict, img_provider):
        super().__init__(cfg)
        self._provider = img_provider

    def grab(self, rect=None):
        self._origin = (0, 0)
        return self._provider(rect)


class TestCaptureShot(unittest.TestCase):
    def test_pick_monitor_dual_screen(self):
        monitors = [
            {"left": 0, "top": 0, "width": 3840, "height": 1080},     # 虚拟总屏
            {"left": 0, "top": 0, "width": 1920, "height": 1080},     # 主屏
            {"left": 1920, "top": 0, "width": 1920, "height": 1080},  # 副屏
        ]
        # 中心在副屏
        m1 = _pick_monitor(monitors, (2100, 100, 3100, 900), default_idx=1)
        self.assertEqual(m1["left"], 1920)

        # 跨屏时中心可能在边缘，按最大重叠面积挑选（左侧 1600px 在主屏、右侧 400px 在副屏 -> 选主屏）
        m2 = _pick_monitor(monitors, (320, 100, 2320, 900), default_idx=2)
        self.assertEqual(m2["left"], 0)

        # 无 rect 时回退 default_idx
        m3 = _pick_monitor(monitors, None, default_idx=1)
        self.assertEqual(m3["left"], 0)

    def test_crop_before_dhash_distinguishes_window_changes(self):
        # 构造两张 1920x1080 的全屏图像：大背景完全相同（横条纹理），仅前台窗口区域 (100,100,600,500) 内部图案不同
        def make_screen(mode: str) -> Image.Image:
            img = Image.new("RGB", (1920, 1080), "#F4F6F9")
            d = ImageDraw.Draw(img)
            for y in range(0, 1080, 40):
                d.line([(0, y), (1920, y)], fill="#DCE2EA", width=3)
            # 窗口内部填充非对称高对比度图案：A 左暗右亮，B 左亮右暗 + 对角块
            d.rectangle([100, 100, 600, 500], fill="#FFFFFF", outline="#111111")
            if mode == "A":
                d.rectangle([100, 100, 350, 500], fill="#111827")
                d.rectangle([350, 100, 600, 500], fill="#F8FAFC")
            else:
                d.rectangle([100, 100, 350, 500], fill="#F8FAFC")
                d.rectangle([350, 100, 600, 500], fill="#111827")
            return img

        seq = [make_screen("A"), make_screen("B"), make_screen("B")]
        idx = {"i": 0}

        def provider(_rect):
            im = seq[idx["i"]]
            idx["i"] += 1
            return im

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = copy.deepcopy(config.DEFAULTS)
            with (
                patch.object(config, "DATA", t),
                patch.object(config, "SHOTS", t / "shots"),
            ):
                cap = _FakeCapturer(cfg, provider)
                rect = (100, 100, 600, 500)

                r1 = cap.shot(now=1764300000.1, rect=rect)
                self.assertIsNotNone(r1)

                # 先裁剪再算 dHash：窗口内部从竖条变成横条，必须识别为新帧而不被背景吞掉
                r2 = cap.shot(now=1764300065.1, rect=rect)
                self.assertIsNotNone(r2)

                # 窗口内部完全相同：正常去重返回 None
                r3 = cap.shot(now=1764300125.1, rect=rect)
                self.assertIsNone(r3)


if __name__ == "__main__":
    unittest.main()
