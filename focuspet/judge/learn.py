# -*- coding: utf-8 -*-
"""纠错回流（设计方案 3.6）。

三类用途按性价比排序：应用级白名单 > 关键词规则 > 提示词样例。
所有用户个人纠错规则只写入本地私有 `data/user_rules.yaml`：
- 不修改仓库共享的 `config/rules.yaml`（拉取更新不覆盖、永不上传 GitHub）；
- 严禁拼入任何发往云端模型的 Prompt（严格本地生效）。
"""
from __future__ import annotations

import time
from pathlib import Path

from ..analyze import golden
from ..analyze.rules import RuleSet, extract_keyword
from ..log import get

log = get("learn")


def _rule_keyword(title: str) -> str:
    """复用到 rules.extract_keyword，保持唯一实现与旧引用兼容。"""
    return extract_keyword(title)


class Corrections:
    def __init__(self, store):
        self.store = store

    def apply(
        self,
        block_id: int | None,
        new_cat: str,
        scope: str = "day",
        make_rule: bool = False,
        exempt: bool = False,
        keyword: str | None = None,
        ruleset: RuleSet | None = None,
        save_golden: bool = True,
        golden_path: Path | str | None = None,
        day: str | None = None,
        block_range: tuple[int, int] | None = None,
    ) -> dict:
        """改一个时间块的分类；优先按稳定范围 (day, start_ts, end_ts) 定位，兼容旧 block_id。"""
        target_day = day or time.strftime("%Y-%m-%d", time.localtime())
        block = None
        if block_range is not None and hasattr(self.store, "block_by_range"):
            st_r, et_r = int(block_range[0]), int(block_range[1])
            row = self.store.block_by_range(target_day, st_r, et_r)
            if row is not None:
                block = dict(row)
            else:
                # 若后台 rebuild 略微扩展/微调了边界，按最大重叠率 >= 0.6 找对应块
                dur_r = max(1, et_r - st_r)
                best_row, best_ov = None, 0.0
                for b in self.store.blocks(target_day):
                    if b["category"] == "gap":
                        continue
                    ov = max(0, min(int(b["end_ts"]), et_r) - max(int(b["start_ts"]), st_r))
                    ratio = ov / dur_r
                    if ratio > best_ov:
                        best_ov, best_row = ratio, b
                if best_row is not None and best_ov >= 0.6:
                    block = dict(best_row)
        if block is None and block_range is None and block_id is not None:
            row = self.store.block_by_id(int(block_id)) if hasattr(self.store, "block_by_id") else None
            if row is not None and (not day or str(row["date"]) == target_day):
                block = dict(row)
            else:
                blocks = {int(b["id"]): dict(b) for b in self.store.blocks(target_day)}
                block = blocks.get(int(block_id))
        if block is None:
            raise ValueError(f"找不到时间块（日期 {target_day}，可能已随后台刷新变化，请重新加载）")

        resolved_id = int(block["id"])
        old = block["category"]
        block_day = str(block.get("date") or target_day)
        if hasattr(self.store, "is_sensitive_range") and self.store.is_sensitive_range(
            block_day, int(block["start_ts"]), int(block["end_ts"])
        ):
            raise ValueError("敏感窗口段仅记录时间，不允许修改分类或写入习惯规则")

        # 只有分类确实改变时才改写时间块与写入 correction；仅勾选「记住规则」时不篡改原块来源
        changed = (new_cat != old)
        if changed:
            ok = self.store.set_block_category(
                resolved_id,
                new_cat,
                expected_range=(int(block["start_ts"]), int(block["end_ts"])),
            )
            if not ok:
                raise ValueError("该时间块刚随后台刷新变动，请刷新列表后再保存")
            self.store._exec(
                "INSERT INTO correction(block_id, old_cat, new_cat, scope, created_ts)"
                " VALUES(?,?,?,?,?)",
                (resolved_id, old, new_cat, scope, int(time.time())),
            )

        rule = None
        if make_rule:
            rule = self._save_user_rule(
                block, new_cat, exempt=exempt, keyword=keyword, ruleset=ruleset
            )

        golden_id = ""
        if save_golden and changed and new_cat in golden.VALID_CATEGORIES:
            try:
                existing = golden.day_labels(block_day, golden_path=golden_path).get(
                    f"{int(block['start_ts'])}-{int(block['end_ts'])}"
                ) or {}
                keep_ot = existing.get("expected_on_task")
                keep_note = str(existing.get("note") or "").strip() or "面板纠错"
                res = golden.upsert_label(
                    self.store,
                    ruleset or RuleSet(),
                    date=block_day,
                    start_ts=int(block["start_ts"]),
                    end_ts=int(block["end_ts"]),
                    expected_category=new_cat,
                    expected_on_task=keep_ot,
                    note=keep_note,
                    golden_path=golden_path,
                    is_protected=True,
                    trusted_orig=(old, str(block.get("activity") or "")),
                    meta={
                        "current_category": old,
                        "current_activity": block.get("activity") or "",
                        "orig_category": old,
                        "orig_activity": block.get("activity") or "",
                        "current_confidence": float(block.get("confidence") or 0),
                        "shot_ref": block.get("shot_ref"),
                        "shot_ts": block.get("shot_ts"),
                        "shot_proc": block.get("shot_proc") or "",
                    },
                )
                golden_id = res.get("id", "")
            except Exception:
                log.debug("纠错同步写入校准集失败（不影响纠错保存）", exc_info=True)

        log.info(
            "纠错：block=%s %s → %s%s",
            resolved_id, old, new_cat, "（已记住本地个人规则）" if rule else "",
        )
        return {
            "block_id": resolved_id,
            "old": old,
            "new": new_cat,
            "changed": changed,
            "scope": scope,
            "rule": rule,
            "golden_id": golden_id,
        }

    def _save_user_rule(
        self,
        block: dict,
        cat: str,
        exempt: bool = False,
        keyword: str | None = None,
        ruleset: RuleSet | None = None,
    ) -> dict | None:
        """把用户确认的规则写入本地私有 data/user_rules.yaml 并立刻热生效。"""
        proc, title, _ = self.store.dominant_window(block["start_ts"], block["end_ts"])
        if not proc:
            return None
        rs = ruleset if ruleset is not None else RuleSet()
        if rs.classify_default_only(proc, title).sensitive:
            return None
        if keyword is None:
            kw = _rule_keyword(title) if rs.is_multi_purpose(proc) else ""
        else:
            kw = str(keyword).strip()
        saved = rs.upsert_user_rule(proc, cat, keyword=kw, exempt=bool(exempt))
        if saved is None:
            return None
        return {
            "id": saved["id"],
            "proc": proc,
            "keyword": kw,
            "category": cat,
            "exempt": bool(exempt),
        }
