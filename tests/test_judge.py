# -*- coding: utf-8 -*-
import copy
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from focuspet import config, goalkind
from focuspet.capture.store import Store, day_of
from focuspet.judge.engine import Judge
from focuspet.judge.intervene import Intervener, PRAISE_DAILY_CAP


def _ts(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 11, 20, hour, minute, 0).timestamp())


class TestJudge(unittest.TestCase):
    def test_goalkind_classification(self):
        self.assertEqual(goalkind.guess("看 Python 网课视频"), "study")
        self.assertEqual(goalkind.guess("晚上放松追剧"), "leisure")
        self.assertEqual(goalkind.guess("修复调度器bug"), "work")
        self.assertEqual(goalkind.guess("整理桌面杂项"), "auto")
        self.assertEqual(goalkind.effective("auto", "整理桌面杂项"), "work")
        self.assertTrue(goalkind.allows("study", "看网课", "entertainment"))
        self.assertFalse(goalkind.allows("work", "写代码", "entertainment"))
        self.assertTrue(goalkind.allows("leisure", "休息", "aimless"))

    def test_judge_chain_gates_and_escalation(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = copy.deepcopy(config.DEFAULTS)
            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "judge.db")
                try:
                    j = Judge(cfg, store)
                    now = _ts(14, 10)
                    ent_block = {
                        "id": 1,
                        "start_ts": _ts(14, 5),
                        "end_ts": now,
                        "category": "entertainment",
                        "activity": "看视频",
                        "proc": "msedge.exe",
                        "confidence": 0.9,
                    }

                    # 1) 无目标时不提醒
                    self.assertEqual(j.evaluate(ent_block, now).level, 0)

                    # 设置 study 目标时放行 entertainment
                    store.set_goal("看数学网课", ts=_ts(14, 0), kind="study")
                    self.assertEqual(j.evaluate(ent_block, now).level, 0)

                    # 切换回 work 目标
                    store.set_goal("写余光测试", ts=_ts(14, 1), kind="work")

                    # 2) 非消耗类放行
                    work_block = dict(ent_block, category="deep_work")
                    self.assertEqual(j.evaluate(work_block, now).level, 0)

                    # 3) 置信度 < 0.7 放行
                    low_conf = dict(ent_block, confidence=0.65)
                    self.assertEqual(j.evaluate(low_conf, now).level, 0)

                    # 4) 时长 < 3 分钟放行
                    short_block = dict(ent_block, start_ts=_ts(14, 8))
                    self.assertEqual(j.evaluate(short_block, now).level, 0)

                    # 5) 正常触发 L1 -> 2 分钟后升 L2 -> 3 分钟后升 L3
                    v1 = j.evaluate(ent_block, now)
                    self.assertEqual(v1.level, 1)
                    j.note_alert(v1, now)

                    # 冷却期同级不重复响（1 分钟后仍不够升级）
                    self.assertEqual(j.evaluate(ent_block, now + 60).level, 0)

                    # 2 分钟后升 L2
                    v2 = j.evaluate(ent_block, now + 125)
                    self.assertEqual(v2.level, 2)
                    j.note_alert(v2, now + 125)

                    # 3 分钟后升 L3
                    v3 = j.evaluate(ent_block, now + 185)
                    self.assertEqual(v3.level, 3)
                    j.note_alert(v3, now + 185)

                    # 已达 L3 后短间隔内不重复响；间隔超过 300s 重置为新一段离题（L1）并正常升 L2/L3
                    self.assertEqual(j.evaluate(ent_block, now + 185 + 200).level, 0)
                    t_ep2 = now + 185 + 650
                    v_ep2_1 = j.evaluate(ent_block, t_ep2)
                    self.assertEqual(v_ep2_1.level, 1)
                    j.note_alert(v_ep2_1, t_ep2)

                    v_ep2_2 = j.evaluate(ent_block, t_ep2 + 125)
                    self.assertEqual(v_ep2_2.level, 2)
                    j.note_alert(v_ep2_2, t_ep2 + 125)

                    v_ep2_3 = j.evaluate(ent_block, t_ep2 + 185)
                    self.assertEqual(v_ep2_3.level, 3)

                    # 6) 临时豁免
                    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
                    store.kv_set(f"exempt:{today}", ["msedge.exe"])
                    self.assertEqual(j.evaluate(ent_block, now + 185 + 650).reason, "exempt")

                    # 7) l3_daily_cap 触发：本段已达 L2 时降级成 2 <= last_level(2)，应被冷却拦截，不再重复刷 L2
                    store.kv_set(f"exempt:{today}", [])
                    store.kv_set(
                        "cooldown:consuming",
                        {
                            "day": today,
                            "first_ts": now,
                            "last": now + 120,
                            "last_level": 2,
                            "l3_today": 5,
                        },
                    )
                    v_cap = j.evaluate(ent_block, now + 200)
                    self.assertEqual(v_cap.level, 0)

                    store.kv_set(
                        "cooldown:consuming",
                        {
                            "day": today,
                            "first_ts": now,
                            "last": now + 60,
                            "last_level": 1,
                            "l3_today": 5,
                        },
                    )
                    v_cap2 = j.evaluate(ent_block, now + 200)
                    self.assertEqual(v_cap2.level, 2)

                    # 8) 总开关关闭
                    cfg_off = copy.deepcopy(cfg)
                    cfg_off["judge"]["enabled"] = False
                    self.assertEqual(Judge(cfg_off, store).evaluate(ent_block, now + 900).level, 0)

                    # 9) 小休模式门控：进入小休后静音，到期后恢复，提前结束也立即恢复
                    t_rest = now + 2000
                    j.start_rest(10, now=t_rest)
                    self.assertGreater(j.rest_remaining(t_rest), 0)
                    v_rest = j.evaluate(ent_block, t_rest + 60)
                    self.assertEqual(v_rest.level, 0)
                    self.assertEqual(v_rest.reason, "resting")
                    # 超过 10 分钟后恢复提醒
                    self.assertGreater(j.evaluate(ent_block, t_rest + 610).level, 0)
                    # 主动结束小休立即恢复
                    j.start_rest(10, now=t_rest + 700)
                    j.end_rest()
                    self.assertEqual(j.rest_remaining(t_rest + 710), 0)
                    self.assertGreater(j.evaluate(ent_block, t_rest + 710).level, 0)
                finally:
                    store.close()

    def test_intervener_check_and_praise(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = copy.deepcopy(config.DEFAULTS)
            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "intervene.db")
                try:
                    events = []
                    j = Judge(cfg, store)
                    iv = Intervener(cfg, store, j, notifier=lambda lvl, txt: events.append((lvl, txt)))
                    now = _ts(15, 10)
                    store.set_goal("做项目", ts=_ts(15, 0), kind="work")

                    res = iv.check(
                        {
                            "id": 9,
                            "start_ts": _ts(15, 5),
                            "end_ts": now,
                            "category": "entertainment",
                            "activity": "玩游戏",
                            "proc": "game.exe",
                            "confidence": 0.95,
                        },
                        now=now,
                    )
                    self.assertIsNotNone(res)
                    self.assertEqual(res["level"], 1)
                    self.assertEqual(len(events), 1)
                    self.assertEqual(len(store.interventions(day_of(now))), 1)

                    # praise: <25 分钟不夸
                    self.assertIsNone(iv.praise({"start_ts": _ts(15, 15), "end_ts": _ts(15, 30)}, now=_ts(15, 30)))

                    # ≥25 分钟夸一次，同一段不重复夸，每日最多 PRAISE_DAILY_CAP 次
                    deep = {"start_ts": _ts(16, 0), "end_ts": _ts(16, 30)}
                    self.assertIsNotNone(iv.praise(deep, now=_ts(16, 30)))
                    self.assertIsNone(iv.praise(deep, now=_ts(16, 31)))

                    for idx in range(PRAISE_DAILY_CAP):
                        blk = {"start_ts": _ts(17, 0) + idx * 3600, "end_ts": _ts(17, 30) + idx * 3600}
                        iv.praise(blk, now=blk["end_ts"])
                    day = datetime.fromtimestamp(_ts(16, 30)).strftime("%Y-%m-%d")
                    self.assertEqual(store.kv_get(f"praise:{day}"), PRAISE_DAILY_CAP)
                finally:
                    store.close()

    def test_app_maybe_judge_fast_track_with_vlm_enabled(self):
        from focuspet.analyze.rules import RuleSet
        from focuspet.main import App

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rules_p = t / "rules.yaml"
            rules_p.write_text(
                """
version: 1
rules:
  - id: r_game
    when: {proc: [Game.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
""",
                encoding="utf-8",
            )
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"

            with (
                patch.object(config, "DB_PATH", t / "app.db"),
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "RULES_PATH", rules_p),
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
            ):
                app = App(cfg, ui=True)
                events = []

                class _FakeBridge:
                    def push(self, lvl, txt):
                        events.append((lvl, txt))

                app.bridge = _FakeBridge()
                try:
                    self.assertEqual(app.scheduler.batch_sec, 900)
                    t_start = _ts(18, 0)
                    app.store.set_goal("写文档", ts=t_start - 60, kind="work")

                    # block 表为空，只插入 4 分钟娱乐采样
                    for s in range(0, 245, 5):
                        app.store.insert_sample(t_start + s, "Game.exe", "Game", None, None)

                    app._maybe_judge(now=t_start + 240)
                    self.assertEqual(len(events), 1)
                    self.assertEqual(events[0][0], 1)

                    # 继续娱乐 2 分钟，应从 L1 升到 L2
                    for s in range(245, 365, 5):
                        app.store.insert_sample(t_start + s, "Game.exe", "Game", None, None)
                    app._maybe_judge(now=t_start + 365)
                    self.assertEqual(len(events), 2)
                    self.assertEqual(events[1][0], 2)
                finally:
                    app.store.close()

    def test_user_rule_exempt_gate_and_vlm_skip(self):
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.analyze.scheduler import Scheduler

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            def_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            def_p.write_text(
                """
version: 1
volatile:
  - Gemini.exe
rules:
  - id: r_gemini
    when: {proc: [Gemini.exe]}
    then: {category: entertainment, weight: 0.8, activity: 玩AI}
""",
                encoding="utf-8",
            )
            rs = RuleSet(def_p, user_path=usr_p)
            rs.upsert_user_rule("Gemini.exe", "entertainment", keyword="测试豁免", exempt=True)

            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            cfg["analyze"]["trust_vlm_volatile"] = True

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "exempt.db")
                try:
                    t0 = _ts(19, 0)
                    store.set_goal("写项目代码", ts=t0 - 60, kind="work")
                    shot = t / "shots" / "a.jpg"
                    shot.parent.mkdir(parents=True, exist_ok=True)
                    shot.write_bytes(b"img")

                    samples = []
                    for s in range(0, 300, 5):
                        samples.append((t0 + s, "Gemini.exe", "测试豁免页面", "shots/a.jpg" if s == 10 else None, None, 0, 0, 1))
                    store.bulk_insert_samples(samples)

                    # 1) 快轨应继承个人规则的 exempt=True，Judge 放行不提醒
                    tail = Scheduler(cfg, store, rs).live_tail_block(now=t0 + 295)
                    self.assertIsNotNone(tail)
                    self.assertTrue(tail["exempt"])
                    v = Judge(cfg, store).evaluate(tail, now=t0 + 295)
                    self.assertEqual(v.level, 0)
                    self.assertEqual(v.reason, "exempt")

                    # 2) 即使进程在 volatile 列表，命中个人规则锁定段后不应发给 VLM 重判
                    sched = Scheduler(cfg, store, rs)
                    with patch.object(vlm, "analyze", side_effect=AssertionError("不应该对个人规则锁定段调用 VLM")):
                        ok = sched.process_window(t0, t0 + 900)
                        self.assertTrue(ok)
                    rows = store.analyses(day_of(t0))
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["source"], "user_rules")
                finally:
                    store.close()

    def test_l2_daily_cap_and_structured_today_exempt(self):
        from focuspet.main import App

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rules_p = t / "rules.yaml"
            rules_p.write_text(
                """
version: 1
volatile:
  - msedge.exe
rules:
  - id: r_vid
    when: {proc: [msedge.exe], title_contains: [视频]}
    then: {category: entertainment, weight: 0.9, activity: 看视频}
  - id: r_game
    when: {proc: [SoloGame.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
""",
                encoding="utf-8",
            )
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["judge"]["l2_daily_cap"] = 1
            with (
                patch.object(config, "DB_PATH", t / "cap.db"),
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "RULES_PATH", rules_p),
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
            ):
                app = App(cfg, ui=False)
                try:
                    now = _ts(16, 10)
                    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
                    app.store.set_goal("写文档", ts=_ts(16, 0), kind="work")

                    blk_course = {
                        "id": 1, "start_ts": _ts(16, 5), "end_ts": now,
                        "category": "entertainment", "activity": "看视频",
                        "proc": "msedge.exe", "title": "公开课教程 - 视频", "confidence": 0.9,
                    }
                    blk_fun = dict(blk_course, title="搞笑短视频 - 视频")

                    # 1) 浏览器/volatile 按「进程+标题关键词」精细豁免：只放行公开课，不放行短视频
                    app.intervener.last_alert_target = {
                        "proc": "msedge.exe", "title": "公开课教程 - 视频", "ts": now - 10
                    }
                    target = app.resolve_exempt_target(now)
                    self.assertIsNotNone(target)
                    self.assertEqual(target[0], "msedge.exe")
                    self.assertEqual(target[1], "公开课教程")

                    entry = app.exempt_current_today(now)
                    self.assertIsNotNone(entry)
                    self.assertEqual(app.judge.evaluate(blk_course, now).reason, "exempt")
                    self.assertEqual(app.judge.evaluate(blk_fun, now).level, 1)

                    # 清除今日豁免后立刻恢复提醒
                    self.assertEqual(app.clear_today_exempt(now), 1)
                    self.assertEqual(app.judge.evaluate(blk_course, now).level, 1)

                    # 2) 独立软件豁免整进程（无关键词）；多用途浏览器无标题时不升级为整款免提醒
                    app.intervener.last_alert_target = {
                        "proc": "msedge.exe", "title": "", "ts": now - 5
                    }
                    self.assertIsNone(app.resolve_exempt_target(now))

                    app.intervener.last_alert_target = {
                        "proc": "SoloGame.exe", "title": "关卡 1", "ts": now - 5
                    }
                    t_game = app.resolve_exempt_target(now)
                    self.assertEqual(t_game[0], "SoloGame.exe")
                    self.assertEqual(t_game[1], "")

                    # 3) l2_daily_cap 达到上限后，同段离题不再从 L1 升 L2（且 entertainment/aimless 共享上限不翻倍）
                    app.store.kv_set(
                        "cooldown:consuming",
                        {"day": today, "first_ts": now - 130, "last": now - 130, "last_level": 1, "l2_today": 1},
                    )
                    self.assertEqual(app.judge.evaluate(blk_fun, now).level, 0)
                    blk_aimless = dict(blk_fun, category="aimless")
                    self.assertEqual(app.judge.evaluate(blk_aimless, now).level, 0)

                    # 4) 冷却期 10 分钟内（例如 6 分钟 = 360s）不得被旧 300s 分支提前重置为 L1
                    app.store.kv_set(
                        "cooldown:consuming",
                        {"day": today, "first_ts": now - 500, "last": now - 360, "last_level": 3, "l3_today": 1},
                    )
                    self.assertEqual(app.judge.evaluate(blk_fun, now).level, 0)
                    self.assertEqual(app.judge.evaluate(blk_aimless, now).level, 0)

                    # 5) 进程名精确匹配：豁免 chat.exe 不得误伤 wechat.exe
                    app.judge.add_today_exempt("chat.exe", keyword="", now=now)
                    blk_wx = dict(blk_fun, proc="wechat.exe")
                    self.assertEqual(app.judge.evaluate(blk_wx, now + 700).level, 1)

                    # 6) P1-3：切回工作后 5 分钟内再开游戏（新离题段），冷却期内静音绝不跳升 L2/L3
                    t_ep1 = _ts(17, 10)
                    blk_ep1 = dict(blk_fun, start_ts=_ts(17, 5), end_ts=t_ep1, proc="SoloGame.exe")
                    app.store.kv_set("cooldown:consuming", {})
                    v_l1 = app.judge.evaluate(blk_ep1, t_ep1)
                    self.assertEqual(v_l1.level, 1)
                    app.judge.note_alert(v_l1, t_ep1)
                    # 中途去写代码 4 分钟，17:14 新开一段娱乐到 17:18（仍在 10 分钟冷却内，但 start_ts > last）
                    blk_ep2 = dict(blk_fun, start_ts=t_ep1 + 240, end_ts=t_ep1 + 480, proc="SoloGame.exe")
                    self.assertEqual(app.judge.evaluate(blk_ep2, t_ep1 + 480).level, 0)

                    # 7) P1-4：18:00-18:10 在看视频，18:10 刚声明目标；18:11 有效离题仅 1 分钟不误报，18:14 才报 L1
                    t_g = _ts(18, 10)
                    app.store.set_goal("开始新任务", ts=t_g, kind="work")
                    app.store.kv_set("cooldown:consuming", {})
                    blk_mid = dict(blk_fun, start_ts=_ts(18, 0), end_ts=t_g + 60, proc="SoloGame.exe")
                    self.assertEqual(app.judge.evaluate(blk_mid, t_g + 60).level, 0)
                    blk_mid2 = dict(blk_fun, start_ts=_ts(18, 0), end_ts=t_g + 240, proc="SoloGame.exe")
                    self.assertEqual(app.judge.evaluate(blk_mid2, t_g + 240).level, 1)
                finally:
                    app.store.close()

    def test_fast_track_return_to_work_no_false_alert_and_cloud_privacy_isolation(self):
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.analyze.scheduler import Scheduler

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            def_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            def_p.write_text(
                """
version: 1
rules:
  - id: r_game
    when: {proc: [Game.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
  - id: r_code
    when: {proc: [Code.exe]}
    then: {category: deep_work, weight: 0.95, activity: 写代码}
""",
                encoding="utf-8",
            )
            rs = RuleSet(def_p, user_path=usr_p)
            rs.upsert_user_rule("SecretTool.exe", "deep_work", keyword="")
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "iso.db")
                try:
                    t0 = _ts(14, 0)
                    store.set_goal("写文档", ts=t0 - 60, kind="work")

                    # 1) 玩 6 分钟游戏后切回写代码仅 20 秒：快轨绝不能把刚切回的工作吞进游戏段误报
                    samples = [(t0 + s, "Game.exe", "Game", None, None, 0, 0, 1) for s in range(0, 360, 5)]
                    samples += [(t0 + 360 + s, "Code.exe", "main.py", None, None, 0, 0, 1) for s in range(0, 25, 5)]
                    store.bulk_insert_samples(samples)
                    sched = Scheduler(cfg, store, rs)
                    self.assertIsNone(sched.live_tail_block(now=t0 + 385))

                    # 2) P0-3：个人规则段、手工纠错段、敏感窗口均不得发送给 match_goal / review_low_confidence
                    day = day_of(t0)
                    store.insert_analysis("b1", [
                        {"start_ts": t0, "end_ts": t0 + 300, "category": "deep_work",
                         "activity": "（个人习惯）", "on_task": 1, "confidence": 1.0,
                         "evidence": "个人规则", "source": "user_rules"},
                        {"start_ts": t0 + 300, "end_ts": t0 + 600, "category": "unknown",
                         "activity": "敏感窗口（不记录细节）", "on_task": None, "confidence": 1.0,
                         "evidence": "敏感", "source": "sensitive"},
                    ])
                    store.replace_blocks(day, [
                        {"start_ts": t0, "end_ts": t0 + 300, "category": "deep_work",
                         "activity": "（个人习惯）", "on_task": 1, "confidence": 0.4},
                        {"start_ts": t0 + 300, "end_ts": t0 + 600, "category": "unknown",
                         "activity": "敏感窗口（不记录细节）", "on_task": None, "confidence": 1.0},
                    ])
                    with (
                        patch.object(vlm, "analyze", side_effect=AssertionError("受保护段不应调用 vlm.analyze")),
                        patch.object(vlm, "match_goal", side_effect=AssertionError("受保护/敏感段不应调用 match_goal")),
                    ):
                        self.assertEqual(sched.review_low_confidence(day), 0)
                        self.assertEqual(sched.match_goal(day), 0)

                    # 3) _fill_holes 降级保护分支不丢失 [cursor, ms) 前半段
                    segs_in = [{"start_ts": 1000, "end_ts": 1900, "category": "deep_work",
                                "activity": "写代码", "confidence": 0.8, "_target": True}]
                    vlm_out = [{"start_ts": 1300, "end_ts": 1600, "category": "life",
                                "activity": "整理笔记", "confidence": 0.8}]
                    filled = Scheduler._fill_holes(segs_in, vlm_out, trust_vlm_volatile=False)
                    self.assertEqual([(x["start_ts"], x["end_ts"]) for x in filled],
                                     [(1000, 1300), (1300, 1600), (1600, 1900)])

                    # 4) 快轨应尊重当前片段的 manual 人工纠错，不再继续提醒
                    t_m = _ts(16, 0)
                    store.bulk_insert_samples(
                        [(t_m + s, "Game.exe", "Game", None, None, 0, 0, 1) for s in range(0, 240, 5)]
                    )
                    store.insert_analysis("man1", [{
                        "start_ts": t_m, "end_ts": t_m + 240, "category": "deep_work",
                        "activity": "人工修正：深度工作", "on_task": 1, "confidence": 1.0,
                        "evidence": "人工", "source": "manual",
                    }])
                    self.assertIsNone(sched.live_tail_block(now=t_m + 240))

                    # 5) 连续消耗超过 30 分钟（> lookback_sec=1800），动态回溯还原真实 start_ts，不误判新段
                    t_long = _ts(17, 0)
                    store.bulk_insert_samples(
                        [(t_long + s, "Game.exe", "LongGame", None, None, 0, 0, 1) for s in range(0, 2400, 10)]
                    )
                    tail_long = sched.live_tail_block(now=t_long + 2400, lookback_sec=1800)
                    self.assertIsNotNone(tail_long)
                    self.assertEqual(int(tail_long["start_ts"]), t_long)
                    judge = Judge(cfg, store)
                    # 在第 35 分钟触发 L1，第 37.5 分钟（仍 >30 分钟滑窗）应准确升至 L2 而非误判新段静音
                    v1 = judge.evaluate(tail_long, now=t_long + 2100)
                    self.assertEqual(v1.level, 1)
                    judge.note_alert(v1, now=t_long + 2100)
                    v2 = judge.evaluate(tail_long, now=t_long + 2250)
                    self.assertEqual(v2.level, 2)
                    judge.note_alert(v2, now=t_long + 2250)
                    v3 = judge.evaluate(tail_long, now=t_long + 2400)
                    self.assertEqual(v3.level, 3)
                finally:
                    store.close()

    def test_consuming_switch_entertainment_aimless_accumulates_without_reset(self):
        from focuspet.analyze.rules import RuleSet
        from focuspet.analyze.scheduler import Scheduler

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            def_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            def_p.write_text(
                """
version: 1
rules:
  - id: r_game
    when: {proc: [Game.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
  - id: r_feed
    when: {proc: [Feed.exe]}
    then: {category: aimless, weight: 0.9, activity: 刷信息流}
""",
                encoding="utf-8",
            )
            rs = RuleSet(def_p, user_path=usr_p)
            cfg = copy.deepcopy(config.DEFAULTS)
            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "sw.db")
                try:
                    t0 = _ts(15, 0)
                    store.set_goal("写设计文档", ts=t0 - 60, kind="work")
                    # 2 分钟 entertainment + 紧接着 2 分钟 aimless（总计 4 分钟 >= 3 分钟阈值）
                    samples = [(t0 + s, "Game.exe", "Game", None, None, 0, 0, 1) for s in range(0, 120, 5)]
                    samples += [(t0 + 120 + s, "Feed.exe", "Feed", None, None, 0, 0, 1) for s in range(0, 125, 5)]
                    store.bulk_insert_samples(samples)
                    sched = Scheduler(cfg, store, rs)
                    judge = Judge(cfg, store)

                    tail = sched.live_tail_block(now=t0 + 245)
                    self.assertIsNotNone(tail)
                    self.assertEqual(int(tail["start_ts"]), t0)
                    self.assertEqual(tail["category"], "aimless")
                    v1 = judge.evaluate(tail, now=t0 + 245)
                    self.assertEqual(v1.level, 1)
                    judge.note_alert(v1, now=t0 + 245)

                    # 再切回 entertainment 2 分钟，应累计并升级到 L2（不因切换类别归零）
                    store.bulk_insert_samples(
                        [(t0 + 250 + s, "Game.exe", "Game", None, None, 0, 0, 1) for s in range(0, 130, 5)]
                    )
                    tail2 = sched.live_tail_block(now=t0 + 380)
                    self.assertIsNotNone(tail2)
                    self.assertEqual(int(tail2["start_ts"]), t0)
                    v2 = judge.evaluate(tail2, now=t0 + 380)
                    self.assertEqual(v2.level, 2)
                finally:
                    store.close()


if __name__ == "__main__":
    unittest.main()
