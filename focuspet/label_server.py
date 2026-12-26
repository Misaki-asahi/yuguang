# -*- coding: utf-8 -*-
"""本地每日账单标注 HTTP 服务（仅监听 127.0.0.1，绝不对外暴露）。"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .analyze import golden
from .analyze.rules import RuleSet
from .log import get

log = get("label_srv")

MAX_BODY_BYTES = 1024 * 1024
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _maybe_apply_db(store, date: str, start_ts: int, end_ts: int, cat: str) -> bool:
    """勾选「同时修正账单分类」时，同步更新该段 block 与 analysis 表的类别。"""
    if not store or cat not in golden.VALID_CATEGORIES:
        return False
    with store._lock:
        row = store.conn.execute(
            "SELECT id FROM block WHERE date=? AND start_ts=? AND end_ts=? LIMIT 1",
            (date, int(start_ts), int(end_ts)),
        ).fetchone()
    if row is None:
        return False
    store.set_block_category(int(row["id"]), cat)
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
    kw = golden._extract_keyword(title) if raw_kw is None else str(raw_kw).strip()
    return ruleset.upsert_user_rule(
        proc,
        cat,
        keyword=kw,
        exempt=bool(payload.get("rule_exempt", False)),
    )


def _make_handler(store, ruleset: RuleSet, golden_path: Path | str | None,
                  cfg: dict | None = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            log.debug("label_http: " + format, *args)

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _send_json(self, status: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._send_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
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
                if not day:
                    self._send_json(400, {"ok": False, "error": "缺少 day 参数"})
                    return
                labels = golden.day_labels(day, golden_path=golden_path)
                self._send_json(200, {"ok": True, "day": day, "labels": labels})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path not in ("/api/golden", "/api/rerender"):
                self._send_json(404, {"ok": False, "error": "not found"})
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
                if not _DAY_RE.match(day):
                    self._send_json(400, {"ok": False, "error": "缺少或非法的 day 参数"})
                    return
                try:
                    from .report.render import render_day
                    use_cfg = cfg if cfg is not None else config.load()
                    out = render_day(use_cfg, store, day, open_browser=False)
                    self._send_json(200, {"ok": True, "day": day, "path": out.name})
                except Exception as exc:
                    log.exception("重渲染日报失败：%s", exc)
                    self._send_json(500, {"ok": False, "error": "重渲染失败"})
                return

            try:
                if isinstance(data.get("items"), list):
                    saved = 0
                    rules_saved = 0
                    labeled_total = 0
                    for item in data["items"]:
                        if not isinstance(item, dict):
                            continue
                        st_i = int(item.get("start_ts") or 0)
                        et_i = int(item.get("end_ts") or 0)
                        res = golden.upsert_label(
                            store,
                            ruleset,
                            date=str(item.get("date") or ""),
                            start_ts=st_i,
                            end_ts=et_i,
                            expected_category=str(item.get("expected_category") or ""),
                            expected_on_task=item.get("expected_on_task"),
                            note=str(item.get("note") or ""),
                            golden_path=golden_path,
                            meta=item.get("meta") if isinstance(item.get("meta"), dict) else None,
                        )
                        if item.get("apply_to_db"):
                            _maybe_apply_db(
                                store,
                                str(item.get("date") or ""),
                                st_i,
                                et_i,
                                res["expected_category"],
                            )
                        if _maybe_save_user_rule(
                            store, ruleset, item, st_i, et_i, res["expected_category"]
                        ):
                            rules_saved += 1
                        labeled_total = res["labeled_total"]
                        saved += 1
                    self._send_json(
                        200,
                        {"ok": True, "saved": saved, "rules_saved": rules_saved, "labeled_total": labeled_total},
                    )
                    return

                st_i = int(data.get("start_ts") or 0)
                et_i = int(data.get("end_ts") or 0)
                res = golden.upsert_label(
                    store,
                    ruleset,
                    date=str(data.get("date") or ""),
                    start_ts=st_i,
                    end_ts=et_i,
                    expected_category=str(data.get("expected_category") or ""),
                    expected_on_task=data.get("expected_on_task"),
                    note=str(data.get("note") or ""),
                    golden_path=golden_path,
                    meta=data.get("meta") if isinstance(data.get("meta"), dict) else None,
                )
                if data.get("apply_to_db"):
                    res["db_updated"] = _maybe_apply_db(
                        store,
                        str(data.get("date") or ""),
                        st_i,
                        et_i,
                        res["expected_category"],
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
    ):
        self.store = store
        self.ruleset = ruleset or RuleSet()
        self.port = int(port)
        self.golden_path = golden_path
        self.cfg = cfg
        self._srv: _LocalHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if self._srv is not None:
            return True
        try:
            handler = _make_handler(self.store, self.ruleset, self.golden_path, cfg=self.cfg)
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
