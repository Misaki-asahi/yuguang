# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from unittest.mock import patch

from focuspet import config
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
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(config, "USER_RULES_PATH", Path(tmp) / "absent_user_rules.yaml"):
                rs = RuleSet()
        self.assertGreaterEqual(len(rs.rules), 40)
        # 规则 ID 不应重复，且所有默认规则权重与类别合法
        ids = [r.get("id") for r in rs.rules]
        self.assertEqual(len(ids), len(set(ids)), "默认规则表存在重复规则 id")
        for rule in rs.rules:
            then = rule["then"]
            cat = then.get("category")
            weight = float(then.get("weight", -1))
            self.assertIn(cat, aggregate.CATEGORIES, f"规则 {rule.get('id')} 类别非法: {cat}")
            self.assertGreaterEqual(weight, 0.0)
            self.assertLessEqual(weight, 1.0)

        self.assertEqual(rs.classify("Code.exe", "scheduler.py").category, "deep_work")
        self.assertEqual(rs.classify("Antigravity.exe", "focuspet").category, "deep_work")
        self.assertEqual(rs.classify("Qoder CN.exe", "Qoder CN").category, "deep_work")
        self.assertEqual(rs.classify("Foo-Win64-Shipping.exe", "").category, "entertainment")
        self.assertEqual(rs.classify("RandomGame.exe", "", parent="steam.exe").category, "entertainment")
        self.assertEqual(rs.classify("wps.exe", "[只读]会议纪要.docx - WPS Office").category, "shallow_work")
        self.assertEqual(rs.classify("wps.exe", "请假条-模板.docx - WPS Office").category, "shallow_work")
        self.assertEqual(rs.classify("wps.exe", "项目设计文档.docx - WPS Office").category, "deep_work")
        self.assertEqual(rs.classify("Weixin.exe", "微信").category, "life")
        self.assertEqual(rs.classify("WeChatAppEx.exe", "").category, "life")
        self.assertEqual(rs.classify("WXWork.exe", "企业微信").category, "shallow_work")
        self.assertEqual(rs.classify("msedge.exe", "阿里云控制台 - Microsoft Edge").category, "shallow_work")
        self.assertEqual(rs.classify("msedge.exe", "openai/python: SDK - GitHub").category, "deep_work")
        self.assertTrue(rs.classify("msedge.exe", "微信支付确认页面").sensitive)
        self.assertTrue(rs.classify("msedge.exe", "招商银行网上银行 - Microsoft Edge").sensitive)
        self.assertTrue(rs.classify("chrome.exe", "中国工商银行个人网银").sensitive)
        self.assertTrue(rs.classify("msedge.exe", "支付宝 - 账单明细").sensitive)
        self.assertTrue(rs.is_volatile("Gemini.exe"))
        self.assertTrue(rs.is_volatile("Qoder CN.exe"))

    def test_user_rules_override_crud_and_legacy_migration(self):
        yaml_default = """
version: 1
volatile:
  - Antigravity.exe
rules:
  - id: video_site
    when: {proc: [msedge.exe], title_contains: [bilibili]}
    then: {category: entertainment, weight: 0.95, activity: 看视频}
  - id: sensitive_title
    when: {title_contains: [密码]}
    then: {category: unknown, weight: 1.0, sensitive: true, activity: 敏感窗口}
  - id: learned_20261201_1
    note: 手动纠错：OldApp.exe
    when: {proc: [OldApp.exe], title_contains: [手册]}
    then: {category: learning, weight: 0.85, activity: 看手册}
"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            def_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            def_p.write_text(yaml_default, encoding="utf-8")

            rs = RuleSet(def_p, user_path=usr_p)
            # 1) 旧 learned_* 自动迁移到 user_rules.yaml，内存中从默认表剔除，且绝不改写仓库默认 rules.yaml
            self.assertEqual(len(rs.rules), 2)
            self.assertEqual(len(rs.list_user_rules()), 1)
            self.assertEqual(def_p.read_text(encoding="utf-8"), yaml_default)
            self.assertEqual(rs.classify("OldApp.exe", "手册第1页").category, "learning")

            # 2) 个人规则压过默认 0.95 高权重规则，但压不过敏感脱敏底线
            r1 = rs.upsert_user_rule("msedge.exe", "learning", keyword="bilibili", exempt=True)
            self.assertIsNotNone(r1)
            h_bili = rs.classify("msedge.exe", "Python教程 - bilibili")
            self.assertEqual(h_bili.category, "learning")
            self.assertTrue(h_bili.exempt)
            self.assertEqual(h_bili.source, "user")

            rs.upsert_user_rule("msedge.exe", "entertainment", keyword="")
            h_sens = rs.classify("msedge.exe", "账号密码修改")
            self.assertTrue(h_sens.sensitive)
            self.assertEqual(h_sens.category, "unknown")

            # 3) 带关键词规则优先于同进程整款软件规则；同条件覆盖不重复堆积
            self.assertEqual(rs.classify("msedge.exe", "Python教程 - bilibili").category, "learning")
            self.assertEqual(rs.classify("msedge.exe", "随便逛逛").category, "entertainment")
            r1_dup = rs.upsert_user_rule("msedge.exe", "deep_work", keyword="bilibili", exempt=False)
            self.assertEqual(r1_dup["id"], r1["id"])
            self.assertEqual(rs.classify("msedge.exe", "Python教程 - bilibili").category, "deep_work")

            # 4) update_user_rule 停用与 delete_user_rule 删除
            rs.update_user_rule(r1["id"], enabled=False)
            # 停用精确规则后，整款规则 entertainment 兜底
            self.assertEqual(rs.classify("msedge.exe", "Python教程 - bilibili").category, "entertainment")
            self.assertTrue(rs.delete_user_rule(r1["id"]))
            self.assertFalse(rs.delete_user_rule("non-existent"))


if __name__ == "__main__":
    unittest.main()
