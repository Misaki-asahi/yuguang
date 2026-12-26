# -*- coding: utf-8 -*-
"""桌宠窗口（设计方案 13.3 / 13.4）。

四个标志位缺一不可，尤其是 Qt.Tool——不加的话它会出现在 Alt+Tab 和任务栏里，
用户第一件事就是关掉它。

素材优先级：**动作包 > 静态立绘 > 手画小熊**。动作包由 focuspet/anim/ 解析、切图、
播放（来自由 aboutme-pets 授权改编的菊鸳包，见 assets/pet/ 下的许可说明）；
本文件只做窗口层：把当前帧画在脚底锚点上、接鼠标事件、切状态、管显示层级。
"""
from __future__ import annotations

import math
import random
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QTimer, Qt
from PySide6.QtGui import (QAction, QColor, QCursor, QFont, QGuiApplication,
                           QPainter, QPainterPath, QPen, QPixmap, QRegion)
from PySide6.QtWidgets import QMenu, QWidget

from .. import config
from ..anim.assets import AssetStore
from ..anim.manifest import load_pack
from ..anim.player import FramePlayer
from ..log import get
from .theme import APP_STYLE

log = get("pet")

W, H = 220, 210
BODY = QColor("#F6C87A")
BODY_DARK = QColor("#E0A94F")
INK = QColor("#3B3A36")

# 美术素材：有立绘就用立绘，没有就回退到下面这套 QPainter 手画的小熊，
# 保证把仓库 clone 下来、素材还没到的时候程序照样能跑。
ART_DIR = Path(__file__).resolve().parents[1] / "assets" / "pet" / "juyuan"
ART_FILE = ART_DIR / "pose.png"
ART_HEIGHT = 180          # 角色在窗口里的基准高度；ui.pet_scale 再乘上去
ART_TOP_MIN = 100         # 气泡占掉的高度，角色头顶不能高过这条线

# 踱步节拍：40ms 一步 ≈ 25 帧/秒，肉眼看起来是连续的
WALK_INTERVAL_MS = 40


