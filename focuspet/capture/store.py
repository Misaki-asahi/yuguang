# -*- coding: utf-8 -*-
"""SQLite 落库（设计方案 14.2）。

一条硬约定：写失败不能丢数据。所有写入都有 jsonl 兜底，下次启动补跑。
另一条：采集线程永远不阻塞在网络或报表上——这里没有长事务，WAL 模式保证读写不互斥。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .. import config
from ..log import get

log = get("store")

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS sample (
  id        INTEGER PRIMARY KEY,
  ts        INTEGER NOT NULL,
  proc      TEXT,
  title     TEXT,
  parent    TEXT,               -- 父进程名：Steam/Epic 启动的游戏靠它认
  shot      TEXT,
  dhash     INTEGER,
  idle      INTEGER DEFAULT 0,
  sensitive INTEGER DEFAULT 0,
  settled   INTEGER DEFAULT 1   -- 0 = 刚切过去、标题可能还没更新，只记不用
);
CREATE INDEX IF NOT EXISTS idx_sample_ts ON sample(ts);

CREATE TABLE IF NOT EXISTS analysis (
  id          INTEGER PRIMARY KEY,
  batch_id    TEXT NOT NULL,
  date        TEXT NOT NULL,
  start_ts    INTEGER NOT NULL,
  end_ts      INTEGER NOT NULL,
  activity    TEXT,
  category    TEXT NOT NULL,
  on_task     INTEGER,
  confidence  REAL,
  evidence    TEXT,
  source      TEXT,
  created_ts  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analysis_date ON analysis(date, start_ts);

CREATE TABLE IF NOT EXISTS block (
  id         INTEGER PRIMARY KEY,
  date       TEXT NOT NULL,
  start_ts   INTEGER NOT NULL,
  end_ts     INTEGER NOT NULL,
  category   TEXT NOT NULL,
  activity   TEXT,
  on_task    INTEGER,
  confidence REAL,
  shot_ref   TEXT,
  shot_ts    INTEGER,           -- 截图拍摄时刻
  shot_proc  TEXT               -- 截图拍摄时的前台进程（和块的进程可能不一致）
);
CREATE INDEX IF NOT EXISTS idx_block_date ON block(date, start_ts);

CREATE TABLE IF NOT EXISTS goal (
  id         INTEGER PRIMARY KEY,
  date       TEXT NOT NULL,
  text       TEXT NOT NULL,
  kind       TEXT DEFAULT 'auto',   -- work / study / leisure / life / auto
  started_ts INTEGER NOT NULL,
  ended_ts   INTEGER,
  status     TEXT DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS intervention (
  id       INTEGER PRIMARY KEY,
  ts       INTEGER NOT NULL,
  level    INTEGER,
  rule_id  TEXT,
  reason   TEXT,
  action   TEXT
);
CREATE INDEX IF NOT EXISTS idx_intervention_ts ON intervention(ts);

CREATE TABLE IF NOT EXISTS correction (
  id         INTEGER PRIMARY KEY,
  block_id   INTEGER,
  old_cat    TEXT,
  new_cat    TEXT,
  scope      TEXT,
  created_ts INTEGER
);

CREATE TABLE IF NOT EXISTS kv (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS vlm_unknown (
  id         INTEGER PRIMARY KEY,
  day        TEXT NOT NULL,
  ts         INTEGER NOT NULL,
  proc       TEXT,
  title      TEXT,
  category   TEXT,
  confidence REAL,
  activity   TEXT
);
CREATE INDEX IF NOT EXISTS idx_vlm_unknown_day ON vlm_unknown(day);

CREATE TABLE IF NOT EXISTS vlm_review (
  id         INTEGER PRIMARY KEY,
  day        TEXT NOT NULL,
  block_id   INTEGER,
  old_cat    TEXT,
  new_cat    TEXT,
  confidence REAL,
  ts         INTEGER
);

CREATE TABLE IF NOT EXISTS rule_conflict (
  id         INTEGER PRIMARY KEY,
  day        TEXT NOT NULL,
  block_id   INTEGER,
  rule_cat   TEXT,
  model_cat  TEXT,
  proc       TEXT,
  title      TEXT,
  confidence REAL,
  ts         INTEGER
);
"""


def day_of(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def day_bounds(day: str) -> tuple[int, int]:
    t = time.strptime(day, "%Y-%m-%d")
    start = int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))
    return start, start + 86400


