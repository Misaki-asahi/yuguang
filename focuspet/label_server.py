# -*- coding: utf-8 -*-
"""本地每日账单标注 HTTP 服务（仅监听 127.0.0.1，强制 Host/Origin/Token 校验）。"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .analyze import golden
from .analyze.rules import RuleSet
from .capture.store import day_bounds
from .log import get

log = get("label_srv")

MAX_BODY_BYTES = 1024 * 1024
TOKEN_HEADER = "X-FocusPet-Token"


def get_label_token(store) -> str:
    """读取或生成本机主密钥（仅存 SQLite kv 表，绝不直接写入分享用日报）。"""
    if store is None:
        return ""
    tok = str(store.kv_get("label_api_token", "") or "").strip()
    if len(tok) >= 16:
        return tok
    tok = secrets.token_urlsafe(24)
    store.kv_set("label_api_token", tok)
    return tok


def derive_day_token(master_token: str, day: str) -> str:
    """按日期派生 HMAC 作用域令牌：某日日报内嵌的令牌只允许读写该日，不能越权碰其他日期。"""
    if not master_token or not _valid_day(day):
        return ""
    mac = hmac.new(
        master_token.encode("utf-8"),
        f"focuspet:day:{day}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"d1_{day}_{mac[:32]}"


def get_day_token(store, day: str) -> str:
    """为指定日期生成嵌入日报 HTML 的日级作用域令牌。"""
    return derive_day_token(get_label_token(store), day)


def rotate_label_token(store) -> str:
    """轮换本机主密钥，立即作废所有历史日报中的旧令牌。"""
    if store is None:
        return ""
    tok = secrets.token_urlsafe(24)
    store.kv_set("label_api_token", tok)
    return tok


def _valid_day(day: str) -> bool:
    if not isinstance(day, str) or len(day) != 10:
        return False
    try:
        datetime.strptime(day, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _is_allowed_origin(origin: str) -> bool:
    """只允许无 Origin（本机直接调用）、file://（Origin: null）或本机回环页。"""
    o = (origin or "").strip()
    if not o or o == "null":
        return True
    parsed = urlparse(o)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in (
        "127.0.0.1", "localhost", "::1"
    )


def _is_allowed_host(host: str, port: int) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    allowed = {
        f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}",
        "127.0.0.1", "localhost", "[::1]",
    }
    return h in allowed


def _sanitize_orig_activity(val: str | None) -> str | None:
    """过滤撤销回写时的活动文案，杜绝恶意入参伪造敏感/保护前缀锁死普通时间块。"""
    s = str(val or "").strip()
    if not s:
        return None
    if "敏感窗口" in s or s == "（个人习惯）" or s.startswith("人工修正"):
        return None
    return s[:80]


def _resolve_revert_orig(
    store,
    day: str,
    start_ts: int,
    end_ts: int,
    item: dict,
    golden_path: Path | str | None,
) -> tuple[str, str | None]:
    """在修改 golden.json 前读取原始权威记录（不过滤空校准），防止撤销口盲信客户端伪造字段。

    若 golden.json 已有记录，强制以本机权威记录为准；若尚无记录，仅在库内该块确系人工修正时
    允许回退至经清洗的客户端原值，拒绝恶意篡改普通未校准时间块。
    """
    saved = golden.get_raw_item(day, int(start_ts), int(end_ts), golden_path=golden_path)
    if saved is not None:
        orig_cat = str(saved.get("orig_category") or saved.get("current_category") or "").strip()
        raw_act = saved.get("orig_activity") or saved.get("current_activity")
        return orig_cat, _sanitize_orig_activity(raw_act)
    if store is not None:
        blk = store.block_by_range(day, int(start_ts), int(end_ts))
        if blk is None:
            return "", None
        act = str(blk["activity"] or "")
        is_manual_blk = act.startswith("人工修正") or any(
            (r["source"] or "") == "manual"
            for r in store.analysis_overlapping(int(start_ts), int(end_ts))
        )
        if not is_manual_blk:
            return "", None
    orig_cat = str(item.get("orig_category") or "").strip()
    raw_act = item.get("orig_activity")
    return orig_cat, _sanitize_orig_activity(raw_act)


