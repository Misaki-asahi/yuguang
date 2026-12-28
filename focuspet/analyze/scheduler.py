# -*- coding: utf-8 -*-
"""批次调度：15 分钟一组，规则优先、模型兜底（设计方案 11.1 / 11.2）。"""
from __future__ import annotations

import threading
import time

from .. import goalkind
from ..capture.store import day_of
from ..log import get
from . import aggregate, vlm
from .rules import RuleSet, describe

log = get("scheduler")

MAX_FRAMES = 6


def _hm(ts: int) -> str:
    return time.strftime("%H:%M", time.localtime(int(ts)))


def _in_ranges(ts: int, ranges: list[dict]) -> bool:
    return any(int(r["start_ts"]) <= ts < int(r["end_ts"]) for r in ranges)


def _unknown_minutes(rows: list) -> float:
    """一批分析行里「unknown」占多少分钟——补洞前后比这个，比数段数靠谱。"""
    return sum(int(r["end_ts"]) - int(r["start_ts"])
               for r in rows if r["category"] == "unknown") / 60.0


def _overlap(seg: dict, block: dict) -> int:
    return max(0, min(int(seg["end_ts"]), int(block["end_ts"]))
               - max(int(seg["start_ts"]), int(block["start_ts"])))


def _parent_of(row) -> str:
    """采样行的父进程名；老库没有这一列时返回空串。"""
    try:
        return row["parent"] or ""
    except (IndexError, KeyError):
        return ""


def _overlap_ratio(seg: dict, block: dict) -> float:
    dur = max(1, int(block["end_ts"]) - int(block["start_ts"]))
    return _overlap(seg, block) / dur


