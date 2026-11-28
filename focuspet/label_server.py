# -*- coding: utf-8 -*-
"""本地每日账单标注 HTTP 服务（仅监听 127.0.0.1，绝不对外暴露）。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .analyze import golden
from .analyze.rules import RuleSet
from .log import get

log = get("label_srv")

MAX_BODY_BYTES = 1024 * 1024


def _maybe_apply_db(store, date: str, start_ts: int, end_ts: int, cat: str) -> bool:
    """勾选「同时修正账单分类」时，同步更新 block 与 analysis 表的类别。"""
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


def _make_handler(store, ruleset: RuleSet, golden_path: Path | str | None):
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
            if parsed.path != "/api/golden":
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

            try:
                if isinstance(data.get("items"), list):
                    saved = 0
                    labeled_total = 0
                    for item in data["items"]:
                        if not isinstance(item, dict):
                            continue
                        res = golden.upsert_label(
                            store,
                            ruleset,
                            date=str(item.get("date") or ""),
                            start_ts=int(item.get("start_ts") or 0),
                            end_ts=int(item.get("end_ts") or 0),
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
                                int(item.get("start_ts") or 0),
                                int(item.get("end_ts") or 0),
                                res["expected_category"],
                            )
                        labeled_total = res["labeled_total"]
                        saved += 1
                    self._send_json(
                        200,
                        {"ok": True, "saved": saved, "labeled_total": labeled_total},
                    )
                    return

                res = golden.upsert_label(
                    store,
                    ruleset,
                    date=str(data.get("date") or ""),
                    start_ts=int(data.get("start_ts") or 0),
                    end_ts=int(data.get("end_ts") or 0),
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
                        int(data.get("start_ts") or 0),
                        int(data.get("end_ts") or 0),
                        res["expected_category"],
                    )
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
    ):
        self.store = store
        self.ruleset = ruleset or RuleSet()
        self.port = int(port)
        self.golden_path = golden_path
        self._srv: _LocalHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if self._srv is not None:
            return True
        try:
            handler = _make_handler(self.store, self.ruleset, self.golden_path)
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