class Store:
    def __init__(self, path: Path | str | None = None):
        if path is None:
            config.ensure_dirs()
        self.path = Path(path or config.DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._analysis_version = 0
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            # 老库补列：settled 是后加的，没有就加上，不影响已有行
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(sample)")}
            if "settled" not in cols:
                try:
                    self.conn.execute("ALTER TABLE sample ADD COLUMN settled INTEGER DEFAULT 1")
                    self.conn.commit()
                    log.info("sample 表补上 settled 列")
                except sqlite3.Error:
                    pass
            # 老库补列：目标类型 kind 是后加的
            gcols = {r["name"] for r in self.conn.execute("PRAGMA table_info(goal)")}
            if "kind" not in gcols:
                try:
                    self.conn.execute("ALTER TABLE goal ADD COLUMN kind TEXT DEFAULT 'auto'")
                    self.conn.commit()
                    log.info("goal 表补上 kind 列")
                except sqlite3.Error:
                    pass
            # 老库补列：父进程 parent（Steam/Epic 启动的游戏靠它认）
            scols = {r["name"] for r in self.conn.execute("PRAGMA table_info(sample)")}
            if "parent" not in scols:
                try:
                    self.conn.execute("ALTER TABLE sample ADD COLUMN parent TEXT")
                    self.conn.commit()
                    log.info("sample 表补上 parent 列")
                except sqlite3.Error:
                    pass
            # 老库补列：块挂的截图是哪个窗口、什么时候拍的
            bcols = {r["name"] for r in self.conn.execute("PRAGMA table_info(block)")}
            for col, ddl in (("shot_ts", "ALTER TABLE block ADD COLUMN shot_ts INTEGER"),
                             ("shot_proc", "ALTER TABLE block ADD COLUMN shot_proc TEXT")):
                if col not in bcols:
                    try:
                        self.conn.execute(ddl)
                        self.conn.commit()
                        log.info("block 表补上 %s 列", col)
                    except sqlite3.Error:
                        pass
        try:
            n = self.replay_pending()
            if n:
                log.info("补回上次写失败的采样 %d 条", n)
        except Exception:
            log.warning("兜底数据回放失败，已跳过")

    # ------------------------------------------------------------ 通用
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------ sample
    @staticmethod
    def _s64(v):
        """dHash 是 64 位无符号数，SQLite 的 INTEGER 只有 63 位可用，必须折成有符号。"""
        if v is None:
            return None
        v &= 0xFFFFFFFFFFFFFFFF
        return v - (1 << 64) if v >= (1 << 63) else v

    def insert_sample(self, ts: int, proc: str, title: str, shot: str | None,
                      dhash: int | None, idle: int = 0,
                      sensitive: int = 0, settled: int = 1, parent: str = "") -> int | None:
        try:
            cur = self._exec(
                "INSERT INTO sample(ts, proc, title, parent, shot, dhash, idle, sensitive,"
                " settled) VALUES(?,?,?,?,?,?,?,?,?)",
                (int(ts), proc, title, parent or "", shot, self._s64(dhash), int(idle),
                 int(sensitive), int(settled)),
            )
            return cur.lastrowid
        except Exception as exc:
            self._spill({"kind": "sample", "ts": int(ts), "proc": proc, "title": title,
                         "parent": parent, "shot": shot, "dhash": dhash, "idle": idle,
                         "sensitive": sensitive, "settled": settled, "error": str(exc)})
            return None

    def _pending_path(self) -> Path:
        """只有真实主库共用 config.PENDING_JSONL；demo.db 或测试库使用独立旁路文件，防止互相消费。"""
        try:
            if self.path.resolve() == Path(config.DB_PATH).resolve():
                return Path(config.PENDING_JSONL)
        except OSError:
            pass
        return self.path.with_suffix(".pending.jsonl")

    def replay_pending(self) -> int:
        """把上次写失败落到 jsonl 的采样补回来，恢复后不丢数据（4 节降级表）。"""
        path = self._pending_path()
        if not path.exists():
            return 0
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        left, ok = [], 0
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("kind") != "sample":
                left.append(line)
                continue
            got = self.insert_sample(row.get("ts", 0), row.get("proc", ""),
                                     row.get("title", ""), row.get("shot"),
                                     row.get("dhash"), row.get("idle", 0),
                                     row.get("sensitive", 0), row.get("settled", 1),
                                     row.get("parent", ""))
            if got:
                ok += 1
            else:
                left.append(line)
        if left:
            path.write_text("\n".join(left) + "\n", encoding="utf-8")
        elif path.exists():
            path.unlink()
        return ok

    def _spill(self, obj: dict) -> None:
        try:
            p = self._pending_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except OSError:
            log.error("写入兜底 jsonl 失败，本条数据丢失")

    def bulk_insert_samples(self, rows: list[tuple]) -> int:
        """演示数据与补跑用：一次事务写多行，避免逐条 commit。"""
        if not rows:
            return 0
        # 严格按列语义缺省：shot=None, dhash=None, idle=0, sensitive=0, settled=1, parent=""
        defaults = (None, None, 0, 0, 1, "")
        fixed = []
        for r in rows:
            lst = list(r)
            if len(lst) > 4 and isinstance(lst[4], int):
                lst[4] = self._s64(lst[4])
            while len(lst) < 9:
                lst.append(defaults[len(lst) - 3] if len(lst) >= 3 else "")
            fixed.append(tuple(lst[:9]))
        with self._lock:
            try:
                self.conn.executemany(
                    "INSERT INTO sample(ts, proc, title, shot, dhash, idle, sensitive, settled, parent)"
                    " VALUES(?,?,?,?,?,?,?,?,?)", fixed)
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return len(rows)

    def clear_day(self, day: str) -> None:
        s, e = day_bounds(day)
        with self._lock:
            self.conn.execute("DELETE FROM sample WHERE ts >= ? AND ts < ?", (s, e))
            self.conn.execute("DELETE FROM analysis WHERE date = ?", (day,))
            self.conn.execute("DELETE FROM block WHERE date = ?", (day,))
            self.conn.execute("DELETE FROM goal WHERE date = ?", (day,))
            self.conn.execute("DELETE FROM intervention WHERE ts >= ? AND ts < ?", (s, e))
            self.conn.commit()

    def samples(self, start_ts: int, end_ts: int) -> list[sqlite3.Row]:
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM sample WHERE ts >= ? AND ts < ? ORDER BY ts",
                (start_ts, end_ts),
            ))

    def last_shot_ts(self) -> int:
        """最近一张截图的时刻。重启时用它续上节奏，避免每次启动都补拍一张。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT MAX(ts) m FROM sample WHERE shot IS NOT NULL").fetchone()
        return int(row["m"] or 0) if row else 0

    def sample_count(self, day: str) -> int:
        s, e = day_bounds(day)
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM sample WHERE ts >= ? AND ts < ?", (s, e)
            ).fetchone()
        return int(row["c"]) if row else 0

    # ------------------------------------------------------------ analysis
    @property
    def analysis_version(self) -> int:
        with self._lock:
            return self._analysis_version

    @staticmethod
    def _trim_against_ranges(rows: list[dict], ranges: list[tuple[int, int]]) -> list[dict]:
        if not ranges:
            return list(rows)
        kept = list(rows)
        for ps, pe in sorted(ranges):
            if pe <= ps:
                continue
            next_kept: list[dict] = []
            for r in kept:
                rs, re_ = int(r["start_ts"]), int(r["end_ts"])
                if re_ <= ps or rs >= pe:
                    next_kept.append(r)
                    continue
                if rs < ps:
                    next_kept.append({**r, "end_ts": ps})
                if re_ > pe:
                    next_kept.append({**r, "start_ts": pe})
            kept = next_kept
        return kept

    def insert_analysis(self, batch_id: str, rows: list[dict]) -> None:
        now = int(time.time())
        with self._lock:
            try:
                for r in rows:
                    self.conn.execute(
                        "INSERT INTO analysis(batch_id, date, start_ts, end_ts, activity,"
                        " category, on_task, confidence, evidence, source, created_ts)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (batch_id, day_of(r["start_ts"]), int(r["start_ts"]),
                         int(r["end_ts"]), r.get("activity", ""), r["category"],
                         r.get("on_task"), float(r.get("confidence", 0)),
                         r.get("evidence", ""), r.get("source", "rules"), now),
                    )
                self._analysis_version += 1
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def insert_analysis_trimming_locked(
        self, batch_id: str, rows: list[dict], ws: int, we: int
    ) -> None:
        """在事务锁内重新读取当前最新的受保护区间并裁剪新段后再写入，杜绝并发覆盖或重叠双行。"""
        now = int(time.time())
        with self._lock:
            try:
                locked = self.conn.execute(
                    "SELECT start_ts, end_ts FROM analysis WHERE start_ts < ? AND end_ts > ?"
                    " AND (COALESCE(source,'') IN ('user_rules', 'manual', 'sensitive')"
                    "      OR COALESCE(activity,'') LIKE '敏感窗口%'"
                    "      OR COALESCE(activity,'') = '（个人习惯）')",
                    (int(we), int(ws)),
                ).fetchall()
                prot_ranges = [(int(r["start_ts"]), int(r["end_ts"])) for r in locked]
                trimmed = self._trim_against_ranges(rows, prot_ranges)
                for r in trimmed:
                    self.conn.execute(
                        "INSERT INTO analysis(batch_id, date, start_ts, end_ts, activity,"
                        " category, on_task, confidence, evidence, source, created_ts)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (batch_id, day_of(r["start_ts"]), int(r["start_ts"]),
                         int(r["end_ts"]), r.get("activity", ""), r["category"],
                         r.get("on_task"), float(r.get("confidence", 0)),
                         r.get("evidence", ""), r.get("source", "rules"), now),
                    )
                self._analysis_version += 1
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def analyses(self, day: str) -> list[sqlite3.Row]:
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM analysis WHERE date = ? ORDER BY start_ts", (day,)
            ))

    def analysis_window(self, ws: int, we: int) -> list[sqlite3.Row]:
        """某个批次窗口里以 start_ts 落入的分析行（补洞前后对比用）。"""
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM analysis WHERE start_ts >= ? AND start_ts < ?"
                " ORDER BY start_ts", (int(ws), int(we))))

    def analysis_overlapping(self, ws: int, we: int) -> list[sqlite3.Row]:
        """与 [ws, we) 存在任意区间重叠的分析行（含跨窗口起点的保护段，供防泄漏与防覆盖查询）。"""
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM analysis WHERE start_ts < ? AND end_ts > ?"
                " ORDER BY start_ts", (int(we), int(ws))))

    def restore_analysis(self, ws: int, we: int, rows: list) -> None:
        """把窗口里的分析行整体换回旧的那份（仅用于单线程整日回滚）。"""
        with self._lock:
            try:
                self.conn.execute(
                    "DELETE FROM analysis WHERE start_ts >= ? AND start_ts < ?",
                    (int(ws), int(we)))
                for r in rows:
                    self.conn.execute(
                        "INSERT INTO analysis(batch_id, date, start_ts, end_ts, activity, category,"
                        " on_task, confidence, evidence, source, created_ts)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (r["batch_id"], r["date"], r["start_ts"], r["end_ts"], r["activity"],
                         r["category"], r["on_task"], r["confidence"], r["evidence"],
                         r["source"], r["created_ts"]))
                self._analysis_version += 1
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def restore_analysis_preserving_locked(self, ws: int, we: int, rows: list) -> None:
        """并发安全回写：仅替换与 [ws, we) 重叠的非受保护行，保留事务时刻最新写入的锁定行。"""
        locked_srcs = ("user_rules", "manual", "sensitive")
        now = int(time.time())
        with self._lock:
            try:
                live_locked = self.conn.execute(
                    "SELECT start_ts, end_ts FROM analysis WHERE start_ts < ? AND end_ts > ?"
                    " AND (COALESCE(source,'') IN ('user_rules', 'manual', 'sensitive')"
                    "      OR COALESCE(activity,'') LIKE '敏感窗口%'"
                    "      OR COALESCE(activity,'') = '（个人习惯）')",
                    (int(we), int(ws)),
                ).fetchall()
                prot_ranges = [(int(r["start_ts"]), int(r["end_ts"])) for r in live_locked]
                self.conn.execute(
                    "DELETE FROM analysis WHERE start_ts < ? AND end_ts > ?"
                    " AND COALESCE(source,'') NOT IN ('user_rules', 'manual', 'sensitive')"
                    " AND COALESCE(activity,'') NOT LIKE '敏感窗口%'"
                    " AND COALESCE(activity,'') <> '（个人习惯）'",
                    (int(we), int(ws)),
                )
                non_locked = [
                    dict(r) for r in rows
                    if (r.get("source") or "") not in locked_srcs
                    and "敏感窗口" not in str(r.get("activity") or "")
                    and str(r.get("activity") or "") != "（个人习惯）"
                ]
                trimmed = self._trim_against_ranges(non_locked, prot_ranges)
                for r in trimmed:
                    st_i = int(r["start_ts"])
                    et_i = int(r["end_ts"])
                    self.conn.execute(
                        "INSERT INTO analysis(batch_id, date, start_ts, end_ts, activity, category,"
                        " on_task, confidence, evidence, source, created_ts)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (r.get("batch_id") or f"{ws}-{we}", r.get("date") or day_of(st_i),
                         st_i, et_i, r.get("activity", ""),
                         r["category"], r.get("on_task"), float(r.get("confidence", 0) or 0),
                         r.get("evidence", ""), r.get("source", "rules"),
                         int(r.get("created_ts") or now)))
                self._analysis_version += 1
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def last_batch_end(self) -> int:
        with self._lock:
            now_cap = int(time.time()) + 300
            row = self.conn.execute(
                "SELECT MAX(end_ts) m FROM analysis WHERE end_ts <= ?", (now_cap,)
            ).fetchone()
        return int(row["m"] or 0)

    # ------------------------------------------------------------ block
    def replace_blocks(
        self, day: str, blocks: list[dict], expected_version: int | None = None
    ) -> bool:
        """重建当天时间块：对 (start_ts, end_ts) 相同的块原地更新以保持 id 稳定。

        传入 expected_version 时采用乐观锁：若并发人工纠错已推进版本号，放弃本次旧快照写入并返回 False。
        """
        with self._lock:
            if expected_version is not None and self._analysis_version != expected_version:
                return False
            try:
                existing = self.conn.execute(
                    "SELECT id, start_ts, end_ts FROM block WHERE date = ? ORDER BY id",
                    (day,),
                ).fetchall()
                by_range: dict[tuple[int, int], list[int]] = {}
                for r in existing:
                    by_range.setdefault((int(r["start_ts"]), int(r["end_ts"])), []).append(int(r["id"]))

                kept_ids: set[int] = set()
                for b in blocks:
                    st, et = int(b["start_ts"]), int(b["end_ts"])
                    reuse = by_range.get((st, et))
                    if reuse:
                        bid = reuse.pop(0)
                        kept_ids.add(bid)
                        self.conn.execute(
                            "UPDATE block SET category=?, activity=?, on_task=?, confidence=?,"
                            " shot_ref=?, shot_ts=?, shot_proc=? WHERE id=?",
                            (b["category"], b.get("activity", ""), b.get("on_task"),
                             float(b.get("confidence", 0) or 0), b.get("shot_ref"),
                             b.get("shot_ts"), b.get("shot_proc"), bid),
                        )
                    else:
                        cur = self.conn.execute(
                            "INSERT INTO block(date, start_ts, end_ts, category, activity,"
                            " on_task, confidence, shot_ref, shot_ts, shot_proc)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (day, st, et, b["category"],
                             b.get("activity", ""), b.get("on_task"),
                             float(b.get("confidence", 0) or 0), b.get("shot_ref"),
                             b.get("shot_ts"), b.get("shot_proc")),
                        )
                        if cur.lastrowid:
                            kept_ids.add(int(cur.lastrowid))

                for r in existing:
                    if int(r["id"]) not in kept_ids:
                        self.conn.execute("DELETE FROM block WHERE id = ?", (int(r["id"]),))
                self.conn.commit()
                return True
            except Exception:
                self.conn.rollback()
                raise

    def blocks(self, day: str) -> list[sqlite3.Row]:
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM block WHERE date = ? ORDER BY start_ts", (day,)
            ))

    def block_by_id(self, block_id: int) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM block WHERE id = ? LIMIT 1", (int(block_id),)
            ).fetchone()

    def block_by_range(self, day: str, start_ts: int, end_ts: int) -> sqlite3.Row | None:
        """按稳定的 (date, start_ts, end_ts) 查找时间块，不依赖易变自增 id。"""
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM block WHERE date = ? AND start_ts = ? AND end_ts = ? LIMIT 1",
                (day, int(start_ts), int(end_ts)),
            ).fetchone()

    def recent_days(self, limit: int = 7) -> list[str]:
        """返回最近有时间块记录的日期列表（降序）。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT date FROM block ORDER BY date DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [str(r["date"]) for r in rows if r["date"]]

    def latest_sample(self, max_age_sec: int = 600,
                      exclude_procs: tuple[str, ...] | None = None) -> sqlite3.Row | None:
        """返回最近一条采样记录（可选排除自身进程，超出 max_age_sec 返回 None）。"""
        since = int(time.time()) - max(30, int(max_age_sec))
        with self._lock:
            if exclude_procs:
                excl = tuple(p.lower() for p in exclude_procs if p)
                placeholders = ",".join("?" for _ in excl)
                return self.conn.execute(
                    f"SELECT * FROM sample WHERE ts >= ? AND idle = 0 AND sensitive = 0"
                    f" AND proc IS NOT NULL AND proc <> '' AND LOWER(proc) NOT IN ({placeholders})"
                    " ORDER BY ts DESC, id DESC LIMIT 1",
                    (since, *excl),
                ).fetchone()
            return self.conn.execute(
                "SELECT * FROM sample WHERE ts >= ? ORDER BY ts DESC, id DESC LIMIT 1",
                (since,),
            ).fetchone()

    def is_protected_range(self, day: str, start_ts: int, end_ts: int) -> bool:
        """该时间段是否包含个人规则、手工纠错或敏感窗口（按时间戳重叠查询，含跨零点保护段）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM analysis WHERE start_ts < ? AND end_ts > ?"
                " AND (COALESCE(source,'') IN ('user_rules', 'manual', 'sensitive')"
                "      OR COALESCE(activity,'') LIKE '敏感窗口%' OR COALESCE(activity,'') = '（个人习惯）')"
                " LIMIT 1",
                (int(end_ts), int(start_ts)),
            ).fetchone()
        return row is not None

    def is_sensitive_range(self, day: str, start_ts: int, end_ts: int) -> bool:
        """该时间段是否属于敏感窗口（禁止人工修改分类或写入校准集，含跨零点敏感段）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM analysis WHERE start_ts < ? AND end_ts > ?"
                " AND (COALESCE(source,'') = 'sensitive' OR COALESCE(activity,'') LIKE '敏感窗口%')"
                " LIMIT 1",
                (int(end_ts), int(start_ts)),
            ).fetchone()
            if row is not None:
                return True
            brow = self.conn.execute(
                "SELECT 1 FROM block WHERE date = ? AND start_ts = ? AND end_ts = ?"
                " AND COALESCE(activity,'') LIKE '敏感窗口%' LIMIT 1",
                (day, int(start_ts), int(end_ts)),
            ).fetchone()
        return brow is not None

    def set_block_category(
        self,
        block_id: int,
        category: str,
        on_task="auto",
        activity: str | None = None,
        evidence: str | None = None,
        source: str = "manual",
        confidence: float = 1.0,
        expected_range: tuple[int, int] | None = None,
        skip_locked: bool = False,
    ) -> bool:
        """改一个时间块的分类：同步重算 on_task、修正矛盾活动文案并标记来源。

        自动复核链路传入 skip_locked=True：在事务锁内二次校验若存在人工纠错/个人规则/敏感段，
        立即放弃写入返回 False，杜绝并发覆盖人工纠错。
        """
        from .. import goalkind
        from ..analyze import aggregate

        with self._lock:
            try:
                row = self.conn.execute(
                    "SELECT id, date, start_ts, end_ts, category, activity, on_task"
                    " FROM block WHERE id=?",
                    (int(block_id),),
                ).fetchone()
                if row is None:
                    return False
                st, et = int(row["start_ts"]), int(row["end_ts"])
                if expected_range is not None and (st, et) != (int(expected_range[0]), int(expected_range[1])):
                    return False
                # 敏感段严禁被修改，避免出现块与 analysis 不一致、下次重建又回弹
                old_act_chk = str(row["activity"] or "")
                if "敏感窗口" in old_act_chk:
                    return False
                sens = self.conn.execute(
                    "SELECT 1 FROM analysis WHERE date=? AND start_ts < ? AND end_ts > ?"
                    " AND (COALESCE(source,'') = 'sensitive' OR COALESCE(activity,'') LIKE '敏感窗口%') LIMIT 1",
                    (row["date"], et, st),
                ).fetchone()
                if sens is not None:
                    return False
                if skip_locked:
                    locked = self.conn.execute(
                        "SELECT 1 FROM analysis WHERE date=? AND start_ts < ? AND end_ts > ?"
                        " AND (COALESCE(source,'') IN ('user_rules', 'manual', 'sensitive')"
                        "      OR COALESCE(activity,'') LIKE '敏感窗口%'"
                        "      OR COALESCE(activity,'') = '（个人习惯）') LIMIT 1",
                        (row["date"], et, st),
                    ).fetchone()
                    if locked is not None:
                        return False
                old_cat = str(row["category"] or "")
                old_act = str(row["activity"] or "")
                if activity is not None:
                    new_act = str(activity)
                elif category != old_cat or not old_act or old_act in ("未识别", "（个人习惯）"):
                    prefix = "人工修正：" if source == "manual" else ""
                    new_act = f"{prefix}{aggregate.label(category)}"
                else:
                    new_act = old_act

                if on_task == "auto":
                    goal_row = self.conn.execute(
                        "SELECT * FROM goal WHERE date=? AND started_ts <= ?"
                        " ORDER BY started_ts DESC, id DESC LIMIT 1",
                        (row["date"], st),
                    ).fetchone()
                    if not goal_row:
                        new_ot = None
                    elif category not in aggregate.PRODUCTIVE and category not in aggregate.CONSUMING:
                        new_ot = None
                    else:
                        gk = goal_row["kind"] if "kind" in goal_row.keys() else "auto"
                        new_ot = 1 if goalkind.allows(gk, goal_row["text"], category) else 0
                elif on_task is None:
                    new_ot = None
                else:
                    new_ot = 1 if bool(on_task) else 0

                conf_val = max(0.0, min(1.0, float(confidence)))
                ev_txt = evidence if evidence is not None else (
                    f"人工修正为「{aggregate.label(category)}」" if source == "manual"
                    else f"更新为「{aggregate.label(category)}」"
                )
                self.conn.execute(
                    "UPDATE block SET category=?, activity=?, on_task=?, confidence=? WHERE id=?",
                    (category, new_act, new_ot, conf_val, int(block_id)),
                )
                # 仅修改本块重叠的允许更新 analysis 行，严禁改写敏感段（自动复核同时排除锁定段）
                where_src = (
                    "COALESCE(source,'') NOT IN ('user_rules', 'manual', 'sensitive')"
                    if skip_locked
                    else "COALESCE(source,'') <> 'sensitive'"
                )
                self.conn.execute(
                    "UPDATE analysis SET category=?, activity=?, on_task=?, confidence=?,"
                    f" source=?, evidence=? WHERE date=? AND start_ts < ? AND end_ts > ? AND {where_src}",
                    (category, new_act, new_ot, conf_val, source, ev_txt, row["date"], et, st),
                )
                self._analysis_version += 1
                self.conn.commit()
                return True
            except Exception:
                self.conn.rollback()
                raise

    def set_block_category_by_range(
        self,
        day: str,
        start_ts: int,
        end_ts: int,
        category: str,
        on_task="auto",
        activity: str | None = None,
        evidence: str | None = None,
        source: str = "manual",
        confidence: float = 1.0,
        skip_locked: bool = False,
    ) -> bool:
        """按稳定的 (day, start_ts, end_ts) 改分类，避免并发 rebuild 重排 id 导致错位。"""
        row = self.block_by_range(day, start_ts, end_ts)
        if row is None:
            return False
        return self.set_block_category(
            int(row["id"]),
            category,
            on_task=on_task,
            activity=activity,
            evidence=evidence,
            source=source,
            confidence=confidence,
            expected_range=(int(start_ts), int(end_ts)),
            skip_locked=skip_locked,
        )

    def set_block_on_task_manual(
        self,
        day: str,
        start_ts: int,
        end_ts: int,
        on_task: bool | None,
        *,
        revert: bool = False,
        orig_source: str = "rules",
    ) -> bool:
        """人工校准或撤销单个非 gap、非敏感时间块的 on_task。

        revert=True 时按当时生效目标重新计算 on_task，并把原 manual 来源恢复为安全的 orig_source。
        """
        from .. import goalkind
        from ..analyze import aggregate

        safe_src = orig_source if orig_source in ("user_rules", "rules", "vlm") else "rules"
        with self._lock:
            try:
                sens = self.conn.execute(
                    "SELECT 1 FROM analysis WHERE date=? AND start_ts < ? AND end_ts > ?"
                    " AND (COALESCE(source,'') = 'sensitive' OR COALESCE(activity,'') LIKE '敏感窗口%') LIMIT 1",
                    (day, int(end_ts), int(start_ts)),
                ).fetchone()
                if sens is not None:
                    return False
                blk = self.conn.execute(
                    "SELECT id, category, on_task, activity FROM block"
                    " WHERE date=? AND start_ts=? AND end_ts=? AND category <> 'gap' LIMIT 1",
                    (day, int(start_ts), int(end_ts)),
                ).fetchone()
                if blk is None or "敏感窗口" in str(blk["activity"] or ""):
                    return False

                if revert:
                    cat = str(blk["category"] or "")
                    goal_row = self.conn.execute(
                        "SELECT * FROM goal WHERE date=? AND started_ts <= ?"
                        " ORDER BY started_ts DESC, id DESC LIMIT 1",
                        (day, int(start_ts)),
                    ).fetchone()
                    if not goal_row or cat not in (aggregate.PRODUCTIVE | aggregate.CONSUMING):
                        ot_val = None
                    else:
                        gk = goal_row["kind"] if "kind" in goal_row.keys() else "auto"
                        ot_val = 1 if goalkind.allows(gk, goal_row["text"], cat) else 0
                    self.conn.execute("UPDATE block SET on_task=? WHERE id=?", (ot_val, int(blk["id"])))
                    self.conn.execute(
                        "UPDATE analysis SET on_task=?,"
                        " source=CASE WHEN COALESCE(source,'')='manual' THEN ? ELSE source END"
                        " WHERE date=? AND start_ts < ? AND end_ts > ?"
                        " AND COALESCE(source,'') <> 'sensitive'"
                        " AND COALESCE(activity,'') NOT LIKE '敏感窗口%'",
                        (ot_val, safe_src, day, int(end_ts), int(start_ts)),
                    )
                    self._analysis_version += 1
                    self.conn.commit()
                    return True

                ot_val = None if on_task is None else (1 if bool(on_task) else 0)
                cur = self.conn.execute(
                    "UPDATE block SET on_task=? WHERE id=?",
                    (ot_val, int(blk["id"])),
                )
                if cur.rowcount:
                    self.conn.execute(
                        "UPDATE analysis SET on_task=?,"
                        " source=CASE WHEN COALESCE(source,'')='user_rules' THEN 'user_rules' ELSE 'manual' END"
                        " WHERE date=? AND start_ts < ? AND end_ts > ?"
                        " AND COALESCE(source,'') <> 'sensitive'"
                        " AND COALESCE(activity,'') NOT LIKE '敏感窗口%'",
                        (ot_val, day, int(end_ts), int(start_ts)),
                    )
                self._analysis_version += 1
                self.conn.commit()
                return cur.rowcount > 0
            except Exception:
                self.conn.rollback()
                raise

    def set_block_on_task_exact(self, day: str, start_ts: int, end_ts: int, on_task: bool) -> int:
        """目标语义匹配用：仅精确更新指定非 gap、非受保护时间块的 on_task。"""
        with self._lock:
            try:
                prot = self.conn.execute(
                    "SELECT 1 FROM analysis WHERE date = ? AND start_ts < ? AND end_ts > ?"
                    " AND (COALESCE(source,'') IN ('user_rules', 'manual', 'sensitive')"
                    "      OR COALESCE(activity,'') LIKE '敏感窗口%'"
                    "      OR COALESCE(activity,'') = '（个人习惯）') LIMIT 1",
                    (day, int(end_ts), int(start_ts)),
                ).fetchone()
                if prot is not None:
                    return 0
                cur = self.conn.execute(
                    "UPDATE block SET on_task=? WHERE date=? AND start_ts=? AND end_ts=?"
                    " AND category <> 'gap'",
                    (1 if on_task else 0, day, int(start_ts), int(end_ts)),
                )
                if cur.rowcount:
                    self.conn.execute(
                        "UPDATE analysis SET on_task=? WHERE date=? AND start_ts < ? AND end_ts > ?"
                        " AND COALESCE(source,'') NOT IN ('user_rules', 'manual', 'sensitive')",
                        (1 if on_task else 0, day, int(end_ts), int(start_ts)),
                    )
                    self._analysis_version += 1
                self.conn.commit()
                return cur.rowcount
            except Exception:
                self.conn.rollback()
                raise

    def set_block_on_task(self, start_ts: int, end_ts: int, on_task: bool) -> int:
        """兼容旧签名：按范围更新非 gap、非受保护块的 on_task。"""
        with self._lock:
            try:
                day = day_of(int(start_ts))
                rows = self.conn.execute(
                    "SELECT id, start_ts, end_ts FROM block"
                    " WHERE date=? AND start_ts>=? AND start_ts<? AND category <> 'gap'",
                    (day, int(start_ts), int(end_ts)),
                ).fetchall()
                updated = 0
                for r in rows:
                    st, et = int(r["start_ts"]), int(r["end_ts"])
                    prot = self.conn.execute(
                        "SELECT 1 FROM analysis WHERE date=? AND start_ts < ? AND end_ts > ?"
                        " AND (source IN ('user_rules', 'manual', 'sensitive')"
                        "      OR activity LIKE '敏感窗口%' OR activity = '（个人习惯）') LIMIT 1",
                        (day, et, st),
                    ).fetchone()
                    if prot is not None:
                        continue
                    cur = self.conn.execute(
                        "UPDATE block SET on_task=? WHERE id=?",
                        (1 if on_task else 0, int(r["id"])),
                    )
                    self.conn.execute(
                        "UPDATE analysis SET on_task=? WHERE date=? AND start_ts < ? AND end_ts > ?"
                        " AND source NOT IN ('user_rules', 'manual', 'sensitive')",
                        (1 if on_task else 0, day, et, st),
                    )
                    updated += cur.rowcount
                self.conn.commit()
                return updated
            except Exception:
                self.conn.rollback()
                raise

    def dominant_window(self, start_ts: int, end_ts: int) -> tuple[str, str, int]:
        """这段时间里出现最多的非空闲非敏感 (进程, 标题, 次数)——纠错生成规则用。"""
        with self._lock:
            rows = list(self.conn.execute(
                "SELECT proc, title, COUNT(*) c FROM sample"
                " WHERE ts>=? AND ts<? AND idle=0 AND sensitive=0"
                " AND proc IS NOT NULL AND proc<>''"
                " AND (title IS NULL OR title<>'<sensitive>')"
                " GROUP BY proc, title ORDER BY c DESC LIMIT 1",
                (int(start_ts), int(end_ts))))
        if not rows:
            return "", "", 0
        r = rows[0]
        return (r["proc"] or ""), (r["title"] or ""), int(r["c"])

    # ------------------------------------------------------------ goal
    def set_goal(self, text: str, ts: int | None = None, kind: str = "auto") -> int:
        ts = int(ts or time.time())
        day = day_of(ts)
        with self._lock:
            self.conn.execute(
                "UPDATE goal SET status='done', ended_ts=? WHERE date=? AND status='active'",
                (ts, day))
            cur = self.conn.execute(
                "INSERT INTO goal(date, text, kind, started_ts, status) VALUES(?,?,?,?,'active')",
                (day, text, (kind or "auto"), ts))
            self.conn.commit()
            return cur.lastrowid

    def last_goal_detail_before(self, day: str) -> tuple[str, str]:
        """今天之前最近一次声明过的 (目标文字, 类型)，用于「沿用上次」。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT text, kind FROM goal WHERE date < ? ORDER BY id DESC LIMIT 1",
                (day,)).fetchone()
        if not row:
            return "", "auto"
        return str(row["text"] or ""), str(row["kind"] or "auto")

    def last_goal_before(self, day: str) -> str:
        """今天之前最近一次声明过的目标，用于「沿用上次」。"""
        text, _ = self.last_goal_detail_before(day)
        return text

    def update_active_goal_kind(self, kind: str, ts: int | None = None) -> bool:
        """直接修改当前生效目标的类型（不重建目标记录）。"""
        goal = self.active_goal(ts)
        if goal is None:
            return False
        self._exec("UPDATE goal SET kind=? WHERE id=?", (kind or "auto", int(goal["id"])))
        return True

    def goal_of_day(self, day: str) -> sqlite3.Row | None:
        """当天最后声明的那条目标（不管几点声明）——目标语义匹配用它。"""
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM goal WHERE date=? ORDER BY started_ts DESC, id DESC LIMIT 1",
                (day,)).fetchone()

    def active_goal(self, ts: int | None = None) -> sqlite3.Row | None:
        """ts 这一刻生效的目标；不给 ts 就是「现在」。

        必须比较 started_ts：目标声明之前的那几段，不能事后被算成「在任务上」。
        —— `--reclassify` 一个历史日期时，下午才写的目标不该套到上午去。
        （status 只表示「被后一条目标取代」，所以这里不按 status 过滤，
         而是取 started_ts 最新的那一条。）
        """
        when = int(ts or time.time())
        day = day_of(when)
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM goal WHERE date=? AND started_ts <= ?"
                " ORDER BY started_ts DESC, id DESC LIMIT 1", (day, when)).fetchone()

    # ------------------------------------------------------------ 模型补洞记录
    def record_vlm_unknown(self, rows: list[dict]) -> None:
        """记下「规则没认出来、由模型补上」的窗口，`--suggest-rules` 用它归纳规则。"""
        if not rows:
            return
        with self._lock:
            for r in rows:
                self.conn.execute(
                    "INSERT INTO vlm_unknown(day, ts, proc, title, category,"
                    " confidence, activity) VALUES(?,?,?,?,?,?,?)",
                    (day_of(r["ts"]), int(r["ts"]), r.get("proc", ""),
                     r.get("title", ""), r.get("category", ""),
                     float(r.get("confidence") or 0), r.get("activity", "")))
            self.conn.commit()

    def vlm_unknowns(self, days: int = 7) -> list[sqlite3.Row]:
        since = day_of(time.time() - max(1, days) * 86400)
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM vlm_unknown WHERE day >= ? ORDER BY ts", (since,)))

    # ------------------------------------------------------------ intervention
    def add_intervention(self, level: int, rule_id: str, reason: str,
                         action: str = "", ts: int | None = None) -> None:
        self._exec(
            "INSERT INTO intervention(ts, level, rule_id, reason, action)"
            " VALUES(?,?,?,?,?)",
            (int(time.time() if ts is None else ts), int(level), rule_id, reason, action))

    def interventions(self, day: str) -> list[sqlite3.Row]:
        s, e = day_bounds(day)
        with self._lock:
            return list(self.conn.execute(
                "SELECT * FROM intervention WHERE ts >= ? AND ts < ? ORDER BY ts",
                (s, e)))

    # ------------------------------------------------------------ kv
    def kv_get(self, key: str, default=None):
        with self._lock:
            row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return default

    def kv_set(self, key: str, value) -> None:
        self._exec("INSERT INTO kv(key, value) VALUES(?,?)"
                   " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value, ensure_ascii=False)))

    # ------------------------------------------------------------ 维护
    def prune(self, samples_days: int = 30) -> int:
        cutoff = int(time.time()) - samples_days * 86400
        with self._lock:
            try:
                cur = self.conn.execute("DELETE FROM sample WHERE ts < ?", (cutoff,))
                removed = cur.rowcount or 0
                # 同步清理辅助表中超期保留的窗口标题明细
                self.conn.execute("DELETE FROM vlm_unknown WHERE ts < ?", (cutoff,))
                self.conn.execute("DELETE FROM rule_conflict WHERE ts < ?", (cutoff,))
                self.conn.commit()
                return removed
            except Exception:
                self.conn.rollback()
                raise
