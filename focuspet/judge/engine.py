# -*- coding: utf-8 -*-
"""离题判定链（设计方案 3.2 / 3.3）。

整条链是「全否才退出」：任何一环不满足，就只记录、不提醒。
这不是保守，是唯一的活路——误报一次用户就关提醒，关掉提醒产品就死了。

判定模块自身出异常时返回「不判定」（9.2 的安全侧设计）：
宁可什么都不提醒，也不能因为 bug 疯狂弹窗。
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from ..analyze.aggregate import CONSUMING
from .. import goalkind


@dataclass
class Verdict:
    level: int
    reason: str
    rule_id: str = ""
    block_id: int | None = None
    seg_start: int = 0


QUIET = Verdict(0, "")


class Judge:
    def __init__(self, cfg: dict, store):
        self.cfg = cfg
        self.store = store
        self.j = cfg["judge"]

    # ---------------------------------------------------------------- 主入口
    def evaluate(self, block, now: int | None = None) -> Verdict:
        try:
            return self._chain(block, int(now or time.time()))
        except Exception:
            return QUIET

    def _chain(self, block, now: int) -> Verdict:
        if not self.j.get("enabled", True):
            return QUIET

        # 1) 会话门控：不在专注会话内，永不提醒
        goal = self.store.active_goal(now)
        if not goal:
            return QUIET

        # 1.5) 小休门控：用户主动点了「休息一下」，到期前绝不打扰
        if self.rest_remaining(now) > 0:
            return Verdict(0, "resting")

        # 2) 豁免名单：会议、白名单、临时豁免
        if self._exempt(block, now):
            return Verdict(0, "exempt")

        # 3) 元数据判定：只有明确的消耗类才继续
        cat = block["category"]
        if cat not in CONSUMING:
            return QUIET

        # 3.5) 目标本身就是「看课程视频 / 放松」这类消耗类活动时，不判跑偏。
        #      类型由用户声明（work/study/leisure/life），auto 时按关键词猜。
        kind = goal["kind"] if "kind" in goal.keys() else "auto"
        if goalkind.allows(kind, goal["text"], cat):
            return QUIET

        # 4) 置信度门槛
        conf = float(block["confidence"] or 0)
        if conf < 0.7:
            return QUIET

        # 5) 持续时长：只从「目标生效时刻」之后起算，绝不把声明目标前的消耗追溯算成离题
        block_start = int(block["start_ts"])
        goal_started = int(goal["started_ts"]) if "started_ts" in goal.keys() else 0
        eff_start = max(block_start, goal_started)
        dur_min = max(0.0, (int(block["end_ts"]) - eff_start) / 60.0)
        if dur_min < float(self.j.get("off_task_minutes", 3)):
            return QUIET

        # 6) 冷却期（所有消耗类共用按天状态与日上限，防止娱乐/无目的来回切让上限翻倍）。
        #    仅在同一连续离题段内升级；若中间切回过工作/空闲形成新离题段，冷却期内保持静音，
        #    过冷却期后再从 L1 重新起算，绝不跳升 L2/L3。
        cooldown = float(self.j.get("cooldown_minutes", 10)) * 60
        state = self.store.kv_get("cooldown:consuming", {}) or {}
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if state.get("day") != today:
            state = {"day": today}

        last_ts = int(state.get("last", 0))
        idle_gap = now - last_ts
        cap_l3 = int(self.j.get("l3_daily_cap", 5))
        cap_l2 = int(self.j.get("l2_daily_cap", 12))
        prev_seg_start = int(state.get("seg_start", 0))
        # 若新消耗段的起点晚于上次提醒时刻（说明中途离开过消耗类）或明显晚于上段起点，视为新离题段
        is_new_episode = bool(
            last_ts > 0 and (
                block_start > last_ts
                or (prev_seg_start > 0 and block_start - prev_seg_start > 90)
            )
        )
        if idle_gap >= cooldown:
            # 冷却期已过，作为新的一段离题重新从 L1 起算
            level = 1
        elif is_new_episode:
            # 冷却期内切回工作后再次开始娱乐：守住冷却静默，不沿用上一段进度跳升 L2/L3
            return Verdict(0, "cooldown")
        else:
            level = self._level(block, now, state)       # 同一段，最多升一级
            if level >= 3 and int(state.get("l3_today", 0)) >= cap_l3:
                level = 2
            if level == 2 and int(state.get("l2_today", 0)) >= cap_l2:
                level = 1
            if level <= int(state.get("last_level", 1)):
                return Verdict(0, "cooldown")

        # 7) 日上限兜底
        if level >= 3 and int(state.get("l3_today", 0)) >= cap_l3:
            level = 2
        if level == 2 and int(state.get("l2_today", 0)) >= cap_l2:
            level = 1
        if level <= 0:
            return QUIET

        return Verdict(level, f"{cat} 持续 {dur_min:.0f} 分钟",
                       rule_id=cat, block_id=block.get("id"), seg_start=block_start)

    # ---------------------------------------------------------------- 小休
    def rest_remaining(self, now: int | None = None) -> int:
        """返回小休还剩多少秒；0 表示未在小休中。"""
        now_ts = int(now or time.time())
        until = int(self.store.kv_get("rest_until", 0) or 0)
        return max(0, until - now_ts)

    def start_rest(self, minutes: float | None = None, now: int | None = None) -> int:
        """进入小休：minutes 默认取 judge.rest_minutes，返回截止时间戳。"""
        now_ts = int(now or time.time())
        mins = float(self.j.get("rest_minutes", 10) if minutes is None else minutes)
        until = now_ts + max(60, int(mins * 60))
        self.store.kv_set("rest_until", until)
        return until

    def end_rest(self) -> None:
        self.store.kv_set("rest_until", 0)

    # ---------------------------------------------------------------- 今日临时豁免
    def exempt_today_entries(self, now: int | None = None) -> list:
        today = time.strftime("%Y-%m-%d", time.localtime(int(now or time.time())))
        raw = self.store.kv_get(f"exempt:{today}", []) or []
        return list(raw) if isinstance(raw, list) else []

    def add_today_exempt(self, proc: str, keyword: str = "",
                         now: int | None = None) -> dict | None:
        """为今天添加一条临时免打扰：独立软件按进程，浏览器/volatile 按进程+关键词。"""
        proc_clean = (proc or "").strip()
        if not proc_clean:
            return None
        kw_clean = (keyword or "").strip()[:24]
        today = time.strftime("%Y-%m-%d", time.localtime(int(now or time.time())))
        key = f"exempt:{today}"
        items = self.exempt_today_entries(now)
        label_txt = f"{proc_clean} · {kw_clean}" if kw_clean else proc_clean
        entry = {"proc": proc_clean, "keyword": kw_clean, "label": label_txt}
        for existing in items:
            if isinstance(existing, dict):
                if (existing.get("proc") or "").lower() == proc_clean.lower() \
                        and (existing.get("keyword") or "").lower() == kw_clean.lower():
                    return existing
            elif isinstance(existing, str) and not kw_clean \
                    and existing.lower() == proc_clean.lower():
                return entry
        items.append(entry)
        self.store.kv_set(key, items)
        return entry

    def clear_today_exempt(self, now: int | None = None) -> int:
        today = time.strftime("%Y-%m-%d", time.localtime(int(now or time.time())))
        key = f"exempt:{today}"
        items = self.exempt_today_entries(now)
        self.store.kv_set(key, [])
        return len(items)

    # ---------------------------------------------------------------- 细节
    def _exempt(self, block, now: int) -> bool:
        if block.get("exempt"):
            return True
        # 临时豁免：今天这个应用（或浏览器特定标题）已被用户点过「我在做正事」
        exempt = self.exempt_today_entries(now)
        proc = (block.get("proc") or "").strip().lower()
        title = (block.get("title") or "").lower()
        for e in exempt:
            if isinstance(e, dict):
                ep = (e.get("proc") or "").strip().lower()
                ek = (e.get("keyword") or "").strip().lower()
                if not ep or ep != proc:
                    continue
                if not ek or ek in title:
                    return True
            elif isinstance(e, str) and e.strip():
                es = e.strip().lower()
                if es == proc or (title and es in title):
                    return True
        return False

    def _level(self, block, now: int, state: dict) -> int:
        """升级：L1 先响，2 分钟仍离题到 L2，3 分钟到 L3（3.5）。"""
        first = int(state.get("first_ts", 0))
        if not first:
            return 1
        elapsed_min = (now - first) / 60.0
        e1, e2 = (self.j.get("escalate_after_minutes") or [2, 3])[:2]
        if elapsed_min >= float(e2):
            return 3
        if elapsed_min >= float(e1):
            return 2
        return 1

    # ---------------------------------------------------------------- 记录
    def note_alert(self, verdict: Verdict, now: int | None = None) -> None:
        if verdict.level <= 0:          # 没提醒就不该留记录
            return
        now = int(now or time.time())
        key = "cooldown:consuming"
        state = self.store.kv_get(key, {}) or {}
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if state.get("day") != today:
            state = {"day": today}
        state["last"] = now
        if verdict.seg_start > 0:
            state["seg_start"] = int(verdict.seg_start)
        if verdict.level == 1:
            # 新的一段离题开始：重置起点与等级，避免继承当天前一次离题的进度
            state["first_ts"] = now
            state["last_level"] = 1
        else:
            state.setdefault("first_ts", now)
            state["last_level"] = max(int(state.get("last_level", 0)), verdict.level)
        if verdict.level == 2:
            state["l2_today"] = int(state.get("l2_today", 0)) + 1
        elif verdict.level >= 3:
            state["l3_today"] = int(state.get("l3_today", 0)) + 1
        self.store.kv_set(key, state)
        self.store.add_intervention(verdict.level, verdict.rule_id, verdict.reason, ts=now)