def _maybe_apply_db(
    store,
    date: str,
    start_ts: int,
    end_ts: int,
    cat: str,
    expected_on_task=None,
    *,
    revert: bool = False,
    orig_activity: str | None = None,
) -> bool:
    """同步更新该段 block 与 analysis 表的类别、on_task 与来源（按稳定起止范围定位）。"""
    if not store:
        return False
    if hasattr(store, "is_sensitive_range") and store.is_sensitive_range(date, start_ts, end_ts):
        return False
    if revert:
        if cat not in golden.VALID_CATEGORIES and cat != "unknown":
            return False
        ot_arg = expected_on_task if expected_on_task in (True, False) else "auto"
        return store.set_block_category_by_range(
            date,
            int(start_ts),
            int(end_ts),
            cat,
            on_task=ot_arg,
            activity=orig_activity if orig_activity else None,
            evidence="已撤销人工校准，恢复原判分类",
            source="rules",
            confidence=0.3 if cat == "unknown" else 0.85,
        )
    if cat in golden.VALID_CATEGORIES:
        ot_arg = expected_on_task if expected_on_task in (True, False) else "auto"
        return store.set_block_category_by_range(
            date,
            int(start_ts),
            int(end_ts),
            cat,
            on_task=ot_arg,
            source="manual",
            confidence=1.0,
        )
    # 分类为空但只校准了「符合当时目标（是/否）」时，仅更新该段的 on_task
    if not cat and expected_on_task in (True, False) and hasattr(store, "set_block_on_task_manual"):
        return store.set_block_on_task_manual(date, int(start_ts), int(end_ts), bool(expected_on_task))
    return False


def _maybe_save_user_rule(
    store,
    ruleset: RuleSet,
    payload: dict,
    start_ts: int,
    end_ts: int,
    cat: str,
    *,
    store_verified_only: bool = False,
) -> dict | None:
    """勾选「记住规则」时，将个人习惯写入本地 user_rules.yaml 并热生效。

    当请求来自日级作用域令牌时（store_verified_only=True），仅接受本机数据库该时段
    实际记录到的窗口进程，严禁盲信客户端伪造的 meta.dominant_proc 写入全局规则。
    """
    if not payload.get("remember_rule") or ruleset is None or cat not in golden.VALID_CATEGORIES:
        return None
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    proc, title = "", ""
    if store is not None and int(start_ts) < int(end_ts):
        dp, dt, _ = store.dominant_window(int(start_ts), int(end_ts))
        proc, title = dp, dt
    if not store_verified_only:
        proc = proc or str(meta.get("dominant_proc") or "").strip()
        title = title or str(meta.get("dominant_title") or "").strip()
    if not proc:
        return None
    if ruleset.classify_default_only(proc, title).sensitive:
        return None
    raw_kw = payload.get("rule_keyword")
    if raw_kw is None:
        kw = golden._extract_keyword(title) if ruleset.is_multi_purpose(proc) else ""
    else:
        kw = str(raw_kw).strip()
    # 日级受限令牌严禁将多用途浏览器整款软件（空关键词）写入全局个人规则；整款规则仅限桌面端设置
    if store_verified_only and ruleset.is_multi_purpose(proc) and not kw:
        return None
    return ruleset.upsert_user_rule(
        proc,
        cat,
        keyword=kw,
        exempt=bool(payload.get("rule_exempt", False)),
    )


def _validate_golden_item(item: dict) -> tuple[str, int, int, str]:
    if not isinstance(item, dict):
        raise ValueError("条目必须是 JSON 对象")
    day = str(item.get("date") or "").strip()
    if not _valid_day(day):
        raise ValueError("缺少或非法的 date 参数")
    st_i = int(item.get("start_ts") or 0)
    et_i = int(item.get("end_ts") or 0)
    if st_i <= 0 or et_i <= st_i:
        raise ValueError("起止时间范围无效")
    # 强校验起止时间戳必须严格落在 date 当天范围内，杜绝跨日越权读样本或写规则
    d_start, d_end = day_bounds(day)
    if st_i < d_start or et_i > d_end:
        raise ValueError("起止时间超出所选日期范围")
    exp_cat = str(item.get("expected_category") or "").strip()
    if exp_cat and exp_cat not in golden.VALID_CATEGORIES:
        raise ValueError(f"非法分类：{exp_cat}")
    exp_ot = item.get("expected_on_task")
    if exp_ot is not None and not isinstance(exp_ot, bool):
        raise ValueError("expected_on_task 必须是 true、false 或 null")
    if item.get("revert_to_orig"):
        orig_cat = str(item.get("orig_category") or "").strip()
        if orig_cat and orig_cat not in golden.VALID_CATEGORIES and orig_cat != "unknown":
            raise ValueError(f"非法原分类：{orig_cat}")
    return day, st_i, et_i, exp_cat


