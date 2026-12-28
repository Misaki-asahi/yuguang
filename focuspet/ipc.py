# -*- coding: utf-8 -*-
"""单实例唤起：托盘图标找不到时，再启动一次就能把窗口叫出来。

做法很土但可靠：运行中的实例在 127.0.0.1 上开一个随机端口，把端口号写进
`data/ipc.port`；后启动的进程读这个文件、连上去发一句话就退出。
不依赖托盘图标是否可见，也不依赖窗口是否被挡住。
"""
from __future__ import annotations

import hmac
import secrets
import socket
import threading

from . import config
from .log import get

log = get("ipc")

PORT_FILE = config.DATA / "ipc.port"


def _read_endpoint() -> tuple[int, str] | None:
    try:
        lines = [ln.strip() for ln in PORT_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            return None
        port = int(lines[0])
        nonce = lines[1] if len(lines) >= 2 else ""
        if not (1 <= port <= 65535) or not nonce:
            return None
        return port, nonce
    except (OSError, ValueError):
        return None


def serve(handler) -> threading.Thread:
    """后台线程监听本机端口，收到带正确一次性口令的唤醒请求后调用 handler()。"""

    def loop() -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        nonce = secrets.token_hex(16)
        expected = f"show {nonce}".encode("ascii")
        try:
            srv.bind(("127.0.0.1", 0))
            srv.listen(5)
            port = srv.getsockname()[1]
            PORT_FILE.parent.mkdir(parents=True, exist_ok=True)
            PORT_FILE.write_text(f"{port}\n{nonce}\n", encoding="utf-8")
            log.info("唤醒端口已就绪：%d", port)
            while True:
                conn, _ = srv.accept()
                try:
                    conn.settimeout(1.0)
                    raw = conn.recv(128).splitlines()[:1]
                    line = raw[0].strip() if raw else b""
                    if line and hmac.compare_digest(line, expected):
                        handler()
                    else:
                        log.debug("忽略口令不匹配的本地唤醒连接")
                except Exception:
                    log.debug("处理唤醒请求失败", exc_info=True)
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass
        except Exception as exc:                       # 端口被占用等，不影响主程序
            log.warning("唤醒服务未启动：%s", exc)
        finally:
            try:
                srv.close()
            except OSError:
                pass

    t = threading.Thread(target=loop, name="ipc", daemon=True)
    t.start()
    return t


def request_show(timeout: float = 1.0) -> bool:
    """告诉正在运行的实例「把窗口显示出来」。没有实例在跑就返回 False。"""
    ep = _read_endpoint()
    if ep is None:
        return False
    port, nonce = ep
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(f"show {nonce}\n".encode("ascii"))
        return True
    except OSError:
        return False


def cleanup() -> None:
    try:
        PORT_FILE.unlink()
    except OSError:
        pass
