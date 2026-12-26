# -*- coding: utf-8 -*-
"""段合并、时间块与指标（设计方案 12.2 / 12.3 / 12.4）。

这里不调用任何模型，纯本地计算——聚合层只负责「合并与计算」。
"""
from __future__ import annotations

# 一级分类：用于统计，颜色与网页账本（素纸账本）统一
CATEGORIES = {
    "deep_work":     {"label": "深度工作", "color": "#1B4965"},
    "shallow_work":  {"label": "浅层工作", "color": "#3B7EA1"},
    "learning":      {"label": "学习",     "color": "#2A8577"},
    "entertainment": {"label": "娱乐",     "color": "#C86416"},
    "aimless":       {"label": "无目的浏览", "color": "#DF9550"},
    "life":          {"label": "生活",     "color": "#7E997B"},
    "system":        {"label": "系统",     "color": "#B8C2CC"},
    "unknown":       {"label": "未识别",   "color": "#8E99A4"},
    "gap":           {"label": "未采集",   "color": "#CDD3CB"},
}
PRODUCTIVE = {"deep_work", "shallow_work", "learning"}
CONSUMING = {"entertainment", "aimless"}
# 空白不是「不知道」，是「没数据」：不参与任何比例，只画在时间轴上
EXCLUDED = {"gap"}


def label(cat: str) -> str:
    return CATEGORIES.get(cat, CATEGORIES["unknown"])["label"]


def color(cat: str) -> str:
    return CATEGORIES.get(cat, CATEGORIES["unknown"])["color"]


def same_kind(a: dict, b: dict) -> bool:
    """同类判定：deep_work 与 learning 视为同一件事的两面（查资料写代码）。"""
    if a["category"] == b["category"]:
        return True
    return a["category"] in ("deep_work", "learning") and b["category"] in ("deep_work", "learning")


def _dur(s: dict) -> int:
    return int(s["end_ts"]) - int(s["start_ts"])


LOCKED_SOURCES = {"manual", "user_rules", "sensitive"}


def _is_locked(seg: dict) -> bool:
    return bool(seg.get("locked") or seg.get("user_locked") or seg.get("sensitive")
                or (seg.get("source") or "") in LOCKED_SOURCES)


def merge_segments(segments: list[dict], gap: int = 180, min_len: int = 60) -> list[dict]:
    """相邻同类且间隔 <= gap 秒则合并；合并后短于 min_len 且紧邻（<= gap）的碎段并入邻居。

    硬约束：
    - 绝不跨越 > gap 秒的无人空白吸收短段，避免把数小时空白算进工作/消耗时长；
    - 绝不跨越 exempt 豁免边界，也不跨越 manual/user_rules/sensitive 受保护边界合并异类段。
    """
    if not segments:
        return []
    items = sorted((dict(s) for s in segments), key=lambda x: x["start_ts"])

    out: list[dict] = []
    for s in items:
        if out:
            last = out[-1]
            l_lock, s_lock = _is_locked(last), _is_locked(s)
            same_lock_and_src = (
                l_lock == s_lock
                and (not l_lock or (last.get("source") or "") == (s.get("source") or ""))
            )
            # 受保护段要求类别严格相等，防止人工改为 learning 后被 same_kind 吞回 deep_work；
            # 同时尊重 on_task 边界，避免中途声明或变更目标后前后段合并丢失 on_task
            cat_match = (last["category"] == s["category"]) if l_lock else same_kind(last, s)
            if (
                same_lock_and_src
                and cat_match
                and last.get("on_task") == s.get("on_task")
                and bool(last.get("exempt")) == bool(s.get("exempt"))
                and s["start_ts"] - last["end_ts"] <= gap
            ):
                d1, d2 = max(1, _dur(last)), max(1, _dur(s))
                c1 = float(last.get("confidence") or 0)
                c2 = float(s.get("confidence") or 0)
                last["confidence"] = round((c1 * d1 + c2 * d2) / (d1 + d2), 4)
                if _dur(s) > _dur(last) and s.get("activity"):
                    last["activity"] = s["activity"]
                last["end_ts"] = max(last["end_ts"], s["end_ts"])
                if not last.get("shot_ref"):
                    last["shot_ref"] = s.get("shot_ref")
                continue
        out.append(dict(s))

    # 二次清理：仅吸收在真实时间上紧邻（间隔 <= gap）且非受保护的短碎片
    i = 0
    while i < len(out):
        s = out[i]
        if _dur(s) >= min_len or len(out) == 1 or _is_locked(s):
            i += 1
            continue
        prev = out[i - 1] if i > 0 else None
        nxt = out[i + 1] if i + 1 < len(out) else None
        # 二次吸收绝不跨空白（> gap）、绝不跨 exempt/受保护边界，也不跨任意 on_task 目标边界
        if prev is not None and (
            s["start_ts"] - prev["end_ts"] > gap
            or bool(prev.get("exempt")) != bool(s.get("exempt"))
            or _is_locked(prev)
            or prev.get("on_task") != s.get("on_task")
        ):
            prev = None
        if nxt is not None and (
            nxt["start_ts"] - s["end_ts"] > gap
            or bool(nxt.get("exempt")) != bool(s.get("exempt"))
            or _is_locked(nxt)
            or nxt.get("on_task") != s.get("on_task")
        ):
            nxt = None
        if prev is None and nxt is None:
            i += 1
            continue

        if prev and nxt:
            p_same = same_kind(prev, s)
            n_same = same_kind(nxt, s)
            if p_same != n_same:
                pick_prev = p_same
            else:
                g_prev = max(0, s["start_ts"] - prev["end_ts"])
                g_nxt = max(0, nxt["start_ts"] - s["end_ts"])
                if g_prev != g_nxt:
                    pick_prev = g_prev < g_nxt
                else:
                    pick_prev = abs(_dur(prev) - _dur(s)) <= abs(_dur(nxt) - _dur(s))
        elif prev:
            pick_prev = True
        else:
            pick_prev = False

        host = prev if pick_prev else nxt
        if same_kind(host, s):
            d_host, d_s = max(1, _dur(host)), max(1, _dur(s))
            c_host = float(host.get("confidence") or 0)
            c_s = float(s.get("confidence") or 0)
            host["confidence"] = round((c_host * d_host + c_s * d_s) / (d_host + d_s), 4)

        if pick_prev:
            prev["end_ts"] = max(prev["end_ts"], s["end_ts"])
        else:
            nxt["start_ts"] = min(nxt["start_ts"], s["start_ts"])
            if not nxt.get("shot_ref"):
                nxt["shot_ref"] = s.get("shot_ref")
        out.pop(i)
        i = max(0, i - 1)
    return out


