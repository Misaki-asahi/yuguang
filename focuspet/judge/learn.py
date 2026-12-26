# -*- coding: utf-8 -*-
"""纠错回流（设计方案 3.6）。

三类用途按性价比排序：应用级白名单 > 关键词规则 > 提示词样例。
所有用户个人纠错规则只写入本地私有 `data/user_rules.yaml`：
- 不修改仓库共享的 `config/rules.yaml`（拉取更新不覆盖、永不上传 GitHub）；
- 严禁拼入任何发往云端模型的 Prompt（严格本地生效）。
"""
from __future__ import annotations

import re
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
        block_id: int,
        new_cat: str,
        scope: str = "day",
        make_rule: bool = False,
        exempt: bool = False,
        keyword: str | None = None,
        ruleset: RuleSet | None = None,
        save_golden: bool = True,
        golden_path: Path | str | None = None,
        day: str | None = None,
    ) -> dict:
        """改一个时间块的分类；支持历史日期；make_rule=True 写入本地个人规则。"""
        row = self.store.block_by_id(int(block_id)) if hasattr(self.store, "block_by_id") else None
        if row is not None:
            block = dict(row)
        else:
            target_day = day or time.strftime("%Y-%m-%d", time.localtime())
            blocks = {int(b["id"]): dict(b) for b in self.store.blocks(target_day)}
            block = blocks.get(int(block_id))
        if block is None:
            raise ValueError(f"找不到时间块 #{block_id}")
        old = block["category"]
        block_day = str(block.get("date") or day or time.strftime("%Y-%m-%d", time.localtime()))

        # 严格只修改选中的这一段，不回溯改写当天其他已入库的时间段
        self.store.set_block_category(int(block_id), new_cat)
        self.store._exec(
            "INSERT INTO correction(block_id, old_cat, new_cat, scope, created_ts)"
            " VALUES(?,?,?,?,?)",
            (int(block_id), old, new_cat, scope, int(time.time())),
        )

        rule = None
        if make_rule:
            rule = self._save_user_rule(
                block, new_cat, exempt=exempt, keyword=keyword, ruleset=ruleset
            )

        golden_id = ""
        if save_golden and new_cat in golden.VALID_CATEGORIES:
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
                    meta={
                        "current_category": old,
                        "current_activity": block.get("activity") or "",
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
            block_id, old, new_cat, "（已记住本地个人规则）" if rule else "",
        )
        return {
            "block_id": int(block_id),
            "old": old,
            "new": new_cat,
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
