# -*- coding: utf-8 -*-
"""入口：DPI → 配置 → 线程 → 事件循环（设计方案 15.3 / 15.5）。

三条线程各管一件事，互不阻塞：
  采集循环   5 秒一次，只做 IO，永远不等网络；
  分析线程   每分钟检查一次「有没有攒够一个批次」；
  日报线程   到点生成，失败也不影响主程序。
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback

from . import config, maintenance
from .analyze.aggregate import CONSUMING, fmt_duration
from .analyze.rules import RuleSet
from .analyze.scheduler import Scheduler
from .capture import shot as shotmod
from .capture import win as winmod
from .capture.store import Store, day_of
from .judge.engine import Judge
from .judge.intervene import Intervener
from .log import get, heartbeat, setup

log = get("main")

# 切窗口后标题要多久才算稳定。网页端（B 站这类 SPA）换标题常有 1~3 秒延迟，
# 太短会把上一个页面的标题记到新页面上。
TITLE_SETTLE_SEC = 3.0
# 一段活动结束后超过这个秒数就不再判定——避免拿很久以前的段落来提醒
JUDGE_STALE_SEC = 120


class App:
    def __init__(self, cfg: dict, ui: bool = False):
        self.cfg = cfg
        self.ui = ui
        winmod.enable_dpi_awareness()

        self.store = Store()
        self.rules = RuleSet()
        self.scheduler = Scheduler(cfg, self.store, self.rules)
        self.judge = Judge(cfg, self.store)
        self.intervener = Intervener(cfg, self.store, self.judge, self._notify)

        self.capturer = shotmod.Capturer(cfg)
        self.paused = False
        self._stop = False
        self._last_win: tuple | None = None
        self._key_changed_at = 0.0
        # 从库里续上上一张截图的时间：否则每次重启都会立刻补拍一张，
        # 把「10 分钟一张」变成「每次重启一张」。
        self._last_shot = float(self.store.last_shot_ts())
        self._shot_win = None          # 上一张截图拍的是哪个窗口
        self._last_report_day = str(self.store.kv_get("last_report_day", "") or "")
        self._stopped = False
        self.label_server = None

    # ---------------------------------------------------------------- 通知
    def _notify(self, level: int, text: str) -> None:
        if self.ui and self.bridge is not None:
            self.bridge.push(level, text)
        else:
            log.info("【提醒 L%d】%s", level, text)

    bridge = None

    # ---------------------------------------------------------------- 采集
    def tick(self, now: float | None = None) -> dict:
        now = float(now or time.time())
        cap = self.cfg["capture"]
        poll = int(cap.get("window_poll_sec", 5))
        self.store.kv_set("poll_sec", poll)

        idle = winmod.idle_seconds()
        if idle >= float(cap.get("idle_threshold_sec", 300)):
            self.store.insert_sample(int(now), "", "", None, None, idle=1)
            self._last_win = None
            heartbeat()
            return {"state": "idle", "idle": idle}

        win = winmod.foreground()
        if win is None:
            heartbeat()
            return {"state": "no-window"}

        priv = self.cfg["privacy"]
        if winmod.is_sensitive_proc(win.proc, priv.get("sensitive_procs", [])):
            self.store.insert_sample(int(now), win.proc, "<sensitive>", None, None,
                                     sensitive=1)
            heartbeat()
            return {"state": "sensitive", "proc": win.proc}

        title = winmod.masked_title(win.title, priv.get("sensitive_keywords", []))
        sensitive = 1 if title == "<sensitive>" else 0

        shot_path = None
        dhash = None
        if not sensitive and priv.get("mode") != "meta_only":
            due = (now - self._last_shot) >= float(cap.get("shot_interval_sec", 600))
            changed = (cap.get("shot_on_window_change", True)
                       and self._last_win is not None and win.key() != self._last_win)
            # 切过去停住了再补一张：volatile/unknown 窗口内容多变，缩短补拍冷却到 60s
            fast_settle = (self.rules.is_volatile(win.proc)
                           or self.rules.classify(win.proc, title, win.parent).category == "unknown")
            settle_gap = (float(cap.get("volatile_settle_gap_sec", 60))
                          if fast_settle else float(cap.get("shot_settle_gap_sec", 120)))
            settled = (cap.get("shot_on_window_settle", True)
                       and win.key() != self._shot_win
                       and (now - self._key_changed_at) >= 5
                       and (now - self._last_shot) >= settle_gap)
            if due or changed or settled:
                self._last_shot = now
                self._shot_win = win.key()
                if not cap.get("shot_fullscreen", False) and winmod.is_fullscreen(win.hwnd):
                    log.debug("全屏窗口跳过截图：%s", win.proc)
                else:
                    rect = None
                    if cap.get("crop_to_window", True):
                        rect = winmod.window_rect(win.hwnd)
                    got = self.capturer.shot(now, rect=rect)
                    if got:
                        shot_path, dhash = got

        # 标题稳定守卫：刚切过去的头几秒，窗口标题可能还是上一个页面的
        # （网页端换标题有延迟），这条采样照记，但标记 unsettled，分类时跳过。
        key = win.key()
        if key != self._last_win:
            self._key_changed_at = now
        settled = 1 if (now - self._key_changed_at) >= TITLE_SETTLE_SEC else 0

        sid = self.store.insert_sample(int(now), win.proc, title, shot_path, dhash,
                                       sensitive=sensitive, settled=settled,
                                       parent=win.parent)
        self._last_win = key
        heartbeat()
        return {"state": "ok", "proc": win.proc, "title": title,
                "shot": shot_path, "id": sid}

    def capture_loop(self) -> None:
        poll = int(self.cfg["capture"].get("window_poll_sec", 5))
        while not self._stop:
            if self.paused:
                self._sleep(2)
                continue
            t0 = time.time()
            try:
                r = self.tick()
                if r.get("state") == "ok" and r.get("shot"):
                    log.info("采样 %s | %s", r["proc"], r["title"][:40])
            except Exception:
                log.error("采集异常：%s", traceback.format_exc(limit=2))
            elapsed = time.time() - t0
            time.sleep(max(0.2, poll - elapsed))

    # ---------------------------------------------------------------- 分析
    def analysis_loop(self) -> None:
        while not self._stop:
            try:
                n = self.scheduler.run()
                if n:
                    log.info("完成 %d 个批次", n)
                # 当时没补上的洞（网络抖动 / 模型答非所问）过一会儿再试一次
                try:
                    self.scheduler.fill_unknowns()
                except Exception:
                    log.debug("补洞失败，下轮再试", exc_info=True)
                self._maybe_judge()
            except Exception:
                log.error("分析异常：%s", traceback.format_exc(limit=2))
            self._sleep(60)

    def _maybe_judge(self, now: int | None = None) -> None:
        now = int(now or time.time())

        # 快轨（离题提醒）：不等待 15 分钟 VLM 批次，直接用最近 30 分钟采样的本地规则滑窗
        tail = self.scheduler.live_tail_block(now=now)
        if tail and now - int(tail["end_ts"]) <= JUDGE_STALE_SEC \
                and tail["category"] in CONSUMING:
            self.intervener.check(tail, now)
            return

        # 慢轨（正向反馈）：仍基于落库的完整 block，确保长专注段起点不被滑窗截断
        day = day_of(now)
        blocks = self.store.blocks(day)
        if not blocks:
            return
        last = dict(blocks[-1])
        if now - int(last["end_ts"]) > JUDGE_STALE_SEC:
            return
        if last["category"] == "deep_work":
            try:
                self.intervener.praise(last, now)
            except Exception:
                log.debug("正向反馈失败，忽略")

    # ---------------------------------------------------------------- 日报
    def _report_hm(self) -> tuple[int, int]:
        try:
            hh, mm = (int(x) for x in str(self.cfg["report"].get("time", "22:00")).split(":")[:2])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return hh, mm
        except Exception:
            pass
        return 22, 0

    def report_loop(self) -> None:
        while not self._stop:
            try:
                day = day_of(time.time())
                hh, mm = self._report_hm()
                now = time.localtime()
                if (now.tm_hour, now.tm_min) >= (hh, mm) and self._last_report_day != day:
                    from .report.render import render_day
                    # 出日报前先让模型复核一遍：低置信度重判 + 规则巡检 + 目标匹配
                    self._auto_review(day)
                    path = render_day(self.cfg, self.store, day, ruleset=self.rules)
                    self._last_report_day = day
                    self.store.kv_set("last_report_day", day)
                    log.info("日报完成：%s", path)
                    self.notify("今日日报", self._digest(day))
                    self.maintenance()
                    # 周报/月报跟着日报一起出、一起提醒
                    self._maybe_period_reports(now)
            except Exception:
                log.error("日报异常：%s", traceback.format_exc(limit=2))
            self._sleep(60)

    def _maybe_period_reports(self, now: time.struct_time) -> None:
        """周末出周报、月末出月报；错过也会在下次启动时补上，同一周期只做一次。"""
        from datetime import date, datetime
        from .report.summary import (month_key, month_range, period_targets,
                                     render_period, week_key, week_range)

        today = date.today()
        weekly_day, monthly_day = period_targets(today, datetime.now(), self.cfg["report"])

        if self.store.kv_get("last_weekly") != week_key(weekly_day):
            s, e = week_range(weekly_day)
            if self._period_has_data(s, e):
                path = render_period(self.cfg, self.store, "weekly", weekly_day)
                log.info("周报完成：%s", path)
                self.notify("本周周报", f"{weekly_day.isoformat()} 这一周已汇总")
            self.store.kv_set("last_weekly", week_key(weekly_day))

        if self.store.kv_get("last_monthly") != month_key(monthly_day):
            s, e = month_range(monthly_day)
            if self._period_has_data(s, e):
                path = render_period(self.cfg, self.store, "monthly", monthly_day)
                log.info("月报完成：%s", path)
                self.notify("本月月报", f"{monthly_day.isoformat()} 这个月已汇总")
            self.store.kv_set("last_monthly", month_key(monthly_day))

    def notify(self, title: str, text: str) -> None:
        """发一条系统通知（托盘气泡）。无界面模式没有托盘，只写日志。"""
        bridge = getattr(self, "bridge", None)
        if bridge is not None:
            bridge.push(-2, f"{title}｜{text}")
        else:
            log.info("通知：%s｜%s", title, text)

    def _auto_review(self, day: str) -> None:
        """出日报前让模型复核一遍：低置信度重判、规则巡检、目标语义匹配。

        全部只改统计口径，失败就跳过，绝不让它挡住日报生成。
        """
        a = self.cfg["analyze"]
        if not a.get("auto_review", True):
            return
        try:
            self.scheduler.review_low_confidence(
                day, limit=int(a.get("review_limit", 12)))
            self.scheduler.inspect_rules(
                day, samples=int(a.get("rule_check_samples", 2)))
            self.scheduler.match_goal(day)
        except Exception:
            log.debug("自动复核失败（不影响日报）", exc_info=True)

    def _digest(self, day: str) -> str:
        """日报生成后给通知用的一行摘要。"""
        from .analyze.aggregate import metrics
        m = metrics([dict(b) for b in self.store.blocks(day)])
        return (f"{m['block_count']} 段 · 专注 {fmt_duration(m['focus_minutes'])} · "
                f"有效比 {m['effective_ratio'] * 100:.0f}%")

    def _period_has_data(self, start, end) -> bool:
        from datetime import timedelta
        d = start
        while d <= end:
            if self.store.blocks(d.isoformat()):
                return True
            d += timedelta(days=1)
        return False

    def _sleep(self, sec: float) -> None:
        end = time.time() + sec
        while not self._stop and time.time() < end:
            time.sleep(min(1.0, end - time.time()))

    # ---------------------------------------------------------------- 维护
    def maintenance(self) -> None:
        """保留策略：截图默认 7 天、明细 30 天（14.4）。启动时和每天出完日报后各跑一次。"""
        if not self.cfg["retention"].get("auto_clean", True):
            return
        try:
            res = maintenance.clean_all(self.cfg, self.store)
            if res["shot_days_removed"] or res["samples_removed"] or res["log_files_removed"]:
                log.info("清理：%d 个截图目录、%d 个日志、%d 条明细，释放 %s",
                         res["shot_days_removed"], res["log_files_removed"],
                         res["samples_removed"], maintenance.human_size(res["freed_bytes"]))
        except Exception as exc:
            log.warning("清理失败（不影响采集）：%s", exc)

    def apply_runtime_settings(self) -> None:
        """偏好设置保存后立即同步给运行中的调度器与桌宠。"""
        self.scheduler.reload_config()
        pet = getattr(self, "pet", None)
        if pet is not None and hasattr(pet, "set_wander"):
            pet.set_wander(bool(self.cfg["ui"].get("pet_wander", False)))

    def resolve_exempt_target(self, now: int | None = None) -> tuple[str, str, str] | None:
        """解析「我在做正事（今日免打扰）」的目标 (proc, keyword, label)。

        优先锁定最近 10 分钟内触发提醒的窗口，避免右键点桌宠时抓到桌宠自身；
        独立软件按整进程豁免，浏览器 / volatile 多用途进程按「进程 + 标题关键词」豁免。
        """
        from .analyze.rules import extract_keyword

        now_ts = int(now or time.time())
        self_procs = ("python.exe", "pythonw.exe")

        proc, title = "", ""
        last_alert = getattr(self.intervener, "last_alert_target", None)
        if isinstance(last_alert, dict) and last_alert.get("proc") \
                and now_ts - int(last_alert.get("ts") or 0) <= 600:
            proc = str(last_alert.get("proc") or "").strip()
            title = str(last_alert.get("title") or "").strip()

        if not proc:
            row = self.store.latest_sample(max_age_sec=600, exclude_procs=self_procs)
            if row is not None:
                proc = (row["proc"] or "").strip()
                title = (row["title"] or "").strip()

        if not proc:
            return None

        need_kw = self.rules.is_multi_purpose(proc)
        kw = extract_keyword(title) if (need_kw and title) else ""
        label_txt = f"{proc} · {kw}" if kw else proc
        return proc, kw, label_txt

    def exempt_current_today(self, now: int | None = None) -> dict | None:
        target = self.resolve_exempt_target(now)
        if not target:
            return None
        proc, kw, _ = target
        return self.judge.add_today_exempt(proc, keyword=kw, now=now)

    def clear_today_exempt(self, now: int | None = None) -> int:
        return self.judge.clear_today_exempt(now)

    def current_activity_summary(self) -> str:
        """控制面板底部单行实时状态：最近采集到的窗口与当前规则归类。"""
        from .analyze.aggregate import label as cat_label

        if self.paused:
            return "当前：已暂停采集"
        row = self.store.latest_sample(max_age_sec=180)
        if row is None:
            return "当前：等待首次采集…"
        if row["idle"]:
            return "当前：空闲（未操作）"
        if row["sensitive"] or (row["title"] or "") == "<sensitive>":
            return "当前：敏感窗口（不记录细节）"
        proc = (row["proc"] or "").strip()
        if not proc:
            return "当前：等待前台窗口…"
        parent = row["parent"] if "parent" in row.keys() else ""
        hit = self.rules.classify(proc, row["title"] or "", parent or "")
        return f"当前：{proc} · {cat_label(hit.category)}"

    # ---------------------------------------------------------------- 启停
    def start(self) -> None:
        import threading
        from .label_server import LabelServer

        self.maintenance()
        port = int(self.cfg.get("report", {}).get("label_port", 18923))
        self.label_server = LabelServer(self.store, self.rules, port=port, cfg=self.cfg)
        self.label_server.start()
        self.threads = [
            threading.Thread(target=self.capture_loop, name="capture", daemon=True),
            threading.Thread(target=self.analysis_loop, name="analyze", daemon=True),
            threading.Thread(target=self.report_loop, name="report", daemon=True),
        ]
        for t in self.threads:
            t.start()
        log.info("余光已启动（%d 条默认规则 + %d 条个人规则，采集间隔 %ss）",
                 len(self.rules.rules), len(self.rules.user_rules),
                 self.cfg["capture"]["window_poll_sec"])

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._stop = True
        if self.label_server is not None:
            self.label_server.stop()
            self.label_server = None
        self.capturer.close()
        for t in getattr(self, "threads", []):
            t.join(timeout=2)
        self.store.close()
        log.info("余光已退出")


# -------------------------------------------------------------------- CLI
def _cmd_unknown(store, days: int = 2) -> None:
    """把「未识别」的窗口按出现次数排出来，方便照着补规则。"""
    import collections
    from .analyze.rules import RuleSet
    from .capture.store import day_bounds, day_of

    rs = RuleSet()
    poll = int(store.kv_get("poll_sec", 5) or 5)
    rows = []
    now = time.time()
    for i in range(max(1, days)):
        rows += store.samples(*day_bounds(day_of(now - i * 86400)))

    counter: collections.Counter = collections.Counter()
    for r in rows:
        if r["idle"] or r["sensitive"] or not (r["proc"] or ""):
            continue
        hit = rs.classify(r["proc"], r["title"] or "")
        if hit.category == "unknown" and not hit.sensitive:
            counter[((r["proc"] or "").lower(), (r["title"] or "").strip()[:64])] += 1

    total = sum(counter.values())
    print(f"最近 {days} 天：未识别采样 {total} 条，涉及 {len(counter)} 个窗口\n")
    if not counter:
        print("没有未识别的窗口，规则覆盖得挺好。")
        return
    print(f"{'条数':>5} {'约分钟':>7}  进程 / 标题")
    for (proc, title), n in counter.most_common(20):
        print(f"{n:>5} {n * poll / 60:>7.0f}  {proc} | {title}")
    print("\n可追加进本机个人规则 focuspet/data/user_rules.yaml（或在桌面「纠错与习惯」里添加），然后：")
    print("  python -m focuspet --reclassify <日期>   # 让历史数据也用上新规则")


def _title_head(title: str) -> str:
    """浏览器标题里取「页面名」：`飞书文档 - Google Chrome` → `飞书文档`。"""
    parts = [p.strip() for p in title.replace("—", "-").split(" - ") if p.strip()]
    if len(parts) >= 2:
        return parts[-2] if parts[-1].lower().find("chrome") >= 0 or len(parts) > 2 else parts[0]
    return parts[0] if parts else ""


def _cmd_suggest_rules(store, days: int = 7) -> None:
    """把「规则没认出来、被模型补上」的窗口归纳成候选规则（只打印，不写文件）。"""
    import collections

    browsers = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}
    rows = store.vlm_unknowns(days)
    if not rows:
        print(f"最近 {days} 天没有需要模型补的未知窗口——规则覆盖得挺好。")
        return

    groups: dict[tuple, dict] = {}
    for r in rows:
        proc = (r["proc"] or "").strip()
        if not proc or not r["category"] or r["category"] == "unknown":
            continue        # 模型也没认出来的，别拿去生成规则
        head = _title_head(r["title"] or "") if proc.lower() in browsers else ""
        key = (proc.lower(), r["category"], head)
        g = groups.setdefault(key, {"proc": proc, "category": r["category"], "n": 0, "conf": 0.0,
                                    "act": collections.Counter(), "title": r["title"] or ""})
        g["n"] += 1
        g["conf"] += float(r["confidence"] or 0)
        if r["activity"]:
            g["act"][r["activity"]] += 1

    cands = [g for g in groups.values() if g["n"] >= 3]
    cands.sort(key=lambda g: -g["n"])

    print(f"最近 {days} 天：模型补了 {len(rows)} 个未知窗口，"
          f"归纳出 {len(cands)} 条候选规则（出现 ≥3 次才算）\n")
    if not cands:
        print("次数还不够，再攒几天。")
        return

    print(f"{'次数':>4} {'置信度':>6}  进程 / 分类")
    for g in cands:
        head = f" 「{g['title'][:24]}」" if g["title"] else ""
        print(f"{g['n']:>4} {g['conf'] / g['n']:>6.2f}  "
              f"{g['proc']:<24} {g['category']}{head}")

    print("\n确认无误的话，可放进本机个人规则 focuspet/data/user_rules.yaml：\n")
    stamp = time.strftime("%Y%m%d")
    for i, g in enumerate(cands, 1):
        act = g["act"].most_common(1)[0][0] if g["act"] else "未识别"
        head = _title_head(g["title"]) if g["proc"].lower() in browsers else ""
        when = f'{{proc: ["{g["proc"]}"]'
        if head:
            when += f', title_contains: ["{head}"]'
        when += "}"
        print(f"  - id: learned_{stamp}_{i}")
        print(f"    note: 模型归纳：{g['proc']} 出现 {g['n']} 次，均判 {g['category']}")
        print(f"    when: {when}")
        print(f"    then: {{category: {g['category']}, weight: 0.7, activity: {act}}}")
    print("\nweight 给 0.7 是故意的：落在「规则 + 模型交叉验证」那一档，"
          "不会直接当成 0.9 的硬结论。")


def _cmd_reclassify(cfg, store, day: str) -> int:
    """用当前规则重跑某一天：只重算 analysis / block，采样和截图不动。"""
    from .analyze.scheduler import Scheduler
    from .capture.store import day_bounds, day_of

    sched = Scheduler(cfg, store)
    start, end = day_bounds(day)
    limit = min(end, int(time.time())) if day == day_of(time.time()) else end
    store._exec("DELETE FROM analysis WHERE date = ?", (day,))
    store._exec("DELETE FROM block WHERE date = ?", (day,))
    batches = 0
    ws = start
    while ws + sched.batch_sec <= limit:
        if sched.process_window(ws, ws + sched.batch_sec):
            batches += 1
        ws += sched.batch_sec
    blocks = sched.rebuild(day)
    print(f"{day} 重新分类完成：{batches} 个批次 → {len(blocks)} 段时间块")
    return 0


def _summary(cfg, store, day: str) -> str:
    from .analyze.aggregate import metrics
    blocks = [dict(b) for b in store.blocks(day)]
    m = metrics(blocks)
    return (f"{day}：{m['block_count']} 段，专注 {fmt_duration(m['focus_minutes'])}，"
            f"消耗 {fmt_duration(m['consumption_minutes'])}，切换 {m['switches']} 次，"
            f"有效比 {m['effective_ratio'] * 100:.0f}%")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="focuspet", description="余光 · 屏幕行为监测与桌宠提醒")
    p.add_argument("--demo", action="store_true", help="造一天演示数据并生成日报")
    p.add_argument("--report", nargs="?", const="today", metavar="YYYY-MM-DD",
                   help="重新生成某天的日报并用浏览器打开（同日旧版会被覆盖）")
    p.add_argument("--unknown", nargs="?", const=2, type=int, metavar="DAYS",
                   help="列出最近 N 天里被判为「未识别」的窗口，用来补规则（默认 2 天）")
    p.add_argument("--suggest-rules", nargs="?", const=7, type=int, metavar="DAYS",
                   help="把模型补过的未知窗口归纳成候选规则（默认最近 7 天，只打印不写文件）")
    p.add_argument("--fill-unknown", nargs="?", const=2, type=int, metavar="HOURS",
                   help="把最近 N 小时仍为「未识别」的窗口重跑一遍（会再调一次模型，默认 2 小时）")
    p.add_argument("--review", nargs="?", const="today", metavar="DATE",
                   help="把当天低置信度（<0.6）的段交给模型重判（默认今天）")
    p.add_argument("--rule-check", nargs="?", const="today", metavar="DATE",
                   help="抽几段「规则很自信」的段让模型复核，冲突只记录不改")
    p.add_argument("--match-goal", nargs="?", const="today", metavar="DATE",
                   help="让模型按今日目标重判各时间块的 on_task")
    p.add_argument("--reclassify", nargs="?", const="today", metavar="YYYY-MM-DD",
                   help="用当前规则重跑某天的分类（默认今天），历史时间块会更新")
    p.add_argument("--export-golden", nargs="?", const=100, type=int, metavar="N",
                   help="从真实数据库分层抽样导出 N 条金标草稿（默认 100 条）")
    p.add_argument("--force-golden", action="store_true",
                   help="配合 --export-golden：允许覆盖已有的金标文件")
    p.add_argument("--eval-golden", nargs="?", const="default", metavar="PATH",
                   help="用当前规则离线评测金标集准确率并输出报告")
    p.add_argument("--with-vlm", action="store_true",
                   help="配合 --eval-golden：启用 rules+vlm 混合评测（会按配置调用视觉模型）")
    p.add_argument("--save-baseline", action="store_true",
                   help="配合 --eval-golden：将本次评测结果保存为对比基线")
    p.add_argument("--import-golden", metavar="PATH",
                   help="从日报导出的标注 JSON 批量导入到金标集")
    p.add_argument("--render-all-reports", action="store_true",
                   help="重新渲染库里所有日期的每日账单 HTML（接入本地标注控件）")
    p.add_argument("--label-server", action="store_true",
                   help="前台启动本地每日账单标注 HTTP 服务（默认 127.0.0.1:18923）")
    p.add_argument("--weekly", action="store_true", help="生成本周周报并打开")
    p.add_argument("--monthly", action="store_true", help="生成本月月报并打开")
    p.add_argument("--no-open", action="store_true",
                   help="配合 --report/--weekly/--monthly：只生成不打开浏览器")
    p.add_argument("--once", action="store_true", help="只采集一次，用于验证环境")
    p.add_argument("--headless", action="store_true", help="不启动托盘和桌宠")
    p.add_argument("--panel", action="store_true",
                   help="启动后直接打开控制面板（桌面快捷方式用）")
    p.add_argument("--duration", type=int, default=0,
                   help="跑够这么多秒就退出，用于验证环境")
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup(args.verbose)
    cfg = config.load()

    if args.demo:
        from .demo import open_demo_store, run as run_demo
        store = open_demo_store()          # 独立的 demo.db，不碰真实数据
        info = run_demo(cfg, store, None)
        print(f"演示完成：{info['day']} · {info['batches']} 批 · "
              f"{info['blocks']} 段 · {info['samples']} 条采样")
        print(f"日报：{info['report']}")
        print(_summary(cfg, store, info["day"]))
        store.close()
        return 0

    if args.report:
        from datetime import datetime as _dt
        from .report.render import render_day
        day = day_of(time.time()) if args.report == "today" else args.report
        try:
            _dt.strptime(day, "%Y-%m-%d")
        except ValueError:
            print(f"日期格式错误（需要 YYYY-MM-DD）：{day}")
            return 1
        store = Store()
        path = render_day(cfg, store, day, open_browser=not args.no_open)
        print(_summary(cfg, store, day))
        print(f"日报：{path}")
        store.close()
        return 0

    if args.unknown:
        store = Store()
        _cmd_unknown(store, args.unknown)
        store.close()
        return 0

    if args.suggest_rules:
        store = Store()
        _cmd_suggest_rules(store, args.suggest_rules)
        store.close()
        return 0

    if args.fill_unknown:
        store = Store()
        sched = Scheduler(cfg, store)
        n = sched.fill_unknowns(hours=args.fill_unknown, force=True)
        left = [b for b in store.blocks(day_of(time.time())) if b["category"] == "unknown"]
        print(f"补洞：重跑 {n} 个窗口，今天还剩 {len(left)} 段未识别")
        store.close()
        return 0

    if args.review or args.rule_check or args.match_goal:
        store = Store()
        sched = Scheduler(cfg, store)
        raw = args.review or args.rule_check or args.match_goal
        day = day_of(time.time()) if raw == "today" else raw
        if args.review:
            print(f"低置信度复核：改了 {sched.review_low_confidence(day)} 段")
        if args.rule_check:
            print(f"规则巡检：发现 {sched.inspect_rules(day)} 处冲突")
        if args.match_goal:
            print(f"目标匹配：更新了 {sched.match_goal(day)} 个时间块")
        store.close()
        return 0

    if args.reclassify:
        store = Store()
        day = day_of(time.time()) if args.reclassify == "today" else args.reclassify
        _cmd_reclassify(cfg, store, day)
        store.close()
        return 0

    if args.export_golden:
        from .analyze import golden
        store = Store()
        try:
            info = golden.export_draft(
                store, RuleSet(), count=args.export_golden, overwrite=args.force_golden
            )
            strata_str = "，".join(f"{k}:{v}" for k, v in info["strata"].items())
            print(f"金标草稿已导出：{info['path']}（共 {info['count']} 条，分层：{strata_str}）")
        except FileExistsError as exc:
            print(str(exc))
        finally:
            store.close()
        return 0

    if args.eval_golden:
        from .analyze import golden, vlm
        if args.with_vlm and not vlm.enabled(cfg):
            print("未启用视觉模型或未设置 API Key，无法使用 --with-vlm。")
            return 1
        gpath = None if args.eval_golden == "default" else args.eval_golden
        try:
            res = golden.evaluate(
                golden_path=gpath,
                ruleset=RuleSet(),
                cfg=cfg,
                with_vlm=args.with_vlm,
                save_baseline=args.save_baseline,
            )
            print(golden.format_report(res))
        except FileNotFoundError:
            print("未找到金标文件，请先运行 python -m focuspet --export-golden 生成草稿。")
        return 0

    if args.import_golden:
        from .analyze import golden
        store = Store()
        try:
            res = golden.import_labels(store, RuleSet(), args.import_golden)
            print(f"导入完成：新增/更新 {res['imported']} 条，当前总计已标 {res['total_labeled']} 条")
        finally:
            store.close()
        return 0

    if args.render_all_reports:
        from .report.render import render_day
        store = Store()
        try:
            with store._lock:
                days = [r["date"] for r in store.conn.execute(
                    "SELECT DISTINCT date FROM block ORDER BY date"
                )]
            for d in days:
                render_day(cfg, store, d, open_browser=False)
            print(f"已刷新 {len(days)} 天的每日账单：{', '.join(days)}")
        finally:
            store.close()
        return 0

    if args.label_server:
        from .label_server import LabelServer
        store = Store()
        port = int(cfg.get("report", {}).get("label_port", 18923))
        srv = LabelServer(store, RuleSet(), port=port, cfg=cfg)
        if not srv.start():
            store.close()
            return 1
        print(f"本地标注服务运行中：http://127.0.0.1:{srv.port}（按 Ctrl+C 停止）")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            srv.stop()
            store.close()
        return 0

    if args.weekly or args.monthly:
        from .report.summary import render_period
        store = Store()
        kind = "weekly" if args.weekly else "monthly"
        path = render_period(cfg, store, kind, open_browser=not args.no_open)
        print(f"{'周报' if kind == 'weekly' else '月报'}：{path}")
        store.close()
        return 0

    # 单实例：先抢锁。抢不到说明已有实例在跑，去唤起它然后自己退出，
    # 避免连点快捷方式开出第二份（内存翻倍、样本重复记录）。
    import atexit
    from . import ipc, singleton
    if not singleton.acquire():
        woke = False
        for _ in range(10):
            if ipc.request_show(timeout=0.5):
                woke = True
                break
            time.sleep(0.2)
        print("余光已经在后台运行，已唤起控制面板。" if woke
              else "余光已经在后台运行（没能唤起，可能正在启动）。")
        return 0
    atexit.register(singleton.release)

    app = App(cfg, ui=not args.headless)

    if args.once:
        r = app.tick()
        print("采样：", r)
        app.store.close()
        return 0

    if args.duration:
        app.ui = False
        app.start()
        log.info("试跑 %d 秒…", args.duration)
        count = 0
        try:
            time.sleep(args.duration)
        finally:
            count = app.store.sample_count(day_of(time.time()))
            app.stop()
        print(f"试跑结束：今日采样 {count} 条")
        return 0

    if args.headless:
        app.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            app.stop()
        return 0

    try:
        from .ui.tray import run_ui
        return run_ui(app, show_panel=args.panel)
    except ImportError:
        log.warning("PySide6 不可用，退回无界面模式")
        args.headless = True
        app.ui = False
        app.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            app.stop()
        return 0


if __name__ == "__main__":
    sys.exit(main())