def attach_shots(segments: list[dict], samples: list) -> list[dict]:
    """给每个块挂一张代表性截图，并记下这张图拍的是哪个窗口。

    截图 10 分钟一张，而进程判定 5 秒一条，两者经常对不上——报告里就会出现
    「进程写编辑器、图里是聊天软件」。所以：优先挑**同一窗口**的图，同时把图的
    拍摄时刻和当时的前台进程一起记下来，让「图不对」这件事在报告里看得见。
    敏感窗口段绝不挂任何截图。
    """
    shots = sorted(((int(r["ts"]), r["shot"], (r["proc"] or ""))
                    for r in samples
                    if r["shot"] and not ("sensitive" in r.keys() and r["sensitive"])),
                   key=lambda x: x[0])
    if not shots:
        return segments

    for seg in segments:
        if (
            seg.get("sensitive")
            or (seg.get("source") or "") == "sensitive"
            or "敏感窗口" in str(seg.get("activity") or "")
        ):
            seg["shot_ref"] = None
            seg["shot_ts"] = None
            seg["shot_proc"] = None
            continue
        if seg.get("shot_ref"):
            continue
        start, end = int(seg["start_ts"]), int(seg["end_ts"])
        procs = [r["proc"] for r in samples
                 if start <= int(r["ts"]) < end and r["proc"]]
        dom = max(set(procs), key=procs.count) if procs else ""

        def pick(pool: list) -> tuple | None:
            inside = [s for s in pool if start <= s[0] < end]
            if inside:
                after = [s for s in inside if s[0] >= start + 3]
                return (after or inside)[0]
            near = [s for s in pool if start - 900 <= s[0] <= end + 900]
            if not near:
                return None
            mid = (start + end) // 2
            return min(near, key=lambda s: abs(s[0] - mid))

        same = [s for s in shots if dom and s[2].lower() == dom.lower()]
        hit = pick(same) or pick(shots)
        if hit:
            seg["shot_ref"], seg["shot_ts"], seg["shot_proc"] = hit[1], hit[0], hit[2]
    return segments


def to_blocks(segments: list[dict]) -> list[dict]:
    """规范成 block 表字段。"""
    blocks = []
    for s in segments:
        if _dur(s) <= 0:
            continue
        blocks.append({
            "start_ts": int(s["start_ts"]),
            "end_ts": int(s["end_ts"]),
            "category": s["category"],
            "activity": s.get("activity", ""),
            "on_task": s.get("on_task"),
            "confidence": float(s.get("confidence") or 0),
            "shot_ref": s.get("shot_ref"),
            "shot_ts": s.get("shot_ts"),
            "shot_proc": s.get("shot_proc"),
        })
    return blocks


