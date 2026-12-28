# -*- coding: utf-8 -*-
"""金标集抽样导出与离线规则评测。

用途：从真实/历史数据中分层抽样生成待标注草稿（保存到 data/golden.json，已 gitignore），
人工标注 expected_category（及可选 expected_on_task）后，离线评估规则准确率并与基线对比。
"""
from __future__ import annotations

import bisect
import json
import os
import random
import re
import shutil
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

from .. import config, goalkind
from ..capture.store import day_bounds, day_of
from . import aggregate, vlm
from .rules import RuleSet

VALID_CATEGORIES = (
    "deep_work",
    "shallow_work",
    "learning",
    "entertainment",
    "aimless",
    "life",
    "system",
)

_STRATA_QUOTAS = (
    ("unknown", 0.20),
    ("volatile", 0.20),
    ("consuming", 0.15),
    ("deep_learning", 0.20),
    ("shallow_work", 0.15),
    ("life_system", 0.10),
)

_FILE_LOCK = threading.Lock()


def _coarse(cat: str) -> str:
    if cat in aggregate.PRODUCTIVE:
        return "productive"
    if cat in aggregate.CONSUMING:
        return "consuming"
    if cat == "unknown":
        return "unknown"
    return "neutral"


def _stratum(item: dict) -> str:
    cat = item.get("current_category", "")
    if cat == "unknown":
        return "unknown"
    if item.get("is_volatile"):
        return "volatile"
    if cat in ("entertainment", "aimless"):
        return "consuming"
    if cat in ("deep_work", "learning"):
        return "deep_learning"
    if cat == "shallow_work":
        return "shallow_work"
    return "life_system"


def _hm(ts: int) -> str:
    return time.strftime("%H:%M", time.localtime(int(ts)))


