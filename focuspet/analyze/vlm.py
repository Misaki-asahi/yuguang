# -*- coding: utf-8 -*-
"""视觉模型客户端（设计方案 11.2–11.5，提示词见附录 A）。

用 urllib 而不是 SDK：少一个依赖，而且兼容任何 OpenAI 协议的地址（云端或本地 Ollama）。
失败策略写死在这里：重试 2 次，仍失败返回 None 由上层决定降级——绝不「尽力猜」。
"""
from __future__ import annotations

import base64
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from .. import config
from ..log import get

log = get("vlm")

VALID = {"deep_work", "shallow_work", "learning", "entertainment",
         "aimless", "life", "system", "unknown"}

# 模型偶尔把中文标签当 category 值写回来（提示词里给了中文别名就容易这样）
ALIAS = {
    "深度工作": "deep_work", "浅层工作": "shallow_work", "学习": "learning",
    "娱乐": "entertainment", "无目的浏览": "aimless", "生活": "life",
    "系统": "system", "未识别": "unknown",
}

SYSTEM_PROMPT = """你是一个屏幕行为分析助手。你的任务是根据用户一段时间内的前台窗口记录和若干张屏幕截图，
判断用户在这段时间里具体在做什么，并把结论整理成结构化数据。

规则：
1. 只描述你在截图和窗口记录里真正看到的内容，不要推测截图中不存在的细节。
2. 每张截图前均附有一行 `[图 N | HH:MM | 进程 | 窗口标题]` 锚点，请结合锚点时刻与画面判断，不要把不同窗口的截图张冠李戴。
3. 每一条结论都必须给出 evidence（证据），写清是截图的哪个部分或哪条窗口记录支撑了这个判断。
4. 如果证据不足，category 填 "unknown"，confidence 填 0.3 以下，不要猜。
5. 时间用 HH:MM 格式，必须落在给定的时间窗内，且 start 小于 end。
6. 一个时间窗内通常有 1~4 段，段与段之间应连续覆盖整个窗口，除非有明显空闲。
   窗口记录有多少条都不要逐条输出——同一件事请合并成一段。输出上限 4 段，
   evidence 不超过 30 字，否则 JSON 会被长度限制截断。
7. category 只能从以下取值中选择：
   deep_work / shallow_work / learning / entertainment / aimless / life / system / unknown
8. on_task 表示这段活动是否服务于用户声明的目标；目标无关时填 null。
9. activity 用不超过 20 个字的中文短语，描述"在做什么"，不要写评价。
10. 只输出 JSON，不要输出任何解释文字或 Markdown 代码块标记。
11. 游戏（包括视觉小说 / galgame / 文字冒险）一律归 entertainment。画面里只有
    角色立绘和对话框时，先看窗口标题是不是游戏名，不要判成「观看动漫」，也不要
    因为「在阅读文字」判成浅层工作。

输出格式（严格）：
{"segments":[{"start":"09:30","end":"09:36","activity":"...",
"category":"...","on_task":true,"confidence":0.0,"evidence":"..."}]}"""

USER_TEMPLATE = """【用户今日目标】
{goal}

【时间窗】
{wstart} 到 {wend}

【需要判断的片段】
{focus}

【规则初判（仅供你参考，可以推翻）】
{cands}

【前台窗口记录】
{timeline}

【屏幕截图（按时间顺序，共 {n} 张）】
{{[附上图片]}}

【上一批结论（仅供参考，可以推翻）】
{prev}

请分析以上内容，输出 JSON。"""


ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_IMAGE_DIRS = ("shots/", "golden_shots/", "shots-demo/")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止任何 3xx 自动跳转，防止本地隐私档绕过或携带 Authorization 头外泄。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"已拒绝重定向至 {newurl}", headers, fp
        )


def safe_data_image_path(rel: str) -> Path | None:
    """严格校验截图相对路径：必须位于 config.DATA 下的 shots/ 或 golden_shots/ 且为常见图片。"""
    s = str(rel or "").strip().replace("\\", "/")
    if not s or s.startswith("/") or (len(s) >= 2 and s[1] == ":"):
        return None
    if ".." in Path(s).parts:
        return None
    try:
        data_dir = Path(config.DATA).resolve()
        target = (data_dir / s).resolve()
        rel_posix = target.relative_to(data_dir).as_posix()
    except (OSError, ValueError):
        return None
    if not any(rel_posix.startswith(prefix) for prefix in ALLOWED_IMAGE_DIRS):
        return None
    if target.suffix.lower() not in ALLOWED_IMAGE_EXTS:
        return None
    if not target.is_file():
        return None
    return target


def _is_loopback_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