def metrics(blocks: list[dict], idle_minutes: float = 0.0, has_goal: bool | None = None) -> dict:
    real = [b for b in blocks if b["category"] not in EXCLUDED]
    total = sum(_dur(b) for b in real) / 60.0
    by_cat: dict[str, float] = {}
    for b in real:
        by_cat[b["category"]] = by_cat.get(b["category"], 0.0) + _dur(b) / 60.0

    productive = sum(by_cat.get(c, 0.0) for c in PRODUCTIVE)
    consumption = sum(by_cat.get(c, 0.0) for c in CONSUMING)

    # 专注：连续 on_task 且 ≥ 25 分钟的 deep_work 段（25 分钟是进入状态的经验下限）
    focus = sum(_dur(b) / 60.0 for b in real
                if b["category"] == "deep_work" and b.get("on_task")
                and _dur(b) >= 25 * 60)

    switches = sum(1 for a, b in zip(real, real[1:]) if a["category"] != b["category"])
    # 空白段（idle / 断档）已经在 real 之外，所以这里不再二次扣减 idle
    awake = total
    ratio = (productive / awake) if awake > 0 else 0.0

    # 当天是否声明了目标：优先采纳显式 has_goal，避免声明目标但全天只用 life/system/unknown 时误报未声明
    goal_tracked = bool(has_goal) or any(b.get("on_task") is not None for b in real)

    return {
        "total_minutes": round(total, 1),
        "idle_minutes": round(idle_minutes, 1),
        "awake_minutes": round(awake, 1),
        "focus_minutes": round(focus, 1),
        "deep_minutes": round(by_cat.get("deep_work", 0.0), 1),
        "goal_tracked": goal_tracked,
        "productive_minutes": round(productive, 1),
        "consumption_minutes": round(consumption, 1),
        "switches": switches,
        "effective_ratio": round(ratio, 3),
        "by_category": {k: round(v, 1) for k, v in by_cat.items()},
        "block_count": len(blocks),
    }


def fmt_duration(minutes: float) -> str:
    m = int(round(minutes))
    if m <= 0:
        return "0 分钟"
    h, mm = divmod(m, 60)
    if h and mm:
        return f"{h} 小时 {mm} 分"
    if h:
        return f"{h} 小时"
    return f"{mm} 分钟"


def summary_line(m: dict, prev_focus: float | None = None, last_goal: str = "") -> str:
    """一句话结论（12.4）：陈述事实，不评价人格，不做比较级。

    没声明目标时不说「专注 0 分钟」——那是误导，会让人以为当天没干活。
    改成「专注未统计」，并把深度工作的时长如实报出来。
    """
    if not m.get("goal_tracked", True):
        line = (f"今天未声明目标，专注未统计"
                f"（深度工作 {fmt_duration(m.get('deep_minutes', 0))}）")
        if last_goal:
            line += f" · 沿用上次目标：{last_goal}"
        return line

    focus = m["focus_minutes"]
    if focus <= 0 and m.get("deep_minutes", 0) > 0:
        # 有深度工作、却一段都没到 25 分钟：说清楚是「被打碎了」，不是「没干活」
        return (f"今天专注 0 分钟——有 {fmt_duration(m['deep_minutes'])}的深度工作，"
                f"但没有一段连续 25 分钟以上。")
    if focus >= 180:
        tail = ""
        if prev_focus is not None:
            delta = int(round(focus - prev_focus))
            tail = f"，比昨天多 {delta} 分钟" if delta > 0 else ""
        return f"今天专注 {fmt_duration(focus)}{tail or '，节奏完整'}。"
    if focus >= 60:
        return f"今天专注 {fmt_duration(focus)}，被切了 {m['switches']} 次。"
    return f"今天专注 {fmt_duration(focus)}，大段时间没有进入状态。"


def suggestion(m: dict) -> str:
    """只给一条建议，且必须是具体动作（12.4 的第 3 条纪律）。"""
    if m["switches"] >= 60:
        return "明天开工时把浏览器标签关到 5 个以内——今天一半的切换都从那里来。"
    if m["consumption_minutes"] >= 90:
        return "明天把手机放到手够不到的地方，先把今天丢掉的那段时间拿回来。"
    if m["focus_minutes"] >= 180:
        return "明天还是这个时段开工，别改——能连续两天比什么都强。"
    if m["focus_minutes"] >= 60:
        return "明天上午先只写一条目标，写完再开浏览器。"
    return "明天开工前先声明目标，哪怕只有一句话，判定才有参照物。"