def _make_handler(store, ruleset: RuleSet, golden_path: Path | str | None,
                  cfg: dict | None = None, token: str = ""):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            log.debug("label_http: " + format, *args)

        def _origin(self) -> str:
            return str(self.headers.get("Origin") or "").strip()

        def _send_cors(self) -> None:
            origin = self._origin()
            if origin and _is_allowed_origin(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", f"Content-Type, {TOKEN_HEADER}")

        def _send_json(self, status: int, obj: dict, cors: bool = True) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            if cors:
                self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _guard_host_origin(self) -> bool:
            port = int(self.server.server_address[1])
            if not _is_allowed_host(self.headers.get("Host") or "", port):
                self._send_json(403, {"ok": False, "error": "forbidden host"}, cors=False)
                return False
            if not _is_allowed_origin(self._origin()):
                self._send_json(403, {"ok": False, "error": "forbidden origin"}, cors=False)
                return False
            return True

        def _guard_token(self, target_days: list[str] | None = None) -> str | None:
            """校验本机令牌：返回 'master' / 'day'；失败写响应并返回 None。"""
            if not token:
                return "master"
            got = str(self.headers.get(TOKEN_HEADER) or "").strip()
            if not got:
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return None
            got_b = got.encode("utf-8")
            master_b = token.encode("utf-8")
            if secrets.compare_digest(got_b, master_b):
                return "master"
            if got.startswith("d1_") and target_days:
                unique_days = {d for d in target_days if _valid_day(d)}
                if len(unique_days) == 1:
                    only_day = next(iter(unique_days))
                    expected_b = derive_day_token(token, only_day).encode("utf-8")
                    if expected_b and secrets.compare_digest(got_b, expected_b):
                        return "day"
                self._send_json(403, {"ok": False, "error": "token scope mismatch"})
                return None
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return None

        def do_OPTIONS(self) -> None:
            if not self._guard_host_origin():
                return
            self.send_response(204)
            self._send_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            if not self._guard_host_origin():
                return
            parsed = urlparse(self.path)
            if parsed.path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "focuspet-label",
                        "port": self.server.server_address[1],
                    },
                )
                return
            if parsed.path == "/api/golden":
                qs = parse_qs(parsed.query)
                day = (qs.get("day") or [""])[0].strip()
                if not _valid_day(day):
                    if not self._guard_token():
                        return
                    self._send_json(400, {"ok": False, "error": "缺少或非法的 day 参数"})
                    return
                if not self._guard_token([day]):
                    return
                labels = golden.day_labels(day, golden_path=golden_path)
                self._send_json(200, {"ok": True, "day": day, "labels": labels})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def _drain_small_body(self) -> None:
            """在提前拒绝小体积 POST 请求前排空请求体，避免 Windows TCP 触发 RST (WinError 10053)。"""
            try:
                cl = int(self.headers.get("Content-Length") or "0")
                if 0 < cl <= 4096:
                    self.rfile.read(cl)
            except Exception:
                pass

        def _precheck_token_sig(self) -> bool:
            """在读取和解析 1MB 请求体前先验证令牌签名合法性（杜绝未认证请求消耗解析开销）。"""
            if not token:
                return True
            got = str(self.headers.get(TOKEN_HEADER) or "").strip()
            if not got:
                self._drain_small_body()
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return False
            got_b = got.encode("utf-8")
            if secrets.compare_digest(got_b, token.encode("utf-8")):
                return True
            if got.startswith("d1_"):
                parts = got.split("_")
                if len(parts) == 3 and _valid_day(parts[1]):
                    expected_b = derive_day_token(token, parts[1]).encode("utf-8")
                    if expected_b and secrets.compare_digest(got_b, expected_b):
                        return True
            self._drain_small_body()
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return False

        def do_POST(self) -> None:
            if not self._guard_host_origin():
                return
            parsed = urlparse(self.path)
            if parsed.path not in ("/api/golden", "/api/rerender"):
                self._drain_small_body()
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            # 解析正文前先验真令牌签名（合法 master 或签名有效的 d1_<day>_<mac>），解析后再复核日级作用域
            if not self._precheck_token_sig():
                return

            ctype = str(self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._drain_small_body()
                self._send_json(415, {"ok": False, "error": "仅接受 application/json"})
                return

            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_BODY_BYTES:
                self._send_json(400, {"ok": False, "error": "请求体大小无效"})
                return
            try:
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                self._send_json(400, {"ok": False, "error": "JSON 解析失败"})
                return

            if not isinstance(data, dict):
                self._send_json(400, {"ok": False, "error": "请求体必须是 JSON 对象"})
                return

            if parsed.path == "/api/rerender":
                day = str(data.get("day") or "").strip()
                if not _valid_day(day):
                    if not self._guard_token():
                        return
                    self._send_json(400, {"ok": False, "error": "缺少或非法的 day 参数"})
                    return
                if not self._guard_token([day]):
                    return
                try:
                    from .report.render import render_day
                    use_cfg = cfg if cfg is not None else config.load()
                    out = render_day(use_cfg, store, day, open_browser=False, ruleset=ruleset)
                    self._send_json(200, {"ok": True, "day": day, "path": out.name})
                except Exception as exc:
                    log.exception("重渲染日报失败：%s", exc)
                    self._send_json(500, {"ok": False, "error": "重渲染失败"})
                return

            try:
                if isinstance(data.get("items"), list):
                    # 全量预校验 + 日级令牌作用域核验 + 敏感段拦截，全部通过后一次性原子落盘
                    parsed_items = [_validate_golden_item(it) for it in data["items"]]
                    days_in_batch = [d for d, _, _, _ in parsed_items]
                    tok_kind = self._guard_token(days_in_batch or None)
                    if not tok_kind:
                        return
                    for day, st_i, et_i, _ in parsed_items:
                        if store is not None and hasattr(store, "is_sensitive_range") \
                                and store.is_sensitive_range(day, st_i, et_i):
                            self._send_json(400, {"ok": False, "error": "敏感窗口段不允许校准或修改"})
                            return
                    # 必须在 upsert 清空前先读取权威原分类/原活动，避免清空后丢失权威记录
                    revert_map: list[tuple[str, str | None]] = [
                        _resolve_revert_orig(
                            store, day, st_i, et_i, item, golden_path,
                        ) if item.get("revert_to_orig") else ("", None)
                        for item, (day, st_i, et_i, _) in zip(data["items"], parsed_items)
                    ]
                    batch_entries = [
                        (
                            {**it, "expected_category": "", "expected_on_task": None, "note": "",
                             "apply_to_db": False, "remember_rule": False, "is_protected": False}
                            if it.get("revert_to_orig")
                            else {**it, "is_protected": True}
                        )
                        for it in data["items"]
                    ]
                    res_list, labeled_total = golden.upsert_labels_batch(
                        store, ruleset, batch_entries,
                        golden_path=golden_path,
                        default_protected=False,
                    )
                    saved = 0
                    rules_saved = 0
                    db_updated = 0
                    item_db_updated: list[bool] = []
                    for item, (day, st_i, et_i, exp_cat), res, (orig_cat, orig_act) in zip(
                        data["items"], parsed_items, res_list, revert_map
                    ):
                        row_upd = False
                        if item.get("revert_to_orig"):
                            if orig_cat and _maybe_apply_db(
                                store, day, st_i, et_i, orig_cat,
                                expected_on_task=res.get("expected_on_task"),
                                revert=True,
                                orig_activity=orig_act,
                            ):
                                db_updated += 1
                                row_upd = True
                        elif item.get("apply_to_db"):
                            if _maybe_apply_db(
                                store, day, st_i, et_i, res["expected_category"],
                                expected_on_task=res.get("expected_on_task"),
                            ):
                                db_updated += 1
                                row_upd = True
                        item_db_updated.append(row_upd)
                        if not item.get("revert_to_orig") and _maybe_save_user_rule(
                            store, ruleset, item, st_i, et_i, res["expected_category"],
                            store_verified_only=(tok_kind == "day"),
                        ):
                            rules_saved += 1
                        saved += 1
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "saved": saved,
                            "db_updated": db_updated,
                            "item_db_updated": item_db_updated,
                            "rules_saved": rules_saved,
                            "labeled_total": labeled_total,
                        },
                    )
                    return

                day, st_i, et_i, exp_cat = _validate_golden_item(data)
                tok_kind = self._guard_token([day])
                if not tok_kind:
                    return
                if store is not None and hasattr(store, "is_sensitive_range") \
                        and store.is_sensitive_range(day, st_i, et_i):
                    self._send_json(400, {"ok": False, "error": "敏感窗口段不允许校准或修改"})
                    return
                is_revert = bool(data.get("revert_to_orig"))
                orig_cat, orig_act = (
                    _resolve_revert_orig(
                        store, day, st_i, et_i, data, golden_path,
                    ) if is_revert else ("", None)
                )
                res = golden.upsert_label(
                    store,
                    ruleset,
                    date=day,
                    start_ts=st_i,
                    end_ts=et_i,
                    expected_category="" if is_revert else exp_cat,
                    expected_on_task=None if is_revert else data.get("expected_on_task"),
                    note="" if is_revert else str(data.get("note") or ""),
                    golden_path=golden_path,
                    meta=data.get("meta") if isinstance(data.get("meta"), dict) else None,
                    is_protected=(not is_revert),
                )
                if is_revert:
                    res["db_updated"] = bool(orig_cat) and _maybe_apply_db(
                        store, day, st_i, et_i, orig_cat,
                        expected_on_task=None,
                        revert=True,
                        orig_activity=orig_act,
                    )
                    res["reverted"] = True
                elif data.get("apply_to_db"):
                    res["db_updated"] = _maybe_apply_db(
                        store, day, st_i, et_i, res["expected_category"],
                        expected_on_task=res.get("expected_on_task"),
                    )
                saved_rule = (
                    None if is_revert else _maybe_save_user_rule(
                        store, ruleset, data, st_i, et_i, res["expected_category"],
                        store_verified_only=(tok_kind == "day"),
                    )
                )
                res["rule_saved"] = bool(saved_rule)
                if saved_rule:
                    res["rule_id"] = saved_rule["id"]
                self._send_json(200, res)
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                log.exception("写入金标失败：%s", exc)
                self._send_json(500, {"ok": False, "error": "服务器内部错误"})

    return Handler