def is_local_endpoint(url: str) -> bool:
    """判断模型接口地址是否严格指向本机回环（兼容 FQDN 尾点与 IPv4-mapped IPv6，DNS 异常 fail-closed）。"""
    from urllib.parse import urlparse
    try:
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").strip().lower().rstrip(".")
    except Exception:
        return False
    if not host:
        return False
    if _is_loopback_ip(host):
        return True
    if host != "localhost":
        return False
    try:
        default_port = 443 if parsed.scheme == "https" else 80
        port = parsed.port or default_port
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (ValueError, OSError):
        return False
    ips = [info[4][0] for info in infos if info and info[4]]
    return bool(ips) and all(_is_loopback_ip(ip) for ip in ips)


def _resolves_to_any_loopback(url: str) -> bool:
    """防云端 API Key 泄露给本机监听服务：凡显式或解析结果含任一回环地址一律返回 True。"""
    if is_local_endpoint(url):
        return True
    from urllib.parse import urlparse
    try:
        parsed = urlparse(str(url or "").strip())
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host:
            return False
        if host == "localhost" or host.endswith(".localhost") or _is_loopback_ip(host):
            return True
        default_port = 443 if parsed.scheme == "https" else 80
        port = parsed.port or default_port
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return any(_is_loopback_ip(info[4][0]) for info in infos if info and info[4])
    except Exception:
        return False


def _is_secure_remote_endpoint(url: str) -> bool:
    """非回环远端模型端点必须使用 https://，杜绝明文 HTTP 发送截图与 API Key。"""
    from urllib.parse import urlparse
    if is_local_endpoint(url):
        return True
    try:
        parsed = urlparse(str(url or "").strip())
        return parsed.scheme == "https" and bool((parsed.hostname or "").strip())
    except Exception:
        return False


def _parse_bool(val) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)) and val in (0, 1):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s == "true":
            return True
        if s == "false":
            return False
    return None


def enabled(cfg: dict) -> bool:
    # 缺失或为空时 fail-closed 视为 meta_only，绝不放开外发
    priv = str(cfg.get("privacy", {}).get("mode") or "meta_only").strip().lower()
    if priv not in ("masked", "local", "meta_only") or priv == "meta_only":
        return False
    a = cfg.get("analyze") or {}
    a_mode = str(a.get("mode") or "rules_only").strip().lower()
    if a_mode not in ("local", "cloud"):
        return False
    endpoint = str(a.get("endpoint") or "").strip()
    if not (endpoint and a.get("model")):
        return False
    # 全本地隐私档或 analyze.mode == "local" 均硬拦截任何非回环地址
    if (priv == "local" or a_mode == "local") and not is_local_endpoint(endpoint):
        return False
    # 非回环远端端点强制使用 HTTPS，杜绝明文外发截图与 API Key
    if not _is_secure_remote_endpoint(endpoint):
        return False
    # 云端模式下没有 key 就等于没配：否则批次会白切到 15 分钟，每批再报一次「未设置 Key」
    if a_mode == "cloud" and priv != "local" and not config.env_key(cfg):
        return False
    return True


def estimate_cost(cfg: dict, n_images: int) -> float:
    return n_images * float(cfg["analyze"].get("cost_per_image_cny", 0.01))


