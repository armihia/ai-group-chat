import asyncio
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright
from ui_helpers import open_settings
from pydantic import ValidationError

from room import alerts
from room.dialogue import Hub, Job
from room.goal_cycle import GoalCycle
from room.memory import Entry
from room.participation import quota_stop_reason, remaining_quota
from room.store import Choice, FreeRules, Settings, Store
from test_participation import Speakers

STEPS = [
    {"member": "codex", "title": "主提人"},
    {"member": "agy", "title": "建议人"},
    {"member": "codex", "title": "复核人"},
]
REPAIR = "依据：初版遗漏负例。\n修改要求：Codex 补上反例，Antigravity 逐步核对。\n[继续修改]"
DONE = "依据：反例已复算，三项条件全部满足。\n[目标达成]"


def configure(h, rid, **changes):
    rules = FreeRules(
        **{"mode": "custom", "steps": STEPS, "until_goal": True, "goal_text": "推导机制，解释反例", **changes}
    )
    cfg = Settings(limit=1, free_order=["codex", "agy"], free_rules=rules, claude=Choice(model="claude-test"))
    h.store.update(rid, "测试", cfg)
    return cfg


@pytest.fixture
def room(tmp_path, monkeypatch):
    real_sleep = asyncio.sleep

    async def fast_sleep(seconds):
        await real_sleep(0 if seconds == 1.6 else seconds)

    monkeypatch.setattr(asyncio, "sleep", fast_sleep)
    h = Hub(Store(tmp_path), Speakers())
    rid = h.store.rooms()[0]["id"]
    yield h, rid
    h.store.db.close()


async def chat(h, rid, **kw):
    h.start(rid, "chat", **kw)
    await asyncio.wait_for(h.discussions[rid].task, 5)


@pytest.mark.asyncio
async def test_until_goal_repeats_with_feedback_and_does_not_spend_claude(room):
    h, rid = room
    entry = h.memory.save(rid, Entry(kind="stage", title="导出因果链", body="给一个可反驳的预测"))
    configure(h, rid, goal_ids=[entry])
    h.providers["claude"] = {"denied": "额度用尽"}
    h.factory.answers = ["我的提议\n[目标达成]", "支持。[收束]", REPAIR, "已补反例", "复算完成", DONE]
    await chat(h, rid)
    assert [c[0] for c in h.factory.calls] == ["codex", "agy", "codex"] * 2
    assert "给一个可反驳的预测" in h.factory.calls[0][1]
    assert "你是本轮目标复核人" in h.factory.calls[2][1]
    assert "上次复核的公开反馈" in h.factory.calls[3][1]
    assert "Codex 补上反例" in h.factory.calls[4][1]
    messages = h.store.messages(rid)
    assert messages[-1]["step"]["ending"] == "goal_done" and not h.continuation(rid)
    assert messages[2]["step"]["next"] == "goal:0"
    assert "[继续修改]" not in messages[2]["body"] and "[目标达成]" not in messages[-1]["body"]
    assert [e["title"] for e in alerts.since(h.store.db, 0)["events"] if e["popup"]] == ["短期目标已达成"]


@pytest.mark.asyncio
async def test_participant_quota_before_and_after_a_turn_halts_all_then_resumes(room):
    h, rid = room
    configure(h, rid)
    h.providers["agy"] = {"limits": [{"left": 0, "window": "weekly"}]}
    await chat(h, rid)
    assert not h.factory.calls
    assert "Antigravity 每周额度已用尽" in h.store.messages(rid)[-1]["body"]
    h.providers["agy"] = {}

    async def fake_read(provider, base):
        await asyncio.sleep(0.015)
        return (
            {"limits": [{"group": "codex", "window": "5h", "left": 0}]}
            if provider == "codex"
            else {"limits": []}
        )

    h.balances.reader = fake_read
    h.factory.answers = ["第一版"]
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls] == ["codex"]
    assert "目标讨论已暂停" in h.store.messages(rid)[-1]["body"]
    assert "Codex 5 小时额度已用尽" in h.store.messages(rid)[-1]["body"]
    anchor = h.continuation(rid)
    assert anchor["step"]["next"] == "goal:1"
    h.balances.reader = None
    h.providers["codex"] = {}
    h.factory.answers = ["继续上轮复算", DONE]
    await chat(h, rid, resume_from=anchor["id"])
    assert [n for n, _ in h.factory.calls] == ["codex", "agy", "codex"]
    assert not h.continuation(rid)


