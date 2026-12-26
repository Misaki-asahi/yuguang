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

from .. import config
from ..analyze import aggregate, golden
from ..capture.store import day_of
from ..label_server import TOKEN_HEADER, get_label_token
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
            t = "" if r["sensitive"] else (r["title"] or "").strip()[:60]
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

    m = aggregate.metrics(blocks, idle_min)
    prev_day = day_of(start - 86400)
    prev_blocks = [dict(b) for b in store.blocks(prev_day)]
    prev_focus = aggregate.metrics(prev_blocks)["focus_minutes"] if prev_blocks else None

    recovery, alert_count = _recovery(store, day)
    longest = max((int(b["end_ts"]) - int(b["start_ts"]) for b in blocks
                   if b["category"] == "deep_work"), default=0)
    goal = store.goal_of_day(day)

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
                      "≥ 25 分钟连续段")
        if m["focus_minutes"] <= 0 and m["deep_minutes"] > 0:
            focus_card = ("is-focus", aggregate.fmt_duration(m["focus_minutes"]), "深度专注",
                          f"未满 25 分 · 深度工作 {aggregate.fmt_duration(m['deep_minutes'])}")
    else:
        # 没声明目标时不要写「0 分钟」——那不是成绩差，是没测量
        focus_card = ("", "未统计", "深度专注",
                      f"未声明目标 · 深度工作 {aggregate.fmt_duration(m['deep_minutes'])}")
    cons_cls = "is-consume" if m["consumption_minutes"] > 0 else ""
    longest_val = aggregate.fmt_duration(d["longest_focus"]) if d["longest_focus"] > 0 else "0 分钟"
    items = [
        focus_card,
        (cons_cls, aggregate.fmt_duration(m["consumption_minutes"]), "消耗时长", "娱乐 + 无目的浏览"),
        ("", ratio, "有效比", "生产性 ÷ 在电脑前"),
        ("", longest_val, "最长专注", "今日单段深度工作"),
        ("", f"{m['switches']} 次", "切换次数", f"约每小时 {per_hour:.1f} 次"),
    ]
    return "\n".join(
        f'<div class="metric{" " + cls if cls else ""}"><b>{_esc(v)}</b><span>{_esc(k)}</span>'
        f'<small>{_esc(s)}</small></div>' for cls, v, k, s in items)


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
    return "".join(links) if links else '<span class="tag-static">余光 · 本地时间账单</span>'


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
    cat_btns.append('<button type="button" class="lbl-btn clear" data-val="">清除</button>')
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
        + '<label class="lbl-chk"><input type="checkbox" class="lbl-rule"> 记住规则</label>'
        + '<label class="lbl-chk"><input type="checkbox" class="lbl-exempt"> 免提醒</label>'
        + '</div>'
        '<div class="lbl-row lbl-kw-row hidden"><span class="lbl-cap">匹配关键词：</span>'
        + f'<input class="lbl-kw" type="text" value="{_esc(default_kw)}" placeholder="留空则匹配整款软件">'
        + f'<span class="lbl-proc-hint">{proc_hint}</span>'
        + '</div>'
        '<div class="lbl-row">'
        + f'<input class="lbl-note" type="text" value="{_esc(note)}" placeholder="备注（可选，回车保存）">'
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
                '<span></span></div>')
            continue

        ev_text = _evidence(b, d["analyses"])
        conf_val = _conf_for(b, d["analyses"])
        key = f"{int(b['start_ts'])}-{int(b['end_ts'])}"
        saved = existing.get(key)

        shot_ref = b.get("shot_ref")
        if (not shot_ref or not (Path(config.DATA) / shot_ref).exists()) and saved:
            archived_ref = (saved.get("shot_ref") or "").strip()
            if archived_ref and (Path(config.DATA) / archived_ref).exists():
                shot_ref = archived_ref
        if shot_ref and (Path(config.DATA) / shot_ref).exists():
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
            img = f'<img src="../{_esc(shot_ref)}" alt="证据截图" loading="lazy" tabindex="0">{cap}'
        elif shot_ref:
            img = '<div class="none">截图已按保留策略清理</div>'
        else:
            img = '<div class="none">这一段没有留下截图</div>'

        exp_cat = (saved.get("expected_category") or "").strip() if saved else ""
        tag_html = ""
        lbl_box = ""
        attrs = f' data-cat="{_esc(cat)}" data-orig-cat="{_esc(cat)}"'
        if enable_labeling:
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
                f' data-orig-cat="{_esc(cat)}"'
                f' data-act="{_esc(b.get("activity") or "")}" data-conf="{conf_val:.2f}"'
                f' data-proc="{_esc(dom_proc)}" data-title="{_esc(dom_title)}" data-vol="{is_vol}"'
            )

        ev_body = (
            '<div class="ev">'
            f'<div><p>{_esc(ev_text) if ev_text else "这一段的依据是窗口标题与进程名（元数据档）。"}</p>'
            f'<p class="ev-meta">置信度 {conf_val:.2f}</p>{lbl_box}</div>'
            f'<div>{img}</div></div>')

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
        f'<span id="lblCount">已校准 {count} 段</span>'
        '</div>'
        '<div class="lbl-bar-right">'
        '<label class="lbl-chk"><input type="checkbox" id="lblFixDb" checked> 同步修正账单分类</label>'
        '<button type="button" class="lbl-bar-btn primary hidden" id="lblRerenderBtn">刷新整页汇总</button>'
        '<button type="button" class="lbl-bar-btn hidden" id="lblSyncBtn">同步到本地</button>'
        '<button type="button" class="lbl-bar-btn" id="lblExportBtn">导出偏好 JSON</button>'
        '</div></div>'
    )


