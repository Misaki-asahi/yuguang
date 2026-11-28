# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from focuspet.analyze import aggregate
from focuspet.analyze.rules import RuleSet, UNKNOWN, describe


class TestRules(unittest.TestCase):
    def test_match_conditions_and_priority(self):
        yaml_text = r"""
version: 1
volatile:
  - Gemini.exe
rules:
  - id: r_proc
    when: {proc: [Code.exe]}
    then: {category: deep_work, weight: 0.9, activity: 写代码}
  - id: r_proc_frag
    when: {proc_contains: ["-Win64-Shipping.exe"]}
    then: {category: entertainment, weight: 0.75, activity: 玩游戏}
  - id: r_parent
    when: {parent_contains: [steam.exe]}
    then: {category: entertainment, weight: 0.8, activity: Steam游戏}
  - id: r_empty_title
    when: {proc: [msedge.exe], title_contains: [""]}
    then: {category: unknown, weight: 0.4, activity: 空白页}
  - id: r_title_low
    when: {proc: [msedge.exe], title_contains: [GitHub]}
    then: {category: shallow_work, weight: 0.7, activity: 浏览GitHub}
  - id: r_title_regex_high
    when: {proc: [msedge.exe], title_regex: 'github\.com/.+/pull/\d+'}
    then: {category: deep_work, weight: 0.92, activity: 看PR}
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "rules.yaml"
            p.write_text(yaml_text, encoding="utf-8")
            rs = RuleSet(p)

            # proc 精确匹配
            h1 = rs.classify("code.exe", "main.py")
            self.assertEqual(h1.rule_id, "r_proc")
            self.assertEqual(h1.category, "deep_work")

            # proc_contains 片段匹配
            h2 = rs.classify("MyGame-Win64-Shipping.exe", "")
            self.assertEqual(h2.rule_id, "r_proc_frag")
            self.assertEqual(h2.category, "entertainment")

            # parent_contains 父进程匹配
            h3 = rs.classify("game.exe", "Title", parent="C:\\Steam\\steam.exe")
            self.assertEqual(h3.rule_id, "r_parent")
            self.assertEqual(h3.category, "entertainment")

            # title_contains 空串匹配空标题
            h4 = rs.classify("msedge.exe", "   ")
            self.assertEqual(h4.rule_id, "r_empty_title")

            # 权重优先：title_regex (0.92) 胜过 title_contains (0.7)
            h5 = rs.classify("msedge.exe", "github.com/a/b/pull/12 - GitHub")
            self.assertEqual(h5.rule_id, "r_title_regex_high")
            self.assertEqual(h5.category, "deep_work")

            # is_volatile 大小写不敏感
            self.assertTrue(rs.is_volatile("gemini.exe"))
            self.assertFalse(rs.is_volatile("code.exe"))

            # 未命中兜底
            h6 = rs.classify("unknown_app.exe", "hello")
            self.assertEqual(h6, UNKNOWN)
            self.assertEqual(describe(h6, "unknown_app.exe"), "未识别")
            self.assertEqual(describe(UNKNOWN.__class__("x", "life", 0.5, ""), "App.exe"), "App.exe 中操作")

    def test_real_rules_yaml_integrity_and_samples(self):
        rs = RuleSet()
        self.assertGreaterEqual(len(rs.rules), 40)
        for rule in rs.rules:
            then = rule["then"]
            cat = then.get("category")
            weight = float(then.get("weight", -1))
            self.assertIn(cat, aggregate.CATEGORIES, f"规则 {rule.get('id')} 类别非法: {cat}")
            self.assertGreaterEqual(weight, 0.0)
            self.assertLessEqual(weight, 1.0)

        self.assertEqual(rs.classify("Code.exe", "scheduler.py").category, "deep_work")
        self.assertEqual(rs.classify("Antigravity.exe", "focuspet").category, "deep_work")
        self.assertEqual(rs.classify("Foo-Win64-Shipping.exe", "").category, "entertainment")
        self.assertEqual(rs.classify("RandomGame.exe", "", parent="steam.exe").category, "entertainment")
        self.assertEqual(rs.classify("Client-Win64-Shipping.exe", "鸣潮").category, "entertainment")
        self.assertTrue(rs.is_volatile("Gemini.exe"))


if __name__ == "__main__":
    unittest.main()
