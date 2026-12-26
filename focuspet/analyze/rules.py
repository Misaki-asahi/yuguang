# -*- coding: utf-8 -*-
"""规则表匹配：零成本的那 80%（设计方案 11.1 的 A 档）。

支持两层规则叠加：
1. 默认规则集 `config/rules.yaml`（随仓库更新，保持只读共享）；
2. 用户个人规则 `data/user_rules.yaml`（本地私有、已 gitignore，绝不上传云端），
   享有本地最高裁决权（敏感词与密码管理器脱敏底线除外）。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml

from .. import config
from ..log import get

log = get("rules")

_USER_LOCK = threading.Lock()

# 常见浏览器进程（多标签多用途，与 volatile 列表统一作为多用途软件处理）
BROWSERS = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
    "opera.exe", "arc.exe", "vivaldi.exe", "360chrome.exe",
}
VALID_USER_CATEGORIES = {
    "deep_work", "shallow_work", "learning",
    "entertainment", "aimless", "life", "system",
}


def extract_keyword(title: str) -> str:
    """从窗口标题提取适合作为 title_contains 的稳定片段（全项目单一实现）。"""
    t = re.sub(r"\s*和另外\s*\d+\s*个页面", "", (title or "").strip())
    for sep in (" - ", " · ", " — ", " | "):
        if sep in t:
            t = t.split(sep)[0].strip()
            break
    return t.strip()[:16]


@dataclass(frozen=True)
class Hit:
    rule_id: str
    category: str
    weight: float
    activity: str = ""
    exempt: bool = False
    sensitive: bool = False
    source: str = "default"


UNKNOWN = Hit("fallback", "unknown", 0.3, "未识别")


def _norm(s: str) -> str:
    return (s or "").strip().lower()


def _rule_proc(rule: dict) -> str:
    procs = (rule.get("when") or {}).get("proc") or []
    return str(procs[0]).strip() if procs else ""


def _rule_keyword(rule: dict) -> str:
    kws = (rule.get("when") or {}).get("title_contains") or []
    return str(kws[0]).strip() if kws else ""


def _is_specific(rule: dict) -> bool:
    w = rule.get("when") or {}
    if w.get("title_regex"):
        return True
    kws = w.get("title_contains") or []
    return any(str(k).strip() for k in kws)


def _match_rule(rule: dict, p: str, t: str, par: str) -> bool:
    w = rule.get("when") or {}
    procs = w.get("proc")
    if procs is not None and p not in {_norm(str(x)) for x in procs}:
        return False

    frags = w.get("proc_contains")
    if frags is not None and not any(_norm(str(x)) in p for x in frags):
        return False

    pfrags = w.get("parent_contains")
    if pfrags is not None and not any(_norm(str(x)) in par for x in pfrags):
        return False

    needles = w.get("title_contains")
    if needles is not None and not any(_title_hit(t, str(n)) for n in needles):
        return False

    regex = w.get("title_regex")
    if regex and not re.search(regex, t, re.I):
        return False
    return True


def _write_yaml_atomic(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(
            yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, default_flow_style=None),
            encoding="utf-8",
        )
        tmp.replace(path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


class RuleSet:
    def __init__(self, path: Path | str | None = None, user_path: Path | str | None = None):
        self.path = Path(path or config.RULES_PATH)
        if user_path is not None:
            self.user_path: Path | None = Path(user_path)
        elif path is None:
            self.user_path = Path(config.USER_RULES_PATH)
        else:
            # 显式传入测试用规则表且未指定 user_path 时保持隔离，不读取真实用户习惯
            self.user_path = None

        self.rules: list[dict] = []
        self.user_rules: list[dict] = []
        self.volatile: set[str] = set()
        self.load()

    def load(self) -> None:
        default_data: dict = {}
        if not self.path.exists():
            log.warning("规则表不存在：%s，将全部交给模型判断", self.path)
            self.rules = []
            self.volatile = set()
        else:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    default_data = yaml.safe_load(f) or {}
                raw_rules = [r for r in (default_data.get("rules") or [])
                             if r.get("when") and r.get("then")]
                self.volatile = {_norm(str(x)) for x in (default_data.get("volatile") or [])}
                migrated, kept = self._split_legacy_learned(raw_rules)
                self.rules = kept
                if migrated and self.user_path is not None:
                    self._migrate_legacy_rules(migrated, default_data, kept)
            except Exception as exc:
                log.error("规则表解析失败：%s（沿用空表，不阻断采集）", exc)
                self.rules = []
                self.volatile = set()

        self._load_user_rules()
        log.info(
            "规则表载入 %d 条默认 + %d 条个人习惯（%d 个内容不固定的进程）",
            len(self.rules), len(self.user_rules), len(self.volatile),
        )

    @staticmethod
    def _split_legacy_learned(raw_rules: list[dict]) -> tuple[list[dict], list[dict]]:
        migrated: list[dict] = []
        kept: list[dict] = []
        for r in raw_rules:
            rid = str(r.get("id") or "")
            if rid.startswith("learned_"):
                migrated.append(r)
            else:
                kept.append(r)
        return migrated, kept

    def _migrate_legacy_rules(self, migrated: list[dict], default_data: dict, kept: list[dict]) -> None:
        """把老版本误追加进默认 rules.yaml 的 learned_* 规则无损迁入本地 user_rules.yaml。"""
        if self.user_path is None:
            return
        try:
            with _USER_LOCK:
                existing = self._read_user_yaml_unlocked()
                existing_keys = {
                    (_norm(_rule_proc(r)), _norm(_rule_keyword(r)))
                    for r in existing
                }
                now_ts = int(time.time())
                added = 0
                for r in migrated:
                    key = (_norm(_rule_proc(r)), _norm(_rule_keyword(r)))
                    if key in existing_keys:
                        continue
                    item = {
                        "id": str(r.get("id") or f"user_{now_ts}_{added}"),
                        "enabled": True,
                        "updated_ts": now_ts,
                        "note": str(r.get("note") or "从旧版习惯迁移"),
                        "when": dict(r.get("when") or {}),
                        "then": {
                            "category": (r.get("then") or {}).get("category", "unknown"),
                            "weight": 1.0,
                            "exempt": bool((r.get("then") or {}).get("exempt", False)),
                            "activity": str((r.get("then") or {}).get("activity") or "（个人习惯）"),
                        },
                    }
                    existing.append(item)
                    existing_keys.add(key)
                    added += 1
                if added:
                    self._write_user_yaml_unlocked(existing)
                    log.info("已将旧版 %d 条手动纠错规则迁入本地个人规则文件（%s）", added, self.user_path)
            # 严禁回写仓库默认 rules.yaml，仅在内存中忽略旧 learned_* 条目
        except Exception:
            self.rules = list(kept) + list(migrated)
            log.warning("迁移旧版手动规则失败，暂保留原规则列表", exc_info=True)

    def _read_user_yaml_unlocked(self) -> list[dict]:
        if self.user_path is None or not self.user_path.exists():
            return []
        try:
            data = yaml.safe_load(self.user_path.read_text(encoding="utf-8")) or {}
            return [r for r in (data.get("rules") or []) if r.get("when") and r.get("then")]
        except Exception as exc:
            bak = self.user_path.with_name(f"{self.user_path.name}.corrupt.{int(time.time())}")
            try:
                if not bak.exists():
                    shutil.copy2(self.user_path, bak)
                log.warning("个人规则表解析失败（已备份至 %s）：%s", bak.name, exc)
            except OSError:
                log.warning("个人规则表解析失败：%s", exc)
            return []

    def _write_user_yaml_unlocked(self, rules: list[dict]) -> None:
        if self.user_path is None:
            return
        payload = {
            "version": 1,
            "note": "仅保存在本机的个人习惯与纠错规则（不入库、不覆盖更新、不上云端）",
            "rules": rules,
        }
        _write_yaml_atomic(self.user_path, payload)

    def _load_user_rules(self) -> None:
        if self.user_path is None:
            self.user_rules = []
            return
        with _USER_LOCK:
            self.user_rules = self._read_user_yaml_unlocked()

    def is_volatile(self, proc: str) -> bool:
        """这个进程的内容是不是「每批都可能不一样」，需要模型看画面。"""
        return _norm(proc) in self.volatile

    def is_multi_purpose(self, proc: str) -> bool:
        """浏览器或 volatile 多用途软件：记住规则与临时豁免默认应绑定标题关键词。"""
        p = _norm(proc)
        return p in self.volatile or p in BROWSERS

    def classify_default_only(self, proc: str, title: str, parent: str = "") -> Hit:
        """仅使用仓库默认规则分类（绝不读取个人习惯规则，供云端上下文隔离使用）。"""
        p, t, par = _norm(proc), _norm(title), _norm(parent)
        default_best: Hit | None = None
        sens_best: Hit | None = None
        for rule in self.rules:
            if not _match_rule(rule, p, t, par):
                continue
            then = rule["then"]
            hit = Hit(
                rule_id=rule.get("id", "?"),
                category=then.get("category", "unknown"),
                weight=float(then.get("weight", 0.5)),
                activity=then.get("activity", ""),
                exempt=bool(then.get("exempt", False)),
                sensitive=bool(then.get("sensitive", False)),
                source="default",
            )
            if hit.sensitive and (sens_best is None or hit.weight > sens_best.weight):
                sens_best = hit
            if default_best is None or hit.weight > default_best.weight:
                default_best = hit
        # 只要命中任意敏感规则即强制脱敏，绝不被更高权重的非敏感规则压掉
        if sens_best is not None:
            return sens_best
        return default_best or UNKNOWN

    def classify(self, proc: str, title: str, parent: str = "") -> Hit:
        p, t, par = _norm(proc), _norm(title), _norm(parent)

        default_best: Hit | None = None
        sens_best: Hit | None = None
        for rule in self.rules:
            if not _match_rule(rule, p, t, par):
                continue
            then = rule["then"]
            hit = Hit(
                rule_id=rule.get("id", "?"),
                category=then.get("category", "unknown"),
                weight=float(then.get("weight", 0.5)),
                activity=then.get("activity", ""),
                exempt=bool(then.get("exempt", False)),
                sensitive=bool(then.get("sensitive", False)),
                source="default",
            )
            if hit.sensitive and (sens_best is None or hit.weight > sens_best.weight):
                sens_best = hit
            if default_best is None or hit.weight > default_best.weight:
                default_best = hit

        # 敏感词与密码管理器属于安全脱敏底线，任意敏感命中均优先且绝不被个人规则压掉
        if sens_best is not None:
            return sens_best

        user_pick: tuple[tuple[int, int, int], Hit] | None = None
        for idx, rule in enumerate(self.user_rules):
            if rule.get("enabled") is False:
                continue
            if not _match_rule(rule, p, t, par):
                continue
            then = rule["then"]
            hit = Hit(
                rule_id=str(rule.get("id", "?")),
                category=str(then.get("category", "unknown")),
                weight=1.0,
                activity=str(then.get("activity") or "（个人习惯）"),
                exempt=bool(then.get("exempt", False)),
                sensitive=False,
                source="user",
            )
            spec = 1 if _is_specific(rule) else 0
            uts = int(rule.get("updated_ts") or 0)
            rank = (spec, uts, idx)
            if user_pick is None or rank > user_pick[0]:
                user_pick = (rank, hit)

        if user_pick is not None:
            return user_pick[1]
        return default_best or UNKNOWN

    # ---------------------------------------------------------------- 个人规则管理（CRUD）
    def list_user_rules(self) -> list[dict]:
        """返回结构化后的个人规则列表，供界面展示与编辑。"""
        with _USER_LOCK:
            raw = self._read_user_yaml_unlocked() if self.user_path else list(self.user_rules)
        out: list[dict] = []
        for r in raw:
            then = r.get("then") or {}
            out.append({
                "id": str(r.get("id") or ""),
                "proc": _rule_proc(r),
                "keyword": _rule_keyword(r),
                "category": str(then.get("category") or "unknown"),
                "exempt": bool(then.get("exempt", False)),
                "enabled": r.get("enabled") is not False,
                "updated_ts": int(r.get("updated_ts") or 0),
                "note": str(r.get("note") or ""),
                "activity": str(then.get("activity") or ""),
            })
        return out

    def upsert_user_rule(
        self,
        proc: str,
        category: str,
        keyword: str = "",
        exempt: bool = False,
        enabled: bool = True,
        note: str = "",
    ) -> dict | None:
        """新增或按 (proc, keyword) 覆盖一条个人本地规则并热重载。"""
        proc_clean = (proc or "").strip()
        cat_clean = str(category or "").strip()
        if not proc_clean or self.user_path is None or cat_clean not in VALID_USER_CATEGORIES:
            return None
        kw_clean = (keyword or "").strip()[:32]
        # 绝不允许把默认敏感进程/敏感标题词写入个人习惯规则
        if self.classify_default_only(proc_clean, kw_clean).sensitive:
            return None
        now_ts = int(time.time())

        when: dict = {"proc": [proc_clean]}
        if kw_clean:
            when["title_contains"] = [kw_clean]

        target_key = (_norm(proc_clean), _norm(kw_clean))
        with _USER_LOCK:
            rules = self._read_user_yaml_unlocked()
            matched_idx = None
            for i, r in enumerate(rules):
                if (_norm(_rule_proc(r)), _norm(_rule_keyword(r))) == target_key:
                    matched_idx = i
                    break

            rid = (
                str(rules[matched_idx].get("id"))
                if matched_idx is not None and rules[matched_idx].get("id")
                else f"user_{now_ts}_{uuid.uuid4().hex[:6]}"
            )
            entry = {
                "id": rid,
                "enabled": bool(enabled),
                "updated_ts": now_ts,
                "note": (note or "").strip()
                or f"个人规则：{proc_clean}{('「' + kw_clean + '」') if kw_clean else ''}",
                "when": when,
                "then": {
                    "category": cat_clean,
                    "weight": 1.0,
                    "exempt": bool(exempt),
                    "activity": "（个人习惯）",
                },
            }
            if matched_idx is not None:
                # 删掉原位置并追加到末尾，保证后更新的一定靠后
                rules.pop(matched_idx)
            rules.append(entry)
            self._write_user_yaml_unlocked(rules)
            self.user_rules = rules

        return {
            "id": rid,
            "proc": proc_clean,
            "keyword": kw_clean,
            "category": cat_clean,
            "exempt": bool(exempt),
            "enabled": bool(enabled),
            "updated_ts": now_ts,
        }

    def update_user_rule(
        self,
        rule_id: str,
        category: str | None = None,
        keyword: str | None = None,
        exempt: bool | None = None,
        enabled: bool | None = None,
    ) -> dict | None:
        """按 rule_id 更新一条已有个人规则并热重载。"""
        if not rule_id or self.user_path is None:
            return None
        if category is not None and str(category).strip() not in VALID_USER_CATEGORIES:
            return None
        with _USER_LOCK:
            rules = self._read_user_yaml_unlocked()
            idx = next((i for i, r in enumerate(rules) if str(r.get("id")) == str(rule_id)), None)
            if idx is None:
                return None
            r = dict(rules[idx])
            when = dict(r.get("when") or {})
            then = dict(r.get("then") or {})
            if category is not None:
                then["category"] = str(category).strip()
            if exempt is not None:
                then["exempt"] = bool(exempt)
            if enabled is not None:
                r["enabled"] = bool(enabled)
            if keyword is not None:
                kw_clean = keyword.strip()[:32]
                if kw_clean:
                    when["title_contains"] = [kw_clean]
                else:
                    when.pop("title_contains", None)
            proc_clean = _rule_proc(r)
            kw_now = _rule_keyword({"when": when})
            if self.classify_default_only(proc_clean, kw_now).sensitive:
                return None
            r["when"] = when
            r["then"] = then
            r["updated_ts"] = int(time.time())
            r["note"] = f"个人规则：{proc_clean}{('「' + kw_now + '」') if kw_now else ''}"
            rules[idx] = r
            self._write_user_yaml_unlocked(rules)
            self.user_rules = rules
        return {
            "id": str(r["id"]),
            "proc": proc_clean,
            "keyword": kw_now,
            "category": str(then.get("category") or "unknown"),
            "exempt": bool(then.get("exempt", False)),
            "enabled": r.get("enabled") is not False,
            "updated_ts": int(r["updated_ts"]),
        }

    def delete_user_rule(self, rule_id: str) -> bool:
        """删除指定的个人规则并热重载。"""
        if not rule_id or self.user_path is None:
            return False
        with _USER_LOCK:
            rules = self._read_user_yaml_unlocked()
            kept = [r for r in rules if str(r.get("id")) != str(rule_id)]
            if len(kept) == len(rules):
                return False
            self._write_user_yaml_unlocked(kept)
            self.user_rules = kept
        return True


def _title_hit(title_lower: str, needle: str) -> bool:
    n = _norm(needle)
    if not n:                      # 空串代表「标题为空」
        return not title_lower.strip()
    return n in title_lower


def describe(hit: Hit, proc: str) -> str:
    """给规则命中的段一个人类可读的活动名。"""
    if hit.activity:
        return hit.activity
    return f"{proc or '未知程序'} 中操作"