@pytest.mark.asyncio
async def test_quota_error_does_not_skip_a_member_or_start_another_round(room):
    h, rid = room
    configure(h, rid, mode="regular", goal_reviewer="claude")
    h.factory.answers = ["有了初稿", RuntimeError("usage limit reached")]
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls] == ["codex", "agy"]
    assert h.continuation(rid)["step"]["next"] == "goal:1"
    assert "暂停" in h.store.messages(rid)[-1]["body"]


def test_goal_quota_values_and_windows():
    assert FreeRules().quota_stops == {}
    for value in [0, -0.1, 100.01, True, "25", float("nan")]:
        with pytest.raises(ValidationError):
            FreeRules(quota_stops={"codex": {"weekly": value}})
    with pytest.raises(ValidationError):
        FreeRules(quota_stops={"agy": {"daily": 5}})
    with pytest.raises(ValidationError):
        FreeRules(quota_stops={"other": {"5h": 5}})
    rows = [
        {"group": "extra", "window": "5h", "left": 2},
        {"group": "codex", "window": "5h", "left": 20},
        {"group": "codex", "window": "weekly", "left": 7.5},
    ]
    info = {"limits": rows}
    assert remaining_quota(info) == {"5h": 20, "weekly": 7.5}
    assert not quota_stop_reason(info, {"5h": 20})
    assert "每周额度剩余 7.5%，低于设定的 8%" in quota_stop_reason(info, {"5h": 20, "weekly": 8})
    assert not quota_stop_reason({**info, "stale": True}, {"weekly": 9})
    for value in [None, False, "1"]:
        assert not remaining_quota({"limits": [{"window": "5h", "left": value}]})
    for expired in [1, "2020-01-02T16:00:00Z", 1600000000000]:
        assert not remaining_quota({"limits": [{"window": "weekly", "left": 5, "reset": expired}]})


@pytest.mark.asyncio
async def test_quota_stop_before_first_speaker_is_resumable(room):
    h, rid = room
    configure(h, rid, quota_stops={"agy": {"5h": 20}, "claude": {"weekly": 40}})
    h.add(rid, "user", "继续探讨这个方案")
    h.providers["claude"] = {"limits": [{"window": "weekly", "left": 9}]}
    h.providers["agy"] = {"limits": [{"window": "5h", "left": 19.9}]}
    await chat(h, rid)
    paused = h.continuation(rid)
    assert not h.factory.calls and paused["kind"] == "availability"
    assert "Antigravity 5 小时额度剩余 19.9%，低于设定的 20%" in paused["body"]
    assert alerts.since(h.store.db, 0)["events"][-1]["title"] == "目标讨论已暂停"
    assert not h.reason(rid, "agy")
    await chat(h, rid, resume_from=paused["id"])
    assert not h.factory.calls and h.continuation(rid)
    h.providers["agy"]["limits"][0]["left"] = 20
    h.factory.answers = ["推导", "核对", DONE]
    await chat(h, rid, resume_from=h.continuation(rid)["id"])
    assert [c[0] for c in h.factory.calls] == ["codex", "agy", "codex"]
    assert not h.continuation(rid)