class Scheduler:
    def __init__(self, cfg: dict, store, ruleset: RuleSet | None = None):
        self.cfg = cfg
        self.store = store
        self.rules = ruleset or RuleSet()
        self._budget_lock = threading.Lock()
        self._run_lock = threading.RLock()
        self.batch_sec = 60
        self.reload_config()

    def reload_config(self) -> None:
        """配置变更后热更新批次时长，无需重启常驻进程。"""
        base = max(60, int(self.cfg["analyze"].get("batch_minutes", 15)) * 60)
        # 规则的批次窗口：没有配视觉模型时，分析是零成本的，按 1 分钟一批走，
        # 这样「今日概览」和日报不会因为等一个 15 分钟窗口而显示 0。
        # 一旦配了模型，就回到 design 里的 15 分钟一批（成本控制）。
        self.batch_sec = base if vlm.enabled(self.cfg) else min(60, base)

    # ---------------------------------------------------------------- 主循环
    def run(self, now: int | None = None) -> int:
        """把所有「已经攒够」的批次跑掉，返回处理数量（带单飞互斥锁防分析/日报线程并发重跑）。"""
        with self._run_lock:
            now = int(now or time.time())
            day = day_of(now)
            day_start, _ = self._bounds(day)

            # 跨零点尾部补批：先收尾前一天最后未跑完的窗口，避免每天末尾丢 1~15 分钟
            last_end = self.store.last_batch_end()
            if 0 < last_end < day_start and (day_start - last_end) <= 86400:
                prev_day = day_of(last_end)
                prev_done = 0
                pws = last_end
                while pws < day_start:
                    pwe = min(day_start, pws + self.batch_sec)
                    try:
                        if self.process_window(pws, pwe):
                            prev_done += 1
                    except Exception as exc:
                        log.exception("跨日补批 %s-%s 失败：%s", pws, pwe, exc)
                    pws = pwe
                if prev_done:
                    self.rebuild(prev_day)

            anchor = self._anchor(day_start, now)

            done = 0
            guard = 0
            # 停机久了会有大量空窗口要追，按时间跨度放开上限，别一轮只追 96 个
            limit = max(96, int((now - anchor) / max(1, self.batch_sec)) + 2)
            while anchor + self.batch_sec <= now and guard < limit:
                guard += 1
                ws, we = anchor, anchor + self.batch_sec
                try:
                    if self.process_window(ws, we):
                        done += 1
                except Exception as exc:                 # 单批失败不能拖垮线程
                    log.exception("批次 %s-%s 处理失败：%s", ws, we, exc)
                anchor = we
            if done:
                self.rebuild(day)
            return done

    def _anchor(self, day_start: int, now: int) -> int:
        last = self.store.last_batch_end()
        if last > day_start:
            return last
        rows = self.store.samples(day_start, now)
        if rows:
            first = int(rows[0]["ts"])
            # 对齐到整批次，避免每次都从零散时间点切窗
            return first - (first - day_start) % self.batch_sec
        return now - self.batch_sec

    @staticmethod
    def _bounds(day: str) -> tuple[int, int]:
        import time as _t
        t = _t.strptime(day, "%Y-%m-%d")
        start = int(_t.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))
        return start, start + 86400

    # ---------------------------------------------------------------- 预算工具
    def _reserve_budget(self, day: str, est: float) -> bool:
        """原子预占预算，避免分析线程与报告线程并发超支。"""
        budget = float(self.cfg["analyze"].get("daily_budget_cny", 2.0))
        if budget <= 0:
            return False
        with self._budget_lock:
            spend = float(self.store.kv_get(f"spend:{day}", 0) or 0)
            if spend + est > budget:
                return False
            if est > 0:
                self.store.kv_set(f"spend:{day}", round(spend + est, 4))
            return True

    def _refund_budget(self, day: str, est: float) -> None:
        if est <= 0:
            return
        with self._budget_lock:
            spend = float(self.store.kv_get(f"spend:{day}", 0) or 0)
            self.store.kv_set(f"spend:{day}", round(max(0.0, spend - est), 4))

    # ---------------------------------------------------------------- 单批
    @staticmethod
    def _overlaps_any(start_ts: int, end_ts: int, ranges: list[tuple[int, int]]) -> bool:
        return any(start_ts < pe and end_ts > ps for ps, pe in ranges)

    @staticmethod
    def _subtract_ranges(segs: list[dict], ranges: list[tuple[int, int]]) -> list[dict]:
        """从新生成的段中扣除已受保护的时间区间，避免直接调用 process_window 时产生重叠双行。"""
        if not ranges:
            return segs
        kept = list(segs)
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

    def _is_sample_sensitive(self, row) -> bool:
        if row["sensitive"] or (row["title"] or "") == "<sensitive>":
            return True
        proc = (row["proc"] or "").strip()
        title = (row["title"] or "").strip()
        if proc or title:
            return bool(self.rules.classify_default_only(proc, title, _parent_of(row)).sensitive)
        return False

    def _block_has_protected_sample(self, samples: list) -> bool:
        """检查时间块内任一非空闲采样是否命中敏感规则或本机个人规则（命中即整块绝不上云）。"""
        for r in samples:
            if r["idle"]:
                continue
            if self._is_sample_sensitive(r):
                return True
            proc = (r["proc"] or "").strip()
            title = (r["title"] or "").strip()
            if proc or title:
                hit = self.rules.classify(proc, title, _parent_of(r))
                if hit.sensitive or hit.source == "user":
                    return True
        return False

    def _call_vlm_with_budget(self, wday: str, batch: dict) -> tuple[list[dict] | None, str | None]:
        """按每次实际尝试预占预算调用视觉模型，防止重试突破每日预算上限。"""
        import inspect

        est = vlm.estimate_cost(self.cfg, len(batch["frames"]))
        charged_attempts = 0
        try:
            sig = inspect.signature(vlm.analyze)
            supports_attempt_cb = "on_attempt" in sig.parameters
        except (TypeError, ValueError):
            supports_attempt_cb = False

        if supports_attempt_cb:
            def _on_attempt(_idx: int) -> bool:
                nonlocal charged_attempts
                if not self._reserve_budget(wday, est):
                    return False
                charged_attempts += 1
                return True

            out, err = vlm.analyze(self.cfg, batch, on_attempt=_on_attempt)
            if out is None and charged_attempts == 0:
                log.warning("今日预算已用完，本批只用规则")
            elif out is None and err and "未设置 API Key" in err:
                # 尚未真正发出远端 HTTP 请求的本地配置错误退回预占额度
                self._refund_budget(wday, est * charged_attempts)
            return out, err

        # 兼容外部测试将 vlm.analyze mock 为两参数函数
        if not self._reserve_budget(wday, est):
            log.warning("今日预算已用完，本批只用规则")
            return None, "今日预算已用完"
        out, err = vlm.analyze(self.cfg, batch)
        if not out:
            self._refund_budget(wday, est)
        return out, err

    def compute_window_segments(
        self,
        ws: int,
        we: int,
        protected_ranges: list[tuple[int, int]] | None = None,
        allow_vlm: bool = True,
    ) -> list[dict] | None:
        """计算单个窗口的分析段但不写库；无采样返回 None。"""
        samples = self.store.samples(ws, we)
        if not samples:
            return None

        # 合并调用方传入与库中现存的重叠受保护区间（含跨窗口起点段及兼容旧行），严禁送给 VLM
        prot: list[tuple[int, int]] = list(protected_ranges or [])
        for r in self.store.analysis_overlapping(ws, we):
            src = (r["source"] or "")
            act = str(r["activity"] or "")
            if src in aggregate.LOCKED_SOURCES or act.startswith("敏感窗口") or act == "（个人习惯）":
                prot.append((int(r["start_ts"]), int(r["end_ts"])))

        segs = self._rules_segments(samples)
        for s in segs:
            if s.get("sensitive") or str(s.get("activity") or "").startswith("敏感窗口"):
                s["sensitive"] = True
                s["source"] = "sensitive"
            elif s.get("user_locked"):
                s["source"] = "user_rules"
            else:
                s["source"] = "rules"

        # 只把「规则认不出来」或「内容本来就不固定」且非受保护、非敏感窗口的段交给模型
        if allow_vlm and self._vlm_allowed():
            targets = []
            for s in segs:
                if (
                    s.get("user_locked")
                    or s.get("sensitive")
                    or (s.get("source") or "") in ("user_rules", "manual", "sensitive")
                    or (prot and self._overlaps_any(int(s["start_ts"]), int(s["end_ts"]), prot))
                ):
                    continue
                if s["category"] == "unknown":
                    targets.append(s)
                    continue
                procs = [r["proc"] for r in samples
                         if s["start_ts"] <= int(r["ts"]) < s["end_ts"]
                         and r["proc"] and not self._is_sample_sensitive(r)]
                if procs and self.rules.is_volatile(max(set(procs), key=procs.count)):
                    s["_volatile"] = True
                    targets.append(s)
            if targets:
                for t in targets:
                    t["_target"] = True
                sub = [
                    r for r in samples
                    if _in_ranges(int(r["ts"]), targets)
                    and not ("settled" in r.keys() and not r["settled"])
                    and not self._is_sample_sensitive(r)
                    and not (
                        (r["proc"] or r["title"])
                        and self.rules.classify(r["proc"] or "", r["title"] or "", _parent_of(r)).source == "user"
                    )
                    and not (prot and any(ps <= int(r["ts"]) < pe for ps, pe in prot))
                ]
                batch = self._build_batch(ws, we, sub, focus=targets)
                if batch and batch["frames"]:
                    wday = day_of(ws)
                    out, err = self._call_vlm_with_budget(wday, batch)
                    if out:
                        trust_vol = bool(self.cfg["analyze"].get("trust_vlm_volatile", False))
                        segs = self._fill_holes(segs, out, trust_vlm_volatile=trust_vol)
                        # 强制校验目标生效口径：无目标时段严禁由模型写出 true/false 污染 goal_tracked
                        for seg in segs:
                            if seg.get("source") == "vlm":
                                if not self.store.active_goal(int(seg["start_ts"])):
                                    seg["on_task"] = None
                                elif seg["category"] not in (aggregate.PRODUCTIVE | aggregate.CONSUMING):
                                    seg["on_task"] = None
                        try:
                            self._record_unknowns(out, sub)
                        except Exception:
                            log.debug("记录未知段失败", exc_info=True)
                    elif err and err != "今日预算已用完":
                        log.warning("补未知段失败，本批保留规则结果：%s", err)

        if prot:
            segs = self._subtract_ranges(segs, prot)
        return segs

    def process_window(
        self,
        ws: int,
        we: int,
        protected_ranges: list[tuple[int, int]] | None = None,
        allow_vlm: bool = True,
        commit: bool = True,
    ):
        segs = self.compute_window_segments(
            ws, we, protected_ranges=protected_ranges, allow_vlm=allow_vlm
        )
        if not commit:
            return segs
        if segs is None:
            return False
        if segs:
            # 落库前在 store 事务锁内再次核验最新受保护区间，防止 VLM 耗时期间并发写入人工纠错产生双行
            self.store.insert_analysis_trimming_locked(f"{ws}-{we}", segs, ws, we)
        return True

    # ---------------------------------------------------------------- 补洞
    @staticmethod
    def _is_locked_row(r) -> bool:
        src = (r["source"] or "")
        act = str(r["activity"] or "")
        return (
            src in aggregate.LOCKED_SOURCES
            or act.startswith("敏感窗口")
            or act == "（个人习惯）"
        )

    def fill_unknowns(self, hours: int = 2, max_attempts: int = 3,
                      force: bool = False) -> int:
        """把最近 hours 小时里仍是 unknown 的窗口重跑一遍（会再调一次模型）。

        全过程在调度单飞锁内执行：双向扩展覆盖跨边界未锁定行，先在内存中算完新段确认有改善，
        再单事务原子替换非受保护行，绝不先删后算，崩溃或中断也不丢原有数据。
        """
        with self._run_lock:
            if not self._vlm_allowed():
                return 0

            now = int(time.time())
            day = day_of(now)
            day_start, day_end = self._bounds(day)
            since = now - max(1, int(hours)) * 3600
            unknown = [b for b in self.store.blocks(day)
                       if b["category"] == "unknown"
                       and since <= int(b["end_ts"]) <= now - self.batch_sec
                       and not self.store.is_protected_range(day, int(b["start_ts"]), int(b["end_ts"]))]
            if not unknown:
                return 0

            windows = sorted({
                day_start + ((int(b["start_ts"]) - day_start) // self.batch_sec) * self.batch_sec
                for b in unknown
            })
            done = 0
            covered_until = 0
            for ws in windows:
                if ws < covered_until:
                    continue
                we = min(day_end, ws + self.batch_sec)
                key = f"filltry:{ws}"
                tries = int(self.store.kv_get(key, 0) or 0)
                if not force and tries >= max_attempts:
                    continue
                # 双向扩展覆盖所有与窗口重叠的非锁定旧分析行，防止跨起点/跨终点行残留产生重叠双行
                eff_ws, eff_we = ws, we
                while True:
                    ov_rows = self.store.analysis_overlapping(eff_ws, eff_we)
                    unlocked = [r for r in ov_rows if not self._is_locked_row(r)]
                    if not unlocked:
                        break
                    min_st = max(day_start, min(int(r["start_ts"]) for r in unlocked))
                    max_et = min(day_end, max(int(r["end_ts"]) for r in unlocked))
                    if min_st >= eff_ws and max_et <= eff_we:
                        break
                    eff_ws = min(eff_ws, min_st)
                    eff_we = max(eff_we, max_et)

                ov_all = self.store.analysis_overlapping(eff_ws, eff_we)
                before_unlocked = [dict(r) for r in ov_all if not self._is_locked_row(r)]
                overlapping_prot = [dict(r) for r in ov_all if self._is_locked_row(r)]
                prot_ranges = [(int(r["start_ts"]), int(r["end_ts"])) for r in overlapping_prot]
                before_unknown = _unknown_minutes(before_unlocked)
                self.store.kv_set(key, tries + 1)

                # 先在内存中逐片计算新结果，不提前删库；异常或无改善时旧数据丝毫不动
                new_rows: list[dict] = []
                had_any = False
                try:
                    sub_ws = eff_ws
                    while sub_ws < eff_we:
                        sub_we = min(eff_we, sub_ws + self.batch_sec)
                        segs = self.compute_window_segments(
                            sub_ws, sub_we, protected_ranges=prot_ranges, allow_vlm=True
                        )
                        if segs is not None:
                            had_any = True
                            now_ts = int(time.time())
                            for s in segs:
                                new_rows.append({
                                    "batch_id": f"{sub_ws}-{sub_we}",
                                    "date": day_of(int(s["start_ts"])),
                                    "start_ts": int(s["start_ts"]),
                                    "end_ts": int(s["end_ts"]),
                                    "activity": s.get("activity", ""),
                                    "category": s["category"],
                                    "on_task": s.get("on_task"),
                                    "confidence": float(s.get("confidence", 0) or 0),
                                    "evidence": s.get("evidence", ""),
                                    "source": s.get("source", "rules"),
                                    "created_ts": now_ts,
                                })
                        sub_ws = sub_we
                except Exception:
                    log.debug("补洞重跑异常，保持原非受保护行不变：%s-%s", eff_ws, eff_we, exc_info=True)
                    continue

                if not had_any:
                    continue
                after_unlocked = [r for r in new_rows if not self._is_locked_row(r)]
                after_unknown = _unknown_minutes(after_unlocked)
                if before_unlocked and after_unknown >= before_unknown:
                    log.info("补洞没变好（unknown %.0f→%.0f 分钟），保留原结果",
                             before_unknown, after_unknown)
                    continue

                # 确认改善后，单事务原子替换 [eff_ws, eff_we) 内重叠的非锁定行
                self.store.restore_analysis_preserving_locked(eff_ws, eff_we, new_rows)
                covered_until = max(covered_until, eff_we)
                done += 1

            if done:
                self.rebuild(day)
                log.info("补洞：重跑 %d 个窗口（最近 %d 小时）", done, hours)
            return done

    @staticmethod
    def _overlay_protected(fresh: list[dict], protected: list[dict]) -> list[dict]:
        """把窗口内的 manual/sensitive 行叠加回重跑产物，裁剪重叠的新行区间。"""
        kept = list(fresh)
        for p in sorted(protected, key=lambda x: int(x["start_ts"])):
            ps, pe = int(p["start_ts"]), int(p["end_ts"])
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
            next_kept.append(p)
            kept = next_kept
        kept.sort(key=lambda x: int(x["start_ts"]))
        return kept

    # ---------------------------------------------------------------- 复核
    def review_low_confidence(self, day: str, limit: int = 12) -> int:
        """把今天低置信度（<0.6）的段送模型重判，有把握就改。"""
        with self._run_lock:
            return self._review_low_confidence_locked(day, limit)

    def _review_low_confidence_locked(self, day: str, limit: int = 12) -> int:
        if not self._vlm_allowed():
            return 0
        rows = [dict(b) for b in self.store.blocks(day)
                if b["category"] not in ("gap", "unknown")
                and float(b["confidence"] or 0) < 0.6]
        changed = 0
        for b in rows[:max(1, int(limit))]:
            # 先拦截个人规则/人工纠错/敏感段，遍历块内全部采样确认安全后再发给模型
            if self.store.is_protected_range(day, b["start_ts"], b["end_ts"]):
                continue
            raw_samples = self.store.samples(b["start_ts"], b["end_ts"])
            if self._block_has_protected_sample(raw_samples):
                continue
            samples = [r for r in raw_samples if not self._is_sample_sensitive(r)]
            if not samples:
                continue
            batch = self._build_batch(b["start_ts"], b["end_ts"], samples)
            if not batch or not batch["frames"]:
                continue
            est = vlm.estimate_cost(self.cfg, len(batch["frames"]))
            if not self._reserve_budget(day, est):
                log.info("低置信度复核因预算上限停止")
                break
            out, err = vlm.analyze(self.cfg, batch)
            if not out:
                self._refund_budget(day, est)
                log.debug("复核失败（%s），跳过", err)
                continue
            best = max(out, key=lambda s: _overlap(s, b))
            if _overlap_ratio(best, b) < 0.5 or float(best["confidence"]) < 0.7:
                continue
            if best["category"] == b["category"]:
                continue
            # 不让模型把「工作/学习」降级成「生活/系统」：那两个类别信息量最低，
            # 模型看不清截图时就爱填它们，会把好好的工作段吃掉（实测踩过）
            if b["category"] in ("deep_work", "shallow_work", "learning") \
                    and best["category"] in ("life", "system"):
                log.debug("复核忽略降级：%s → %s", b["category"], best["category"])
                continue
            ev_txt = f"模型复核：{(best.get('evidence') or aggregate.label(best['category']))[:120]}"
            act_txt = (best.get("activity") or "").strip() or None
            updated = self.store.set_block_category_by_range(
                day,
                int(b["start_ts"]),
                int(b["end_ts"]),
                best["category"],
                activity=act_txt,
                evidence=ev_txt,
                source="vlm_review",
                confidence=float(best["confidence"]),
                skip_locked=True,
            )
            if not updated:
                continue
            self.store._exec(
                "INSERT INTO vlm_review(day, block_id, old_cat, new_cat, confidence, ts)"
                " VALUES(?,?,?,?,?,?)",
                (day, b["id"], b["category"], best["category"],
                 float(best["confidence"]), int(time.time())))
            changed += 1
            time.sleep(1.2)             # 别把免费额度打满
        if changed:
            log.info("低置信度复核：改了 %d 段", changed)
        return changed

    def inspect_rules(self, day: str, samples: int = 3) -> int:
        """抽几段「规则很自信」的段让模型复核，冲突只记录、不自动改。"""
        with self._run_lock:
            return self._inspect_rules_locked(day, samples)

    def _inspect_rules_locked(self, day: str, samples: int = 3) -> int:
        if not self._vlm_allowed():
            return 0
        rows = [dict(b) for b in self.store.blocks(day)
                if b["category"] not in ("gap", "unknown")
                and float(b["confidence"] or 0) >= 0.9]
        if not rows:
            return 0
        step = max(1, len(rows) // max(1, int(samples)))
        picked = rows[::step][:max(1, int(samples))]
        found = 0
        for b in picked:
            if self.store.is_protected_range(day, b["start_ts"], b["end_ts"]):
                continue
            raw_samples = self.store.samples(b["start_ts"], b["end_ts"])
            if self._block_has_protected_sample(raw_samples):
                continue
            proc, title, _ = self.store.dominant_window(b["start_ts"], b["end_ts"])
            segs = [r for r in raw_samples if not self._is_sample_sensitive(r)]
            if not segs:
                continue
            batch = self._build_batch(b["start_ts"], b["end_ts"], segs)
            if not batch or not batch["frames"]:
                continue
            est = vlm.estimate_cost(self.cfg, len(batch["frames"]))
            if not self._reserve_budget(day, est):
                break
            out, err = vlm.analyze(self.cfg, batch)
            if not out:
                self._refund_budget(day, est)
                continue
            best = max(out, key=lambda s: _overlap(s, b))
            if _overlap_ratio(best, b) < 0.5 or float(best["confidence"]) < 0.8:
                continue
            if best["category"] == b["category"]:
                continue
            self.store._exec(
                "INSERT INTO rule_conflict(day, block_id, rule_cat, model_cat, proc, title,"
                " confidence, ts) VALUES(?,?,?,?,?,?,?,?)",
                (day, b["id"], b["category"], best["category"], proc, title,
                 float(best["confidence"]), int(time.time())))
            found += 1
            time.sleep(1.2)
        if found:
            log.info("规则巡检：发现 %d 处规则与模型结论不一致", found)
        return found

    # ---------------------------------------------------------------- 目标匹配
    def match_goal(self, day: str) -> int:
        """让模型按「各时段当时生效的目标」重新判断时间块的 on_task。"""
        with self._run_lock:
            return self._match_goal_locked(day)

    def _match_goal_locked(self, day: str) -> int:
        if not self._vlm_allowed():
            return 0
        raw_blocks = [dict(b) for b in self.store.blocks(day) if b["category"] != "gap"]
        if not raw_blocks:
            return 0

        # 按每个块开始时刻实际生效的目标分组，绝不用晚些声明的目标追溯上午块
        grouped: dict[str, list[dict]] = {}
        for b in raw_blocks:
            goal = self.store.active_goal(int(b["start_ts"]))
            if not goal:
                continue
            act = str(b.get("activity") or "")
            if "敏感窗口" in act or act == "（个人习惯）":
                continue
            if self.store.is_protected_range(day, b["start_ts"], b["end_ts"]):
                continue
            raw_samples = self.store.samples(b["start_ts"], b["end_ts"])
            if self._block_has_protected_sample(raw_samples):
                continue
            b["win_hint"] = self._win_hint(int(b["start_ts"]), int(b["end_ts"]), raw_samples)
            grouped.setdefault(str(goal["text"]), []).append(b)
        if not grouped:
            log.info("目标匹配跳过：当天没有在目标生效期内的可匹配时间块")
            return 0

        chunk = max(4, int(self.cfg["analyze"].get("goal_chunk", 12)))
        est_text = float(self.cfg["analyze"].get("cost_per_text_cny", 0.002))
        n = 0
        budget_exhausted = False
        for goal_text, blocks in grouped.items():
            if budget_exhausted:
                break
            for i in range(0, len(blocks), chunk):
                if not self._reserve_budget(day, est_text):
                    log.info("目标匹配因预算上限停止")
                    budget_exhausted = True
                    break
                part = blocks[i:i + chunk]
                out, err = vlm.match_goal(self.cfg, day, goal_text, part)
                if not out:
                    self._refund_budget(day, est_text)
                    continue
                # 仅在本次实际发送的 part 中按最大重叠逐块匹配，禁止裸区间 SQL 穿透受保护段
                for b in part:
                    best_seg = max(out, key=lambda s: _overlap(s, b))
                    if _overlap_ratio(best_seg, b) < 0.5:
                        continue
                    n += self.store.set_block_on_task_exact(
                        day, int(b["start_ts"]), int(b["end_ts"]), bool(best_seg["on_task"])
                    )
                time.sleep(1.0)
        if n:
            log.info("目标匹配：更新 %d 个时间块的 on_task", n)
        return n

    def _win_hint(self, start_ts: int, end_ts: int, rows: list | None = None) -> str:
        """提取该块内出现最多的前 2 个非敏感、非个人规则窗口标题，帮纯文本目标匹配识别项目上下文。"""
        import collections
        if rows is None:
            rows = self.store.samples(start_ts, end_ts)
        counter: collections.Counter[tuple[str, str]] = collections.Counter()
        for r in rows:
            if r["idle"] or self._is_sample_sensitive(r):
                continue
            proc = (r["proc"] or "").strip()
            if not proc:
                continue
            title = (r["title"] or "").strip()
            if self.rules.classify(proc, title, _parent_of(r)).source == "user":
                continue
            counter[(proc, title[:28])] += 1
        parts = [f"{p}:{t}" if t else p for (p, t), _ in counter.most_common(2)]
        return " / ".join(parts)[:60]

    # ---------------------------------------------------------------- 段级合并
    @staticmethod
    def _fill_holes(segs: list[dict], out: list[dict],
                    trust_vlm_volatile: bool = False) -> list[dict]:
        """把模型结论填进「标了 _target 的段」覆盖的时间里，其余规则/敏感段原样保留。

        目标段可能是 unknown（规则认不出），也可能是内容不固定的应用（规则只能当先验）。
        模型可能返回跨出目标窗口或互相重叠的段，这里按 cursor 严格单调裁剪；
        敏感段与个人规则锁定段永不允许被模型覆盖。
        """
        filled: list[dict] = []
        for s in segs:
            if (
                s.get("user_locked")
                or s.get("sensitive")
                or (s.get("source") or "") in ("user_rules", "manual", "sensitive")
                or not s.get("_target")
            ):
                filled.append(s)
                continue
            covered = sorted((m for m in out
                              if m["end_ts"] > s["start_ts"] and m["start_ts"] < s["end_ts"]),
                             key=lambda x: (x["start_ts"], x["end_ts"]))
            if not covered:
                filled.append(s)
                continue
            cursor = s["start_ts"]
            for m in covered:
                ms = max(m["start_ts"], s["start_ts"], cursor)
                me = min(m["end_ts"], s["end_ts"])
                if ms >= me:
                    continue
                # 默认保护：免费模型看不清画面时爱填「生活/系统」，不让它把工作段降级掉；
                # 当配置了 trust_vlm_volatile=True 且段属于 volatile 时，放开类别改判。
                allow_downgrade = trust_vlm_volatile and bool(s.get("_volatile"))
                if not allow_downgrade \
                        and s["category"] in ("deep_work", "shallow_work", "learning") \
                        and m["category"] in ("life", "system"):
                    act = (m.get("activity") or "").strip()
                    if act and act not in ("无操作", "无可见活动"):
                        if ms > cursor:
                            filled.append({**s, "start_ts": cursor, "end_ts": ms})
                        filled.append({**s, "start_ts": ms, "end_ts": me, "activity": act})
                        cursor = me
                    continue
                if ms > cursor:
                    filled.append({**s, "start_ts": cursor, "end_ts": ms})
                filled.append({**m, "start_ts": ms, "end_ts": me, "source": "vlm"})
                cursor = me
            if cursor < s["end_ts"]:
                filled.append({**s, "start_ts": cursor, "end_ts": s["end_ts"]})
        filled.sort(key=lambda x: x["start_ts"])
        return filled

    def _record_unknowns(self, out: list[dict], samples: list) -> None:
        """把模型对这些未知窗口的判断落库，`--suggest-rules` 用它归纳候选规则。"""
        rows = []
        for s in out:
            inside = [r for r in samples
                      if s["start_ts"] <= int(r["ts"]) < s["end_ts"]
                      and not r["idle"] and (r["proc"] or "")]
            if not inside:
                continue
            counter: dict[tuple[str, str], int] = {}
            for r in inside:
                key = ((r["proc"] or "").lower(), (r["title"] or "")[:80])
                counter[key] = counter.get(key, 0) + 1
            (proc, title) = max(counter, key=counter.get)
            rows.append({"ts": s["start_ts"], "proc": proc, "title": title,
                         "category": s["category"], "confidence": s["confidence"],
                         "activity": s.get("activity", "")})
        self.store.record_vlm_unknown(rows)

    def _on_task(self, cat: str, ts: int):
        """没有目标声明就不判定 on_task（3.1：先有目标，才有摸鱼）。

        目标类型（工作/学习/休闲/生活）决定消耗类算不算在任务上：
        目标是「看课程视频」时，娱乐类也是任务内的事。
        """
        goal = self.store.active_goal(ts)
        if not goal:
            return None
        if cat not in aggregate.PRODUCTIVE and cat not in aggregate.CONSUMING:
            return None                     # system / unknown 不参与判定
        kind = goal["kind"] if "kind" in goal.keys() else "auto"
        return goalkind.allows(kind, goal["text"], cat)

    def _vlm_allowed(self) -> bool:
        """能不能调模型：没配模型、或隐私档是「只发元数据」时都不调。"""
        if not vlm.enabled(self.cfg):
            return False
        return self.cfg["privacy"].get("mode") != "meta_only"

    def _rules_segments(self, samples: list) -> list[dict]:
        poll = max(1, int(self.store.kv_get("poll_sec")
                          or self.cfg["capture"].get("window_poll_sec", 5)))
        # 相邻采样断档超过此阈值（如合盖休眠、暂停采集、进程阻塞）强制切段，绝不吞并空白
        break_gap = max(poll * 6, 60)
        segs: list[dict] = []
        cur: dict | None = None
        for r in samples:
            ts = int(r["ts"])
            if cur is not None and (ts - int(cur["end_ts"])) > break_gap:
                cur = self._close(segs, cur, int(cur["end_ts"]) + poll)
            if r["idle"]:
                cur = self._close(segs, cur, ts)
                continue
            # 刚切窗口、标题还没稳定的采样：记了，但不参与分类（避免把上个页面的标题算进来）
            if "settled" in r.keys() and not r["settled"]:
                cur = self._close(segs, cur, ts)
                continue
            if r["sensitive"] or (r["title"] or "") == "<sensitive>":
                cat, act, conf = "unknown", "敏感窗口（不记录细节）", 1.0
                is_exempt, is_user, is_sens = False, False, True
                evidence = "敏感窗口，只记录时间，不记录内容。"
            else:
                hit = self.rules.classify(r["proc"], r["title"], _parent_of(r))
                if hit.sensitive:
                    # 规则层判定敏感（如支付/密码管理器）同样立即脱敏，严禁拼原始标题或送入 VLM
                    cat, act, conf = "unknown", "敏感窗口（不记录细节）", 1.0
                    is_exempt, is_user, is_sens = False, False, True
                    evidence = "敏感窗口，只记录时间，不记录内容。"
                else:
                    cat, act, conf = hit.category, describe(hit, r["proc"]), hit.weight
                    is_exempt = bool(hit.exempt)
                    is_user = (hit.source == "user")
                    is_sens = False
                    src_txt = "个人规则" if is_user else f"规则 {hit.rule_id}"
                    evidence = (f"进程 {r['proc']}，窗口「{(r['title'] or '')[:40]}」，"
                                f"命中{src_txt}（权重 {hit.weight:.2f}）")

            ot = self._on_task(cat, ts)
            if (
                cur
                and cur["category"] == cat
                and cur.get("on_task") == ot
                and bool(cur.get("exempt")) == is_exempt
                and bool(cur.get("user_locked")) == is_user
                and bool(cur.get("sensitive")) == is_sens
            ):
                cur["end_ts"] = ts
                cur["_conf_sum"] += conf
                cur["_conf_n"] += 1
                continue
            cur = self._close(segs, cur, ts)
            cur = {"start_ts": ts, "end_ts": ts, "category": cat,
                   "activity": act, "on_task": ot,
                   "confidence": conf, "_conf_sum": conf, "_conf_n": 1,
                   "exempt": is_exempt, "user_locked": is_user, "sensitive": is_sens,
                   "shot_ref": None if is_sens else r["shot"], "evidence": evidence}

        if cur:
            last_ts = int(samples[-1]["ts"])
            if (last_ts - int(cur["end_ts"])) <= break_gap:
                cur["end_ts"] = max(cur["end_ts"], last_ts)
            cur["confidence"] = round(cur.pop("_conf_sum") / max(1, cur.pop("_conf_n")), 4)
            segs.append(cur)
        # 只有一条采样的段长度为零，按实际采样间隔补齐，避免高频切窗虚增时长
        for s in segs:
            if s["end_ts"] <= s["start_ts"]:
                s["end_ts"] = s["start_ts"] + poll
        return segs

    @staticmethod
    def _close(segs: list, cur: dict | None, ts: int):
        if cur:
            cur["end_ts"] = max(cur["end_ts"], ts)
            cur["confidence"] = round(cur.pop("_conf_sum") / max(1, cur.pop("_conf_n")), 4)
            segs.append(cur)
        return None

    def _build_batch(self, ws: int, we: int, samples: list,
                     focus: list[dict] | None = None) -> dict | None:
        # 入口再次防御性过滤敏感样本、未稳定切窗样本与个人规则样本，不单独依赖调用方
        safe_samples = [
            r for r in samples
            if not ("settled" in r.keys() and not r["settled"])
            and not self._is_sample_sensitive(r)
            and not (
                (r["proc"] or r["title"])
                and self.rules.classify(r["proc"] or "", r["title"] or "", _parent_of(r)).source == "user"
            )
        ]
        if not safe_samples:
            return None
        timeline = [(int(r["ts"]), r["proc"], r["title"]) for r in safe_samples]
        shots = [r for r in safe_samples if r["shot"]]
        frames: list[dict] = []
        if shots:
            if len(shots) <= MAX_FRAMES:
                picked_shots = shots
            else:
                idxs = [round(i * (len(shots) - 1) / (MAX_FRAMES - 1)) for i in range(MAX_FRAMES)]
                picked_shots = [shots[i] for i in dict.fromkeys(idxs)]
            frames = [
                {
                    "path": s["shot"],
                    "ts": int(s["ts"]),
                    "proc": s["proc"] or "",
                    "title": (s["title"] or "")[:60],
                }
                for s in picked_shots
            ]

        # 仅当窗口开始前已声明目标时传给模型，防止中途声明目标被追溯套到前半段
        goal = self.store.active_goal(ws)
        prev = self._prev_summary(ws)
        return {
            "start_ts": ws, "end_ts": we, "timeline": timeline,
            "frames": frames, "goal": goal["text"] if goal else "",
            "prev": prev,
            "focus": "、".join(f"{_hm(s['start_ts'])}-{_hm(s['end_ts'])}" for s in focus)
                     if focus else "",
            "cands": "、".join(f"{c}（{aggregate.label(c)}）" for c in self._candidates(safe_samples)),
        }

    def _candidates(self, samples: list) -> list[str]:
        """仅使用仓库默认规则对这批采样做初判（严禁读取个人习惯规则或敏感样本）。"""
        counter: dict[str, int] = {}
        for r in samples:
            if r["idle"] or r["sensitive"] or (r["title"] or "") == "<sensitive>":
                continue
            hit = self.rules.classify_default_only(r["proc"], r["title"], _parent_of(r))
            if hit.category != "unknown":
                counter[hit.category] = counter.get(hit.category, 0) + 1
        return [c for c, _ in sorted(counter.items(), key=lambda kv: -kv[1])[:2]]

    def _prev_summary(self, ws: int) -> str:
        rows = self.store.analyses(day_of(ws - 1))
        rows = [
            r for r in rows
            if int(r["end_ts"]) <= ws
            and (r["source"] or "") not in ("user_rules", "manual", "sensitive")
            and "敏感窗口" not in (r["activity"] or "")
            and (r["activity"] or "") != "（个人习惯）"
        ]
        if not rows:
            return ""
        last = rows[-1]
        return f"上一批结论：{last['activity']}（{aggregate.label(last['category'])}）"

    # ---------------------------------------------------------------- 快轨滑窗
    def live_tail_block(self, now: int | None = None,
                        lookback_sec: int = 1800) -> dict | None:
        """快轨提醒用：只读最近窗口的 sample 做纯本地规则聚合，不等 VLM 批次。

        严格守住「宁可漏报，不可误报」：只要最新采样为空闲或已切回非消耗类，
        绝不被 min_len 合并吞回前一段娱乐而误报升级；同时尊重人工纠错与敏感段，
        并在连续消耗触及滑窗左边界时自动回溯到当天起点，防止超过 30 分钟后误重置。
        """
        now = int(now or time.time())
        day = day_of(now)
        day_start, _ = self._bounds(day)
        since = max(day_start, now - max(60, int(lookback_sec)))
        samples = self.store.samples(since, now + 1)
        if not samples:
            return None
        if samples[-1]["idle"]:
            return None
        if "settled" in samples[-1].keys() and not samples[-1]["settled"]:
            return None
        segs = self._rules_segments(samples)
        if not segs:
            return None
        raw_last = segs[-1]
        if raw_last["category"] not in aggregate.CONSUMING:
            return None

        # 仅合并紧邻同消耗类短间歇（<= 60s），不跨长空闲或工作切换虚增时长；
        # 同时向前回溯相邻消耗类（如 entertainment 与 aimless 互切，间隔 <= 60s 且同免提醒态），
        # 防止用户通过来回切换视频与信息流重置连续离题计时与 L1/L2/L3 升级链。
        def _consuming_episode(seg_list: list[dict]) -> dict | None:
            m = aggregate.merge_segments(seg_list, gap=60, min_len=0)
            if not m:
                return None
            ep = dict(m[-1])
            ep_exempt = bool(ep.get("exempt", False))
            ep_ot = ep.get("on_task")
            ep_locked = bool(ep.get("locked") or (ep.get("source") or "") in aggregate.LOCKED_SOURCES)
            ep_start = int(ep["start_ts"])
            if not ep_locked:
                for prev_seg in reversed(m[:-1]):
                    prev_locked = bool(
                        prev_seg.get("locked")
                        or (prev_seg.get("source") or "") in aggregate.LOCKED_SOURCES
                    )
                    if (
                        not prev_locked
                        and prev_seg["category"] in aggregate.CONSUMING
                        and bool(prev_seg.get("exempt", False)) == ep_exempt
                        and prev_seg.get("on_task") == ep_ot
                        and (ep_start - int(prev_seg["end_ts"])) <= 60
                    ):
                        ep_start = int(prev_seg["start_ts"])
                    else:
                        break
            ep["start_ts"] = ep_start
            return ep

        last = _consuming_episode(segs)
        if not last:
            return None

        # 若连续消耗段顶到滑窗左边界且当天前面还有样本，回溯到当天起点还原真实 start_ts
        if since > day_start and int(last["start_ts"]) <= int(samples[0]["ts"]) + 60:
            full_samples = self.store.samples(day_start, now + 1)
            if full_samples and not full_samples[-1]["idle"]:
                full_segs = self._rules_segments(full_samples)
                if full_segs and full_segs[-1]["category"] in aggregate.CONSUMING:
                    full_ep = _consuming_episode(full_segs)
                    if full_ep:
                        samples = full_samples
                        raw_last = full_segs[-1]
                        last = full_ep

        # 以最近活跃末段窗口（raw_last）确定当前 proc/title，避免切去非豁免标签仍继承旧豁免标题
        recent_start = max(int(raw_last["start_ts"]), int(last["end_ts"]) - 30)
        procs: dict[str, int] = {}
        titles: dict[tuple[str, str], int] = {}
        for r in samples:
            if not (recent_start <= int(r["ts"]) <= int(last["end_ts"])):
                continue
            if r["idle"]:
                continue
            p = (r["proc"] or "").strip()
            if not p:
                continue
            procs[p] = procs.get(p, 0) + 1
            t = "" if r["sensitive"] else (r["title"] or "").strip()[:80]
            titles[(p, t)] = titles.get((p, t), 0) + 1
        dom_proc = max(procs, key=procs.get) if procs else ""
        last["proc"] = dom_proc
        if dom_proc:
            pt = {k: v for k, v in titles.items() if k[0] == dom_proc}
            last["title"] = max(pt, key=pt.get)[1] if pt else ""
        else:
            last["title"] = ""
        last["exempt"] = bool(raw_last.get("exempt", False) or last.get("exempt", False))

        # 叠加人工纠错与敏感段（按区间重叠查询，绝不漏掉跨窗口起点的保护段）
        tail_ts = int(samples[-1]["ts"])
        prot_rows = [
            r for r in self.store.analysis_overlapping(int(last["start_ts"]), now + 1)
            if (r["source"] or "") in ("manual", "sensitive")
        ]
        for pr in reversed(prot_rows):
            prs, pre = int(pr["start_ts"]), int(pr["end_ts"])
            covers_tail = prs <= tail_ts <= pre
            same_ongoing = False
            if not covers_tail and pre >= int(raw_last["start_ts"]) and dom_proc:
                pr_proc, _, _ = self.store.dominant_window(prs, pre)
                same_ongoing = bool(pr_proc and pr_proc.lower() == dom_proc.lower())
            if covers_tail or same_ongoing:
                if (pr["source"] or "") == "sensitive" or pr["category"] not in aggregate.CONSUMING:
                    return None
                last["category"] = pr["category"]
                break

        return last

    # ---------------------------------------------------------------- 聚合
    def rebuild(self, day: str) -> list[dict]:
        """把当天的 analysis 重新合并成 block（幂等，严格乐观锁绝不覆盖并发人工纠错）。"""
        with self._run_lock:
            blocks: list[dict] = []
            for attempt in range(5):
                ver = self.store.analysis_version
                rows = self.store.analyses(day)
                segs = [{
                    "start_ts": int(r["start_ts"]), "end_ts": int(r["end_ts"]),
                    "category": r["category"], "activity": r["activity"],
                    "on_task": r["on_task"], "confidence": float(r["confidence"] or 0),
                    "source": (r["source"] if "source" in r.keys() else "") or "rules",
                    "locked": ((r["source"] if "source" in r.keys() else "") in aggregate.LOCKED_SOURCES),
                    "shot_ref": None,
                } for r in rows]
                merged = aggregate.merge_segments(segs, gap=180, min_len=60)
                day_start, day_end = self._bounds(day)
                samples = self.store.samples(day_start, day_end)
                aggregate.attach_shots(merged, samples)
                blocks = aggregate.to_blocks(merged)
                self._rescore(blocks, rows, on_task_fn=self._on_task)
                # 空白处（idle 或采集断档）补灰段，不猜测，只标出来
                blocks = _fill_gaps(blocks, day_start, day_end)
                if self.store.replace_blocks(day, blocks, expected_version=ver):
                    return blocks
                if attempt < 4:
                    time.sleep(0.02)
            # 严禁无版本校验强行覆写：放弃本轮旧快照并返回库中最新块，保护并发人工纠错
            log.warning("rebuild(%s) 连续遭遇并发校准写入，已放弃覆盖以保护最新人工纠错", day)
            return [dict(b) for b in self.store.blocks(day)]

    @staticmethod
    def _rescore(blocks: list[dict], rows: list, on_task_fn=None) -> None:
        """按「时长 × 置信度」给每个块重新投票选类别。

        合并时短段会被吞进邻居，可能让整块挂上邻居的类别（GitHub 那 40 秒就是这样
        被微信的段吞掉的）。这里按证据票数复核：只有新类别票数明显更高（>1.25 倍）
        才改，避免轻微抖动就翻脸。
        """
        import collections

        for b in blocks:
            if b["category"] in ("gap", "unknown"):
                continue
            # 跳过人工修正、个人规则与敏感段，避免证据投票翻盘
            if any(
                (a["source"] if "source" in a.keys() else "") in ("manual", "user_rules", "sensitive")
                and int(a["end_ts"]) > int(b["start_ts"])
                and int(a["start_ts"]) < int(b["end_ts"])
                for a in rows
            ):
                continue
            scores: dict[str, float] = {}
            dur_by_cat: dict[str, int] = {}
            conf_dur_by_cat: dict[str, float] = {}
            acts: dict[str, collections.Counter] = {}
            for a in rows:
                if int(a["end_ts"]) <= int(b["start_ts"]) or int(a["start_ts"]) >= int(b["end_ts"]):
                    continue
                ov = (min(int(a["end_ts"]), int(b["end_ts"]))
                      - max(int(a["start_ts"]), int(b["start_ts"])))
                if ov <= 0:
                    continue
                cat = a["category"]
                if cat in ("gap", "unknown"):
                    continue        # 未识别不参与投票，不能把已判出的段投回未知
                conf = float(a["confidence"] or 0.3)
                scores[cat] = scores.get(cat, 0.0) + ov * conf
                dur_by_cat[cat] = dur_by_cat.get(cat, 0) + ov
                conf_dur_by_cat[cat] = conf_dur_by_cat.get(cat, 0.0) + ov * conf
                acts.setdefault(cat, collections.Counter())[a["activity"] or ""] += ov
            if not scores:
                continue
            top, top_score = max(scores.items(), key=lambda kv: kv[1])
            if top == b["category"] or top_score <= scores.get(b["category"], 0.0) * 1.25:
                continue
            b["category"] = top
            b["confidence"] = round(conf_dur_by_cat[top] / max(1, dur_by_cat[top]), 4)
            if acts.get(top):
                b["activity"] = acts[top].most_common(1)[0][0]
            if on_task_fn is not None:
                b["on_task"] = on_task_fn(top, int(b["start_ts"]))


def _fill_gaps(blocks: list[dict], day_start: int, day_end: int) -> list[dict]:
    """时间轴上空掉的地方画灰段——「跳过空洞，不插值」（9.2）。"""
    if not blocks:
        return []
    out = []
    prev_end = None
    for b in blocks:
        if prev_end is not None and b["start_ts"] - prev_end > 600:
            out.append({"start_ts": prev_end, "end_ts": b["start_ts"],
                        "category": "gap", "activity": "未采集",
                        "on_task": None, "confidence": 0, "shot_ref": None})
        out.append(b)
        prev_end = b["end_ts"]
    return out