class Pet(QWidget):
    def __init__(self, cfg: dict, app=None, tray=None):
        super().__init__()
        self.cfg = cfg
        self.app = app
        self.tray = tray
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setToolTip("余光 · 右键有菜单")

        # 素材优先级：动作包（逐帧） > 静态立绘 > 手画小熊
        self._pack = load_pack()
        self._store = None
        self._player = None
        if self._pack is not None:
            scale = float(cfg["ui"].get("pet_scale", 1.0) or 1.0)
            self._store = AssetStore(self._pack, scale=scale)
            self._player = FramePlayer(self._store, self)
            self._player.frameChanged.connect(self.update)
            self._player.finished.connect(self._on_anim_finished)

        self._art = self._load_art()
        cw, chh = self._content_size()
        self.setFixedSize(max(W, cw + 20), ART_TOP_MIN + chh + 8)

        self.state = "idle"          # idle / walking / watching / alert / rest / sleep
        self.text = ""
        self.phase = 0.0
        self.gait = 0.0              # 走路节拍，和呼吸的 phase 分开
        self._drag: QPoint | None = None
        self._press_pos: QPoint | None = None
        self._pre_alert_pos: QPoint | None = None
        self._moved = 0
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._clear_text)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._animate)
        self._tick.start(90)

        # 自主踱步：速度（像素/秒）、方向、休息到什么时候、下次换向时间
        self._wander = bool(cfg["ui"].get("pet_wander", False))
        self._speed = float(cfg["ui"].get("pet_speed", 60) or 60)
        self._vx = 0.0
        self._vy = 0.0
        self._rest_until = 0.0
        self._turn_at = 0.0
        self._walk = QTimer(self)
        self._walk.timeout.connect(self._step)
        if self._wander:
            self._walk.start(WALK_INTERVAL_MS)

        pos = cfg["ui"].get("pet_position") or [1720, 900]
        self.move(int(pos[0]), int(pos[1]))
        self._mode = "top"
        self.set_mode(cfg["ui"].get("pet_mode", "top"))

    def set_wander(self, enabled: bool) -> None:
        """热切换自由踱步，无需重启；隐藏状态下不启动定时器。"""
        self._wander = bool(enabled)
        if self._wander:
            if self._mode != "hidden" and not self._walk.isActive():
                self._walk.start(WALK_INTERVAL_MS)
        else:
            if self._walk.isActive():
                self._walk.stop()
            self._vx = self._vy = 0.0
            self.state = "idle"
            if self._mode != "hidden":
                self._play_idle()

    # ---------------------------------------------------------------- 显示层级
    MODES = ("top", "desktop", "hidden")

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """切换桌宠的显示层级（控制面板上那三档）。

        top      始终置顶：压在所有窗口上面
        desktop  只在桌面显示：沉到普通窗口下面，桌面看得见、一开窗口就藏起来
        hidden   不显示：提醒改走托盘气泡
        """
        mode = mode if mode in self.MODES else "top"
        self._mode = mode
        pos = self.pos()
        flags = Qt.FramelessWindowHint | Qt.Tool
        if mode == "top":
            flags |= Qt.WindowStaysOnTopHint
        elif mode == "desktop":
            flags |= Qt.WindowStaysOnBottomHint
        self.setWindowFlags(flags)      # 这个调用会把窗口藏起来
        if mode == "hidden":
            self._hide_timer.stop()
            if getattr(self, "_tick", None) is not None:
                self._tick.stop()
            if getattr(self, "_walk", None) is not None:
                self._walk.stop()
            if self._player is not None:
                self._player.stop()
            self.text = ""
            self.state = "idle"
            self._pre_alert_pos = None
            self.hide()
            return
        self.move(pos)                  # 重建窗口后位置会丢，放回去
        self.ensure_on_screen(pos=pos)  # 从隐藏恢复或拔掉副屏后保证仍在可见屏内，不覆盖当前坐标
        self.show()
        self._apply_mask()
        if getattr(self, "_tick", None) is not None and not self._tick.isActive():
            self._tick.start(90)
        if self._wander and getattr(self, "_walk", None) is not None and not self._walk.isActive():
            self._walk.start(WALK_INTERVAL_MS)

    # ---------------------------------------------------------------- 立绘
    def _load_art(self):
        """读静态立绘并按 ui.pet_scale / 屏幕 DPI 预缩放好；缺文件返回 None。"""
        if not ART_FILE.exists():
            return None
        pm = QPixmap(str(ART_FILE))
        if pm.isNull():
            return None
        dpr = self.devicePixelRatioF() or 1.0
        scale = float(self.cfg["ui"].get("pet_scale", 1.0) or 1.0) * dpr
        target_h = max(1, int(round(ART_HEIGHT * scale)))
        target_w = max(1, int(round(pm.width() * target_h / pm.height())))
        pm = pm.scaled(target_w, target_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        return pm

    def _art_size(self) -> tuple[int, int]:
        """立绘的逻辑尺寸（除以 devicePixelRatio，才是窗口里的像素）。"""
        dpr = self._art.devicePixelRatio() or 1.0
        return (max(1, int(round(self._art.width() / dpr))),
                max(1, int(round(self._art.height() / dpr))))

    def _content_size(self) -> tuple[int, int]:
        """当前素材内容的逻辑尺寸：动作包画布 > 静态立绘 > 手画小熊。"""
        if self._store is not None:
            return self._store.canvas_size()
        if self._art is not None:
            return self._art_size()
        return (W, 140)

    def _apply_mask(self) -> None:
        """只在角色身体那一块接收鼠标：窗口是透明的，但不用遮罩的话上方空白
        区域会挡住桌面点击。气泡显示期间取消遮罩，否则气泡会被裁掉。"""
        if self.text:
            self.clearMask()
            return
        cw, ch = self._content_size()
        x = (self.width() - cw) // 2 - 2
        y = self.height() - ch - 2
        self.setMask(QRegion(x, y, cw + 4, ch + 2))

    # ---------------------------------------------------------------- 状态
    def _animate(self) -> None:
        self.phase += 0.12
        # 动作包由自己的 QTimer 换帧并触发 update()；静态立绘也不用重绘；
        # 只有手画小熊需要 90ms 一次呼吸/眨眼
        if self._player is None and self._art is None:
            self.update()

    # ---------------------------------------------------------------- 动画
    def _play(self, state: str, loop: bool | None = None) -> bool:
        if self._player is None:
            return False
        return self._player.play(state, loop)

    def _play_idle(self) -> None:
        """待机：从 manifest 的 idle 列表里随机挑一个（避免每次启动都同一张脸）。"""
        if self._player is None:
            return
        key = self._pack.pick_event("idle") if self._pack is not None else None
        if key is None:
            key = "idle_a"
        self._play(key)

    def _on_anim_finished(self, key: str) -> None:
        """一次性动作播完 → 回到待机（气泡文字由 _hide_timer 自己清）。"""
        self.state = "alert" if self.text else "idle"
        self._play_idle()

    def showEvent(self, e):
        super().showEvent(e)
        if self._player is not None and not self._player.is_playing():
            self._play_idle()

    def show_idle_pos(self) -> None:
        """把桌宠放到屏幕右下角贴边（首次启动 / 坐标越界时）。"""
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.x() + area.width() - self.width() + 40,
                  area.y() + area.height() - self.height() + 10)

    def ensure_on_screen(self, pos: QPoint | None = None) -> None:
        """若目标/配置坐标仍在可用屏幕范围内则保留，否则回落到右下角默认位置。"""
        if pos is not None:
            x, y = int(pos.x()), int(pos.y())
        else:
            saved = self.cfg["ui"].get("pet_position")
            if not saved or len(saved) < 2:
                self.show_idle_pos()
                return
            x, y = int(saved[0]), int(saved[1])
        screens = QGuiApplication.screens() or []
        for sc in screens:
            area = sc.availableGeometry()
            # 左右对称允许贴边半隐藏（宽度 55% 以内），防止右边缘半隐藏重启后被误判越界
            if (area.left() - self.width() * 0.55 <= x <= area.right() - self.width() * 0.45
                    and area.top() - 20 <= y <= area.bottom() - 40):
                self.move(x, y)
                return
        self.show_idle_pos()

    def alert(self, text: str, ms: int = 5000, level: int = 1) -> None:
        if self._mode == "hidden":
            return
        self.text = text
        self.state = "alert"
        self.show()
        self.raise_()
        if level >= 3:
            if self._pre_alert_pos is None:
                self._pre_alert_pos = QPoint(self.pos())
            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                self.move(area.center().x() - self.width() // 2,
                          area.center().y() - self.height() // 2)
        self._hide_timer.start(ms)
        if self._player is not None:
            if level <= 0:
                self.state = "praise"
                praise_key = self._pack.pick_event("praise") if self._pack is not None else None
                if praise_key:
                    self._play(praise_key, loop=False)
                else:
                    self._play_idle()
            else:
                self.state = "alert"
                self._play(self._pack.pick_event("alert") or "alert_tired")
        self._apply_mask()
        self.update()

    def _clear_text(self) -> None:
        self.text = ""
        self.state = "idle"
        if self._pre_alert_pos is not None:
            self.move(self._pre_alert_pos)
            self._pre_alert_pos = None
        if self._wander:
            # 走动模式下别瞬移回右下角，原地缓一下接着走
            self._vx = self._vy = 0.0
            self._rest_until = time.monotonic() + random.uniform(1.5, 3.5)
        self._play_idle()
        self._apply_mask()
        self.update()

    # ------------------------------------------------------------ 自主踱步
    def _screen_area(self) -> QRect:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1280, 800)
        return screen.availableGeometry()

    def _pick_direction(self, now: float) -> None:
        """随机挑方向：主要横向走、纵向轻微飘；四分之一概率原地歇一会儿。"""
        if random.random() < 0.25:
            self._vx = self._vy = 0.0
            self._rest_until = now + random.uniform(1.5, 5.0)
            self.state = "idle"
            self._play_idle()
            return
        speed = self._speed * random.uniform(0.6, 1.2)
        angle = random.uniform(-0.45, 0.45)
        direction = random.choice((-1.0, 1.0))
        self._vx = math.cos(angle) * speed * direction
        self._vy = math.sin(angle) * speed * 0.5
        self._turn_at = now + random.uniform(2.5, 6.0)

    def _step(self) -> None:
        """每 40ms 走一小步；拖动、说话、隐藏、睡觉时都不动。"""
        if not self.isVisible() or self._drag is not None or self.text:
            return
        if self.state == "sleep":
            return
        now = time.monotonic()
        if now < self._rest_until:
            self.state = "idle"
            idle_keys = set(self._pack.events.get("idle") or ("idle_a",)) if self._pack is not None else {"idle_a"}
            if self._player is not None and self._player.key not in idle_keys:
                self._play_idle()
            return
        if now >= self._turn_at or (self._vx == 0.0 and self._vy == 0.0):
            self._pick_direction(now)
            return

        area = self._screen_area()
        step = WALK_INTERVAL_MS / 1000.0
        x = self.x() + self._vx * step
        y = self.y() + self._vy * step

        left, top = area.x(), area.y()
        right, bottom = (area.x() + area.width() - self.width(),
                         area.y() + area.height() - self.height())
        if x <= left:
            x = left
            self._vx = abs(self._vx)
        elif x >= right:
            x = right
            self._vx = -abs(self._vx)
        if y <= top:
            y = top
            self._vy = abs(self._vy)
        elif y >= bottom:
            y = bottom
            self._vy = -abs(self._vy)

        self.move(int(round(x)), int(round(y)))
        self.state = "walking"
        self.gait += 0.35
        if self._player is not None and not self._player.is_playing("walk"):
            self._play(self._pack.pick_event("walk") or "walk")
        self.cfg["ui"]["pet_position"] = [self.x(), self.y()]

    # ---------------------------------------------------------------- 交互
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._press_pos = e.globalPosition().toPoint()
            self._moved = 0
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            if self._press_pos is not None:
                delta = e.globalPosition().toPoint() - self._press_pos
                self._moved = max(self._moved, abs(delta.x()) + abs(delta.y()))
            # 被拎起来时切「悬空」动画（只切一次，别每帧都重播）
            if self._moved > 6 and self._player is not None and not self._player.is_playing("drag"):
                self.state = "dragging"
                self._play(self._pack.pick_event("drag") or "drag", loop=True)
            e.accept()

    @staticmethod
    def _has_adjacent_screen(area: QRect, side: str) -> bool:
        """检测屏幕左右外侧是否相邻其他显示器，避免在双屏接缝处强行半隐藏吸附。"""
        probe_y = area.center().y()
        probe_x = area.left() - 25 if side == "left" else area.right() + 25
        for sc in (QGuiApplication.screens() or []):
            if sc.geometry().contains(probe_x, probe_y):
                return True
        return False

    def mouseReleaseEvent(self, e):
        if self._drag is None:
            return
        self._drag = None
        area = self._screen_area()
        x, y = self.x(), self.y()
        w, h = self.width(), self.height()
        # 仅在没有相邻副屏的物理外边缘做贴边半隐藏
        if x < area.left() + 20 and not self._has_adjacent_screen(area, "left"):
            x = area.left() - w // 2
        elif x + w > area.x() + area.width() - 20 and not self._has_adjacent_screen(area, "right"):
            x = area.x() + area.width() - w // 2
        x = max(area.left() - w // 2, min(x, area.x() + area.width() - w // 2))
        y = max(area.top(), min(y, area.bottom() - h + 20))
        self.move(x, y)
        self.cfg["ui"]["pet_position"] = [self.x(), self.y()]
        self._rest_until = time.monotonic() + random.uniform(2.0, 4.0)

        # 没怎么动 = 点一下：播一个点击回应；真拖过就取消 L3 归位、持久化坐标并回待机
        if self._moved <= 6:
            key = self._pack.pick_event("click") if self._pack is not None else None
            if key is not None:
                self.state = "click"
                self._play(key, loop=False)
            else:
                self._play_idle()
        else:
            self._pre_alert_pos = None
            try:
                config.save(self.cfg)
            except Exception as exc:
                log.debug("保存桌宠坐标失败：%s", exc)
            self._play_idle()
        self._press_pos = None
        self._moved = 0
        e.accept()

    def mouseDoubleClickEvent(self, e):
        self._clear_text()

    def contextMenuEvent(self, e) -> None:
        """桌宠右键菜单：即时豁免当前窗口、小休、设目标、开面板与隐藏。"""
        menu = QMenu(self)
        menu.setStyleSheet(APP_STYLE)

        app = self.app
        tray = self.tray
        judge = getattr(app, "judge", None) if app is not None else None

        # 1) 「我在做正事（今日免打扰）」
        resolve_fn = getattr(app, "resolve_exempt_target", None) if app is not None else None
        target = resolve_fn() if callable(resolve_fn) else None
        if target is not None:
            _proc, _kw, label_txt = target
            short = label_txt if len(label_txt) <= 26 else label_txt[:26] + "…"
            act_ex = QAction(f"我在做正事（今日免打扰：{short}）", menu)
            act_ex.triggered.connect(self._exempt_current)
            menu.addAction(act_ex)
        else:
            act_ex = QAction("我在做正事（暂无可豁免窗口）", menu)
            act_ex.setEnabled(False)
            menu.addAction(act_ex)

        exempt_list = (
            judge.exempt_today_entries()
            if (judge is not None and hasattr(judge, "exempt_today_entries"))
            else []
        )
        if exempt_list:
            act_clr = QAction(f"清除今日临时豁免（{len(exempt_list)} 条）", menu)
            act_clr.triggered.connect(self._clear_exempt)
            menu.addAction(act_clr)

        menu.addSeparator()

        # 2) 小休开关
        if judge is not None and hasattr(judge, "rest_remaining"):
            rem = judge.rest_remaining()
            if rem > 0:
                rem_min = max(1, (rem + 59) // 60)
                act_rest = QAction(f"结束小休（剩 {rem_min} 分钟）", menu)
            else:
                mins = int(self.cfg["judge"].get("rest_minutes", 10))
                act_rest = QAction(f"小休 {mins} 分钟", menu)
            act_rest.triggered.connect(self._toggle_rest)
            menu.addAction(act_rest)

        # 3) 面板、目标、纠错
        if tray is not None:
            act_panel = QAction("打开控制面板", menu)
            act_panel.triggered.connect(lambda: tray.open_panel())
            menu.addAction(act_panel)

            goal = app.store.active_goal() if app is not None else None
            act_goal = QAction("更换目标…" if goal else "设定目标…", menu)
            act_goal.triggered.connect(tray._start_focus)
            menu.addAction(act_goal)

            act_fix = QAction("纠错与习惯…", menu)
            act_fix.triggered.connect(tray._open_fix)
            menu.addAction(act_fix)

        menu.addSeparator()
        act_hide = QAction("隐藏桌宠（改为托盘提醒）", menu)
        act_hide.triggered.connect(self._hide_pet)
        menu.addAction(act_hide)

        menu.exec(e.globalPos())

    def _exempt_current(self) -> None:
        if self.app is None or not hasattr(self.app, "exempt_current_today"):
            return
        entry = self.app.exempt_current_today()
        if entry:
            lbl = entry.get("label") or entry.get("proc") or ""
            self.alert(f"知道了，今天不再提醒 {lbl}", ms=3500, level=1)

    def _clear_exempt(self) -> None:
        if self.app is None or not hasattr(self.app, "clear_today_exempt"):
            return
        n = self.app.clear_today_exempt()
        if n:
            self.alert(f"已清除今日 {n} 条临时免打扰", ms=3000, level=1)

    def _toggle_rest(self) -> None:
        judge = getattr(self.app, "judge", None) if self.app is not None else None
        if judge is None:
            return
        if judge.rest_remaining() > 0:
            judge.end_rest()
            self.alert("小休结束，继续记录", ms=2500, level=1)
        else:
            judge.start_rest()
            mins = int(self.cfg["judge"].get("rest_minutes", 10))
            self.alert(f"好，休息 {mins} 分钟不打扰你", ms=3000, level=1)
        if self.tray is not None and self.tray.panel is not None:
            self.tray.panel.refresh()

    def _hide_pet(self) -> None:
        self.cfg["ui"]["pet_mode"] = "hidden"
        try:
            config.save(self.cfg)
        except Exception:
            pass
        self.set_mode("hidden")
        if self.tray is not None:
            if self.tray.panel is not None:
                idx = self.tray.panel.pet_mode.findData("hidden")
                if idx >= 0:
                    self.tray.panel.pet_mode.blockSignals(True)
                    self.tray.panel.pet_mode.setCurrentIndex(idx)
                    self.tray.panel.pet_mode.blockSignals(False)
            self.tray.message("余光", "桌宠已隐藏，提醒将改走托盘通知；可在控制面板恢复显示。")

    # ---------------------------------------------------------------- 绘制
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        if self.text:
            self._draw_bubble(p)

        # 动作包优先：画当前帧（脚底贴窗口底边、水平居中）
        if self._player is not None:
            pm = self._player.current()
            if pm is not None:
                self._draw_frame(p, pm)
                return

        if self._art is not None:
            self._draw_art(p)
            return

        walking = self.state == "walking"
        breathe = math.sin(self.phase) * 2.0
        bob = math.sin(self.gait) * 2.2 if walking else breathe * 0.4
        cx, cy = W // 2, 150 + bob
        r = 46

        # 影子
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 28))
        p.drawEllipse(QPoint(cx, int(cy + r + 8)), 34, 7)

        if walking:
            # 两条小短腿交替迈步（画在影子之后、身体之前，露出下沿）
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#D9A45B"))
            for i in (0, 1):
                lift = math.sin(self.gait + i * math.pi) * 7.0
                lx = cx - 24 + i * 36
                ly = cy + r * 0.92 - 8 - lift
                p.drawRoundedRect(int(lx), int(ly), 14, 18, 6, 6)

        # 身体
        grad = QColor(BODY)
        if self.state == "sleep":
            grad = QColor("#D9CDBA")
        p.setBrush(grad)
        p.drawEllipse(QPoint(cx, int(cy)), r, int(r * 0.92))
        p.setBrush(BODY_DARK)
        p.drawEllipse(QPoint(cx, int(cy + 20)), int(r * 0.55), int(r * 0.30))

        # 眼睛（目光跟着鼠标）
        blink = (int(self.phase * 3) % 37) == 0
        eye_y = int(cy - 6)
        look = self.mapFromGlobal(QCursor.pos())
        nx = max(-1.0, min(1.0, (look.x() - cx) / 90.0))
        ny = max(-1.0, min(1.0, (look.y() - cy) / 90.0))
        p.setBrush(INK)
        if blink or self.state == "sleep":
            pen = QPen(INK, 3, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(cx - 16, eye_y, cx - 6, eye_y)
            p.drawLine(cx + 6, eye_y, cx + 16, eye_y)
        else:
            p.setPen(Qt.NoPen)
            ox, oy = nx * 2.4, ny * 2.0
            p.drawEllipse(QPoint(cx - 11 + int(ox), eye_y + int(oy)), 5, 6)
            p.drawEllipse(QPoint(cx + 11 + int(ox), eye_y + int(oy)), 5, 6)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPoint(cx - 9 + int(ox), eye_y - 2 + int(oy)), 1.8, 2.0)
            p.drawEllipse(QPoint(cx + 13 + int(ox), eye_y - 2 + int(oy)), 1.8, 2.0)

        # 嘴
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(INK, 2, Qt.SolidLine, Qt.RoundCap))
        if self.state == "alert":
            p.setBrush(QColor("#C9705E"))                    # 张嘴说话
            p.drawEllipse(QPoint(cx, int(cy + 12)), 6, 6)
        elif self.state == "watching":
            p.drawArc(QRect(cx - 8, int(cy + 4), 16, 12), 180 * 16, 180 * 16)
        elif self.state == "sleep":
            p.drawLine(cx - 5, int(cy + 10), cx + 5, int(cy + 10))
        elif walking:
            p.drawArc(QRect(cx - 7, int(cy + 6), 14, 9), 200 * 16, 140 * 16)
        else:
            p.drawArc(QRect(cx - 8, int(cy + 6), 16, 10), 180 * 16, 180 * 16)

        # 腮红
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(235, 150, 120, 90))
        p.drawEllipse(QPoint(cx - 26, int(cy + 8)), 6, 4)
        p.drawEllipse(QPoint(cx + 26, int(cy + 8)), 6, 4)

    def _draw_frame(self, p: QPainter, pm: QPixmap) -> None:
        """动作包的一帧：脚底贴窗口底边、水平居中，脚下垫一点影子。"""
        size = pm.deviceIndependentSize()
        w = int(round(size.width()))
        h = int(round(size.height()))
        x = (self.width() - w) // 2
        y = self.height() - h

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 28))
        p.drawEllipse(QPoint(self.width() // 2, y + h - 4), max(14, w // 4), 6)

        dest = QRect(x, y, w, h)
        p.drawPixmap(dest, pm)

    def _draw_art(self, p: QPainter) -> None:
        """静态立绘：脚底贴窗口底边中心，脚下垫一点影子。"""
        aw, ah = self._art_size()
        x = (self.width() - aw) // 2
        y = self.height() - ah - 2

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 30))
        p.drawEllipse(QPoint(self.width() // 2, y + ah - 2), max(18, aw // 3), 7)

        p.drawPixmap(x, y, self._art)

    def _draw_bubble(self, p: QPainter) -> None:
        w = self.width()
        shown = self.text if len(self.text) <= 48 else (self.text[:47] + "…")
        rect = QRect(6, 4, w - 12, 80)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        p.setPen(QPen(QColor("#C2C9C1"), 1))
        p.setBrush(QColor(255, 255, 255, 250))
        p.drawPath(path)

        # 小尾巴
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 250))
        tri = QPainterPath()
        tri.moveTo(w / 2 - 7, 84)
        tri.lineTo(w / 2 + 7, 84)
        tri.lineTo(w / 2, 95)
        tri.closeSubpath()
        p.drawPath(tri)

        p.setPen(QColor("#171B21"))
        f = QFont("Microsoft YaHei", 9)
        p.setFont(f)
        p.drawText(rect.adjusted(10, 6, -10, -6),
                   Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, shown)