def _hm(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def build_messages(cfg: dict, batch: dict) -> dict:
    lines = []
    last = None
    for t, proc, title in batch["timeline"]:
        key = (proc, title)
        if key == last:                 # 连续同一窗口只留一条，省 token
            continue
        last = key
        lines.append(f"{_hm(t)}  {proc}  |  {title}")
    if not lines:
        lines.append("（本批次没有可用的窗口记录）")
    # 窗口记录太多时先抽稀：模型会照着每条记录逐分钟输出段，JSON 直接被截断
    if len(lines) > 20:
        step = max(1, len(lines) // 18)
        thinned = lines[::step]
        if thinned[-1] != lines[-1]:
            thinned.append(lines[-1])
        lines = thinned

    text = USER_TEMPLATE.format(
        goal=batch.get("goal") or "（今天没有声明目标，只做分类）",
        wstart=_hm(batch["start_ts"]),
        wend=_hm(batch["end_ts"]),
        focus=batch.get("focus") or "整个时间窗",
        cands=batch.get("cands") or "（无）",
        timeline="\n".join(lines),
        n=len(batch.get("frames", [])),
        prev=batch.get("prev") or "（无）",
    )

    content = [{"type": "text", "text": text}]
    img_idx = 0
    for frame in batch.get("frames", []):
        if isinstance(frame, dict):
            rel = frame.get("path") or ""
            ts_val = int(frame.get("ts") or batch["start_ts"])
            proc_val = frame.get("proc") or "未知进程"
            title_val = (frame.get("title") or "")[:60]
            anchor = f"[图 {img_idx + 1} | {_hm(ts_val)} | {proc_val} | {title_val}]"
        else:
            rel = str(frame)
            anchor = ""
        if not rel:
            continue
        path = safe_data_image_path(rel)
        if path is None:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        img_idx += 1
        if anchor:
            content.append({"type": "text", "text": anchor})
        b64 = base64.b64encode(raw).decode("ascii")
        ext = path.suffix.lower()
        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"}})

    return {
        "model": cfg["analyze"]["model"],
        "temperature": 0,
        # 各家的上限不一样：智谱 GLM-4V-Flash 只允许 [1,1024]，写死 1200 会被 400 拒掉
        "max_tokens": int(cfg["analyze"].get("max_tokens", 1024)),
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
    }


def _post(cfg: dict, payload: dict) -> tuple[str | None, str | None]:
    priv = str(cfg.get("privacy", {}).get("mode") or "meta_only").strip().lower()
    if priv not in ("masked", "local", "meta_only"):
        return None, f"隐私档配置非法（{priv}），已拒绝调用外部模型"
    if priv == "meta_only":
        return None, "当前为只记元数据隐私档，已禁止调用外部模型"

    a = cfg.get("analyze") or {}
    a_mode = str(a.get("mode") or "rules_only").strip().lower()
    if a_mode not in ("local", "cloud"):
        return None, f"分析模式配置非法或已关闭（{a_mode}），已拒绝调用外部模型"
    url = str(a.get("endpoint") or "").strip().rstrip("/")
    if not url:
        return None, "未配置模型接口地址"
    is_loopback = is_local_endpoint(url)
    if (priv == "local" or a_mode == "local") and not is_loopback:
        return None, f"当前为本地模式，已拦截非本机接口地址：{url}"
    if not _is_secure_remote_endpoint(url):
        return None, f"非本机模型地址必须使用 https://：{url}"

    key = config.env_key(cfg)
    if not key and a_mode == "cloud" and priv != "local":
        return None, "未设置 API Key（环境变量 %s）" % a.get("api_key_env")

    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    # 全本地隐私档或任何指向回环的别名地址绝不附带云端 API Key，防止误泄露给本机其他监听服务
    if key and priv != "local" and not is_loopback and not _resolves_to_any_loopback(url):
        req.add_header("Authorization", f"Bearer {key}")

    try:
        handlers: list = [_NoRedirectHandler()]
        # 本地回环或全本地隐私档：强制禁用系统/环境代理，绝不让截图经代理外发
        if priv == "local" or is_loopback:
            handlers.insert(0, urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        with opener.open(req, timeout=float(a.get("timeout_sec", 30))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"], None
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        return None, f"HTTP {exc.code}: {detail}"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def parse_json(text: str) -> dict | None:
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.lower().startswith("json"):
            s = s[4:]
    try:
        return json.loads(s)
    except ValueError:
        i, j = s.find("{"), s.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(s[i:j + 1])
            except ValueError:
                return None
    return None


def validate(data: dict | None, win_start: int, win_end: int,
             min_conf: float = 0.6) -> list[dict]:
    """三道校验，任何一道不过就当解析失败，绝不尽力猜（11.4）。"""
    # 模型偶尔直接吐一个数组而不是 {"segments": [...]}，这里兼容一下
    if isinstance(data, list):
        data = {"segments": data}
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        return []
    day = datetime.fromtimestamp(win_start).date()
    out = []
    for s in data["segments"]:
        if not isinstance(s, dict):
            continue
        cat = s.get("category")
        cat = ALIAS.get(str(cat).strip(), cat)
        if cat not in VALID:
            continue
        try:
            h1, m1 = (int(x) for x in str(s["start"]).split(":")[:2])
            h2, m2 = (int(x) for x in str(s["end"]).split(":")[:2])
            st = int(datetime(day.year, day.month, day.day, h1, m1).timestamp())
            et = int(datetime(day.year, day.month, day.day, h2, m2).timestamp())
        except Exception:
            continue
        # 模型只精确到分钟，窗口边界常差几十秒；放 1 分钟容差，再裁回窗口内
        if not (win_start - 60 <= st < et <= win_end + 60):
            continue
        st, et = max(st, win_start), min(et, win_end)
        if st >= et:
            continue
        if not (s.get("evidence") or "").strip():
            continue
        try:
            conf = float(s.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        if conf != conf:  # NaN 防护
            continue
        conf = max(0.0, min(1.0, conf))
        if conf < float(min_conf):
            cat = "unknown"             # 低置信度归入 unknown，不参与统计
        out.append({
            "start_ts": st, "end_ts": et,
            "activity": str(s.get("activity", ""))[:40],
            "category": cat,
            "on_task": _parse_bool(s.get("on_task")),
            "confidence": conf,
            "evidence": str(s.get("evidence", ""))[:200],
            "source": "vlm",
        })
    return out


def analyze(cfg: dict, batch: dict, on_attempt=None) -> tuple[list[dict] | None, str | None]:
    """返回 (segments, error)。None 表示这一批失败，上层应降级而不是编造。

    可选回调 on_attempt(attempt_idx) 在每次真正发起 _post 请求前调用；返回 False 时中止重试（用于预算硬控制）。
    """
    payload = build_messages(cfg, batch)
    retries = max(0, int(cfg["analyze"].get("retry", 2)))
    err = None
    for attempt in range(retries + 1):
        if callable(on_attempt) and not on_attempt(attempt):
            err = "已达到每日预算上限，停止重试"
            break
        text, err = _post(cfg, payload)
        if text is None:
            log.warning("模型调用失败（第 %d 次）：%s", attempt + 1, err)
            if attempt < retries:
                time.sleep(min(2 ** attempt, 8))
            continue
        try:
            segs = validate(parse_json(text), batch["start_ts"], batch["end_ts"],
                            float(cfg["analyze"].get("min_confidence", 0.6)))
        except Exception as exc:
            segs = []
            log.warning("模型输出校验异常（第 %d 次）：%s", attempt + 1, exc)
        if segs:
            return segs, None
        err = "模型输出无法通过校验"
        log.warning("%s（第 %d 次），原文前 120 字：%s", err, attempt + 1, text[:120])
    return None, err


# ---------------------------------------------------------------- 目标语义匹配
GOAL_SYSTEM = """你是时间账单核对助手。给你用户今天声明的目标和一组时间块，
判断每个时间块是否真的服务于这个目标。

规则：
1. 只判断有明确证据的块；拿不准的不要输出，宁缺毋滥。
2. on_task 只能是 true 或 false。
3. 时间用 HH:MM，必须落在当天 00:00–23:59，start 小于 end。
4. 一次最多输出 15 条，多出来的块直接省略（输出有长度限制）。
5. 只输出 JSON，不要解释、不要 Markdown 代码块标记。

输出格式（严格）：
{"segments":[{"start":"09:30","end":"09:40","on_task":true}]}"""


def match_goal(cfg: dict, day: str, goal_text: str,
               blocks: list[dict]) -> tuple[list[dict] | None, str | None]:
    """纯文本调用：让模型按目标给每个时间块判 on_task（不传图，省额度）。"""
    from datetime import datetime

    lines = []
    for b in blocks:
        start = datetime.fromtimestamp(int(b["start_ts"])).strftime("%H:%M")
        end = datetime.fromtimestamp(int(b["end_ts"])).strftime("%H:%M")
        cat = b.get("category", "")
        act = (b.get("activity") or "")[:24]
        win_hint = (b.get("win_hint") or "").strip()
        if win_hint:
            lines.append(f"{start}-{end}  {cat}：{act}  [{win_hint[:60]}]")
        else:
            lines.append(f"{start}-{end}  {cat}：{act}")
    if not lines:
        return None, "没有时间块"
    user = (f"【今日目标】\n{goal_text}\n\n【时间块】\n" + "\n".join(lines)
            + "\n\n请判断每个块是否服务于目标，输出 JSON。")
    payload = {
        "model": cfg["analyze"]["model"],
        "temperature": 0,
        "max_tokens": int(cfg["analyze"].get("max_tokens", 1024)),
        "messages": [
            {"role": "system", "content": GOAL_SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": user}]},
        ],
    }
    text, err = _post(cfg, payload)
    if text is None:
        return None, err
    data = parse_json(text)
    if isinstance(data, dict):
        segs = data.get("segments")
    elif isinstance(data, list):
        segs = data
    else:
        segs = None
    if not isinstance(segs, list):
        log.warning("目标匹配输出无法解析，原文前 200 字：%s", text[:200])
        return None, "输出无法解析"

    base = datetime.strptime(day, "%Y-%m-%d")
    out = []
    for s in segs:
        try:
            h1, m1 = (int(x) for x in str(s["start"]).split(":")[:2])
            h2, m2 = (int(x) for x in str(s["end"]).split(":")[:2])
            st = int(base.replace(hour=h1, minute=m1).timestamp())
            et = int(base.replace(hour=h2, minute=m2).timestamp())
        except Exception:
            continue
        ot = _parse_bool(s.get("on_task"))
        if st >= et or ot is None:
            continue
        out.append({"start_ts": st, "end_ts": et, "on_task": ot})
    return out or None, None
