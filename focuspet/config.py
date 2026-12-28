# -*- coding: utf-8 -*-
"""配置加载与路径约定。

设计原则（见设计方案 15.4）：配置项控制在 20 项量级，全部有内置默认值；
config.yaml 缺失或损坏时用默认值重建，旧文件改名备份，绝不让程序起不来。
"""
from __future__ import annotations

import copy
import logging
import os
import shutil
import time
import uuid
from pathlib import Path

import yaml

_log = logging.getLogger("focuspet.config")

ROOT = Path(__file__).resolve().parent          # focuspet/
CONFIG_PATH = ROOT / "config.yaml"
RULES_PATH = ROOT / "config" / "rules.yaml"

DATA = ROOT / "data"
USER_RULES_PATH = DATA / "user_rules.yaml"
SHOTS = DATA / "shots"
REPORTS = DATA / "reports"
LOGS = DATA / "logs"
DB_PATH = DATA / "focuspet.db"
DEMO_DB = DATA / "demo.db"          # 演示数据单独一个库，绝不碰真实数据
HEARTBEAT = DATA / "heartbeat.txt"
PENDING_JSONL = DATA / "pending.jsonl"
GOLDEN_PATH = DATA / "golden.json"
GOLDEN_BASELINE = DATA / "golden_baseline.json"
GOLDEN_SHOTS = DATA / "golden_shots"

DEFAULTS = {
    "app": {
        "name": "余光",
        "version": "0.3.1",           # 跟 focuspet/__init__.py 的 __version__ 保持一致
    },
    "capture": {
        "window_poll_sec": 5,
        "shot_interval_sec": 600,      # 10 分钟一张（2026-11-06 从 60 秒放宽）
        "shot_on_window_change": False,  # 切窗口不再补拍，否则上面那个间隔形同虚设
        "idle_threshold_sec": 300,
        "max_shot_side": 1280,
        "crop_to_window": True,    # 只截前台窗口：同样 1280 像素，字清楚得多
        "shot_on_window_settle": True,   # 切窗口停住 5 秒补一张，免得图和进程对不上
        "shot_settle_gap_sec": 120,      # 补拍最小间隔
        "volatile_settle_gap_sec": 60,   # volatile/unknown 窗口切窗补拍最短间隔
        "shot_fullscreen": False,        # 默认跳过全屏防 DRM 黑屏，开启后由 is_black 兜底
        "jpeg_quality": 70,
        "screens": [1],
    },
    "analyze": {
        "batch_minutes": 15,
        "mode": "cloud",            # cloud | local | rules_only
        "endpoint": "",             # 兼容 OpenAI 协议的地址
        "model": "",
        "api_key_env": "FOCUSPET_KEY",
        "min_confidence": 0.6,
        "daily_budget_cny": 2.0,
        "max_tokens": 1024,         # 智谱 GLM-4V 系列上限就是 1024，写大了会被 400
        "trust_vlm_volatile": False, # 默认保护免费模型不把工作降级成 life/system；换强模型可开启
        "auto_review": True,        # 出日报前自动做一次模型复核/匹配
        "review_limit": 12,         # 低置信度复核每次最多几段
        "rule_check_samples": 2,    # 规则巡检每次抽几段
        "retry": 2,
        "timeout_sec": 30,
    },
    "judge": {
        "enabled": True,
        "off_task_minutes": 3,
        "cooldown_minutes": 10,
        "l2_daily_cap": 12,
        "l3_daily_cap": 5,
        "rest_minutes": 10,
        "escalate_after_minutes": [2, 3],
    },
    "privacy": {
        "mode": "masked",           # local | masked | meta_only
        "strip_crop": [0, 0, 1.0, 0.94],
        "sensitive_procs": [
            "KeePass.exe", "1Password.exe", "Bitwarden.exe", "KeePassXC.exe",
        ],
        "sensitive_keywords": ["密码", "转账", "支付", "身份证", "银行卡", "网银", "网上银行", "手机银行"],
    },
    "retention": {
        "shots_days": 7,          # 截图只留一周（磁盘大头）
        "samples_days": 30,       # 明细留久一点，几 MB 而已
        "logs_days": 7,
        "auto_clean": True,       # 启动时 + 每天出完日报后自动清
    },
    "ui": {
        "pet_mode": "top",        # top=始终置顶 / desktop=只在桌面显示 / hidden=不显示
        "pet_position": [1720, 900],
        "pet_scale": 1.0,
        "pet_wander": False,      # 默认钉在原地；想要它自己溜达就改成 true
        "pet_speed": 60,          # 踱步速度（像素/秒）
        "theme": "light",
        "autostart": True,
        "goal_presets": [
            {"label": "开发写代码", "text": "开发写代码", "kind": "work"},
            {"label": "学习查资料", "text": "学习查资料", "kind": "study"},
            {"label": "自由放松", "text": "自由放松", "kind": "leisure"},
        ],
    },
    "report": {
        "time": "22:00",
        "weekly_day": 6,           # 0=周一 … 6=周日，默认周日晚上出周报
        "open_browser": True,
        "browser": "",             # 留空则自动找 Edge / Chrome / Firefox
        "label_port": 18923,       # 本地每日账单标注服务端口（只监听 127.0.0.1）
    },
}