class _LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class LabelServer:
    """跟随常驻进程或独立运行在 127.0.0.1 的本地标注服务。"""

    def __init__(
        self,
        store,
        ruleset: RuleSet | None = None,
        port: int = 18923,
        golden_path: Path | str | None = None,
        cfg: dict | None = None,
        token: str | None = None,
    ):
        self.store = store
        self.ruleset = ruleset or RuleSet()
        self.port = int(port)
        self.golden_path = golden_path
        self.cfg = cfg
        if token is not None:
            self.token = str(token)
        elif store is not None:
            self.token = get_label_token(store)
        else:
            # 即使在无 store 场景下也强制生成随机临时令牌，防止服务裸奔
            self.token = secrets.token_urlsafe(24)
        self._srv: _LocalHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if self._srv is not None:
            return True
        try:
            handler = _make_handler(
                self.store, self.ruleset, self.golden_path,
                cfg=self.cfg, token=self.token,
            )
            self._srv = _LocalHTTPServer(("127.0.0.1", self.port), handler)
            self.port = int(self._srv.server_address[1])
        except OSError as exc:
            log.warning("本地标注服务端口 %d 启动失败：%s", self.port, exc)
            self._srv = None
            return False

        self._thread = threading.Thread(
            target=self._srv.serve_forever, name="label_http", daemon=True
        )
        self._thread.start()
        log.info("本地标注服务已启动：http://127.0.0.1:%d", self.port)
        return True

    def stop(self) -> None:
        srv = self._srv
        if srv is None:
            return
        self._srv = None
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
