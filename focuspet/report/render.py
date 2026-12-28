# -*- coding: utf-8 -*-
"""把当天的 block 渲染成一张单文件 HTML 账单（设计方案 7.1 / 12.5）。

三条设计要求写死在这里：
  1. 一句话结论放最上面，不看图也知道今天怎么样；
  2. 每个数字都能点开看证据；
  3. 只给一条建议，且必须是具体动作。
只用 HTML + CSS，不引任何前端框架——十年后还能直接双击打开。
"""
from __future__ import annotations

import html
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from string import Template

from .. import config, maintenance
from ..analyze import aggregate, golden, vlm
from ..capture.store import day_of
from ..label_server import TOKEN_HEADER, _valid_day, get_day_token
from ..log import get

log = get("report")

TEMPLATE = Path(__file__).parent / "template.html"


def _hm(ts: int) -> str:
    return time.strftime("%H:%M", time.localtime(int(ts)))


# ---------------------------------------------------------------- 用浏览器打开
# 不能用 os.startfile：.html 的默认关联很可能是编辑器（这台机器就是 VSCode），
# 那样「打开日报」会变成在编辑器里看源码。必须显式点名浏览器。
_BROWSER_CANDIDATES = [
    ("ProgramFiles(x86)", "Microsoft/Edge/Application/msedge.exe"),
    ("ProgramFiles", "Microsoft/Edge/Application/msedge.exe"),
    ("ProgramFiles", "Google/Chrome/Application/chrome.exe"),
    ("ProgramFiles(x86)", "Google/Chrome/Application/chrome.exe"),
    ("LOCALAPPDATA", "Google/Chrome/Application/chrome.exe"),
    ("ProgramFiles", "Mozilla Firefox/firefox.exe"),
]


def find_browser() -> str | None:
    """按常见安装路径找浏览器；配置里指定了就用配置的。"""
    env = os.environ.get("FOCUSPET_BROWSER", "").strip()
    if env and Path(env).exists():
        return env
    for var, rel in _BROWSER_CANDIDATES:
        base = os.environ.get(var, "")
        if not base:
            continue
        p = Path(base) / rel
        if p.exists():
            return str(p)
    return None


def open_in_browser(path: Path | str, cfg: dict | None = None) -> bool:
    """在浏览器里打开日报。

    返回的是「真的送到了」而不只是「我调用过了」——浏览器启动器在某些环境里
    会立刻退出（返回码非 0），以前一律返回 True，界面就会骗人说「已打开」。
    """
    path = Path(path)
    configured = ""
    if cfg:
        configured = str(cfg.get("report", {}).get("browser", "") or "").strip()
    exe = configured if configured and Path(configured).exists() else find_browser()

    if exe:
        try:
            proc = subprocess.Popen(
                [exe, path.resolve().as_uri()],
                close_fds=True,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            )
            # 启动器正常会继续活着（或转交后台进程）；秒退且非 0 就是没起来
            try:
                code = proc.wait(timeout=1.2)
            except subprocess.TimeoutExpired:
                return True                      # 还在跑，认为成功
            if code == 0:
                return True
            log.warning("浏览器启动器退出码 %s，改走系统关联", code)
        except Exception as exc:
            log.warning("用 %s 打开失败：%s，改走系统关联", exe, exc)

    # 兜底：交给系统关联——但只有关联对象真是浏览器时才这么做，
    # 否则会把日报丢进 VSCode（这台机器的 .html 就关联到了 VSCode）。
    if _assoc_is_browser():
        try:
            os.startfile(str(path))
            return True
        except Exception:
            pass

    log.warning("无法自动打开浏览器，请手动打开 %s", path)
    return False