def _merge(base: dict, override: dict) -> dict:
    """递归合并配置；base 中为 dict 的段落若被非 dict 覆盖则保留默认并告警。"""
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if k in out and isinstance(out[k], dict):
            if isinstance(v, dict):
                out[k] = _merge(out[k], v)
            else:
                _log.warning("配置段落 %r 类型非法（期望映射），已保留默认配置", k)
        else:
            out[k] = v
    return out


def ensure_dirs() -> None:
    for d in (DATA, SHOTS, REPORTS, LOGS, RULES_PATH.parent):
        d.mkdir(parents=True, exist_ok=True)


def _sanitize_fields(cfg: dict) -> None:
    """校验关键嵌套字段的类型与范围，非法类型回退默认值，避免合法 YAML 类型写错导致启动崩溃。"""
    priv = cfg["privacy"]
    # sensitive_procs / sensitive_keywords 必须是字符串列表（防止写成单个字符串被按字符拆解）
    for key in ("sensitive_procs", "sensitive_keywords"):
        val = priv.get(key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            _log.warning("配置 privacy.%s 类型非法（期望字符串列表），已恢复默认", key)
            priv[key] = copy.deepcopy(DEFAULTS["privacy"][key])

    strip = priv.get("strip_crop")
    valid_strip = False
    if isinstance(strip, (list, tuple)) and len(strip) == 4:
        try:
            l, t, r, b = (float(x) for x in strip)
            if 0.0 <= l < r <= 1.0 and 0.0 <= t < b <= 1.0:
                priv["strip_crop"] = [l, t, r, b]
                valid_strip = True
        except (TypeError, ValueError):
            pass
    if not valid_strip:
        _log.warning("配置 privacy.strip_crop 无效，已恢复默认")
        priv["strip_crop"] = copy.deepcopy(DEFAULTS["privacy"]["strip_crop"])

    cap = cfg["capture"]
    screens = cap.get("screens")
    if not isinstance(screens, list) or not screens or not all(
        isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in screens
    ):
        _log.warning("配置 capture.screens 无效，已恢复默认")
        cap["screens"] = copy.deepcopy(DEFAULTS["capture"]["screens"])

    for sec, key, lo, hi, as_type in (
        ("capture", "window_poll_sec", 1, 60, int),
        ("capture", "shot_interval_sec", 10, 86400, int),
        ("capture", "idle_threshold_sec", 30, 7200, int),
        ("capture", "max_shot_side", 320, 4096, int),
        ("capture", "jpeg_quality", 20, 95, int),
        ("analyze", "batch_minutes", 1, 120, int),
        ("analyze", "max_tokens", 64, 16384, int),
        ("analyze", "daily_budget_cny", 0.0, 1000.0, float),
        ("retention", "shots_days", 1, 3650, int),
        ("retention", "samples_days", 1, 3650, int),
        ("retention", "logs_days", 1, 3650, int),
    ):
        raw_v = cfg[sec].get(key)
        try:
            if isinstance(raw_v, bool):
                raise ValueError("bool")
            num = as_type(raw_v)
            if not (lo <= num <= hi):
                raise ValueError("range")
            cfg[sec][key] = num
        except (TypeError, ValueError):
            _log.warning("配置 %s.%s 无效（%r），已恢复默认", sec, key, raw_v)
            cfg[sec][key] = DEFAULTS[sec][key]


def load(path: Path | str | None = None) -> dict:
    """读取配置；文件损坏或缺少显式隐私档时按 fail-closed 降为 meta_only。"""
    ensure_dirs()
    path = Path(path) if path else CONFIG_PATH
    if not path.exists():
        cfg = copy.deepcopy(DEFAULTS)
        save(cfg, path)
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        if not isinstance(raw, dict):
            raise ValueError("配置文件顶层必须是映射")
        cfg = _merge(DEFAULTS, raw)
        # 对已存在的配置文件，未显式声明合法 privacy.mode 一律 fail-closed 降为 meta_only，绝不默许外发
        raw_priv = raw.get("privacy")
        raw_priv_mode = (
            str(raw_priv.get("mode") or "").strip().lower()
            if isinstance(raw_priv, dict) and "mode" in raw_priv else ""
        )
        if raw_priv_mode not in ("masked", "local", "meta_only"):
            _log.warning("隐私档配置缺失或无效（%r），已按 fail-closed 降为 meta_only", raw_priv_mode)
            cfg["privacy"]["mode"] = "meta_only"
        else:
            cfg["privacy"]["mode"] = raw_priv_mode
        # analyze.mode 同样做大小写归一化与白名单校验，非法值 fail-closed 降为 rules_only
        a_mode = str(cfg.get("analyze", {}).get("mode") or "").strip().lower()
        if a_mode not in ("rules_only", "local", "cloud"):
            _log.warning("分析模式配置无效（%r），已按 fail-closed 降为 rules_only", a_mode)
            cfg["analyze"]["mode"] = "rules_only"
        else:
            cfg["analyze"]["mode"] = a_mode
        # 老配置只有 pet_enabled；迁移成三档 pet_mode（top / desktop / hidden）
        old_ui = raw.get("ui") if isinstance(raw.get("ui"), dict) else {}
        if "pet_mode" not in old_ui and "pet_enabled" in old_ui:
            cfg["ui"]["pet_mode"] = "top" if old_ui["pet_enabled"] else "hidden"
        _sanitize_fields(cfg)
        return cfg
    except Exception as exc:
        backup = path.with_suffix(f".broken-{time.strftime('%Y%m%d-%H%M%S')}.yaml")
        try:
            shutil.copy2(path, backup)
        except OSError:
            pass
        cfg = copy.deepcopy(DEFAULTS)
        # 配置文件损坏时采用 fail-closed：隐私档降为 meta_only，防止意外放开外发
        cfg["privacy"]["mode"] = "meta_only"
        save(cfg, path)
        _log.warning("配置文件解析失败（%s），已备份至 %s 并以 meta_only 隐私档重建", exc, backup.name)
        return cfg


def save(cfg: dict, path: Path | str | None = None) -> None:
    path = Path(path) if path else CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp, path)


def env_key(cfg: dict) -> str:
    """API Key 只从环境变量读，不写进配置文件（附录 C 的约定）。

    进程环境里没有时再读一次「用户环境变量」注册表：`setx` 之后 Explorer 未必
    刷新过自己的环境块，从快捷方式/开机自启拉起来的进程会拿不到 key。
    """
    name = cfg["analyze"].get("api_key_env", "FOCUSPET_KEY")
    val = (os.environ.get(name) or "").strip()
    if val:
        return val
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val = str(winreg.QueryValueEx(k, name)[0]).strip()
    except Exception:
        val = ""
    return val


def day_dir(day: str) -> Path:
    """截图按天归档：data/shots/YYYY-MM-DD/。"""
    p = SHOTS / day
    p.mkdir(parents=True, exist_ok=True)
    return p