@pytest.mark.asyncio
async def test_quota_stop_waits_for_refresh_and_keeps_review_position(room):
    h, rid = room
    configure(h, rid, quota_stops={"agy": {"weekly": 25, "5h": 10}})

    async def read(provider, base):
        await asyncio.sleep(0.005)
        if provider == "codex":
            return {"limits": [{"group": "codex", "window": "5h", "left": 8}]}
        return {
            "limits": [
                {
                    "group": "Gemini Models",
                    "window": "weekly",
                    "left": 24 if len(h.factory.calls) >= 2 else 30,
                },
                {"group": "Gemini Models", "window": "5h", "left": 10},
                {"group": "Claude and GPT models", "window": "weekly", "left": 2},
            ]
        }

    h.balances.reader = read
    h.factory.answers = ["初稿", "建议", DONE]
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls] == ["codex", "agy"]
    assert "Antigravity 每周额度剩余 24%" in h.store.messages(rid)[-1]["body"]
    anchor = h.continuation(rid)
    assert anchor["step"]["next"] == "goal:2"
    await chat(h, rid, resume_from=anchor["id"])
    assert h.continuation(rid)["id"] == anchor["id"] and len(h.factory.calls) == 2
    configure(h, rid, quota_stops={"agy": {"weekly": 24}})
    await chat(h, rid, resume_from=anchor["id"])
    assert "你是本轮目标复核人" in h.factory.calls[-1][1]
    assert not h.continuation(rid)
    await h.balances.ready("codex")


@pytest.mark.asyncio
async def test_quota_stop_is_specific_to_goal_and_claude_channel(room):
    h, rid = room
    cfg = configure(h, rid, mode="review", quota_stops={"claude": {"weekly": 15}})
    h.providers["claude"] = {"limits": [{"window": "weekly", "left": 80}]}
    h.providers["cc"] = {"limits": [{"window": "weekly", "left": 10}]}
    cfg.claude_channel = "cc"
    h.store.update(rid, "切换渠道", cfg)
    await chat(h, rid)
    assert not h.factory.calls and "Claude 每周额度剩余 10%" in h.store.messages(rid)[-1]["body"]
    cfg.claude_channel = "agy"
    h.store.update(rid, "恢复渠道", cfg)
    h.factory.answers = ["方案\n[提交方案]", "支持\n[同意方案]", DONE]
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls] == ["agy", "codex", "claude"]
    h.providers["claude"]["limits"][0]["left"] = 4
    h.factory.answers = ["单独回答"]
    await chat(h, rid, targets=["claude"])
    assert h.store.messages(rid)[-1]["body"] == "单独回答"
    configure(h, rid, until_goal=False, quota_stops={"codex": {"5h": 90}})
    h.providers["codex"] = {"limits": [{"window": "5h", "left": 5}]}
    h.factory.answers = ["照常发言"]
    await chat(h, rid)
    assert h.store.messages(rid)[-1]["body"] == "照常发言"


@pytest.mark.asyncio
async def test_goal_pause_conditions_and_reviewer_endorsement(room):
    h, rid = room
    configure(h, rid, mode="regular", max_reviews=2)
    h.factory.answers = ["甲", REPAIR, "乙", REPAIR]
    await chat(h, rid)
    last = h.continuation(rid)
    assert last["step"]["ending"] == "goal_stalled"
    h.factory.answers = ["丙", REPAIR, "丁", REPAIR.replace("补上反例", "补充计算")]
    await chat(h, rid, resume_from=last["id"])
    assert h.continuation(rid)["step"]["ending"] == "goal_limit"
    h.factory.answers = ["新方案", "没有说明依据\n[目标达成]"]
    await chat(h, rid)
    last = h.continuation(rid)
    assert last["step"]["ending"] == "goal_unclear" and last["step"]["next"] == "goal:1"
    h.factory.answers = [DONE]
    await chat(h, rid, resume_from=last["id"])
    assert not h.continuation(rid)
    h.factory.answers = ["只能做实验\n[收束]", "需要实测数据\n[目标受阻]"]
    await chat(h, rid)
    assert h.continuation(rid)["step"]["ending"] == "goal_blocked"


@pytest.mark.asyncio
async def test_goal_review_needs_consensus_and_explicit_replies_stay_solo(room):
    h, rid = room
    configure(h, rid, mode="review")
    h.factory.answers = ["提议\n[提交方案]", "不同意\n[建议修改]", DONE]
    await chat(h, rid)
    assert h.continuation(rid)["step"]["ending"] == "goal_unclear"
    h.factory.answers = ["方案二\n[提交方案]", "赞成\n[同意方案]", DONE]
    await chat(h, rid)
    final = h.store.messages(rid)[-1]
    assert final["step"]["ending"] == "approved"
    assert final["step"]["members"] == ["agy", "codex", "claude"]
    h.factory.answers = ["只回答你"]
    await chat(h, rid, reply_to=h.store.reply_to(rid, final["id"]))
    assert len(h.factory.calls) == 7
    assert "【本轮短期目标与验收条件】" not in h.factory.calls[-1][1]