def _assoc_is_browser() -> bool:
    """`.html` 的默认打开方式是不是浏览器。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.html\UserChoice",
        )
        prog, _ = winreg.QueryValueEx(key, "ProgId")
    except OSError:
        return False
    prog = str(prog or "").lower()
    return any(x in prog for x in ("chrome", "edge", "firefox", "browser"))


def _esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


def _pct(ts: int, day_start: int) -> float:
    return max(0.0, min(100.0, (int(ts) - day_start) / 86400.0 * 100.0))


def _idle_minutes(store, day: str, poll_sec: int) -> float:
    start, end = store_day_bounds(day)
    rows = store.samples(start, end)
    idle = sum(1 for r in rows if r["idle"])
    return idle * poll_sec / 60.0


def store_day_bounds(day: str) -> tuple[int, int]:
    from ..capture.store import day_bounds
    return day_bounds(day)


def _recovery(store, day: str) -> tuple[float | None, int]:
    rows = store.interventions(day)
    alerts = [r for r in rows if r["action"] != "user_action"]
    back = [r for r in rows if r["action"] == "back_to_work"]
    if not alerts:
        return None, 0
    return min(1.0, len(back) / len(alerts)), len(alerts)


def _evidence(block, analyses: list) -> str:
    """只拿「和这个块同类」的判据。

    块是几段合并出来的，如果连别的类别的判据一起贴上去，就会出现
    「标着浅层工作、证据却在说 GitHub 深度工作」的矛盾。
    """
    texts = []
    for a in analyses:
        if a["category"] != block["category"]:
            continue
        if int(a["start_ts"]) < int(block["end_ts"]) and int(a["end_ts"]) > int(block["start_ts"]):
            ev = (a["evidence"] or "").strip()
            if ev and ev not in texts:
                texts.append(ev)
    return "；".join(texts[:2])


def _attach_dom_procs(blocks: list[dict], samples: list) -> None:
    """为每个时间块标出主窗口进程与主标题，用于核对截图归属与记住习惯规则。"""
    import bisect
    sts = [int(r["ts"]) for r in samples]
    for b in blocks:
        if b.get("category") == "gap":
            continue
        lo = bisect.bisect_left(sts, int(b["start_ts"]))
        hi = bisect.bisect_left(sts, int(b["end_ts"]))
        counts: dict[str, int] = {}
        titles: dict[tuple[str, str], int] = {}
        for r in samples[lo:hi]:
            if r["idle"] or not (r["proc"] or "").strip():
                continue
            p = (r["proc"] or "").strip()
            counts[p] = counts.get(p, 0) + 1
            raw_t = (r["title"] or "").strip()
            t = "" if (r["sensitive"] or raw_t == "<sensitive>") else raw_t[:60]
            titles[(p, t)] = titles.get((p, t), 0) + 1
        b["dom_proc"] = max(counts, key=counts.get) if counts else ""
        if b["dom_proc"]:
            dom_titles = {k: v for k, v in titles.items() if k[0] == b["dom_proc"]}
            b["dom_title"] = max(dom_titles, key=dom_titles.get)[1] if dom_titles else ""
        else:
            b["dom_title"] = ""


def collect(store, day: str) -> dict:
    blocks = [dict(b) for b in store.blocks(day)]
    start, end = store_day_bounds(day)
    samples = store.samples(start, end)
    _attach_dom_procs(blocks, samples)
    poll = int(store.kv_get("poll_sec", 5) or 5)
    idle_min = _idle_minutes(store, day, poll)

    goal = store.goal_of_day(day)
    m = aggregate.metrics(blocks, idle_min, has_goal=(goal is not None))
    prev_day = day_of(start - 86400)
    prev_blocks = [dict(b) for b in store.blocks(prev_day)]
    prev_goal = store.goal_of_day(prev_day)
    prev_m = aggregate.metrics(prev_blocks, has_goal=(prev_goal is not None)) if prev_blocks else None
    prev_focus = (
        prev_m["focus_minutes"]
        if (prev_m is not None and prev_m.get("goal_tracked"))
        else None
    )

    recovery, alert_count = _recovery(store, day)
    if m.get("goal_tracked", True):
        longest = max((int(b["end_ts"]) - int(b["start_ts"]) for b in blocks
                       if b["category"] == "deep_work" and b.get("on_task")), default=0)
    else:
        longest = max((int(b["end_ts"]) - int(b["start_ts"]) for b in blocks
                       if b["category"] == "deep_work"), default=0)

    return {
        "day": day, "start": start, "end": end,
        "blocks": blocks, "samples": len(samples),
        "metrics": m, "prev_focus": prev_focus,
        "recovery": recovery, "alerts": alert_count,
        "longest_focus": longest / 60.0,
        "analyses": store.analyses(day),
        "last_goal": store.last_goal_before(day),
        "goal_text": str(goal["text"]) if goal else "",
    }


def _cards(d: dict) -> str:
    m = d["metrics"]
    ratio = f"{m['effective_ratio'] * 100:.0f}%"
    per_hour = (m["switches"] / (m["awake_minutes"] / 60.0)) if m["awake_minutes"] >= 30 else 0
    if m.get("goal_tracked", True):
        focus_card = ("is-focus", aggregate.fmt_duration(m["focus_minutes"]), "深度专注",
                      "", "目标内单段 ≥ 25 分钟的深度工作累计")
        if m["focus_minutes"] <= 0 and m["deep_minutes"] > 0:
            focus_card = ("is-focus", aggregate.fmt_duration(m["focus_minutes"]), "深度专注",
                          f"深度工作 {aggregate.fmt_duration(m['deep_minutes'])}（均未满 25 分）",
                          "目标内单段 ≥ 25 分钟才计入深度专注")
    else:
        # 没声明目标时不要写「0 分钟」——那不是成绩差，是没测量
        focus_card = ("", "未统计", "深度专注",
                      f"深度工作 {aggregate.fmt_duration(m['deep_minutes'])}",
                      "未声明今日目标，不统计任务内专注")
    cons_cls = "is-consume" if m["consumption_minutes"] > 0 else ""
    longest_val = aggregate.fmt_duration(d["longest_focus"]) if d["longest_focus"] > 0 else "0 分钟"
    items = [
        focus_card,
        (cons_cls, aggregate.fmt_duration(m["consumption_minutes"]), "消耗时长", "", "娱乐与无目的浏览合计"),
        ("", ratio, "有效比", "", "工作与学习时长 ÷ 在电脑前时长"),
        ("", longest_val, "最长专注" if m.get("goal_tracked", True) else "最长深度工作", "",
         "今日最长单段连续专注" if m.get("goal_tracked", True) else "今日最长单段深度工作"),
        ("", f"{m['switches']} 次", "切换次数", f"每小时 {per_hour:.1f} 次" if per_hour > 0 else "",
         "跨类别切换次数"),
    ]
    out = []
    for cls, v, k, s, tip in items:
        sub_html = f"<small>{_esc(s)}</small>" if s else ""
        out.append(
            f'<div class="metric{" " + cls if cls else ""}" title="{_esc(tip)}">'
            f'<b>{_esc(v)}</b><span>{_esc(k)}</span>{sub_html}</div>'
        )
    return "\n".join(out)


def _ruler() -> str:
    ticks = [f'<i style="left:{h / 24 * 100:.4f}%">{h:02d}:00</i>' for h in range(0, 24, 3)]
    ticks.append('<i class="end">24:00</i>')
    return "\n".join(ticks)


def _timeline(d: dict) -> str:
    start = d["start"]
    out = [f'<span class="tick" style="left:{h / 24 * 100:.4f}%"></span>'
           for h in range(3, 24, 3)]
    for b in d["blocks"]:
        left = _pct(b["start_ts"], start)
        width = max(0.12, _pct(b["end_ts"], start) - left)
        cat = b["category"]
        if cat == "gap":
            out.append(f'<span class="blk gap" style="left:{left:.3f}%;width:{width:.3f}%"'
                       f' title="{_hm(b["start_ts"])}–{_hm(b["end_ts"])} 未采集"></span>')
            continue
        tip = f'{_hm(b["start_ts"])}–{_hm(b["end_ts"])} {aggregate.label(cat)}：{b.get("activity") or ""}'
        out.append(
            f'<a class="blk" href="#blk-{b["id"]}" style="left:{left:.3f}%;width:{width:.3f}%;'
            f'background:{aggregate.color(cat)}" title="{_esc(tip)}" aria-label="{_esc(tip)}"></a>')
    return "\n".join(out)


def _nav_links(day: str, is_demo: bool) -> str:
    """静态相对路径跨天/周报导航：只给本地已存在的报表生成链接。"""
    if is_demo:
        return '<span class="tag-static">余光 · 演示账单</span>'
    import re
    from datetime import date as _date
    from .summary import week_key

    reports_dir = Path(config.REPORTS)
    day_files = sorted(
        p.stem for p in reports_dir.glob("????-??-??.html")
        if re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem)
    ) if reports_dir.exists() else []
    prev_day = next((x for x in reversed(day_files) if x < day), None)
    next_day = next((x for x in day_files if x > day), None)

    links = []
    if prev_day:
        links.append(f'<a href="{_esc(prev_day)}.html">← {_esc(prev_day[5:])}</a>')
    if next_day:
        links.append(f'<a href="{_esc(next_day)}.html">{_esc(next_day[5:])} →</a>')
    try:
        wk = week_key(_date.fromisoformat(day))
        if (reports_dir / f"weekly-{wk}.html").exists():
            links.append(f'<a href="weekly-{_esc(wk)}.html">本周汇总</a>')
    except ValueError:
        pass
    return "".join(links) if links else ""


def _filter_bar_html(enable_labeling: bool) -> str:
    cal_btn = '<button type="button" class="flt-btn" data-flt="calibrated" aria-pressed="false">已校准</button>' if enable_labeling else ""
    return (
        '<div class="filter-bar" id="filterBar" role="group" aria-label="按类型筛选">'
        '<button type="button" class="flt-btn active" data-flt="all" aria-pressed="true">全部</button>'
        '<button type="button" class="flt-btn" data-flt="consume" aria-pressed="false">消耗</button>'
        '<button type="button" class="flt-btn" data-flt="unknown" aria-pressed="false">未识别</button>'
        + cal_btn +
        '</div>'
    )


def _legend(d: dict) -> str:
    by_cat = d["metrics"]["by_category"]
    rows = [(c, v) for c, v in by_cat.items() if v > 0]
    rows.sort(key=lambda x: -x[1])
    return "\n".join(
        f'<div><i class="sw" style="background:{aggregate.color(c)}"></i>'
        f'{aggregate.label(c)}<em>{aggregate.fmt_duration(v)}</em></div>'
        for c, v in rows)


def _conf_for(block, analyses: list) -> float:
    """这个块「按它自己的类别」有多可信。

    块是几段合并来的，存的 confidence 取的是最小值——混进一小段 unknown 就会
    显示成 0.30，看着像瞎猜。这里取同类段里最可信的那条，才是这个结论的真实依据。
    """
    confs = [float(a["confidence"] or 0) for a in analyses
             if a["category"] == block["category"]
             and int(a["start_ts"]) < int(block["end_ts"])
             and int(a["end_ts"]) > int(block["start_ts"])]
    return max(confs) if confs else float(block.get("confidence") or 0)


def _label_box(saved: dict | None, dom_proc: str = "", dom_title: str = "",
               is_multi: bool = False) -> str:
    saved = saved or {}
    exp_cat = (saved.get("expected_category") or "").strip()
    exp_ot = saved.get("expected_on_task")
    note = saved.get("note") or ""
    # 只有浏览器或 volatile 多用途软件才默认预填标题关键词；独立软件默认留空匹配整款软件
    default_kw = golden._extract_keyword(dom_title) if is_multi else ""
    proc_hint = f"适用进程：{_esc(dom_proc)}" if dom_proc else "留空则匹配整款软件"

    cat_btns = []
    for cat in golden.VALID_CATEGORIES:
        active = (exp_cat == cat)
        cls = "lbl-btn active" if active else "lbl-btn"
        cat_btns.append(
            f'<button type="button" class="{cls}" data-val="{cat}"'
            f' aria-pressed="{"true" if active else "false"}">'
            f'{aggregate.label(cat)}</button>'
        )
    cat_btns.append('<button type="button" class="lbl-btn clear" data-val="">清除分类</button>')
    cat_btns.append('<button type="button" class="lbl-btn lbl-undo hidden">撤销</button>')

    ot_opts = [("true", "是", exp_ot is True), ("false", "否", exp_ot is False), ("null", "不标", exp_ot is None)]
    ot_btns = []
    for val, txt, active in ot_opts:
        cls = "lbl-ot active" if active else "lbl-ot"
        ot_btns.append(
            f'<button type="button" class="{cls}" data-ot="{val}"'
            f' aria-pressed="{"true" if active else "false"}">{txt}</button>'
        )

    return (
        '<div class="lbl-box">'
        '<div class="lbl-row"><span class="lbl-cap">习惯校准：</span>'
        + "".join(cat_btns)
        + '</div>'
        '<div class="lbl-row"><span class="lbl-cap">符合当时目标：</span>'
        + "".join(ot_btns)
        + '</div>'
        '<div class="lbl-row"><span class="lbl-cap">规则选项：</span>'
        '<label class="lbl-chk"><input type="checkbox" class="lbl-rule"> 记住为本机规则</label>'
        '<label class="lbl-chk"><input type="checkbox" class="lbl-exempt"> 同类免提醒</label>'
        '</div>'
        '<div class="lbl-row lbl-kw-row hidden"><span class="lbl-cap">匹配关键词：</span>'
        + f'<input class="lbl-kw" type="text" aria-label="规则匹配关键词" value="{_esc(default_kw)}" placeholder="留空则匹配整款软件">'
        + '<button type="button" class="lbl-save-btn lbl-kw-save">保存</button>'
        + f'<span class="lbl-proc-hint">{proc_hint}</span>'
        + '</div>'
        '<div class="lbl-row lbl-note-row"><span class="lbl-cap">备注：</span>'
        '<div class="lbl-input-wrap">'
        + f'<input class="lbl-note" type="text" aria-label="本段校准备注" value="{_esc(note)}" placeholder="可选，回车保存">'
        '<button type="button" class="lbl-save-btn lbl-note-save">保存</button>'
        '</div>'
        '<span class="lbl-msg" aria-live="polite"></span></div></div>'
    )


def _blocks(d: dict, existing: dict[str, dict] | None = None,
            enable_labeling: bool = True, ruleset=None) -> str:
    out = []
    existing = existing or {}
    day = d["day"]
    for b in d["blocks"]:
        cat = b["category"]
        if cat == "gap":
            out.append(
                '<div class="row row-gap" data-gap="1" data-cat="gap">'
                f'<span class="t">{_hm(b["start_ts"])}–{_hm(b["end_ts"])}</span>'
                f'<i class="sw" style="background:{aggregate.color("gap")}"></i>'
                '<span class="what"><b>未采集</b><span>这段时间没有数据（空闲或程序未运行）</span></span>'
                f'<span class="d">{aggregate.fmt_duration((b["end_ts"] - b["start_ts"]) / 60)}</span>'
                '<span class="gap-dash" aria-hidden="true">—</span></div>')
            continue

        ev_text = _evidence(b, d["analyses"])
        conf_val = _conf_for(b, d["analyses"])
        key = f"{int(b['start_ts'])}-{int(b['end_ts'])}"
        saved = existing.get(key)

        is_sens_blk = (
            "敏感窗口" in str(b.get("activity") or "")
            or any(
                int(a["start_ts"]) < int(b["end_ts"])
                and int(a["end_ts"]) > int(b["start_ts"])
                and (
                    (("source" in a.keys() and a["source"] == "sensitive"))
                    or "敏感窗口" in str(a["activity"] or "")
                )
                for a in d["analyses"]
            )
        )

        shot_ref = None if is_sens_blk else b.get("shot_ref")
        safe_path = vlm.safe_data_image_path(shot_ref) if shot_ref else None
        if not is_sens_blk and safe_path is None and saved:
            archived_ref = (saved.get("shot_ref") or "").strip()
            archived_safe = vlm.safe_data_image_path(archived_ref) if archived_ref else None
            if archived_safe is not None:
                shot_ref = archived_ref
                safe_path = archived_safe
        if is_sens_blk:
            img = '<div class="none">敏感窗口只记录时间，不保留截图</div>'
            has_shot = False
        elif shot_ref and safe_path is not None:
            cap = ""
            shot_proc = (b.get("shot_proc") or "").strip()
            dom_proc = (b.get("dom_proc") or "").strip()
            mismatch = False
            if shot_proc and dom_proc and shot_proc.lower() != dom_proc.lower():
                mismatch = True
            elif b.get("shot_ts"):
                sts = int(b["shot_ts"])
                if sts < int(b["start_ts"]) - 60 or sts > int(b["end_ts"]) + 60:
                    mismatch = True
            if b.get("shot_ts") or mismatch:
                warn = (
                    ' <span class="shot-warn">（非本窗口截图，校准请以左侧文字为准）</span>'
                    if mismatch else ""
                )
                ts_txt = f'截图 {_hm(b["shot_ts"])} · ' if b.get("shot_ts") else "截图 · "
                cap = (f'<p class="shot-cap">'
                       f'{ts_txt}{_esc(shot_proc or "未知窗口")}{warn}</p>')
            rel_img = safe_path.relative_to(Path(config.DATA).resolve()).as_posix()
            img = (
                f'<img src="../{_esc(rel_img)}" class="ev-shot" alt="证据截图" loading="lazy"'
                f' tabindex="0" role="button" aria-label="点击放大查看证据截图">{cap}'
            )
            has_shot = True
        elif shot_ref:
            img = '<div class="none">截图已按保留策略清理</div>'
            has_shot = False
        else:
            img = '<div class="none">这一段没有留下截图</div>'
            has_shot = False

        exp_cat = (saved.get("expected_category") or "").strip() if saved else ""
        tag_html = ""
        lbl_box = ""
        cur_act = b.get("activity") or ""
        # 复用上方统一的 is_sens_blk，确保禁挂图与禁校准单一事实来源一致
        # 若此前校准并刷新过，优先从 saved 读取首次改写前的真实原分类与原活动，确保刷新后仍可真撤销
        orig_cat = (saved.get("orig_category") or "").strip() if saved else ""
        orig_cat = orig_cat or cat
        orig_act = (saved.get("orig_activity") or "").strip() if saved else ""
        orig_act = orig_act or cur_act
        attrs = f' data-cat="{_esc(cat)}" data-orig-cat="{_esc(orig_cat)}" data-orig-act="{_esc(orig_act)}"'
        if enable_labeling and not is_sens_blk:
            tag_cls = " show" if exp_cat else ""
            tag_txt = f"已校准·{aggregate.label(exp_cat)}" if exp_cat else ""
            tag_html = f'<em class="lbl-tag{tag_cls}">{_esc(tag_txt)}</em>'
            dom_proc = (b.get("dom_proc") or "").strip()
            dom_title = (b.get("dom_title") or "").strip()
            is_multi = bool(ruleset is not None and dom_proc and ruleset.is_multi_purpose(dom_proc))
            lbl_box = _label_box(saved, dom_proc=dom_proc, dom_title=dom_title, is_multi=is_multi)
            is_vol = "1" if is_multi else "0"
            attrs = (
                f' data-day="{_esc(day)}" data-start="{int(b["start_ts"])}"'
                f' data-end="{int(b["end_ts"])}" data-cat="{_esc(cat)}"'
                f' data-orig-cat="{_esc(orig_cat)}" data-orig-act="{_esc(orig_act)}"'
                f' data-act="{_esc(cur_act)}" data-conf="{conf_val:.2f}"'
                f' data-proc="{_esc(dom_proc)}" data-title="{_esc(dom_title)}" data-vol="{is_vol}"'
            )

        if has_shot:
            ev_body = (
                f'<div class="ev">'
                f'<div><p>{_esc(ev_text) if ev_text else "这一段根据窗口标题与进程名归类。"}</p>'
                f'<p class="ev-meta">置信度 {conf_val:.2f}</p>{lbl_box}</div>'
                f'<div>{img}</div></div>'
            )
        else:
            no_shot_note = (
                "敏感窗口只记录时间，不保留截图" if is_sens_blk
                else ("截图已按保留策略清理" if shot_ref else "未保留截图")
            )
            ev_body = (
                f'<div class="ev no-shot">'
                f'<div><p>{_esc(ev_text) if ev_text else "这一段根据窗口标题与进程名归类。"}</p>'
                f'<p class="ev-meta">置信度 {conf_val:.2f} · {no_shot_note}</p>{lbl_box}</div>'
                f'</div>'
            )

        out.append(
            f'<details class="row" id="blk-{b["id"]}"{attrs}><summary>'
            f'<span class="t">{_hm(b["start_ts"])}–{_hm(b["end_ts"])}</span>'
            f'<i class="sw" style="background:{aggregate.color(cat)}"></i>'
            f'<span class="what"><b>{aggregate.label(cat)}</b>'
            f'<span>{_esc(b.get("activity") or "")}</span>{tag_html}</span>'
            f'<span class="d">{aggregate.fmt_duration((b["end_ts"] - b["start_ts"]) / 60)}</span>'
            '<span class="chev"></span></summary>'
            f'{ev_body}</details>')
    return "\n".join(out) or '<p class="filter-empty">今天还没有数据。</p>'


def _label_toolbar_html(count: int) -> str:
    return (
        '<div class="lbl-bar" id="lblBar">'
        '<div class="lbl-bar-left">'
        '<span class="lbl-dot"></span>'
        '<span id="lblStatus" aria-live="polite">正在检测本地服务…</span>'
        '<span class="lbl-sep" aria-hidden="true">·</span>'
        f'<span id="lblCount" aria-live="polite">已校准 {count} 段</span>'
        '</div>'
        '<div class="lbl-bar-right">'
        '<label class="lbl-chk"><input type="checkbox" id="lblFixDb" checked> 同步修正账单分类</label>'
        '<button type="button" class="lbl-bar-btn primary hidden" id="lblRerenderBtn">刷新整页汇总</button>'
        '<button type="button" class="lbl-bar-btn hidden" id="lblSyncBtn">同步到本地</button>'
        '<button type="button" class="lbl-bar-btn" id="lblExportBtn">导出偏好 JSON</button>'
        '</div></div>'
    )


def _js_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")


def _label_script_html(day: str, port: int, token: str = "") -> str:
    cat_map = {c: aggregate.label(c) for c in golden.VALID_CATEGORIES}
    color_map = {c: aggregate.color(c) for c in golden.VALID_CATEGORIES}
    # 注意：template.html 使用 string.Template 渲染，此 JS 片段内不要出现美元符号
    return (
        "<script>\n"
        "(function(){\n"
        f"  var DAY = {_js_json(day)};\n"
        f"  var API = {_js_json(f'http://127.0.0.1:{int(port)}/api/golden')};\n"
        f"  var RERENDER = {_js_json(f'http://127.0.0.1:{int(port)}/api/rerender')};\n"
        f"  var HEALTH = {_js_json(f'http://127.0.0.1:{int(port)}/api/health')};\n"
        f"  var TOKEN = {_js_json(token)};\n"
        f"  var TOKEN_HDR = {_js_json(TOKEN_HEADER)};\n"
        f"  var STORE_KEY = 'focuspet_golden_' + DAY;\n"
        f"  var LABELS = {_js_json(cat_map)};\n"
        f"  var COLORS = {_js_json(color_map)};\n"
        + """  var bar = document.getElementById('lblBar');
  var statusEl = document.getElementById('lblStatus');
  var countEl = document.getElementById('lblCount');
  var fixDbEl = document.getElementById('lblFixDb');
  var rerenderBtn = document.getElementById('lblRerenderBtn');
  var syncBtn = document.getElementById('lblSyncBtn');
  var exportBtn = document.getElementById('lblExportBtn');
  var isOnline = false;
  var writeQueue = Promise.resolve();

  function enqueue(fn){
    writeQueue = writeQueue.then(fn, fn);
    return writeQueue;
  }
  function fetchApi(url, options){
    return fetch(url, options).then(function(r){
      return r.text().then(function(txt){
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch(e){}
        return {ok: r.ok, status: r.status, data: data};
      });
    });
  }

  function authHeaders(jsonBody){
    var h = {};
    if(jsonBody) h['Content-Type'] = 'application/json';
    if(TOKEN) h[TOKEN_HDR] = TOKEN;
    return h;
  }
  function readLocal(){
    try { return JSON.parse(localStorage.getItem(STORE_KEY) || '{}') || {}; }
    catch(e){ return {}; }
  }
  function writeLocal(obj){
    try { localStorage.setItem(STORE_KEY, JSON.stringify(obj)); } catch(e){}
  }
  function keyOf(row){
    return row.getAttribute('data-start') + '-' + row.getAttribute('data-end');
  }
  function parseOt(v){
    if(v === 'true' || v === true) return true;
    if(v === 'false' || v === false) return false;
    return null;
  }
  function syncKwVisibility(row){
    var ruleEl = row.querySelector('.lbl-rule');
    var kwRow = row.querySelector('.lbl-kw-row');
    if(kwRow && ruleEl) kwRow.classList.toggle('hidden', !ruleEl.checked);
  }
  function rowState(row){
    var catBtn = row.querySelector('.lbl-btn.active');
    var otBtn = row.querySelector('.lbl-ot.active');
    var ruleEl = row.querySelector('.lbl-rule');
    var exEl = row.querySelector('.lbl-exempt');
    var kwEl = row.querySelector('.lbl-kw');
    var noteEl = row.querySelector('.lbl-note');
    return {
      expected_category: catBtn ? (catBtn.getAttribute('data-val') || '') : '',
      expected_on_task: otBtn ? parseOt(otBtn.getAttribute('data-ot')) : null,
      remember_rule: ruleEl ? Boolean(ruleEl.checked) : false,
      rule_exempt: exEl ? Boolean(exEl.checked) : false,
      rule_keyword: kwEl ? kwEl.value.trim() : '',
      note: noteEl ? noteEl.value.trim() : ''
    };
  }
  function applyRow(row, st){
    var cat = (st && st.expected_category) ? st.expected_category : '';
    var ot = (st && (st.expected_on_task === true || st.expected_on_task === false)) ? String(st.expected_on_task) : 'null';
    var note = (st && st.note) ? st.note : '';
    row.querySelectorAll('.lbl-btn:not(.clear):not(.lbl-undo)').forEach(function(b){
      var v = b.getAttribute('data-val') || '';
      var on = (v !== '' && v === cat);
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    row.querySelectorAll('.lbl-ot').forEach(function(b){
      var on = (b.getAttribute('data-ot') === ot);
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    var ruleEl = row.querySelector('.lbl-rule');
    if(ruleEl && typeof st.remember_rule === 'boolean') ruleEl.checked = st.remember_rule;
    var exEl = row.querySelector('.lbl-exempt');
    if(exEl && typeof st.rule_exempt === 'boolean') exEl.checked = st.rule_exempt;
    var kwEl = row.querySelector('.lbl-kw');
    if(kwEl && typeof st.rule_keyword === 'string' && document.activeElement !== kwEl){
      kwEl.value = st.rule_keyword;
    }
    syncKwVisibility(row);
    var noteEl = row.querySelector('.lbl-note');
    if(noteEl && document.activeElement !== noteEl) noteEl.value = note;
    var tag = row.querySelector('.lbl-tag');
    if(tag){
      if(cat){
        tag.textContent = '已校准·' + (LABELS[cat] || cat);
        tag.classList.add('show');
      } else {
        tag.textContent = '';
        tag.classList.remove('show');
      }
    }
    var undoBtn = row.querySelector('.lbl-undo');
    if(undoBtn){
      var orig = row.getAttribute('data-orig-cat') || '';
      var curCat = row.getAttribute('data-cat') || '';
      undoBtn.classList.toggle('hidden', !orig || curCat === orig);
    }
    if(typeof window.__focuspetApplyFilter === 'function') window.__focuspetApplyFilter();
  }
  function refreshCount(){
    var n = 0;
    document.querySelectorAll('details.row[data-start]').forEach(function(row){
      var hasOt = Boolean(row.querySelector('.lbl-ot.active[data-ot="true"], .lbl-ot.active[data-ot="false"]'));
      if(row.querySelector('.lbl-btn.active') || hasOt) n += 1;
    });
    if(countEl) countEl.textContent = '已校准 ' + n + ' 段';
    var local = readLocal();
    var pend = 0;
    Object.keys(local).forEach(function(k){ if(local[k] && local[k].pending) pend += 1; });
    if(syncBtn) syncBtn.classList.toggle('hidden', pend === 0);
  }
  function payloadOf(row, st){
    var body = {
      date: row.getAttribute('data-day'),
      start_ts: Number(row.getAttribute('data-start')),
      end_ts: Number(row.getAttribute('data-end')),
      expected_category: st.expected_category,
      expected_on_task: st.expected_on_task,
      remember_rule: Boolean(st.remember_rule),
      rule_exempt: Boolean(st.rule_exempt),
      note: st.note,
      apply_to_db: Boolean(fixDbEl && fixDbEl.checked),
      meta: {
        current_category: row.getAttribute('data-cat') || '',
        current_activity: row.getAttribute('data-act') || '',
        orig_category: row.getAttribute('data-orig-cat') || '',
        orig_activity: row.getAttribute('data-orig-act') || '',
        current_confidence: Number(row.getAttribute('data-conf') || 0),
        dominant_proc: row.getAttribute('data-proc') || '',
        dominant_title: row.getAttribute('data-title') || ''
      }
    };
    if(st.remember_rule){
      body.rule_keyword = typeof st.rule_keyword === 'string' ? st.rule_keyword : '';
    }
    return body;
  }
  function setOnline(ok, extra){
    isOnline = ok;
    if(!bar || !statusEl) return;
    bar.classList.toggle('online', ok);
    if(ok){
      statusEl.textContent = extra || '本地服务在线 · 改动仅存本机';
    } else {
      statusEl.textContent = extra || '离线模式 · 改动暂存浏览器，可导出 JSON';
    }
  }
  function setRowMsg(row, text, cls){
    var el = row.querySelector('.lbl-msg');
    if(!el) return;
    el.textContent = text;
    el.className = 'lbl-msg ' + (cls || '');
  }
  function updateRowHeading(row, cat, actText){
    var catTitle = row.querySelector('summary .what > b');
    var actSpan = row.querySelector('summary .what > span');
    var sw = row.querySelector('summary .sw');
    if(catTitle) catTitle.textContent = LABELS[cat] || cat;
    if(sw && COLORS[cat]) sw.style.background = COLORS[cat];
    row.setAttribute('data-cat', cat);
    if(typeof actText === 'string'){
      if(actSpan) actSpan.textContent = actText;
      row.setAttribute('data-act', actText);
    }
  }
  function saveRow(row, opts){
    opts = opts || {};
    syncKwVisibility(row);
    var prevState = opts.prevState || null;
    var st = rowState(row);
    var ruleEl = row.querySelector('.lbl-rule');
    var exEl = row.querySelector('.lbl-exempt');
    var origCat = row.getAttribute('data-orig-cat') || '';
    var origAct = row.getAttribute('data-orig-act') || '';
    var curCatNow = row.getAttribute('data-cat') || '';
    var wantRevert = Boolean(opts.revertToOrig || (opts.clearAll && origCat && curCatNow !== origCat));
    var wantRevertOt = Boolean(opts.revertOnTask);
    if(opts.clearAll || opts.revertToOrig){
      st.expected_category = '';
      st.expected_on_task = null;
      st.note = '';
      row.querySelectorAll('.lbl-ot').forEach(function(b){
        var isNull = b.getAttribute('data-ot') === 'null';
        b.classList.toggle('active', isNull);
        b.setAttribute('aria-pressed', isNull ? 'true' : 'false');
      });
      var noteElClr = row.querySelector('.lbl-note');
      if(noteElClr) noteElClr.value = '';
      st.remember_rule = false;
      st.rule_exempt = false;
      if(ruleEl) ruleEl.checked = false;
      if(exEl) exEl.checked = false;
      syncKwVisibility(row);
      row.querySelectorAll('.lbl-btn:not(.clear):not(.lbl-undo)').forEach(function(b){
        b.classList.remove('active');
        b.setAttribute('aria-pressed', 'false');
      });
    }
    if((st.remember_rule || st.rule_exempt) && !st.expected_category){
      var curCat = (row.getAttribute('data-cat') || '').trim();
      if(curCat && curCat !== 'unknown' && curCat !== 'gap'){
        st.expected_category = curCat;
      } else {
        if(ruleEl) ruleEl.checked = false;
        if(exEl) exEl.checked = false;
        syncKwVisibility(row);
        setRowMsg(row, '请先点选上面一个分类再记住规则', 'warn');
        return;
      }
    }
    if(!st.remember_rule){
      st.rule_exempt = false;
      if(exEl) exEl.checked = false;
    }
    if(st.remember_rule && row.getAttribute('data-vol') === '1' && !st.rule_keyword){
      // 保留勾选并展开关键词输入框，引导用户输入关键词而非强制取消勾选陷入死锁
      syncKwVisibility(row);
      var kwInput = row.querySelector('.lbl-kw');
      if(kwInput) kwInput.focus();
      setRowMsg(row, '多用途软件请先填写匹配关键词并点保存（整款生效请到桌面端「纠错与习惯」设置）', 'warn');
      return;
    }
    var item = payloadOf(row, st);
    if(wantRevert && origCat){
      item.revert_to_orig = true;
      item.orig_category = origCat;
      item.orig_activity = origAct;
      // 撤销走服务端 revert_to_orig 专用分支，不走 apply_to_db 覆盖
      item.apply_to_db = false;
    } else if(wantRevertOt && !st.expected_category){
      item.revert_on_task = true;
      item.apply_to_db = false;
    }
    var sig = JSON.stringify(item);
    if(opts.dedupe && row._lastSavedSig === sig){
      if(opts.explicitClick) setRowMsg(row, '未改动', '');
      return;
    }
    row._lastSavedSig = sig;
    var seq = (row._seq || 0) + 1;
    row._seq = seq;
    var k = keyOf(row);
    var local = readLocal();
    item.pending = true;
    item._seq = seq;
    local[k] = item;
    writeLocal(local);
    applyRow(row, st);
    refreshCount();
    enqueue(function(){
      if(row._seq !== seq) return Promise.resolve();
      return fetchApi(API, {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify(item)
      }).then(function(resp){
        if(row._seq !== seq) return;
        var res = resp.data;
        if(resp.ok && res && res.ok){
          var cur = readLocal();
          if(cur[k] && cur[k]._seq === seq) cur[k].pending = false;
          writeLocal(cur);
          setOnline(true);
          if(wantRevert && origCat){
            if(res.db_updated){
              updateRowHeading(row, origCat, origAct);
              if(rerenderBtn) rerenderBtn.classList.remove('hidden');
            }
          } else if(wantRevertOt && res.db_updated){
            if(rerenderBtn) rerenderBtn.classList.remove('hidden');
          } else if(res.db_updated && st.expected_category){
            var newAct = (st.expected_category !== origCat)
              ? ('人工修正：' + (LABELS[st.expected_category] || st.expected_category))
              : origAct;
            updateRowHeading(row, st.expected_category, newAct);
            if(rerenderBtn) rerenderBtn.classList.remove('hidden');
          } else if(res.db_updated && st.expected_on_task !== null){
            if(rerenderBtn) rerenderBtn.classList.remove('hidden');
          }
          applyRow(row, st);
          if(wantRevert){
            setRowMsg(row, res.db_updated ? '已撤销校准并恢复原分类' : '已清除偏好（账单时段未还原）', res.db_updated ? 'ok' : 'warn');
          } else if(wantRevertOt){
            setRowMsg(row, res.db_updated ? '已清除目标符合度并恢复默认判断' : '已清除目标符合度偏好', 'ok');
          } else if(res.rule_saved && res.db_updated){
            setRowMsg(row, '已修正账单并记住本机规则', 'ok');
          } else if(res.rule_saved){
            setRowMsg(row, '已记住本机规则（后续即生效）', 'ok');
          } else if(st.remember_rule && !res.rule_saved && row.getAttribute('data-vol') === '1'){
            setRowMsg(row, '规则未保存：多用途软件关键词须为本段窗口标题中的至少 2 个字', 'warn');
          } else if(res.db_updated && !st.expected_category && st.expected_on_task !== null){
            setRowMsg(row, '已同步目标符合度到账单', 'ok');
          } else if(res.db_updated){
            setRowMsg(row, '已修正本段分类，可点上方「刷新整页汇总」', 'ok');
          } else if(fixDbEl && fixDbEl.checked && st.expected_category){
            setRowMsg(row, '已保存本机偏好（原时段边界已变化，未直接改写账单）', 'warn');
          } else if(st.expected_on_task !== null && !st.expected_category){
            setRowMsg(row, '已保存目标符合度偏好', 'ok');
          } else {
            setRowMsg(row, st.expected_category ? '已保存到本机偏好' : '已清除校准', 'ok');
          }
          refreshCount();
        } else if(resp.status === 400){
          row._lastSavedSig = '';
          var cur400 = readLocal();
          if(cur400[k] && cur400[k]._seq === seq) delete cur400[k];
          writeLocal(cur400);
          if(prevState) applyRow(row, prevState);
          setOnline(true);
          setRowMsg(row, (res && res.error) ? res.error : '该时段不可校准（可能已变更为敏感段）', 'warn');
          refreshCount();
        } else if(resp.status === 401 || resp.status === 403){
          row._lastSavedSig = '';
          setOnline(false, '本页令牌已失效，请从托盘重新打开今日日报');
          setRowMsg(row, '令牌已失效，改动已暂存浏览器', 'warn');
          refreshCount();
        } else {
          row._lastSavedSig = '';
          setRowMsg(row, '本地服务异常（HTTP ' + resp.status + '），已暂存浏览器', 'warn');
          refreshCount();
        }
      }).catch(function(){
        if(row._seq !== seq) return;
        row._lastSavedSig = '';
        setOnline(false);
        setRowMsg(row, '本地服务未运行，已暂存浏览器', 'warn');
        refreshCount();
      });
    });
  }
  function syncPending(){
    return enqueue(function(){
      var local = readLocal();
      var entries = [];
      Object.keys(local).forEach(function(k){
        if(local[k] && local[k].pending) entries.push({k: k, seq: local[k]._seq || 0, item: local[k]});
      });
      if(!entries.length) return Promise.resolve(true);
      var rowsByKey = {};
      document.querySelectorAll('details.row[data-start]').forEach(function(r){ rowsByKey[keyOf(r)] = r; });

      function applySyncedRow(e, rowUpdated){
        var r = rowsByKey[e.k];
        if(!r) return;
        if(rowUpdated){
          var origC = r.getAttribute('data-orig-cat') || '';
          var origA = r.getAttribute('data-orig-act') || '';
          if(e.item.revert_to_orig && origC){
            updateRowHeading(r, origC, origA);
          } else if(e.item.apply_to_db && e.item.expected_category){
            var na = (e.item.expected_category !== origC)
              ? ('人工修正：' + (LABELS[e.item.expected_category] || e.item.expected_category))
              : origA;
            updateRowHeading(r, e.item.expected_category, na);
          }
        }
        setRowMsg(r, '已同步到本机', 'ok');
      }

      return fetchApi(API, {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({items: entries.map(function(e){ return e.item; })})
      }).then(function(resp){
        var res = resp.data;
        if(resp.ok && res && res.ok){
          var cur = readLocal();
          var perRow = Array.isArray(res.item_db_updated) ? res.item_db_updated : null;
          entries.forEach(function(e, idx){
            if(cur[e.k] && (cur[e.k]._seq || 0) === e.seq) cur[e.k].pending = false;
            applySyncedRow(e, perRow ? Boolean(perRow[idx]) : Boolean(res.db_updated));
          });
          writeLocal(cur);
          if(res.db_updated && rerenderBtn) rerenderBtn.classList.remove('hidden');
          setOnline(true, '已同步 ' + entries.length + ' 条本地偏好');
          refreshCount();
          return true;
        }
        if(resp.status === 401 || resp.status === 403){
          setOnline(false, '本页令牌已失效，请从托盘重新打开今日日报');
          refreshCount();
          return false;
        }
        if(resp.status !== 400){
          setOnline(false, '本地服务异常（HTTP ' + resp.status + '），请稍后重试');
          refreshCount();
          return false;
        }
        // 批量被 HTTP 400 拒绝时自动降级逐条同步：仅清除确实返回 400 的失效/敏感条目，保留合法待同步项
        var okCount = 0;
        var dropCount = 0;
        var anyDb = false;
        var aborted = '';
        var p = Promise.resolve();
        entries.forEach(function(e){
          p = p.then(function(){
            if(aborted) return;
            return fetchApi(API, {
              method: 'POST',
              headers: authHeaders(true),
              body: JSON.stringify(e.item)
            }).then(function(ir){
              var r1 = ir.data;
              var cur = readLocal();
              if(ir.ok && r1 && r1.ok){
                if(cur[e.k] && (cur[e.k]._seq || 0) === e.seq) cur[e.k].pending = false;
                writeLocal(cur);
                okCount += 1;
                if(r1.db_updated) anyDb = true;
                applySyncedRow(e, Boolean(r1.db_updated));
              } else if(ir.status === 400){
                if(cur[e.k] && (cur[e.k]._seq || 0) === e.seq) delete cur[e.k];
                writeLocal(cur);
                dropCount += 1;
                if(rowsByKey[e.k]){
                  setRowMsg(
                    rowsByKey[e.k],
                    (r1 && r1.error) ? (r1.error + '，已跳过') : '该时段不可同步（可能已变更为敏感段），已跳过',
                    'warn'
                  );
                }
              } else if(ir.status === 401 || ir.status === 403){
                aborted = 'auth';
              } else {
                aborted = 'err';
              }
            }).catch(function(){
              aborted = 'net';
            });
          });
        });
        return p.then(function(){
          if(aborted === 'auth'){
            setOnline(false, '本页令牌已失效，请从托盘重新打开今日日报');
            refreshCount();
            return false;
          }
          if(aborted){
            setOnline(false);
            refreshCount();
            return false;
          }
          if(anyDb && rerenderBtn) rerenderBtn.classList.remove('hidden');
          var msg = '已同步 ' + okCount + ' 条' + (dropCount ? ('，跳过 ' + dropCount + ' 条无效暂存') : '');
          setOnline(true, msg);
          refreshCount();
          return true;
        });
      }).catch(function(){
        setOnline(false);
        refreshCount();
        return false;
      });
    });
  }

  document.querySelectorAll('details.row[data-start]').forEach(function(row){
    row.querySelectorAll('.lbl-btn:not(.lbl-undo)').forEach(function(btn){
      btn.addEventListener('click', function(){
        var prevState = rowState(row);
        var val = btn.getAttribute('data-val') || '';
        if(val !== '' && prevState.expected_category === val){
          return;
        }
        row.querySelectorAll('.lbl-btn:not(.clear):not(.lbl-undo)').forEach(function(b){
          var on = (val !== '' && b === btn);
          b.classList.toggle('active', on);
          b.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
        var isClear = (val === '');
        var revertOtOnClear = isClear && !prevState.expected_category && prevState.expected_on_task !== null;
        saveRow(row, {clearAll: isClear, revertOnTask: revertOtOnClear, prevState: prevState});
      });
    });
    var undoBtn = row.querySelector('.lbl-undo');
    if(undoBtn){
      undoBtn.addEventListener('click', function(){
        saveRow(row, {revertToOrig: true});
      });
    }
    row.querySelectorAll('.lbl-ot').forEach(function(btn){
      btn.addEventListener('click', function(){
        var prevState = rowState(row);
        var nextOt = parseOt(btn.getAttribute('data-ot'));
        if(prevState.expected_on_task === nextOt){
          return;
        }
        row.querySelectorAll('.lbl-ot').forEach(function(b){
          b.classList.remove('active');
          b.setAttribute('aria-pressed', 'false');
        });
        btn.classList.add('active');
        btn.setAttribute('aria-pressed', 'true');
        var wantRevOt = (nextOt === null && prevState.expected_on_task !== null && !prevState.expected_category);
        saveRow(row, {prevState: prevState, revertOnTask: wantRevOt});
      });
    });
    var ruleEl = row.querySelector('.lbl-rule');
    if(ruleEl){
      ruleEl.addEventListener('change', function(){
        var prevState = rowState(row);
        prevState.remember_rule = !ruleEl.checked;
        if(!ruleEl.checked && exEl) exEl.checked = false;
        saveRow(row, {prevState: prevState});
      });
    }
    var exEl = row.querySelector('.lbl-exempt');
    if(exEl){
      exEl.addEventListener('change', function(){
        var prevState = rowState(row);
        prevState.rule_exempt = !exEl.checked;
        if(exEl.checked && ruleEl && !ruleEl.checked) ruleEl.checked = true;
        saveRow(row, {prevState: prevState});
      });
    }
    var kwEl = row.querySelector('.lbl-kw');
    if(kwEl){
      kwEl.addEventListener('keydown', function(e){
        if(e.key === 'Enter'){ e.preventDefault(); kwEl.blur(); }
      });
      kwEl.addEventListener('change', function(){
        if(ruleEl && ruleEl.checked) saveRow(row, {dedupe: true});
      });
    }
    var kwSave = row.querySelector('.lbl-kw-save');
    if(kwSave){
      kwSave.addEventListener('click', function(){
        if(ruleEl && ruleEl.checked){
          saveRow(row, {dedupe: true, explicitClick: true});
        } else {
          setRowMsg(row, '请先勾选「记住为本机规则」', 'warn');
        }
      });
    }
    var noteEl = row.querySelector('.lbl-note');
    if(noteEl){
      noteEl.addEventListener('keydown', function(e){
        if(e.key === 'Enter'){ e.preventDefault(); noteEl.blur(); }
      });
      noteEl.addEventListener('change', function(){ saveRow(row, {dedupe: true}); });
    }
    var noteSave = row.querySelector('.lbl-note-save');
    if(noteSave){
      noteSave.addEventListener('click', function(){ saveRow(row, {dedupe: true, explicitClick: true}); });
    }
  });

  if(rerenderBtn){
    rerenderBtn.addEventListener('click', function(){
      rerenderBtn.disabled = true;
      rerenderBtn.textContent = '正在刷新…';
      syncPending().then(function(synced){
        if(!synced){
          rerenderBtn.disabled = false;
          rerenderBtn.textContent = '刷新整页汇总';
          setOnline(false, '尚有本地改动未能同步，请稍后重试或先导出 JSON');
          return null;
        }
        return fetchApi(RERENDER, {
          method: 'POST',
          headers: authHeaders(true),
          body: JSON.stringify({day: DAY})
        });
      }).then(function(resp){
        if(resp === null) return;
        var res = resp.data;
        if(resp.ok && res && res.ok){
          window.location.reload();
        } else if(resp.status === 401 || resp.status === 403){
          rerenderBtn.disabled = false;
          rerenderBtn.textContent = '刷新整页汇总';
          setOnline(false, '本页令牌已失效，请从托盘重新打开今日日报');
        } else {
          rerenderBtn.disabled = false;
          rerenderBtn.textContent = '刷新整页汇总';
          setOnline(true, (res && res.error) ? res.error : ('重渲染失败（HTTP ' + resp.status + '）'));
        }
      }).catch(function(){
        rerenderBtn.disabled = false;
        rerenderBtn.textContent = '刷新整页汇总';
        setOnline(false);
      });
    });
  }
  if(syncBtn){
    syncBtn.addEventListener('click', function(){
      syncPending();
    });
  }
  if(exportBtn){
    exportBtn.addEventListener('click', function(){
      var items = [];
      document.querySelectorAll('details.row[data-start]').forEach(function(row){
        var st = rowState(row);
        if(st.expected_category || st.expected_on_task !== null || st.note || st.remember_rule || st.rule_exempt){
          items.push(payloadOf(row, st));
        }
      });
      var blob = new Blob([JSON.stringify({day: DAY, items: items}, null, 2)], {type: 'application/json'});
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'focuspet-prefs-' + DAY + '.json';
      a.click();
      setTimeout(function(){ URL.revokeObjectURL(url); }, 1000);
    });
  }

  // 初始化：先恢复本地暂存与撤销按钮显隐，再把拉取服务端状态纳入串行队列
  var cached = readLocal();
  document.querySelectorAll('details.row[data-start]').forEach(function(row){
    var k = keyOf(row);
    if(cached[k]){
      applyRow(row, cached[k]);
    } else {
      var undoBtn = row.querySelector('.lbl-undo');
      if(undoBtn){
        var orig = row.getAttribute('data-orig-cat') || '';
        var curCat = row.getAttribute('data-cat') || '';
        undoBtn.classList.toggle('hidden', !orig || curCat === orig);
      }
    }
  });
  refreshCount();

  fetchApi(HEALTH).then(function(h){
    if(!h.ok || !h.data || !h.data.ok) throw new Error('bad');
    return syncPending().then(function(synced){
      if(!synced) return;
      return enqueue(function(){
        return fetchApi(
          API.replace('/api/golden', '/api/golden?day=' + encodeURIComponent(DAY)),
          {headers: authHeaders(false)}
        ).then(function(resp){
          var res = resp.data;
          if(resp.status === 401 || resp.status === 403){
            setOnline(false, '本页令牌已失效，请从托盘重新打开今日日报');
            refreshCount();
            return;
          }
          if(resp.ok && res && res.ok && res.labels){
            var cur = readLocal();
            document.querySelectorAll('details.row[data-start]').forEach(function(row){
              var k = keyOf(row);
              if(cur[k] && cur[k].pending) return; // 保护尚未同步的新本地改动，不被旧 GET 覆盖
              if(res.labels[k]){
                var srv = res.labels[k];
                var merged = {
                  expected_category: srv.expected_category || '',
                  expected_on_task: (srv.expected_on_task === true || srv.expected_on_task === false) ? srv.expected_on_task : null,
                  note: srv.note || '',
                  remember_rule: false,
                  rule_exempt: false
                };
                applyRow(row, merged);
                var item = payloadOf(row, merged);
                item.pending = false;
                cur[k] = item;
              } else if(cur[k]){
                delete cur[k];
                applyRow(row, {
                  expected_category: '',
                  expected_on_task: null,
                  note: '',
                  remember_rule: false,
                  rule_exempt: false
                });
              }
            });
            writeLocal(cur);
            refreshCount();
          }
          setOnline(true);
        });
      });
    });
  }).catch(function(){
    setOnline(false);
    refreshCount();
  });
})();
</script>"""
    )


def render_day(cfg: dict, store, day: str | None = None,
               open_browser: bool | None = None, out_name: str | None = None,
               enable_labeling: bool | None = None, ruleset=None) -> Path:
    day = day or day_of(time.time())
    if not _valid_day(day):
        raise ValueError(f"非法日期参数：{day}")
    if out_name is not None:
        if Path(out_name).name != out_name or ".." in out_name or "/" in out_name or "\\" in out_name:
            raise ValueError(f"非法输出文件名：{out_name}")
    d = collect(store, day)
    m = d["metrics"]
    if enable_labeling is None:
        enable_labeling = (out_name != "demo.html")
    existing = golden.day_labels(day) if enable_labeling else {}
    port = int(cfg.get("report", {}).get("label_port", 18923))
    # 日报仅内嵌绑定该日期的 HMAC 作用域令牌，绝不写入跨天主密钥
    token = get_day_token(store, day) if enable_labeling else ""

    if not d["blocks"]:
        if d["samples"]:
            wait_lbl = f"{int(cfg['analyze'].get('batch_minutes', 15))} 分钟" if vlm.enabled(cfg) else "1 分钟"
            summary = f"刚开始记录，还没攒够第一批（{wait_lbl}），过一会儿再看。"
            sub = f"已经记下 {d['samples']} 条采样；第一批分析会在本个 {wait_lbl} 窗口结束时完成。"
        else:
            summary = "今天还没有数据——程序可能没在运行。"
            sub = "先让余光跑一天，晚上再来看。"
    else:
        summary = aggregate.summary_line(m, d["prev_focus"], d["last_goal"])
        if m.get("goal_tracked", True):
            sub = (f"识别出 {m['block_count']} 段 · 有效比 {m['effective_ratio'] * 100:.0f}% · "
                   f"最长一段专注 {aggregate.fmt_duration(d['longest_focus'])}")
        else:
            sub = (f"识别出 {m['block_count']} 段 · 有效比 {m['effective_ratio'] * 100:.0f}% · "
                   f"深度工作 {aggregate.fmt_duration(m['deep_minutes'])}"
                   f"（没声明目标，专注不参与统计）")

    from ..analyze.rules import RuleSet
    rs = ruleset if ruleset is not None else (RuleSet() if enable_labeling else None)
    is_demo = (out_name == "demo.html")
    date_cn = time.strftime("%Y 年 %m 月 %d 日", time.strptime(day, "%Y-%m-%d"))
    tracked_txt = aggregate.fmt_duration(m["total_minutes"])
    goal_txt = d.get("goal_text") or ""
    head_meta = (
        f"今日目标：{goal_txt} · 在电脑前 {tracked_txt}"
        if goal_txt else f"未声明今日目标 · 在电脑前 {tracked_txt}"
    )
    tpl = Template(TEMPLATE.read_text(encoding="utf-8"))
    blocks_html = _blocks(d, existing=existing, enable_labeling=enable_labeling, ruleset=rs)
    rendered_keys = {
        f"{int(b['start_ts'])}-{int(b['end_ts'])}"
        for b in d["blocks"]
        if b["category"] != "gap"
    }
    labeled_count = sum(
        1 for k, v in existing.items()
        if k in rendered_keys
        and (v.get("expected_category") or v.get("expected_on_task") in (True, False))
    )
    out = tpl.safe_substitute(
        title=f"余光 · {day} 时间账单",
        date_cn=date_cn,
        head_meta=_esc(head_meta),
        nav_links=_nav_links(day, is_demo=is_demo),
        summary=_esc(summary),
        sub_line=_esc(sub),
        cards=_cards(d),
        ruler=_ruler(),
        timeline=_timeline(d),
        legend=_legend(d) or '<div class="tag-static">暂无分类数据</div>',
        filter_bar=_filter_bar_html(enable_labeling),
        label_toolbar=_label_toolbar_html(labeled_count) if enable_labeling else "",
        blocks=blocks_html,
        suggestion=_esc(aggregate.suggestion(m)),
        version=_esc(cfg["app"].get("version", "0.2.0")),
        footer_right=f"生成于 {time.strftime('%H:%M')} · {d['samples']} 条采样",
        label_script=_label_script_html(day, port, token=token) if enable_labeling else "",
    )

    folder = Path(config.REPORTS)
    folder.mkdir(parents=True, exist_ok=True)
    name = out_name or f"{day}.html"
    path = folder / name
    with maintenance.REPORT_IO_LOCK:
        tmp = folder / f".{name}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_text(out, encoding="utf-8")
        os.replace(tmp, path)
    log.info("日报已生成：%s（%d 字节，覆盖同日旧版）", path, path.stat().st_size)

    if open_browser is None:
        open_browser = bool(cfg["report"].get("open_browser", True))
    if open_browser:
        open_in_browser(path, cfg)
    return path