def _label_script_html(day: str, port: int, token: str = "") -> str:
    cat_map = {c: aggregate.label(c) for c in golden.VALID_CATEGORIES}
    color_map = {c: aggregate.color(c) for c in golden.VALID_CATEGORIES}
    # 注意：template.html 使用 string.Template 渲染，此 JS 片段内不要出现美元符号
    return (
        "<script>\n"
        "(function(){\n"
        f"  var DAY = {json.dumps(day)};\n"
        f"  var API = {json.dumps(f'http://127.0.0.1:{int(port)}/api/golden')};\n"
        f"  var RERENDER = {json.dumps(f'http://127.0.0.1:{int(port)}/api/rerender')};\n"
        f"  var HEALTH = {json.dumps(f'http://127.0.0.1:{int(port)}/api/health')};\n"
        f"  var TOKEN = {json.dumps(token)};\n"
        f"  var TOKEN_HDR = {json.dumps(TOKEN_HEADER)};\n"
        f"  var STORE_KEY = 'focuspet_golden_' + DAY;\n"
        f"  var LABELS = {json.dumps(cat_map, ensure_ascii=False)};\n"
        f"  var COLORS = {json.dumps(color_map, ensure_ascii=False)};\n"
        + """  var bar = document.getElementById('lblBar');
  var statusEl = document.getElementById('lblStatus');
  var countEl = document.getElementById('lblCount');
  var fixDbEl = document.getElementById('lblFixDb');
  var rerenderBtn = document.getElementById('lblRerenderBtn');
  var syncBtn = document.getElementById('lblSyncBtn');
  var exportBtn = document.getElementById('lblExportBtn');
  var isOnline = false;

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
      if(row.querySelector('.lbl-btn.active')) n += 1;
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
      statusEl.textContent = extra || '离线模式 · 改动暂存浏览器，可导出导入';
    }
  }
  function setRowMsg(row, text, cls){
    var el = row.querySelector('.lbl-msg');
    if(!el) return;
    el.textContent = text;
    el.className = 'lbl-msg ' + (cls || '');
  }
  function updateRowHeading(row, cat){
    var catTitle = row.querySelector('summary .what > b');
    var sw = row.querySelector('summary .sw');
    if(catTitle) catTitle.textContent = LABELS[cat] || cat;
    if(sw && COLORS[cat]) sw.style.background = COLORS[cat];
    row.setAttribute('data-cat', cat);
  }
  function saveRow(row, opts){
    opts = opts || {};
    syncKwVisibility(row);
    var st = rowState(row);
    var ruleEl = row.querySelector('.lbl-rule');
    var exEl = row.querySelector('.lbl-exempt');
    if(opts.clearAll){
      st.expected_category = '';
      st.remember_rule = false;
      st.rule_exempt = false;
      if(ruleEl) ruleEl.checked = false;
      if(exEl) exEl.checked = false;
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
    if(st.remember_rule && row.getAttribute('data-vol') === '1' && !st.rule_keyword){
      if(!confirm((row.getAttribute('data-proc') || '该软件') + '在不同场景下用途不同，当前匹配关键词为空，记住后会按整款软件生效。确定吗？')){
        if(ruleEl) ruleEl.checked = false;
        st.remember_rule = false;
        syncKwVisibility(row);
      }
    }
    var seq = (row._seq || 0) + 1;
    row._seq = seq;
    var k = keyOf(row);
    var local = readLocal();
    var item = payloadOf(row, st);
    item.pending = true;
    item._seq = seq;
    local[k] = item;
    writeLocal(local);
    applyRow(row, st);
    refreshCount();
    fetch(API, {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify(item)
    }).then(function(r){ return r.json(); }).then(function(res){
      if(row._seq !== seq) return; // 丢弃乱序返回的旧响应
      if(res && res.ok){
        var cur = readLocal();
        if(cur[k] && cur[k]._seq === seq) cur[k].pending = false;
        writeLocal(cur);
        setOnline(true);
        if(res.db_updated && st.expected_category){
          updateRowHeading(row, st.expected_category);
          if(rerenderBtn) rerenderBtn.classList.remove('hidden');
        }
        applyRow(row, st);
        if(res.rule_saved && res.db_updated){
          setRowMsg(row, '已修正账单并记住本机规则', 'ok');
        } else if(res.rule_saved){
          setRowMsg(row, '已记住本机规则（后续即生效）', 'ok');
        } else if(res.db_updated){
          setRowMsg(row, '已修正本段分类，可点上方「刷新整页汇总」', 'ok');
        } else if(fixDbEl && fixDbEl.checked && st.expected_category){
          setRowMsg(row, '已保存本机偏好（原时段边界已变化，未直接改写账单）', 'warn');
        } else {
          setRowMsg(row, st.expected_category ? '已保存到本机偏好' : '已清除校准', 'ok');
        }
        refreshCount();
      } else {
        setRowMsg(row, '保存失败，已暂存浏览器', 'warn');
      }
    }).catch(function(){
      if(row._seq !== seq) return;
      setOnline(false);
      setRowMsg(row, '本地服务未运行，已暂存浏览器', 'warn');
      refreshCount();
    });
  }
  function syncPending(){
    var local = readLocal();
    var entries = [];
    Object.keys(local).forEach(function(k){
      if(local[k] && local[k].pending) entries.push({k: k, seq: local[k]._seq || 0, item: local[k]});
    });
    if(!entries.length) return Promise.resolve(true);
    return fetch(API, {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({items: entries.map(function(e){ return e.item; })})
    }).then(function(r){ return r.json(); }).then(function(res){
      if(res && res.ok){
        var cur = readLocal();
        entries.forEach(function(e){
          if(cur[e.k] && (cur[e.k]._seq || 0) === e.seq) cur[e.k].pending = false;
        });
        writeLocal(cur);
        if(res.db_updated && rerenderBtn) rerenderBtn.classList.remove('hidden');
        setOnline(true, '已同步 ' + entries.length + ' 条本地偏好');
        refreshCount();
        return true;
      }
      return false;
    }).catch(function(){
      setOnline(false);
      return false;
    });
  }

  document.querySelectorAll('details.row[data-start]').forEach(function(row){
    row.querySelectorAll('.lbl-btn:not(.lbl-undo)').forEach(function(btn){
      btn.addEventListener('click', function(){
        var val = btn.getAttribute('data-val') || '';
        row.querySelectorAll('.lbl-btn:not(.clear):not(.lbl-undo)').forEach(function(b){
          b.classList.toggle('active', val !== '' && b === btn);
        });
        saveRow(row, {clearAll: val === ''});
      });
    });
    var undoBtn = row.querySelector('.lbl-undo');
    if(undoBtn){
      undoBtn.addEventListener('click', function(){
        var orig = row.getAttribute('data-orig-cat') || '';
        if(!orig) return;
        row.querySelectorAll('.lbl-btn:not(.clear):not(.lbl-undo)').forEach(function(b){
          b.classList.toggle('active', b.getAttribute('data-val') === orig);
        });
        saveRow(row);
      });
    }
    row.querySelectorAll('.lbl-ot').forEach(function(btn){
      btn.addEventListener('click', function(){
        row.querySelectorAll('.lbl-ot').forEach(function(b){ b.classList.remove('active'); });
        btn.classList.add('active');
        saveRow(row);
      });
    });
    var ruleEl = row.querySelector('.lbl-rule');
    if(ruleEl){
      ruleEl.addEventListener('change', function(){ saveRow(row); });
    }
    var exEl = row.querySelector('.lbl-exempt');
    if(exEl){
      exEl.addEventListener('change', function(){
        if(exEl.checked && ruleEl && !ruleEl.checked) ruleEl.checked = true;
        saveRow(row);
      });
    }
    var kwEl = row.querySelector('.lbl-kw');
    if(kwEl){
      kwEl.addEventListener('keydown', function(e){
        if(e.key === 'Enter'){ e.preventDefault(); kwEl.blur(); }
      });
      kwEl.addEventListener('change', function(){
        if(ruleEl && ruleEl.checked) saveRow(row);
      });
    }
    var noteEl = row.querySelector('.lbl-note');
    if(noteEl){
      noteEl.addEventListener('keydown', function(e){
        if(e.key === 'Enter'){ e.preventDefault(); noteEl.blur(); }
      });
      noteEl.addEventListener('change', function(){ saveRow(row); });
    }
  });

  if(rerenderBtn){
    rerenderBtn.addEventListener('click', function(){
      rerenderBtn.disabled = true;
      rerenderBtn.textContent = '正在刷新…';
      syncPending().then(function(){
        return fetch(RERENDER, {
          method: 'POST',
          headers: authHeaders(true),
          body: JSON.stringify({day: DAY})
        });
      }).then(function(r){ return r.json(); }).then(function(res){
        if(res && res.ok){
          window.location.reload();
        } else {
          rerenderBtn.disabled = false;
          rerenderBtn.textContent = '刷新整页汇总';
          setOnline(true, '重渲染失败，请稍后重试');
        }
      }).catch(function(){
        rerenderBtn.disabled = false;
        rerenderBtn.textContent = '刷新整页汇总';
        setOnline(false);
      });
    });
  }
  if(syncBtn){
    syncBtn.addEventListener('click', function(){ syncPending(); });
  }
  if(exportBtn){
    exportBtn.addEventListener('click', function(){
      var items = [];
      document.querySelectorAll('details.row[data-start]').forEach(function(row){
        var st = rowState(row);
        if(st.expected_category || st.expected_on_task !== null || st.note || st.remember_rule){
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

  // 初始化：先恢复本地暂存，再尝试连本地服务同步并对齐服务端状态
  var cached = readLocal();
  document.querySelectorAll('details.row[data-start]').forEach(function(row){
    var k = keyOf(row);
    if(cached[k]) applyRow(row, cached[k]);
  });
  refreshCount();

  fetch(HEALTH, {headers: authHeaders(false)}).then(function(r){ return r.json(); }).then(function(h){
    if(!h || !h.ok) throw new Error('bad');
    return syncPending().then(function(){
      return fetch(API.replace('/api/golden', '/api/golden?day=' + encodeURIComponent(DAY)), {headers: authHeaders(false)});
    }).then(function(r){ return r.json(); }).then(function(res){
      if(res && res.ok && res.labels){
        var cur = readLocal();
        document.querySelectorAll('details.row[data-start]').forEach(function(row){
          var k = keyOf(row);
          if(res.labels[k]){
            var merged = Object.assign({}, cur[k] || {}, res.labels[k]);
            applyRow(row, merged);
            var item = payloadOf(row, merged);
            item.pending = false;
            cur[k] = item;
          } else if(cur[k] && !cur[k].pending){
            delete cur[k];
            applyRow(row, {expected_category: '', expected_on_task: null, note: ''});
          }
        });
        writeLocal(cur);
        refreshCount();
      }
      setOnline(true);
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
    d = collect(store, day)
    m = d["metrics"]
    if enable_labeling is None:
        enable_labeling = (out_name != "demo.html")
    existing = golden.day_labels(day) if enable_labeling else {}
    port = int(cfg.get("report", {}).get("label_port", 18923))
    token = get_label_token(store) if enable_labeling else ""

    if not d["blocks"]:
        if d["samples"]:
            summary = "刚开始记录，还没攒够第一批（15 分钟），过一会儿再看。"
            sub = (f"已经记下 {d['samples']} 条采样；第一批分析会在本个 15 分钟窗口结束时完成。")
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
    labeled_count = sum(1 for v in existing.values() if v.get("expected_category"))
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
    tmp = folder / f".{name}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(out, encoding="utf-8")
    os.replace(tmp, path)
    log.info("日报已生成：%s（%d 字节，覆盖同日旧版）", path, path.stat().st_size)

    if open_browser is None:
        open_browser = bool(cfg["report"].get("open_browser", True))
    if open_browser:
        open_in_browser(path, cfg)
    return path
