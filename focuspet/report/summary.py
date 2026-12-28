# -*- coding: utf-8 -*-
"""周报与月报（设计方案 12.5 的扩展）。

数据来源只有一张表：`block`（永久保留）。所以周报/月报不依赖 `sample` 明细，
清掉明细也不影响历史汇总。

一周的定义：周一到周日。月的定义：1 日到月末。
同一周/同一月重复生成只会覆盖同一个文件。
"""
from __future__ import annotations

import html
import os
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from string import Template

from .. import config
from ..analyze import aggregate
from ..log import get
from .render import open_in_browser

log = get("summary")

TEMPLATE = Path(__file__).parent / "summary_template.html"

WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]


def _esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


# ------------------------------------------------------------------ 区间
def week_range(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())          # 周一
    return start, start + timedelta(days=6)


def month_range(day: date) -> tuple[date, date]:
    start = day.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


def week_key(day: date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def month_key(day: date) -> str:
    return day.strftime("%Y-%m")


def period_targets(today: date, now_dt, cfg: dict) -> tuple[date, date]:
    """最近一个「已经到点」的周报日和月报日。

    周日 21:00 没开机，周一早上也该把上周补出来——所以不判「今天是不是周日」，
    而是找最近一个已经过去的触发点。
    """
    from datetime import datetime as _dt

    wd = int(cfg.get("weekly_day", 6))
    # 周报/月报跟着日报一起出：时间用 report.time 这一个口径
    wh, wm = _hm(cfg.get("time", "22:00"))
    weekly_day = today - timedelta(days=(today.weekday() - wd) % 7)
    if _dt.combine(weekly_day, _time(wh, wm)) > now_dt:
        weekly_day -= timedelta(days=7)

    mh, mm = _hm(cfg.get("time", "22:00"))
    start_m, end_m = month_range(today)
    if _dt.combine(end_m, _time(mh, mm)) <= now_dt:
        monthly_day = end_m
    else:
        monthly_day = month_range(start_m - timedelta(days=1))[1]
    return weekly_day, monthly_day


def _hm(text: str) -> tuple[int, int]:
    try:
        hh, mm = (int(x) for x in str(text).split(":")[:2])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except Exception:
        pass
    return 22, 0


def _time(hh: int, mm: int):
    from datetime import time as _t
    return _t(hh, mm)


# ------------------------------------------------------------------ 汇总
def _metrics_for(store, day: date) -> tuple[dict, bool]:
    day_str = day.isoformat()
    blocks = [dict(b) for b in store.blocks(day_str)]
    goal = store.goal_of_day(day_str) if hasattr(store, "goal_of_day") else None
    return aggregate.metrics(blocks, has_goal=(goal is not None)), bool(blocks)


def collect(store, start: date, end: date,
            kind: str = "weekly", as_of: date | None = None) -> dict:
    ref_day = as_of or date.today()
    days = []
    d = start
    while d <= end:
        m, has = _metrics_for(store, d)
        days.append({"date": d, "metrics": m, "has": has})
        d += timedelta(days=1)

    def total(key: str) -> float:
        return round(sum(x["metrics"][key] for x in days), 1)

    total_min = total("total_minutes")
    productive = total("productive_minutes")
    focus = total("focus_minutes")
    deep = total("deep_minutes")
    cons = total("consumption_minutes")
    switches = int(sum(x["metrics"]["switches"] for x in days))
    active = [x for x in days if x["has"]]
    goal_tracked = any(x["metrics"].get("goal_tracked") for x in active)

    by_cat: dict[str, float] = {}
    for x in days:
        for c, v in x["metrics"]["by_category"].items():
            by_cat[c] = round(by_cat.get(c, 0.0) + v, 1)

    # 月报对比上一个自然月；周报对比上一个等长 7 天周期
    if kind == "monthly":
        p_start, p_end = month_range(start - timedelta(days=1))
    else:
        span = (end - start).days + 1
        p_end = start - timedelta(days=1)
        p_start = p_end - timedelta(days=span - 1)
    prev_focus = 0.0
    prev_tracked = False
    d = p_start
    while d <= p_end:
        m, has_prev = _metrics_for(store, d)
        if has_prev and m.get("goal_tracked"):
            prev_tracked = True
            prev_focus += m["focus_minutes"]
        d += timedelta(days=1)

    if goal_tracked:
        best = max(active, key=lambda x: x["metrics"]["focus_minutes"], default=None)
    else:
        best = max(active, key=lambda x: x["metrics"]["deep_minutes"], default=None)
    worst = max(active, key=lambda x: x["metrics"]["consumption_minutes"], default=None)

    elapsed = sum(1 for x in days if x["date"] <= ref_day)
    return {
        "start": start, "end": end, "days": days, "active_days": len(active),
        "elapsed_days": elapsed, "goal_tracked": goal_tracked, "deep": deep,
        "focus": focus, "consumption": cons, "productive": productive,
        "total": total_min, "switches": switches,
        "ratio": (productive / total_min) if total_min else 0.0,
        "daily_focus": (focus / len(active)) if active else 0.0,
        "by_category": by_cat,
        "prev_focus": round(prev_focus, 1) if prev_tracked else 0.0,
        "prev_tracked": prev_tracked,
        "best": best, "worst": worst,
    }


# ------------------------------------------------------------------ 文案
def _cmp_text(cur: float, prev: float, unit: str) -> str:
    if prev <= 0:
        return f"{unit}暂无可比数据"
    diff = cur - prev
    if abs(diff) < 10:
        return f"和{unit}基本持平"
    return f"比{unit}{'多' if diff > 0 else '少'} {aggregate.fmt_duration(abs(diff))}"


def summary_line(data: dict, unit: str) -> str:
    if data["active_days"] > 0 and not data.get("goal_tracked", True):
        return (
            f"这段时间未声明目标，专注未统计"
            f"（深度工作 {aggregate.fmt_duration(data.get('deep', 0))}）。"
        )
    return f"这段时间专注 {aggregate.fmt_duration(data['focus'])}，{_cmp_text(data['focus'], data['prev_focus'], unit)}。"


def suggestion(data: dict) -> str:
    days = max(1, data["active_days"])
    if data["ratio"] < 0.4:
        return "下个周期先把每天开工的第一件事写下来——有效比低通常不是不够努力，是目标一直在换。"
    if data["switches"] / days > 50:
        return "把每天最常切进去的两个网站限时，切换次数能掉三分之一，比延长工作时间管用。"
    if data["consumption"] / max(1.0, data["total"]) > 0.25:
        return "消耗占比超过四分之一了，先砍掉最固定的那一段（多半在晚上），别全面开花。"
    return "这个节奏可以保持，下个周期只盯一件事：每天第一段深度工作别晚于开工后一小时。"


# ------------------------------------------------------------------ 渲染
def _cards(data: dict, kind: str) -> str:
    per_day = aggregate.fmt_duration(data["daily_focus"])
    cons_cls = "is-consume" if data["consumption"] > 0 else ""
    if data["active_days"] > 0 and not data.get("goal_tracked", True):
        focus_card = ("", "未统计", "总专注", f"深度工作 {aggregate.fmt_duration(data.get('deep', 0))}",
                      "未声明目标，专注不参与统计")
    else:
        focus_card = ("is-focus", aggregate.fmt_duration(data["focus"]), "总专注", f"日均 {per_day}",
                      "本周期任务内深度专注总计")
    items = [
        focus_card,
        (cons_cls, aggregate.fmt_duration(data["consumption"]), "总消耗", "", "娱乐与无目的浏览合计"),
        ("", f"{data['ratio'] * 100:.0f}%", "有效比", "", "工作与学习时长 ÷ 在电脑前时长"),
        ("", f"{data['switches']} 次", "切换次数", f"日均 {data['switches'] / max(1, data['active_days']):.0f} 次",
         "跨类别切换总次数"),
        ("", f"{data['active_days']} 天", "有记录", f"共 {data['elapsed_days']} 天", "统计周期内有记录的天数"),
    ]
    out = []
    for cls, v, k, s, tip in items:
        sub_html = f"<small>{_esc(s)}</small>" if s else ""
        out.append(
            f'<div class="metric{" " + cls if cls else ""}" title="{_esc(tip)}">'
            f'<b>{_esc(v)}</b><span>{_esc(k)}</span>{sub_html}</div>'
        )
    return "\n".join(out)


def _period_nav_links(kind: str, current_key: str, today: date) -> str:
    """静态相对路径跨周期导航（仅对已存在的周报/月报生成链接）。"""
    reports_dir = Path(config.REPORTS)
    if not reports_dir.exists():
        return ""
    prefix = "weekly-" if kind == "weekly" else "monthly-"
    files = sorted(p.stem[len(prefix):] for p in reports_dir.glob(f"{prefix}*.html"))
    prev_k = next((k for k in reversed(files) if k < current_key), None)
    next_k = next((k for k in files if k > current_key), None)
    links = []
    if prev_k:
        links.append(f'<a href="{prefix}{_esc(prev_k)}.html">← {"上一周" if kind == "weekly" else "上个月"}</a>')
    if next_k:
        links.append(f'<a href="{prefix}{_esc(next_k)}.html">{"下一周" if kind == "weekly" else "下个月"} →</a>')
    if kind == "weekly":
        mk = month_key(today)
        if (reports_dir / f"monthly-{mk}.html").exists():
            lbl = "本月汇总" if mk == month_key(date.today()) else f"{today.month}月汇总"
            links.append(f'<a href="monthly-{_esc(mk)}.html">{lbl}</a>')
    else:
        wk_files = sorted(p.stem[len("weekly-"):] for p in reports_dir.glob("weekly-*.html"))
        if wk_files:
            links.append(f'<a href="weekly-{_esc(wk_files[-1])}.html">最近周报</a>')
    return "".join(links)


def _chart(data: dict, kind: str) -> tuple[str, str, bool]:
    raw_peak = max((x["metrics"]["focus_minutes"] + x["metrics"]["consumption_minutes"]
                    for x in data["days"]), default=0.0)
    peak = raw_peak if raw_peak > 0 else 1.0
    peak_txt = f"峰值 {aggregate.fmt_duration(raw_peak)}" if raw_peak > 0 else "暂无数据"

    total_days = len(data["days"])
    cols = []
    has_other_only = False
    for idx, x in enumerate(data["days"], 1):
        m = x["metrics"]
        f = m["focus_minutes"]
        c = m["consumption_minutes"]
        total_fc = f + c
        other_min = max(0.0, float(m.get("total_minutes") or 0.0) - total_fc)
        stack_h = (total_fc / peak * 100.0) if total_fc > 0 else 0.0
        fh = (f / total_fc * 100.0) if total_fc > 0 else 0.0
        ch = (c / total_fc * 100.0) if total_fc > 0 else 0.0
        label = WEEKDAY_CN[x["date"].weekday()] if kind == "weekly" else str(x["date"].day)
        # 月报窄屏精准显示日期刻度：首日、末日，以及距离末日 >= 3 天的 5 的倍数（31 天时不显示 30，绝不碰撞）
        show_lbl = (
            kind == "weekly"
            or idx == 1
            or idx == total_days
            or (idx % 5 == 0 and (total_days - idx) >= 3)
        )
        cls = "col" + ("" if x["has"] else " empty")
        f_tip = aggregate.fmt_duration(f) if m.get("goal_tracked", True) else "未统计"
        if total_fc > 0:
            tip = f'{x["date"].strftime("%m-%d")} 专注 {f_tip}，消耗 {aggregate.fmt_duration(c)}'
            inner = (
                f'<div class="bar-stack" style="height:{stack_h:.1f}%">'
                + (f'<div class="seg focus" style="height:{fh:.1f}%"></div>' if f > 0 else "")
                + (f'<div class="seg cons" style="height:{ch:.1f}%"></div>' if c > 0 else "")
                + '</div>'
            )
        elif x["has"] and other_min > 0:
            has_other_only = True
            tip = f'{x["date"].strftime("%m-%d")} 专注 {f_tip}，消耗 0 分钟（其他学习/工作等 {aggregate.fmt_duration(other_min)}）'
            inner = '<div class="bar-stack"><div class="seg other-stub"></div></div>'
        else:
            tip = f'{x["date"].strftime("%m-%d")} 无记录'
            inner = '<div class="bar-stack"><div class="seg empty-stub"></div></div>'
        lbl_attr = ' data-show-lbl="1"' if show_lbl else ''
        cols.append(
            f'<div class="{cls}"{lbl_attr} role="img" title="{_esc(tip)}" aria-label="{_esc(tip)}">'
            f'<div class="bar">{inner}</div><div class="lbl">{label}</div></div>'
        )
    return "\n".join(cols), peak_txt, has_other_only


def _categories(data: dict) -> str:
    rows = sorted(((c, v) for c, v in data["by_category"].items() if v > 0),
                  key=lambda kv: -kv[1])
    if not rows:
        return '<p class="muted">这个周期还没有数据。</p>'
    peak = rows[0][1] or 1
    out = []
    for cat, minutes in rows:
        width = minutes / peak * 100
        clr = aggregate.color(cat)
        out.append(
            f'<div class="cat"><span class="name"><i class="dot" style="background:{clr}"></i>'
            f'{aggregate.label(cat)}</span>'
            f'<span class="track"><i style="width:{width:.1f}%;background:{clr}"></i></span>'
            f'<span class="val">{aggregate.fmt_duration(minutes)}</span></div>')
    return "\n".join(out)


def _table(data: dict, kind: str, as_of: date | None = None) -> str:
    rows = []
    ref_day = as_of or date.today()
    reports_dir = Path(config.REPORTS)
    for x in data["days"]:
        m = x["metrics"]
        d = x["date"]
        label = f'{d.strftime("%m-%d")} <span class="wd">周{WEEKDAY_CN[d.weekday()]}</span>'
        if d > ref_day:                     # 还没到的日子不列，免得看着像"零产出"
            continue
        if kind == "monthly" and not x["has"]:
            continue
        day_str = d.isoformat()
        day_cell = (
            f'<a class="day-link" href="{day_str}.html">{label}</a>'
            if (reports_dir / f"{day_str}.html").exists()
            else label
        )
        focus_txt = aggregate.fmt_duration(m["focus_minutes"]) if m.get("goal_tracked", True) else "未统计"
        rows.append(
            f'<tr><td>{day_cell}</td><td>{focus_txt}</td>'
            f'<td>{aggregate.fmt_duration(m["consumption_minutes"])}</td>'
            f'<td>{m["switches"]}</td><td>{m["effective_ratio"] * 100:.0f}%</td></tr>')
    if not rows:
        return '<p class="muted">这个周期还没有数据。</p>'
    return ('<table aria-label="逐日时间统计"><thead><tr>'
            '<th scope="col">日期</th><th scope="col">专注</th><th scope="col">消耗</th>'
            '<th scope="col">切换</th><th scope="col">有效比</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table>")


def render_period(cfg: dict, store, kind: str = "weekly", today: date | None = None,
                  open_browser: bool | None = None) -> Path:
    """kind: weekly | monthly。同周期重复生成会覆盖同一个文件。"""
    today = today or date.today()
    if kind == "weekly":
        start, end = week_range(today)
        name = f"weekly-{week_key(today)}.html"
        title_cn = f"{start.strftime('%Y 年 %m 月 %d 日')} — {end.strftime('%m 月 %d 日')}"
        period_cn = "本周"
        unit = "上周"
    else:
        start, end = month_range(today)
        name = f"monthly-{month_key(today)}.html"
        title_cn = f"{start.strftime('%Y 年 %m 月')}"
        period_cn = "本月"
        unit = "上个月"

    data = collect(store, start, end, kind=kind, as_of=today)
    best = data["best"]
    best_parts = []
    if best:
        if data.get("goal_tracked", True) and best["metrics"].get("focus_minutes", 0) > 0:
            best_parts.append(
                f'最专注的一天是 <span class="nw">{_esc(best["date"].strftime("%m-%d"))}，'
                f'{_esc(aggregate.fmt_duration(best["metrics"]["focus_minutes"]))}。</span>'
            )
        elif best["metrics"].get("deep_minutes", 0) > 0:
            best_parts.append(
                f'深度工作最多的是 <span class="nw">{_esc(best["date"].strftime("%m-%d"))}，'
                f'{_esc(aggregate.fmt_duration(best["metrics"]["deep_minutes"]))}。</span>'
            )
    worst = data["worst"]
    if worst and worst["metrics"]["consumption_minutes"] > 0:
        best_parts.append(
            f'消耗最多的是 <span class="nw">{_esc(worst["date"].strftime("%m-%d"))}，'
            f'{_esc(aggregate.fmt_duration(worst["metrics"]["consumption_minutes"]))}。</span>'
        )
    sub_html = " ".join(best_parts) if best_parts else _esc("这个周期还没有可对比的数据。")

    cur_key = week_key(today) if kind == "weekly" else month_key(today)
    chart_html, peak_txt, has_other_only = _chart(data, kind)
    other_legend = (
        '<span><i class="sw" style="background:var(--bar-other)"></i>仅其他记录</span>'
        if has_other_only else ""
    )
    tpl = Template(TEMPLATE.read_text(encoding="utf-8"))
    out = tpl.safe_substitute(
        title=f"余光 · {period_cn}汇总",
        period=period_cn,
        range=title_cn,
        nav_links=_period_nav_links(kind, cur_key, today),
        summary=_esc(summary_line(data, unit)),
        sub=sub_html,
        cards=_cards(data, kind),
        chart_cls="is-month" if kind == "monthly" else "is-week",
        chart_peak=_esc(peak_txt),
        chart=chart_html,
        other_legend=other_legend,
        categories=_categories(data),
        table=_table(data, kind, as_of=today),
        suggestion=_esc(suggestion(data)),
        version=_esc(cfg["app"].get("version", "0.2.0")),
        footer_right=f"生成于 {time.strftime('%Y-%m-%d %H:%M')}",
    )

    folder = Path(config.REPORTS)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    tmp = folder / f".{name}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(out, encoding="utf-8")
    os.replace(tmp, path)
    log.info("汇总已生成：%s（%s → %s）", path, start, end)

    if open_browser is None:
        open_browser = bool(cfg["report"].get("open_browser", True))
    if open_browser:
        open_in_browser(path, cfg)
    return path