def _write_json_atomic(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def export_draft(
    store,
    ruleset: RuleSet,
    out_path: Path | str | None = None,
    count: int = 100,
    days: int = 21,
    overwrite: bool = False,
) -> dict:
    """从 store 最近 days 天非 gap 时间块中分层抽样，导出待标注金标草稿。"""
    out = Path(out_path or config.GOLDEN_PATH)
    if out.exists() and not overwrite:
        raise FileExistsError(f"金标文件已存在：{out}（如需覆盖请传入 overwrite=True 或 --force-golden）")

    count = max(1, int(count))
    days = max(1, int(days))
    since_day = day_of(time.time() - days * 86400)

    with store._lock:
        blocks = list(
            store.conn.execute(
                "SELECT * FROM block WHERE date >= ? AND category <> 'gap' ORDER BY start_ts",
                (since_day,),
            )
        )
        min_ts = int(blocks[0]["start_ts"]) if blocks else 0
        samples = (
            list(
                store.conn.execute(
                    "SELECT ts, proc, title, parent FROM sample"
                    " WHERE ts >= ? AND idle = 0 AND sensitive = 0"
                    " AND (title IS NULL OR title <> '<sensitive>')"
                    " AND (settled IS NULL OR settled = 1)"
                    " ORDER BY ts",
                    (min_ts,),
                )
            )
            if blocks
            else []
        )

    sample_ts = [int(r["ts"]) for r in samples]
    raw_items: list[dict] = []

    for b in blocks:
        st, et = int(b["start_ts"]), int(b["end_ts"])
        cur_act = str(b["activity"] or "")
        # 绝不把敏感窗口段导出到评测集
        if "敏感窗口" in cur_act:
            continue
        is_prot = bool(
            hasattr(store, "is_protected_range")
            and store.is_protected_range(b["date"], st, et)
        )
        lo = bisect.bisect_left(sample_ts, st)
        hi = bisect.bisect_left(sample_ts, et)

        win_counter: Counter[tuple[str, str, str]] = Counter()
        has_rule_sens = False
        for r in samples[lo:hi]:
            proc = (r["proc"] or "").strip()
            if not proc:
                continue
            title = (r["title"] or "").strip()
            if title == "<sensitive>":
                has_rule_sens = True
                break
            parent = (r["parent"] or "").strip()
            if ruleset.classify_default_only(proc, title, parent).sensitive:
                has_rule_sens = True
                break
            win_counter[(proc, title, parent)] += 1
        if has_rule_sens or (
            hasattr(store, "is_sensitive_range") and store.is_sensitive_range(b["date"], st, et)
        ):
            continue

        top_windows = [
            {"proc": p, "title": t, "parent": par, "count": c}
            for (p, t, par), c in win_counter.most_common(3)
        ]
        dom_proc = top_windows[0]["proc"] if top_windows else ""
        dom_title = top_windows[0]["title"] if top_windows else ""
        dom_parent = top_windows[0]["parent"] if top_windows else ""
        if dom_proc and ruleset.classify(dom_proc, dom_title, dom_parent).source == "user":
            is_prot = True

        goal = store.active_goal(st)
        goal_text = goal["text"] if goal else ""
        goal_kind = (goal["kind"] if goal and "kind" in goal.keys() else "") or ""

        bkeys = b.keys()
        raw_items.append(
            {
                "date": b["date"],
                "start_ts": st,
                "end_ts": et,
                "time_range": f"{_hm(st)}-{_hm(et)}",
                "duration_sec": max(0, et - st),
                "dominant_proc": dom_proc,
                "dominant_title": dom_title,
                "dominant_parent": dom_parent,
                "top_windows": top_windows,
                "shot_ref": b["shot_ref"],
                "shot_ts": b["shot_ts"] if "shot_ts" in bkeys else None,
                "shot_proc": (b["shot_proc"] if "shot_proc" in bkeys else None) or "",
                "goal_text": goal_text,
                "goal_kind": goal_kind,
                "is_volatile": bool(dom_proc and ruleset.is_volatile(dom_proc)),
                "is_protected": is_prot,
                "current_category": b["category"],
                "current_activity": cur_act,
                "current_confidence": round(float(b["confidence"] or 0.0), 3),
                "expected_category": "",
                "expected_on_task": None,
                "note": "",
            }
        )

    # 同一 (进程, 标题前30字, 当前类别) 最多保留 2 条，优先保留有截图且时长较长的块
    dedup_buckets: dict[tuple[str, str, str], list[dict]] = {}
    for rec in raw_items:
        key = (
            rec["dominant_proc"].lower(),
            rec["dominant_title"][:30].lower(),
            rec["current_category"],
        )
        dedup_buckets.setdefault(key, []).append(rec)

    candidates: list[dict] = []
    for grp in dedup_buckets.values():
        grp.sort(key=lambda x: (1 if x["shot_ref"] else 0, x["duration_sec"]), reverse=True)
        candidates.extend(grp[:2])

    # 按 6 个分层桶抽样
    rng = random.Random(42)
    by_stratum: dict[str, list[dict]] = {name: [] for name, _ in _STRATA_QUOTAS}
    for rec in candidates:
        by_stratum[_stratum(rec)].append(rec)

    picked: list[dict] = []
    picked_keys: set[tuple[int, int]] = set()
    strata_counts: dict[str, int] = {}

    for name, ratio in _STRATA_QUOTAS:
        pool = list(by_stratum[name])
        quota = max(1, round(count * ratio)) if pool and count >= len(_STRATA_QUOTAS) else int(round(count * ratio))
        take = min(len(pool), quota, max(0, count - len(picked)))
        if take <= 0:
            strata_counts[name] = 0
            continue
        chosen = rng.sample(pool, take) if take < len(pool) else pool
        for rec in chosen:
            k = (rec["start_ts"], rec["end_ts"])
            if k not in picked_keys:
                picked.append(rec)
                picked_keys.add(k)
        strata_counts[name] = len(chosen)

    if len(picked) < count:
        leftover = [r for r in candidates if (r["start_ts"], r["end_ts"]) not in picked_keys]
        if leftover:
            rng.shuffle(leftover)
            for rec in leftover[: count - len(picked)]:
                picked.append(rec)
                picked_keys.add((rec["start_ts"], rec["end_ts"]))
                st_name = _stratum(rec)
                strata_counts[st_name] = strata_counts.get(st_name, 0) + 1

    picked.sort(key=lambda x: x["start_ts"])
    width = max(3, len(str(len(picked))))
    final_items = []
    for idx, rec in enumerate(picked, 1):
        item = {"id": f"G{idx:0{width}d}"}
        item.update(rec)
        final_items.append(item)

    payload = {
        "version": 1,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "source_days": days,
        "valid_categories": list(VALID_CATEGORIES),
        "instructions": (
            "请在每条记录的 expected_category 中填入以下 7 个合法类别之一："
            + ", ".join(VALID_CATEGORIES)
            + "；若目标明确且想评估任务相关性，可把 expected_on_task 设为 true 或 false。"
        ),
        "items": final_items,
    }
    _write_json_atomic(out, payload)
    return {
        "path": str(out),
        "count": len(final_items),
        "candidates": len(candidates),
        "strata": strata_counts,
    }


def predict_item(item: dict, ruleset: RuleSet) -> dict:
    """使用当前规则表离线预测单条金标样本的类别与 on_task。"""
    windows = item.get("top_windows") or []
    scores: dict[str, float] = {}
    best_hit: dict[str, tuple[float, str, float]] = {}

    if windows:
        for w in windows:
            hit = ruleset.classify(
                w.get("proc", ""), w.get("title", ""), w.get("parent", "")
            )
            cnt = max(1, int(w.get("count", 1) or 1))
            weight = max(float(hit.weight), 0.1)
            scores[hit.category] = scores.get(hit.category, 0.0) + cnt * weight
            prev = best_hit.get(hit.category)
            if prev is None or hit.weight > prev[2]:
                best_hit[hit.category] = (cnt * weight, hit.rule_id, hit.weight)
    else:
        proc = item.get("dominant_proc", "")
        title = item.get("dominant_title", "")
        parent = item.get("dominant_parent", "")
        if proc or title:
            hit = ruleset.classify(proc, title, parent)
            scores[hit.category] = max(float(hit.weight), 0.1)
            best_hit[hit.category] = (scores[hit.category], hit.rule_id, hit.weight)

    if scores:
        pred_cat = max(
            scores.keys(),
            key=lambda c: (scores[c], best_hit[c][2]),
        )
        _, rule_id, rule_weight = best_hit[pred_cat]
    else:
        pred_cat, rule_id, rule_weight = "unknown", "fallback", 0.3

    goal_text = (item.get("goal_text") or "").strip()
    pred_on_task = None
    if goal_text and pred_cat in (aggregate.PRODUCTIVE | aggregate.CONSUMING):
        pred_on_task = bool(
            goalkind.allows(item.get("goal_kind") or "auto", goal_text, pred_cat)
        )

    return {
        "predicted_category": pred_cat,
        "rule_id": rule_id,
        "weight": round(float(rule_weight), 3),
        "predicted_on_task": pred_on_task,
    }


def _shot_matches_item(item: dict) -> tuple[bool, str]:
    """校验截图位于安全数据目录内且确实归属该时间段与主导进程，防止路径越界或错位图。"""
    shot_ref = (item.get("shot_ref") or "").strip()
    if not shot_ref or vlm.safe_data_image_path(shot_ref) is None:
        return False, "no_shot"
    dom_proc = (item.get("dominant_proc") or "").strip().lower()
    shot_proc = (item.get("shot_proc") or "").strip().lower()
    if dom_proc and shot_proc and dom_proc != shot_proc:
        return False, "shot_mismatch"
    st = int(item.get("start_ts") or 0)
    et = int(item.get("end_ts") or 0)
    shot_ts = item.get("shot_ts")
    if shot_ts is not None and st > 0 and et >= st:
        sts = int(shot_ts)
        if sts < st - 60 or sts > et + 60:
            return False, "shot_mismatch"
    return True, ""


def _is_item_protected(item: dict, ruleset: RuleSet) -> bool:
    """个人规则命中、手工纠错或敏感窗口段绝不发送给外部模型评测。"""
    if item.get("is_protected") or item.get("is_sensitive"):
        return True
    if str(item.get("source") or "") in ("user_rules", "manual", "sensitive"):
        return True
    act = str(item.get("current_activity") or "")
    if "敏感窗口" in act or act == "（个人习惯）" or act.startswith("人工修正"):
        return True
    dom_proc = str(item.get("dominant_proc") or "").strip()
    dom_title = str(item.get("dominant_title") or "").strip()
    dom_parent = str(item.get("dominant_parent") or "").strip()
    if dom_title == "<sensitive>":
        return True
    if dom_proc or dom_title:
        hit = ruleset.classify(dom_proc, dom_title, dom_parent)
        if hit.source == "user" or hit.sensitive:
            return True
    for w in item.get("top_windows") or []:
        wt = str(w.get("title") or "").strip()
        wp = str(w.get("proc") or "").strip()
        if wt == "<sensitive>":
            return True
        if wp or wt:
            wh = ruleset.classify(wp, wt, str(w.get("parent") or ""))
            if wh.source == "user" or wh.sensitive:
                return True
    return False


def predict_item_vlm(
    item: dict,
    ruleset: RuleSet,
    cfg: dict,
    analyze_fn=None,
) -> dict:
    """rules+vlm 混合预测：仅对非受保护的 unknown/volatile 且留有同窗安全截图的条目调模型。"""
    base = predict_item(item, ruleset)
    if _is_item_protected(item, ruleset):
        return {**base, "vlm_status": "skipped_protected"}
    need_vlm = base["predicted_category"] == "unknown" or bool(item.get("is_volatile"))
    if not need_vlm:
        return {**base, "vlm_status": "skipped_rule"}
    if analyze_fn is None and not vlm.enabled(cfg):
        return {**base, "vlm_status": "disabled"}

    ok_shot, reason = _shot_matches_item(item)
    if not ok_shot:
        return {**base, "vlm_status": reason}
    shot_ref = (item.get("shot_ref") or "").strip()

    st = int(item.get("start_ts") or 0)
    et = int(item.get("end_ts") or 0)
    if st <= 0 or et <= st:
        base_ts = int(time.time())
        st = base_ts - max(60, int(item.get("duration_sec") or 300))
        et = base_ts

    proc = item.get("dominant_proc") or ""
    title = item.get("dominant_title") or ""
    mid = (st + et) // 2
    timeline = [(st, proc, title)]
    # 规则候选仅取默认规则结果，严禁把个人规则结果拼进外部模型 Prompt
    def_hit = ruleset.classify_default_only(proc, title, item.get("dominant_parent") or "")
    batch = {
        "start_ts": st,
        "end_ts": et,
        "timeline": timeline,
        "frames": [{"path": shot_ref, "ts": mid, "proc": proc, "title": title[:60]}],
        "goal": (item.get("goal_text") or "").strip(),
        "prev": "",
        "focus": f"{_hm(st)}-{_hm(et)}",
        "cands": (
            f"{def_hit.category}（{aggregate.label(def_hit.category)}）"
            if def_hit.category != "unknown"
            else ""
        ),
    }

    caller = analyze_fn or vlm.analyze
    out, _ = caller(cfg, batch)
    if not out:
        return {**base, "vlm_status": "error"}

    best = max(
        out,
        key=lambda s: max(0, min(int(s["end_ts"]), et) - max(int(s["start_ts"]), st)),
    )
    mcat = best["category"]
    trust_vol = bool(cfg.get("analyze", {}).get("trust_vlm_volatile", False))
    if (
        not trust_vol
        and base["predicted_category"] in ("deep_work", "shallow_work", "learning")
        and mcat in ("life", "system")
    ):
        mcat = base["predicted_category"]

    goal_text = (item.get("goal_text") or "").strip()
    pred_on_task = None
    if goal_text and mcat in (aggregate.PRODUCTIVE | aggregate.CONSUMING):
        pred_on_task = bool(
            goalkind.allows(item.get("goal_kind") or "auto", goal_text, mcat)
        )

    return {
        "predicted_category": mcat,
        "rule_id": "vlm" if mcat != base["predicted_category"] or base["predicted_category"] == "unknown" else base["rule_id"],
        "weight": round(float(best.get("confidence") or 0.0), 3),
        "predicted_on_task": pred_on_task,
        "vlm_status": "ok",
    }


def evaluate(
    golden_path: Path | str | None = None,
    ruleset: RuleSet | None = None,
    baseline_path: Path | str | None = None,
    save_baseline: bool = False,
    cfg: dict | None = None,
    with_vlm: bool = False,
    analyze_fn=None,
    max_vlm: int = 30,
    delay_sec: float = 0.8,
) -> dict:
    """用当前规则（或 rules+vlm）离线评测金标集，返回详细指标并与基线对比。"""
    gpath = Path(golden_path or config.GOLDEN_PATH)
    if not gpath.exists():
        raise FileNotFoundError(f"金标文件不存在：{gpath}")

    data = json.loads(gpath.read_text(encoding="utf-8"))
    items = data.get("items") or []
    rs = ruleset or RuleSet()
    bpath = Path(baseline_path) if baseline_path is not None else config.GOLDEN_BASELINE
    active_cfg = cfg or config.DEFAULTS

    labeled = 0
    unlabeled = 0
    invalid_labels: list[dict] = []

    correct = 0
    coarse_correct = 0
    unknown_pred = 0
    severe_errors = 0

    volatile_total = 0
    volatile_correct = 0

    on_task_total = 0
    on_task_correct = 0

    by_expected: dict[str, dict] = {}
    mismatches: list[dict] = []
    predictions: dict[str, str] = {}
    outcomes: dict[str, bool] = {}
    vlm_stats = {
        "called": 0, "ok": 0, "no_shot": 0, "shot_mismatch": 0,
        "error": 0, "skipped_cap": 0, "skipped_protected": 0,
    }

    for item in items:
        exp = (item.get("expected_category") or "").strip()
        if not exp:
            unlabeled += 1
            continue
        if exp not in VALID_CATEGORIES:
            invalid_labels.append({"id": item.get("id", "?"), "value": exp})
            continue

        labeled += 1
        if with_vlm:
            base_pred = predict_item(item, rs)
            if _is_item_protected(item, rs):
                pred = {**base_pred, "vlm_status": "skipped_protected"}
                vlm_stats["skipped_protected"] += 1
            else:
                need_vlm = base_pred["predicted_category"] == "unknown" or bool(item.get("is_volatile"))
                if need_vlm:
                    ok_shot, reason = _shot_matches_item(item)
                    if not ok_shot:
                        pred = {**base_pred, "vlm_status": reason}
                        vlm_stats[reason] = vlm_stats.get(reason, 0) + 1
                    elif vlm_stats["called"] >= max_vlm:
                        pred = {**base_pred, "vlm_status": "skipped_cap"}
                        vlm_stats["skipped_cap"] += 1
                    else:
                        if analyze_fn is None and vlm_stats["called"] > 0 and delay_sec > 0:
                            time.sleep(delay_sec)
                        vlm_stats["called"] += 1
                        pred = predict_item_vlm(item, rs, active_cfg, analyze_fn=analyze_fn)
                        if pred.get("vlm_status") == "ok":
                            vlm_stats["ok"] += 1
                        else:
                            vlm_stats["error"] += 1
                else:
                    pred = base_pred
        else:
            pred = predict_item(item, rs)
        pcat = pred["predicted_category"]
        iid = str(item.get("id") or f"#{labeled}")
        predictions[iid] = pcat

        is_ok = pcat == exp
        outcomes[iid] = is_ok
        if is_ok:
            correct += 1
        else:
            mismatches.append(
                {
                    "id": iid,
                    "proc": item.get("dominant_proc", ""),
                    "title": (item.get("dominant_title") or "")[:40],
                    "expected": exp,
                    "predicted": pcat,
                    "rule_id": pred["rule_id"],
                }
            )

        c_exp = _coarse(exp)
        c_pred = _coarse(pcat)
        if c_exp == c_pred:
            coarse_correct += 1
        if pcat == "unknown":
            unknown_pred += 1
        if (c_exp == "productive" and c_pred == "consuming") or (
            c_exp == "consuming" and c_pred == "productive"
        ):
            severe_errors += 1

        if item.get("is_volatile"):
            volatile_total += 1
            if is_ok:
                volatile_correct += 1

        exp_ot = item.get("expected_on_task")
        pred_ot = pred["predicted_on_task"]
        if isinstance(exp_ot, bool) and pred_ot is not None:
            on_task_total += 1
            if exp_ot == pred_ot:
                on_task_correct += 1

        stat = by_expected.setdefault(exp, {"total": 0, "correct": 0, "accuracy": 0.0})
        stat["total"] += 1
        if is_ok:
            stat["correct"] += 1

    for stat in by_expected.values():
        stat["accuracy"] = round(stat["correct"] / stat["total"], 4) if stat["total"] else 0.0

    accuracy = round(correct / labeled, 4) if labeled else 0.0
    coarse_accuracy = round(coarse_correct / labeled, 4) if labeled else 0.0
    unknown_rate = round(unknown_pred / labeled, 4) if labeled else 0.0
    severe_error_rate = round(severe_errors / labeled, 4) if labeled else 0.0
    volatile_accuracy = (
        round(volatile_correct / volatile_total, 4) if volatile_total else None
    )
    on_task_accuracy = (
        round(on_task_correct / on_task_total, 4) if on_task_total else None
    )

    diff = None
    if labeled > 0 and bpath.exists():
        try:
            base = json.loads(bpath.read_text(encoding="utf-8"))
            base_acc = float(base.get("accuracy", 0.0))
            base_outcomes = base.get("outcomes") or {}
            fixed = [
                k for k, ok in outcomes.items() if ok and base_outcomes.get(k) is False
            ]
            regressed = [
                k for k, ok in outcomes.items() if (not ok) and base_outcomes.get(k) is True
            ]
            diff = {
                "baseline_accuracy": base_acc,
                "delta_accuracy": round(accuracy - base_acc, 4),
                "fixed_ids": fixed,
                "regressed_ids": regressed,
            }
        except Exception:
            diff = None

    result = {
        "golden_path": str(gpath),
        "baseline_path": str(bpath),
        "mode": "rules+vlm" if with_vlm else "rules_only",
        "vlm_model": (active_cfg.get("analyze", {}).get("model") or "") if with_vlm else "",
        "vlm_stats": vlm_stats if with_vlm else None,
        "total": len(items),
        "labeled": labeled,
        "unlabeled": unlabeled,
        "invalid_labels": invalid_labels,
        "correct": correct,
        "accuracy": accuracy,
        "coarse_accuracy": coarse_accuracy,
        "unknown_rate": unknown_rate,
        "severe_error_rate": severe_error_rate,
        "volatile_total": volatile_total,
        "volatile_accuracy": volatile_accuracy,
        "on_task_total": on_task_total,
        "on_task_accuracy": on_task_accuracy,
        "by_expected": by_expected,
        "mismatches": mismatches,
        "predictions": predictions,
        "outcomes": outcomes,
        "diff": diff,
    }

    if save_baseline and labeled > 0:
        _write_json_atomic(
            bpath,
            {
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
                "accuracy": accuracy,
                "coarse_accuracy": coarse_accuracy,
                "unknown_rate": unknown_rate,
                "severe_error_rate": severe_error_rate,
                "labeled": labeled,
                "predictions": predictions,
                "outcomes": outcomes,
            },
        )
        result["baseline_saved"] = True
    else:
        result["baseline_saved"] = False

    return result


def format_report(result: dict, max_mismatches: int = 15) -> str:
    """把 evaluate() 的结果整理成人类可读的中文报告。"""
    lines = [
        f"金标集评测：{result['golden_path']}",
        f"评测模式：{result.get('mode', 'rules_only')}"
        + (f"（模型 {result['vlm_model']}）" if result.get("vlm_model") else ""),
        f"总条目：{result['total']} ｜ 已标注：{result['labeled']} ｜ 未标注：{result['unlabeled']}",
    ]
    if result.get("vlm_stats"):
        vs = result["vlm_stats"]
        prot_s = f" / 受保护跳过 {vs.get('skipped_protected', 0)}" if vs.get("skipped_protected") else ""
        lines.append(
            f"VLM 统计：调用 {vs['called']} 次（成功 {vs['ok']} / 失败 {vs['error']} / "
            f"无截图 {vs['no_shot']} / 错位图跳过 {vs.get('shot_mismatch', 0)} / "
            f"达上限跳过 {vs['skipped_cap']}{prot_s}）"
        )
    if result["invalid_labels"]:
        bad = "、".join(f"{x['id']}({x['value']})" for x in result["invalid_labels"][:10])
        lines.append(f"警告：发现 {len(result['invalid_labels'])} 条非法类别标注：{bad}")

    if result["labeled"] == 0:
        lines.append(
            "当前没有已标注样本。请打开金标文件，在 expected_category 中填入以下类别之一："
            + " / ".join(VALID_CATEGORIES)
        )
        return "\n".join(lines)

    lines.extend(
        [
            f"精确准确率：{result['accuracy'] * 100:.1f}% ({result['correct']}/{result['labeled']})",
            f"粗类准确率（生产/消耗/中性）：{result['coarse_accuracy'] * 100:.1f}%",
            f"未识别占比（unknown）：{result['unknown_rate'] * 100:.1f}%",
            f"严重反向误判（生产↔消耗）：{result['severe_error_rate'] * 100:.1f}%",
        ]
    )
    if result["volatile_accuracy"] is not None:
        lines.append(
            f"内容不固定进程（volatile）准确率：{result['volatile_accuracy'] * 100:.1f}%"
            f"（共 {result['volatile_total']} 条）"
        )
    if result["on_task_accuracy"] is not None:
        lines.append(
            f"目标相关性（on_task）准确率：{result['on_task_accuracy'] * 100:.1f}%"
            f"（共 {result['on_task_total']} 条）"
        )

    if result["by_expected"]:
        lines.append("按真实类别统计：")
        for cat in VALID_CATEGORIES:
            st = result["by_expected"].get(cat)
            if st:
                lines.append(
                    f"  - {cat:14s}: {st['accuracy'] * 100:5.1f}% ({st['correct']}/{st['total']})"
                )

    if result["diff"]:
        d = result["diff"]
        sign = "+" if d["delta_accuracy"] >= 0 else ""
        lines.append(
            f"与基线对比：{sign}{d['delta_accuracy'] * 100:.1f}%"
            f"（修复 {len(d['fixed_ids'])} 条，回退 {len(d['regressed_ids'])} 条）"
        )
        if d["regressed_ids"]:
            lines.append("  回退条目：" + ", ".join(d["regressed_ids"][:10]))

    if result["mismatches"]:
        lines.append(f"错判样例（共 {len(result['mismatches'])} 条，展示前 {min(max_mismatches, len(result['mismatches']))} 条）：")
        for m in result["mismatches"][:max_mismatches]:
            lines.append(
                f"  [{m['id']}] {m['proc']} | {m['title']} -> "
                f"期望 {m['expected']} / 预测 {m['predicted']}（规则 {m['rule_id']}）"
            )

    if result.get("baseline_saved"):
        lines.append(f"已保存本次结果到基线：{result['baseline_path']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 本地交互标注（日报直写）
def _empty_payload() -> dict:
    return {
        "version": 1,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "source_days": 21,
        "valid_categories": list(VALID_CATEGORIES),
        "instructions": (
            "请在每条记录的 expected_category 中填入以下 7 个合法类别之一："
            + ", ".join(VALID_CATEGORIES)
            + "；若目标明确且想评估任务相关性，可把 expected_on_task 设为 true 或 false。"
        ),
        "items": [],
    }


def _next_id(items: list[dict]) -> str:
    max_num = 0
    for it in items:
        m = re.match(r"^G(\d+)$", str(it.get("id") or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    next_num = max_num + 1
    width = max(3, len(str(next_num)))
    return f"G{next_num:0{width}d}"


def stats_summary(golden_path: Path | str | None = None) -> tuple[int, int]:
    """返回 (已标注条数, 总条目数)，文件不存在时返回 (0, 0)。"""
    gpath = Path(golden_path or config.GOLDEN_PATH)
    with _FILE_LOCK:
        if not gpath.exists():
            return 0, 0
        try:
            data = json.loads(gpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0, 0
    items = data.get("items") or []
    labeled = sum(1 for x in items if (x.get("expected_category") or "").strip() in VALID_CATEGORIES)
    return labeled, len(items)


def _load_golden_unlocked(gpath: Path) -> dict:
    """安全读取 golden.json；若文件损坏则备份后以空结构重建，绝不让接口 500 崩掉。"""
    if not gpath.exists():
        return _empty_payload()
    try:
        data = json.loads(gpath.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
        raise ValueError("golden.json 顶层结构非法")
    except Exception as exc:
        bak = gpath.with_name(f"{gpath.name}.corrupt.{int(time.time())}")
        try:
            if not bak.exists():
                shutil.copy2(gpath, bak)
        except OSError:
            pass
        return _empty_payload()


def _cleanup_unreferenced_archived_shot(items: list[dict], shot_ref: str | None) -> None:
    """当某条校准被撤销或清空后，先断开对应日报引用再删除不再被引用的 golden_shots/ 归档图。"""
    ref = str(shot_ref or "").strip().replace("\\", "/")
    if not ref.startswith("golden_shots/"):
        return
    if any(str(it.get("shot_ref") or "").strip().replace("\\", "/") == ref for it in items):
        return
    target = vlm.safe_data_image_path(ref)
    if target is None:
        return
    try:
        data_dir = Path(config.DATA).resolve()
        if target.relative_to(data_dir).as_posix().startswith("golden_shots/"):
            from .. import maintenance
            maintenance.detach_golden_shot_ref(target.name)
            target.unlink(missing_ok=True)
    except (ValueError, OSError):
        pass


def get_raw_item(
    day: str,
    start_ts: int,
    end_ts: int,
    golden_path: Path | str | None = None,
) -> dict | None:
    """按 (date, start_ts, end_ts) 精确读取原始金标条目（不过滤已清空校准的记录，供撤销核验原值）。"""
    gpath = Path(golden_path or config.GOLDEN_PATH)
    st, et = int(start_ts), int(end_ts)
    with _FILE_LOCK:
        if not gpath.exists():
            return None
        try:
            data = json.loads(gpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        for it in data.get("items") or []:
            if (
                it.get("date") == day
                and int(it.get("start_ts", 0)) == st
                and int(it.get("end_ts", 0)) == et
            ):
                return dict(it)
    return None


def day_labels(day: str, golden_path: Path | str | None = None) -> dict[str, dict]:
    """读取某一天的已标注条目，按 'start_ts-end_ts' 返回映射。"""
    gpath = Path(golden_path or config.GOLDEN_PATH)
    with _FILE_LOCK:
        if not gpath.exists():
            return {}
        try:
            data = json.loads(gpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    out: dict[str, dict] = {}
    for it in data.get("items") or []:
        if it.get("date") != day:
            continue
        exp_cat = (it.get("expected_category") or "").strip()
        exp_ot = it.get("expected_on_task")
        note = (it.get("note") or "").strip()
        if not exp_cat and exp_ot is None and not note:
            continue
        key = f"{int(it.get('start_ts', 0))}-{int(it.get('end_ts', 0))}"
        out[key] = {
            "id": it.get("id", ""),
            "expected_category": exp_cat,
            "expected_on_task": exp_ot,
            "note": note,
            "shot_ref": (it.get("shot_ref") or "").strip(),
            "orig_category": str(it.get("orig_category") or it.get("current_category") or "").strip(),
            "orig_activity": str(it.get("orig_activity") or it.get("current_activity") or "").strip(),
            "orig_source": str(it.get("orig_source") or "").strip(),
            "orig_on_task": it.get("orig_on_task"),
        }
    return out


def _build_item_from_store(
    store,
    ruleset: RuleSet,
    date: str,
    start_ts: int,
    end_ts: int,
    meta: dict | None = None,
    trusted_orig: tuple[str, str] | None = None,
) -> dict:
    """从数据库（或兜底 meta）构造一条完整的金标记录。"""
    meta = meta or {}
    st, et = int(start_ts), int(end_ts)
    top_windows: list[dict] = []
    block_row = None
    goal = None

    is_prot = False
    src_val = ""
    orig_src_val = "rules"
    if store is not None:
        with store._lock:
            samples = list(
                store.conn.execute(
                    "SELECT proc, title, parent FROM sample"
                    " WHERE ts >= ? AND ts < ? AND idle = 0 AND sensitive = 0"
                    " AND (title IS NULL OR title <> '<sensitive>')"
                    " AND (settled IS NULL OR settled = 1)",
                    (st, et),
                )
            )
            block_row = store.conn.execute(
                "SELECT * FROM block WHERE date = ? AND start_ts = ? AND end_ts = ? LIMIT 1",
                (date, st, et),
            ).fetchone()
            an_rows = store.conn.execute(
                "SELECT source FROM analysis WHERE date = ? AND start_ts < ? AND end_ts > ?",
                (date, et, st),
            ).fetchall()
            an_srcs = {str(r["source"] or "") for r in an_rows}
            if "sensitive" in an_srcs:
                src_val, is_prot = "sensitive", True
            elif "manual" in an_srcs:
                src_val, is_prot = "manual", True
            elif "user_rules" in an_srcs:
                src_val, is_prot = "user_rules", True
                orig_src_val = "user_rules"
            elif "vlm" in an_srcs:
                orig_src_val = "vlm"
        win_counter: Counter[tuple[str, str, str]] = Counter()
        for r in samples:
            proc = (r["proc"] or "").strip()
            if not proc:
                continue
            title = (r["title"] or "").strip()
            parent = (r["parent"] or "").strip()
            if ruleset.classify_default_only(proc, title, parent).sensitive:
                is_prot = True
                src_val = "sensitive"
                continue
            win_counter[(proc, title, parent)] += 1
        top_windows = [
            {"proc": p, "title": t, "parent": par, "count": c}
            for (p, t, par), c in win_counter.most_common(3)
        ]
        goal = store.active_goal(st)

    dom_proc = top_windows[0]["proc"] if top_windows else str(meta.get("dominant_proc") or "")
    dom_title = top_windows[0]["title"] if top_windows else str(meta.get("dominant_title") or "")
    dom_parent = top_windows[0]["parent"] if top_windows else str(meta.get("dominant_parent") or "")
    if dom_proc or dom_title:
        h_chk = ruleset.classify(dom_proc, dom_title, dom_parent)
        if h_chk.source == "user" or h_chk.sensitive:
            is_prot = True
            if not src_val:
                src_val = "sensitive" if h_chk.sensitive else "user_rules"

    cur_cat = (block_row["category"] if block_row else None) or str(meta.get("current_category") or "")
    cur_act = (block_row["activity"] if block_row else None) or str(meta.get("current_activity") or "")
    if "敏感窗口" in cur_act or cur_act.startswith("人工修正"):
        is_prot = True
    cur_conf = (
        float(block_row["confidence"] or 0.0)
        if block_row is not None
        else float(meta.get("current_confidence") or 0.0)
    )
    shot_ref = (block_row["shot_ref"] if block_row else None) or meta.get("shot_ref")
    bkeys = block_row.keys() if block_row is not None else ()
    shot_ts = (block_row["shot_ts"] if "shot_ts" in bkeys else None)
    if shot_ts is None:
        shot_ts = meta.get("shot_ts")
    shot_proc = (block_row["shot_proc"] if "shot_proc" in bkeys else None) or meta.get("shot_proc") or ""

    # 首次构建条目时，原分类/原活动优先采信本机权威来源（trusted_orig 或数据库当前值），
    # 绝不让不受信任的客户端 meta.orig_category 覆盖数据库真实原值
    if trusted_orig is not None:
        orig_cat_val = str(trusted_orig[0] or cur_cat)
        orig_act_val = str(trusted_orig[1] or cur_act)
    else:
        orig_cat_val = cur_cat or str(meta.get("orig_category") or "")
        orig_act_val = cur_act or str(meta.get("orig_activity") or "")
    raw_ot = block_row["on_task"] if block_row is not None else None
    orig_ot_val = None if raw_ot is None else bool(raw_ot)

    return {
        "date": date,
        "start_ts": st,
        "end_ts": et,
        "time_range": f"{_hm(st)}-{_hm(et)}",
        "duration_sec": max(0, et - st),
        "dominant_proc": dom_proc,
        "dominant_title": dom_title,
        "dominant_parent": dom_parent,
        "top_windows": top_windows or (meta.get("top_windows") or []),
        "shot_ref": shot_ref,
        "shot_ts": shot_ts,
        "shot_proc": shot_proc,
        "goal_text": goal["text"] if goal else str(meta.get("goal_text") or ""),
        "goal_kind": (goal["kind"] if goal and "kind" in goal.keys() else "") or str(meta.get("goal_kind") or ""),
        "is_volatile": bool(dom_proc and ruleset.is_volatile(dom_proc)),
        "is_protected": is_prot,
        "source": src_val,
        "orig_source": orig_src_val,
        "orig_on_task": orig_ot_val,
        "current_category": cur_cat,
        "current_activity": cur_act,
        "orig_category": orig_cat_val,
        "orig_activity": orig_act_val,
        "current_confidence": round(cur_conf, 3),
        "expected_category": "",
        "expected_on_task": None,
        "note": "",
    }


def _archive_shot(item: dict) -> bool:
    """将金标条目关联的截图归档到 golden_shots/（仅允许合法图片文件，按归档时刻起算保留期）。"""
    shot_ref = (item.get("shot_ref") or "").strip().replace("\\", "/")
    if not shot_ref:
        return False
    src = vlm.safe_data_image_path(shot_ref)
    if src is None:
        item["shot_ref"] = None
        return False
    data_dir = Path(config.DATA).resolve()
    rel = src.relative_to(data_dir)
    if rel.as_posix().startswith("golden_shots/"):
        return True

    date_str = re.sub(r"[^0-9A-Za-z_-]", "", str(item.get("date") or "unknown")) or "unknown"
    st = int(item.get("start_ts") or 0)
    et = int(item.get("end_ts") or 0)
    ext = src.suffix.lower() if src.suffix else ".jpg"
    archive_dir = data_dir / "golden_shots"
    archive_dir.mkdir(parents=True, exist_ok=True)
    dst = archive_dir / f"{date_str}_{st}_{et}{ext}"
    if not dst.exists():
        # 使用 copyfile + 刷新 mtime 为当前归档时刻，避免刚归档的老截图因源图旧 mtime 被保留策略立刻误删
        shutil.copyfile(src, dst)
        try:
            os.utime(dst, None)
        except OSError:
            pass

    item.setdefault("orig_shot_ref", shot_ref)
    item["shot_ref"] = f"golden_shots/{dst.name}"
    return True


def _backfill_shot_meta(target: dict, store, date: str, st: int, et: int, meta: dict | None) -> None:
    """当已有金标条目缺少截图或时间戳归属信息时，从 meta 或 store 补齐。"""
    meta = meta or {}
    has_ref = bool((target.get("shot_ref") or "").strip())
    has_ts = target.get("shot_ts") is not None
    has_proc = bool((target.get("shot_proc") or "").strip())
    if has_ref and has_ts and has_proc:
        return

    if not has_ref and meta.get("shot_ref"):
        target["shot_ref"] = meta["shot_ref"]
        has_ref = True
    if not has_ts and meta.get("shot_ts") is not None:
        target["shot_ts"] = meta["shot_ts"]
        has_ts = True
    if not has_proc and meta.get("shot_proc"):
        target["shot_proc"] = meta["shot_proc"]
        has_proc = True

    if store is not None and not (has_ref and has_ts and has_proc):
        with store._lock:
            row = store.conn.execute(
                "SELECT * FROM block WHERE date = ? AND start_ts = ? AND end_ts = ? LIMIT 1",
                (date, st, et),
            ).fetchone()
        if row is not None:
            rkeys = row.keys()
            if not has_ref and row["shot_ref"]:
                target["shot_ref"] = row["shot_ref"]
            if not has_ts and "shot_ts" in rkeys and row["shot_ts"] is not None:
                target["shot_ts"] = row["shot_ts"]
            if not has_proc and "shot_proc" in rkeys and row["shot_proc"]:
                target["shot_proc"] = row["shot_proc"]


def upsert_label(
    store,
    ruleset: RuleSet,
    date: str,
    start_ts: int,
    end_ts: int,
    expected_category: str,
    expected_on_task=None,
    note: str = "",
    golden_path: Path | str | None = None,
    meta: dict | None = None,
    is_protected: bool | None = None,
    trusted_orig: tuple[str, str] | None = None,
) -> dict:
    """新增或更新一条金标标注并原子写回 golden.json。"""
    exp_cat = (expected_category or "").strip()
    if exp_cat and exp_cat not in VALID_CATEGORIES:
        raise ValueError(f"非法类别：{exp_cat}")
    if expected_on_task is not None and not isinstance(expected_on_task, bool):
        raise ValueError("expected_on_task 必须是 true、false 或 null")
    if not date or int(start_ts) >= int(end_ts):
        raise ValueError("日期或时间范围无效")

    note_str = str(note or "").strip()
    st, et = int(start_ts), int(end_ts)
    gpath = Path(golden_path or config.GOLDEN_PATH)

    with _FILE_LOCK:
        data = _load_golden_unlocked(gpath)
        items = data.setdefault("items", [])

        target = None
        for it in items:
            if (
                it.get("date") == date
                and int(it.get("start_ts", 0)) == st
                and int(it.get("end_ts", 0)) == et
            ):
                target = it
                break

        if target is None:
            if not exp_cat and expected_on_task is None and not note_str:
                labeled_total = sum(
                    1 for x in items if (x.get("expected_category") or "").strip() in VALID_CATEGORIES
                )
                return {
                    "ok": True,
                    "id": "",
                    "expected_category": "",
                    "expected_on_task": None,
                    "note": "",
                    "labeled_total": labeled_total,
                    "shot_archived": False,
                }
            rec = _build_item_from_store(store, ruleset, date, st, et, meta=meta, trusted_orig=trusted_orig)
            target = {"id": _next_id(items)}
            target.update(rec)
            items.append(target)
        else:
            _backfill_shot_meta(target, store, date, st, et, meta)

        target["expected_category"] = exp_cat
        target["expected_on_task"] = expected_on_task
        target["note"] = note_str
        is_cleared = (not exp_cat and expected_on_task is None and not note_str)
        if is_cleared:
            if is_protected is False:
                target["is_protected"] = False
                if target.get("source") == "manual":
                    target["source"] = ""
            old_shot = target.get("shot_ref")
            if str(old_shot or "").replace("\\", "/").startswith("golden_shots/"):
                target["shot_ref"] = target.get("orig_shot_ref") or None
                _cleanup_unreferenced_archived_shot(items, old_shot)
        elif is_protected:
            target["is_protected"] = True
            if not target.get("source"):
                target["source"] = "manual"
        if (exp_cat or expected_on_task is not None) and meta:
            target.setdefault("orig_category", str(target.get("current_category") or meta.get("orig_category") or ""))
            target.setdefault("orig_activity", str(target.get("current_activity") or meta.get("orig_activity") or ""))

        archived = False
        if not is_cleared:
            archived = _archive_shot(target)

        _write_json_atomic(gpath, data)
        labeled_total = sum(
            1 for x in items if (x.get("expected_category") or "").strip() in VALID_CATEGORIES
        )
        return {
            "ok": True,
            "id": target.get("id", ""),
            "expected_category": exp_cat,
            "expected_on_task": expected_on_task,
            "note": note_str,
            "labeled_total": labeled_total,
            "shot_archived": bool(archived),
        }


def upsert_labels_batch(
    store,
    ruleset: RuleSet,
    entries: list[dict],
    golden_path: Path | str | None = None,
    default_protected: bool = False,
) -> tuple[list[dict], int]:
    """在单次锁与单次原子写盘中批量更新 golden.json，避免中途失败造成部分写入。"""
    normalized: list[tuple[str, int, int, str, bool | None, str, dict | None, bool]] = []
    for e in entries:
        is_revert = bool(e.get("revert_to_orig"))
        exp_cat = "" if is_revert else str(e.get("expected_category") or "").strip()
        if exp_cat and exp_cat not in VALID_CATEGORIES:
            raise ValueError(f"非法类别：{exp_cat}")
        exp_ot = None if is_revert else e.get("expected_on_task")
        if exp_ot is not None and not isinstance(exp_ot, bool):
            raise ValueError("expected_on_task 必须是 true、false 或 null")
        day = str(e.get("date") or "").strip()
        st, et = int(e.get("start_ts") or 0), int(e.get("end_ts") or 0)
        if not day or st <= 0 or st >= et:
            raise ValueError("日期或时间范围无效")
        note_str = "" if is_revert else str(e.get("note") or "").strip()
        meta = e.get("meta") if isinstance(e.get("meta"), dict) else None
        mark_prot = False if is_revert else bool(
            default_protected
            or e.get("is_protected")
            or e.get("apply_to_db")
            or e.get("remember_rule")
        )
        normalized.append((day, st, et, exp_cat, exp_ot, note_str, meta, mark_prot))

    gpath = Path(golden_path or config.GOLDEN_PATH)
    results: list[dict] = []
    with _FILE_LOCK:
        data = _load_golden_unlocked(gpath)
        items = data.setdefault("items", [])
        dirty = False

        for day, st, et, exp_cat, exp_ot, note_str, meta, mark_prot in normalized:
            target = None
            for it in items:
                if (
                    it.get("date") == day
                    and int(it.get("start_ts", 0)) == st
                    and int(it.get("end_ts", 0)) == et
                ):
                    target = it
                    break
            is_cleared = (not exp_cat and exp_ot is None and not note_str)
            if target is None:
                if is_cleared:
                    results.append({
                        "ok": True, "id": "", "expected_category": "",
                        "expected_on_task": None, "note": "", "shot_archived": False,
                    })
                    continue
                rec = _build_item_from_store(store, ruleset, day, st, et, meta=meta)
                target = {"id": _next_id(items)}
                target.update(rec)
                items.append(target)
            else:
                _backfill_shot_meta(target, store, day, st, et, meta)

            target["expected_category"] = exp_cat
            target["expected_on_task"] = exp_ot
            target["note"] = note_str
            if is_cleared:
                if not mark_prot:
                    target["is_protected"] = False
                    if target.get("source") == "manual":
                        target["source"] = ""
                old_shot = target.get("shot_ref")
                if str(old_shot or "").replace("\\", "/").startswith("golden_shots/"):
                    target["shot_ref"] = target.get("orig_shot_ref") or None
                    _cleanup_unreferenced_archived_shot(items, old_shot)
            elif mark_prot:
                target["is_protected"] = True
                if not target.get("source"):
                    target["source"] = "manual"
            if (exp_cat or exp_ot is not None) and meta:
                target.setdefault("orig_category", str(target.get("current_category") or meta.get("orig_category") or ""))
                target.setdefault("orig_activity", str(target.get("current_activity") or meta.get("orig_activity") or ""))
            archived = False
            if not is_cleared:
                archived = _archive_shot(target)
            dirty = True
            results.append({
                "ok": True,
                "id": target.get("id", ""),
                "expected_category": exp_cat,
                "expected_on_task": exp_ot,
                "note": note_str,
                "shot_archived": bool(archived),
            })

        if dirty:
            _write_json_atomic(gpath, data)
        labeled_total = sum(
            1 for x in items if (x.get("expected_category") or "").strip() in VALID_CATEGORIES
        )
    return results, labeled_total


def archive_existing_shots(golden_path: Path | str | None = None) -> dict:
    """为 golden.json 中已有标注且原图仍在本地的条目补全截图归档。"""
    gpath = Path(golden_path or config.GOLDEN_PATH)
    with _FILE_LOCK:
        if not gpath.exists():
            return {"checked": 0, "archived": 0}
        data = json.loads(gpath.read_text(encoding="utf-8"))
        items = data.get("items") or []
        checked = 0
        archived = 0
        changed = False
        for it in items:
            if (it.get("expected_category") or "").strip() not in VALID_CATEGORIES:
                continue
            checked += 1
            before = it.get("shot_ref")
            if _archive_shot(it):
                archived += 1
                if it.get("shot_ref") != before:
                    changed = True
        if changed:
            _write_json_atomic(gpath, data)
        return {"checked": checked, "archived": archived}


def _extract_keyword(title: str) -> str:
    from .rules import extract_keyword
    return extract_keyword(title)


def import_labels(
    store,
    ruleset: RuleSet,
    import_path: Path | str,
    golden_path: Path | str | None = None,
) -> dict:
    """从浏览器导出的 JSON 文件批量导入校准条目（含勾选的个人本地规则）。

    强校验日期与时间边界、拦截敏感窗口段、标记人工校准保护，且在连库模式下只信库内真实进程写规则。
    """
    raw = json.loads(Path(import_path).read_text(encoding="utf-8"))
    entries = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ValueError("导入文件格式错误：需要列表或包含 items 的对象")

    imported = 0
    rules_saved = 0
    total_labeled = 0
    for e in entries:
        if not isinstance(e, dict):
            continue
        date = str(e.get("date") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            continue
        try:
            st = int(e.get("start_ts") or 0)
            et = int(e.get("end_ts") or 0)
        except (ValueError, TypeError):
            continue
        try:
            d_start, d_end = day_bounds(date)
        except Exception:
            continue
        if st < d_start or et > d_end or st >= et:
            continue
        if store is not None and hasattr(store, "is_sensitive_range") \
                and store.is_sensitive_range(date, st, et):
            continue
        exp_cat = str(e.get("expected_category") or "").strip()
        meta = e.get("meta") if isinstance(e.get("meta"), dict) else e

        res = upsert_label(
            store,
            ruleset,
            date=date,
            start_ts=st,
            end_ts=et,
            expected_category=exp_cat,
            expected_on_task=e.get("expected_on_task"),
            note=str(e.get("note") or ""),
            golden_path=golden_path,
            meta=meta,
            is_protected=True,
        )
        total_labeled = res["labeled_total"]
        if res.get("id"):
            imported += 1

        if e.get("remember_rule") and exp_cat in VALID_CATEGORIES and ruleset is not None:
            proc, title = "", ""
            if store is not None and st < et:
                dp, dt, _ = store.dominant_window(st, et)
                proc, title = dp, dt
            else:
                proc = str((meta or {}).get("dominant_proc") or "").strip()
                title = str((meta or {}).get("dominant_title") or "").strip()
            if proc and title != "<sensitive>" and not ruleset.classify_default_only(proc, title).sensitive:
                raw_kw = e.get("rule_keyword")
                kw = _extract_keyword(title) if raw_kw is None else str(raw_kw).strip()
                # 导入离线 JSON 时同样拦截多用途浏览器空关键词或非标题真实子串的宽泛全局规则
                if ruleset.is_multi_purpose(proc):
                    if not kw or len(kw) < 2 or (title and kw.lower() not in title.lower()):
                        continue
                if ruleset.upsert_user_rule(
                    proc, exp_cat, keyword=kw, exempt=bool(e.get("rule_exempt", False))
                ):
                    rules_saved += 1
    return {"imported": imported, "rules_saved": rules_saved, "total_labeled": total_labeled}

