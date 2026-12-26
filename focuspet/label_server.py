# -*- coding: utf-8 -*-
"""本地每日账单标注 HTTP 服务（仅监听 127.0.0.1，强制 Host/Origin/Token 校验）。"""
from __future__ import annotations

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
from .log import get

log = get("label_srv")

MAX_BODY_BYTES = 1024 * 1024
TOKEN_HEADER = "X-FocusPet-Token"


def get_label_token(store) -> str:
    """读取或生成持久化的本机随机标注令牌（保存在当前 SQLite kv 表，绝不入库/上云）。"""
    if store is None:
        return ""
    tok = str(store.kv_get("label_api_token", "") or "").strip()
    if len(tok) >= 16:
        return tok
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
        return True
    allowed = {
        f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}",
        "127.0.0.1", "localhost", "[::1]",
    }
    return h in allowed


def _maybe_apply_db(
    store,
    date: str,
    start_ts: int,
    end_ts: int,
    cat: str,
    expected_on_task=None,
) -> bool:
    """勾选「同步修正账单分类」时，同步更新该段 block 与 analysis 表的类别、on_task 与置信度。"""
    if not store or cat not in golden.VALID_CATEGORIES:
        return False
    with store._lock:
        row = store.conn.execute(
            "SELECT id FROM block WHERE date=? AND start_ts=? AND end_ts=? LIMIT 1",
            (date, int(start_ts), int(end_ts)),
        ).fetchone()
    if row is None:
        return False
    ot_arg = expected_on_task if expected_on_task in (True, False) else "auto"
    store.set_block_category(int(row["id"]), cat, on_task=ot_arg)
    return True


def _maybe_save_user_rule(
    store,
    ruleset: RuleSet,
    payload: dict,
    start_ts: int,
    end_ts: int,
    cat: str,
) -> dict | None:
    """勾选「记住规则」时，将个人习惯写入本地 user_rules.yaml 并热生效。"""
    if not payload.get("remember_rule") or ruleset is None or cat not in golden.VALID_CATEGORIES:
        return None
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    proc = str(meta.get("dominant_proc") or "").strip()
    title = str(meta.get("dominant_title") or "").strip()
    if (not proc or not title) and store is not None and int(start_ts) < int(end_ts):
        dp, dt, _ = store.dominant_window(int(start_ts), int(end_ts))
        proc = proc or dp
        title = title or dt
    if not proc:
        return None
    raw_kw = payload.get("rule_keyword")
    if raw_kw is None:
        kw = golden._extract_keyword(title) if ruleset.is_multi_purpose(proc) else ""
    else:
        kw = str(raw_kw).strip()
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
    exp_cat = str(item.get("expected_category") or "").strip()
    if exp_cat and exp_cat not in golden.VALID_CATEGORIES:
        raise ValueError(f"非法分类：{exp_cat}")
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

        def _guard_token(self) -> bool:
            if not token:
                return True
            got = str(self.headers.get(TOKEN_HEADER) or "").strip()
            if not secrets.compare_digest(got, token):
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return False
            return True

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
                if not self._guard_token():
                    return
                qs = parse_qs(parsed.query)
                day = (qs.get("day") or [""])[0].strip()
                if not _valid_day(day):
                    self._send_json(400, {"ok": False, "error": "缺少或非法的 day 参数"})
                    return
                labels = golden.day_labels(day, golden_path=golden_path)
                self._send_json(200, {"ok": True, "day": day, "labels": labels})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            if not self._guard_host_origin():
                return
            parsed = urlparse(self.path)
            if parsed.path not in ("/api/golden", "/api/rerender"):
                self._send_json(404, {"ok": False, "error": "not found"})
                return
            if not self._guard_token():
                return

            ctype = str(self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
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
                    self._send_json(400, {"ok": False, "error": "缺少或非法的 day 参数"})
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
                    # 全量预校验通过后再落盘，避免中途抛错导致部分写入
                    parsed_items = [_validate_golden_item(it) for it in data["items"]]
                    saved = 0
                    rules_saved = 0
                    db_updated = 0
                    labeled_total = 0
                    for item, (day, st_i, et_i, exp_cat) in zip(data["items"], parsed_items):
                        res = golden.upsert_label(
                            store,
                            ruleset,
                            date=day,
                            start_ts=st_i,
                            end_ts=et_i,
                            expected_category=exp_cat,
                            expected_on_task=item.get("expected_on_task"),
                            note=str(item.get("note") or ""),
                            golden_path=golden_path,
                            meta=item.get("meta") if isinstance(item.get("meta"), dict) else None,
                        )
                        if item.get("apply_to_db"):
                            if _maybe_apply_db(
                                store, day, st_i, et_i, res["expected_category"],
                                expected_on_task=res.get("expected_on_task"),
                            ):
                                db_updated += 1
                        if _maybe_save_user_rule(
                            store, ruleset, item, st_i, et_i, res["expected_category"]
                        ):
                            rules_saved += 1
                        labeled_total = res["labeled_total"]
                        saved += 1
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "saved": saved,
                            "db_updated": db_updated,
                            "rules_saved": rules_saved,
                            "labeled_total": labeled_total,
                        },
                    )
                    return

                day, st_i, et_i, exp_cat = _validate_golden_item(data)
                res = golden.upsert_label(
                    store,
                    ruleset,
                    date=day,
                    start_ts=st_i,
                    end_ts=et_i,
                    expected_category=exp_cat,
                    expected_on_task=data.get("expected_on_task"),
                    note=str(data.get("note") or ""),
                    golden_path=golden_path,
                    meta=data.get("meta") if isinstance(data.get("meta"), dict) else None,
                )
                if data.get("apply_to_db"):
                    res["db_updated"] = _maybe_apply_db(
                        store, day, st_i, et_i, res["expected_category"],
                        expected_on_task=res.get("expected_on_task"),
                    )
                saved_rule = _maybe_save_user_rule(
                    store, ruleset, data, st_i, et_i, res["expected_category"]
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
        self.token = get_label_token(store) if token is None else str(token)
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
