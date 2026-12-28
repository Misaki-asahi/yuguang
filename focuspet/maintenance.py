# -*- coding: utf-8 -*-
"""数据清理：截图、日志、采样明细（设计方案 14.4 保留策略）。

默认只留一周的截图——那是磁盘大头。明细留在库里更久（几十 MB 而已），
但都可以在设置面板里改。删之前一律校验路径前缀，防止配置写错删到别处。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config
from .log import get

log = get("maint")
_MAINT_LOCK = threading.Lock()
# 报告 HTML 读写共享锁：防止后台保留清理 detach_* 与 render_day 并发覆盖同一份日报
REPORT_IO_LOCK = threading.RLock()


def _tree_size(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def detach_shot_refs(day: str) -> int:
    """删截图前先把当天日报里的 <img> 换成占位说明，避免历史报表里一堆断图。

    报告是自包含 HTML，只替换我们自己生成的 img 标签，别的一概不动。
    """
    report = Path(config.REPORTS) / f"{day}.html"
    with REPORT_IO_LOCK:
        if not report.exists():
            return 0
        try:
            text = report.read_text(encoding="utf-8")
        except OSError:
            return 0
        pattern = re.compile(
            r'<img\b[^>]*\bsrc="\.\./(?:shots/' + re.escape(day) + r'/|golden_shots/' + re.escape(day) + r'_)[^"]*"[^>]*>'
            r'(?:\s*<p\b[^>]*class="shot-cap"[^>]*>.*?</p>|\s*<p style="margin-top:6px[^"]*">.*?</p>)?',
            re.S,
        )
        new, n = pattern.subn('<div class="none">截图已按保留策略清理</div>', text)
        if n:
            tmp = report.with_name(f".{report.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(new, encoding="utf-8")
            os.replace(tmp, report)
            log.info("%s 的日报里有 %d 张截图被清理，已替换为说明", day, n)
        return n


def clean_shots(days: int, base: Path | None = None) -> tuple[int, int]:
    """删掉超过 days 天的截图目录，返回 (目录数, 释放字节)。"""
    base = Path(base or config.SHOTS)
    if not base.exists():
        return 0, 0
    cutoff = time.time() - days * 86400
    dirs = 0
    freed = 0
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        try:
            if d.stat().st_mtime >= cutoff:
                continue
        except OSError:
            continue
        try:
            d.resolve().relative_to(base.resolve())
        except ValueError:
            log.warning("拒绝删除越界路径：%s", d)
            continue
        detach_shot_refs(d.name)          # 先断开日报引用，再删
        freed += _tree_size(d)
        shutil.rmtree(d, ignore_errors=True)
        dirs += 1
    return dirs, freed


def clean_logs(days: int) -> tuple[int, int]:
    """轮转日志由 handler 自己按 7 份滚动，这里兜底清更老的残档。"""
    base = Path(config.LOGS)
    if not base.exists():
        return 0, 0
    cutoff = time.time() - days * 86400
    files = 0
    freed = 0
    for f in base.glob("focuspet.log.*"):
        try:
            if f.stat().st_mtime >= cutoff:
                continue
            freed += f.stat().st_size
            f.unlink()
            files += 1
        except OSError:
            continue
    return files, freed


def detach_golden_shot_ref(filename: str) -> int:
    """删除单张过期归档图前，断开对应日期历史日报中对该 golden_shots/ 文件的引用。"""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})_", str(filename or ""))
    if not m:
        return 0
    day = m.group(1)
    report = Path(config.REPORTS) / f"{day}.html"
    with REPORT_IO_LOCK:
        if not report.exists():
            return 0
        try:
            text = report.read_text(encoding="utf-8")
        except OSError:
            return 0
        pattern = re.compile(
            r'<img\b[^>]*\bsrc="\.\./golden_shots/' + re.escape(filename) + r'"[^>]*>'
            r'(?:\s*<p\b[^>]*class="shot-cap"[^>]*>.*?</p>|\s*<p style="margin-top:6px[^"]*">.*?</p>)?',
            re.S,
        )
        new, n = pattern.subn('<div class="none">截图已按保留策略清理</div>', text)
        if n:
            tmp = report.with_name(f".{report.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(new, encoding="utf-8")
            os.replace(tmp, report)
        return n


def clean_golden_shots(days: int, base: Path | None = None) -> tuple[int, int]:
    """清理超过 days 天的校准归档截图（golden_shots/），遵循同一截图保留策略并断开日报引用。"""
    base = Path(base or (Path(config.DATA) / "golden_shots"))
    if not base.exists():
        return 0, 0
    cutoff = time.time() - days * 86400
    base_res = base.resolve()
    files = 0
    freed = 0
    for f in sorted(base.iterdir()):
        if not f.is_file():
            continue
        try:
            f.resolve().relative_to(base_res)
            if f.stat().st_mtime >= cutoff:
                continue
            detach_golden_shot_ref(f.name)
            freed += f.stat().st_size
            f.unlink()
            files += 1
        except (ValueError, OSError):
            continue
    return files, freed


def clean_demo_shots(days: int, base: Path | None = None) -> tuple[int, int]:
    """清理超过 days 天的演示占位图目录（shots-demo/），避免长期堆积。"""
    base = Path(base or (Path(config.DATA) / "shots-demo"))
    if not base.exists():
        return 0, 0
    cutoff = time.time() - days * 86400
    base_res = base.resolve()
    dirs = 0
    freed = 0
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        try:
            d.resolve().relative_to(base_res)
            if d.stat().st_mtime >= cutoff:
                continue
        except (ValueError, OSError):
            continue
        freed += _tree_size(d)
        shutil.rmtree(d, ignore_errors=True)
        dirs += 1
    return dirs, freed


def clean_all(cfg: dict, store=None) -> dict:
    """按配置清理一遍（互斥防并发清理碰撞），返回可读的结果。"""
    with _MAINT_LOCK:
        r = cfg["retention"]
        shots_days = int(r.get("shots_days", 7))
        logs_days = int(r.get("logs_days", 7))
        samples_days = int(r.get("samples_days", 30))

        d_shots, b_shots = clean_shots(shots_days)
        g_shots, b_gshots = clean_golden_shots(shots_days)
        dm_shots, b_dmshots = clean_demo_shots(shots_days)
        d_logs, b_logs = clean_logs(logs_days)
        samples = store.prune(samples_days) if store is not None else 0

        res = {
            "shot_days_removed": d_shots,
            "golden_shots_removed": g_shots,
            "demo_shots_removed": dm_shots,
            "log_files_removed": d_logs,
            "samples_removed": samples,
            "freed_bytes": b_shots + b_gshots + b_dmshots + b_logs,
            "kept_days": shots_days,
        }
        log.info("清理完成：%s", res)
        return res


def human_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"