@pytest.mark.asyncio
async def test_fixed_limit_large_and_custom_repeat(room):
    h, rid = room
    cfg = configure(h, rid, mode="regular", until_goal=False)
    cfg.limit = 10**9
    h.store.update(rid, "大上限", cfg)
    assert len(Job(h, rid, "chat", "", 0, "").queue) <= 3
    cfg.limit = 17
    h.store.update(rid, "自定次数", cfg)
    h.factory.answers = ["再来"] * 17
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls] == ["codex", "agy"] * 8 + ["codex"]
    cfg = configure(h, rid, until_goal=False, repeat_steps=True)
    cfg.limit = 7
    h.store.update(rid, "循环", cfg)
    h.factory.answers = ["按步骤"] * 7
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls[17:]] == ["codex", "agy", "codex"] * 2 + ["codex"]
    assert h.continuation(rid)["step"]["next"] == "step:1"


def test_goal_validation_and_no_progress():
    with pytest.raises(ValidationError):
        FreeRules(until_goal=True)
    with pytest.raises(ValidationError):
        Settings(limit=0)
    with pytest.raises(ValidationError):
        FreeRules(max_reviews=0)
    cfg = Settings(free_rules=FreeRules(until_goal=True, goal_text="目标"))
    cycle = GoalCycle(cfg, ["codex", "agy"], [])
    cycle.advance("", "提议")
    assert not cycle.advance("无进展", "依据：缺材料\n修改要求：甲补例证")["pause"]
    cycle.advance("", "修订")
    assert cycle.advance("无进展", "依据：仍缺材料\n修改要求：乙补证据")["ending"] == "goal_stalled"


@pytest.mark.asyncio
async def test_goal_removed_pauses_before_call_and_guide_invalidates_old_verdict(room):
    h, rid = room
    target = h.memory.save(rid, Entry(kind="stage", title="本阶段", body="给出时间轴"))
    configure(h, rid, goal_ids=[target])
    h.memory.archive(rid, target)
    await chat(h, rid)
    assert not h.factory.calls and "已经修改或归档" in h.store.messages(rid)[-1]["body"]
    cfg = configure(h, rid, mode="regular")
    cycle = GoalCycle(cfg, ["codex", "agy"], [])
    cycle.advance("", "草案")
    cycle.interrupted = True
    fresh = cycle.advance("目标达成", "依据：旧目标已达成")
    assert not fresh["ending"] and fresh["next"] == "goal:0"
    cycle.advance("", "新提议")
    assert cycle.advance("目标达成", "依据：新目标达成", changed=True)["ending"] == "goal_paused"


@pytest.mark.asyncio
async def test_goal_reviewer_asks_user_and_override_is_explicit(room):
    h, rid = room
    configure(h, rid, goal_reviewer="claude")
    h.factory.answers = ["提议", "意见", "汇总", "@我 请选择是限定时间还是扩大范围？"]
    await chat(h, rid)
    assert [n for n, _ in h.factory.calls] == ["codex", "agy", "codex", "claude"]
    assert h.store.messages(rid)[-1]["state"] == "ask" and not h.continuation(rid)
    assert "你是本轮目标复核人" in h.factory.calls[3][1]


def test_quota_stop_controls_and_retry(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1370, "height": 942})
        page.set_default_timeout(11000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(local)
        open_settings(page, "schedule")
        expect(page.locator("#quotaStops")).to_have_count(0)
        page.locator("#endPolicy").select_option("goal")
        page.locator("#goalText").fill("核查两组实验的结果")
        page.locator("#quotaStops summary").click()
        codex = page.get_by_label("Codex 每周剩余低于")
        agy = page.get_by_label("Antigravity 5 小时剩余低于")
        expect(page.locator("#quotaStops")).to_contain_text("余 88%")
        expect(page.locator("#quotaStops")).to_contain_text("暂无读数")
        agy.fill("101")
        page.locator("[data-do=saveSchedule]").click()
        expect(agy).to_be_focused()
        agy.fill("25.5")
        codex.fill("80")
        if root := os.environ.get("HEYi_PREVIEW"):
            page.locator("#quotaStops").screenshot(path=str(Path(root) / "quota-stops.png"))
        page.set_viewport_size({"width": 375, "height": 760})
        assert page.locator("#modal").evaluate("m=>m.scrollWidth<=m.clientWidth+1")
        page.set_viewport_size({"width": 1370, "height": 942})
        page.locator("[data-do=saveSchedule]").click()
        expect(page.locator("#modal")).not_to_be_visible()
        page.reload()
        page.locator("#draft").fill("目标复核演示")
        page.locator("#send").click()
        expect(page.locator("#log")).to_contain_text("Codex 每周额度剩余 75%，低于设定的 80%")
        expect(page.locator("#log article.codex")).to_have_count(0)
        open_settings(page, "schedule")
        expect(codex).to_have_value("80")
        expect(agy).to_have_value("25.5")
        codex.fill("")
        page.locator("[data-do=saveSchedule]").click()
        page.locator("#log .notice [data-do=continueChat]").click()
        expect(page.locator("#log article.codex")).to_have_count(1)
        page.locator(".goal-progress").click()
        expect(page.locator("#modal")).to_contain_text("Antigravity 5 小时剩余低于 25.5%")
        page.keyboard.press("Escape")
        open_settings(page, "schedule")
        agy.fill("95")
        page.locator("[data-do=saveSchedule]").click()
        expect(page.locator("#log")).to_contain_text("Antigravity 5 小时额度剩余 88%，低于设定的 95%")
        expect(page.locator("#log [data-do=continueChat]")).to_have_count(1)
        assert not errors, errors
        browser.close()


def test_goal_controls_and_live_review(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1370, "height": 942})
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(local)
        expect(page.locator("#roomName")).to_be_visible()
        rid = page.evaluate("localStorage.getItem('lastRoom')")
        path = f"{local}/api/rooms/{rid}/memory"
        page.request.post(
            path,
            data={"kind": "stage", "title": "验证反例", "body": "完成机制推导，给出可核查的反例"},
            headers={"X-Heyi": "local"},
        )
        page.reload()
        open_settings(page, "schedule")
        page.locator("#limit").fill("31")
        page.locator("[data-do=saveSchedule]").click()
        expect(page.locator("#modal")).not_to_be_visible()
        page.reload()
        open_settings(page, "schedule")
        expect(page.locator("#limit")).to_have_value("31")
        page.locator("#freeMode [data-name=custom]").click()
        page.locator("#member-0").select_option("codex")
        page.locator("#member-1").select_option("agy")
        page.locator("#member-2").select_option("codex")
        page.locator("#endPolicy").select_option("goal")
        expect(page.locator(".stage-choice input")).to_be_checked()
        expect(page.locator("#goalReviewer option:checked")).to_contain_text("Codex")
        page.locator("#maxReviews").fill("4")
        page.locator("#goalText").fill("列出两个可以复算的情境")
        if root := os.environ.get("HEYi_PREVIEW"):
            page.screenshot(path=str(Path(root) / "goal.png"))
        page.set_viewport_size({"width": 375, "height": 745})
        assert page.locator("#modal").evaluate("m=>m.scrollWidth<=m.clientWidth+1")
        page.set_viewport_size({"width": 1370, "height": 942})
        page.locator("[data-do=saveSchedule]").click()
        expect(page.locator("#schedule")).to_have_text("按目标讨论")
        page.reload()
        page.locator("#draft").fill("目标复核演示")
        page.locator("#send").click()
        expect(page.locator(".goal-progress")).to_contain_text("Codex 复核")
        page.locator(".goal-progress").click()
        expect(page.locator("#modal")).to_contain_text("两个可以复算的情境")
        page.keyboard.press("Escape")
        expect(page.locator("#log .phase-label").last).to_contain_text("短期目标已达成", timeout=18000)
        expect(page.locator("#log article")).to_have_count(4)
        expect(page.locator("#log [data-do=continueChat]")).to_have_count(0)
        assert not errors, errors
        browser.close()
