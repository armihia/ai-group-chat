import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from room.app import make_app
from room import alerts
from room.dialogue import Hub
from room.free_rules import parse_position, ReviewCycle
from room.store import Store, Settings, FreeRules, Choice, Watch


class Speakers:
    def __init__(self):
        self.answers = []
        self.calls = []

    def __call__(self, name, notify, write):
        owner = self

        class Driver:
            async def run(self, cwd, prompt, model, effort):
                owner.calls.append((name, prompt, model, effort))
                notify("text", "一条具体的意见。")
                return owner.answers.pop(0) if owner.answers else "直接回答追问。"

        return Driver()


def setup(tmp_path, limit=4):
    hub = Hub(Store(tmp_path), Speakers())
    rid = hub.store.rooms()[0]["id"]
    cfg = Settings(
        limit=limit,
        agy=Choice(model="gemini-medium", effort="medium"),
        claude=Choice(model="claude-test"),
        free_order=["codex"],
        free_rules=FreeRules(mode="review", guidance="每次修订都举例"),
        watch=Watch(members=["claude"], interval=2),
    )
    hub.providers["agy"] = {
        "models": [
            {
                "id": "gemini",
                "efforts": ["high", "medium"],
                "variants": {"high": "gemini-high", "medium": "gemini-medium"},
            }
        ]
    }
    hub.store.update(rid, "试验", cfg)
    return hub, rid, cfg


def test_consensus_must_be_explicit_and_role_specific():
    flow = ReviewCycle(FreeRules(mode="review"))
    assert flow.advance("同意方案")["next"] == "advise"
    assert flow.advance("同意方案")["next"] == "lead"
    assert flow.advance("提交方案")["next"] == "assess"
    assert flow.advance("建议修改")["next"] == "lead"
    assert flow.advance("提交方案")["next"] == "assess"
    flow.interrupted = True
    assert flow.advance("同意方案")["next"] == "lead"
    for answer in (
        "已经同意",
        "只是引用\n> [同意方案]",
        "示例\n```\n[同意方案]",
        "[同意方案]",
        "我不认同。\n[建议修改]\n[同意方案]",
    ):
        assert parse_position(answer)[1] == ""
    assert parse_position("清晰可行。\n[同意方案]") == ("清晰可行。", "同意方案")
    with pytest.raises(ValidationError):
        FreeRules(mode="review", lead={"member": "codex"})


@pytest.mark.asyncio
async def test_three_roles_return_continue_and_approve(tmp_path):
    h, rid, cfg = setup(tmp_path)
    h.factory.answers = [
        "方案甲\n[提交方案]",
        "接受甲\n[同意方案]",
        "缺反例\n[打回修改]",
        "已补反例的方案乙\n[提交方案]",
    ]
    h.start(rid, "chat")
    await h.discussions[rid].task
    calls = h.factory.calls
    assert [c[0] for c in calls] == ["agy", "codex", "claude", "agy"]
    assert "充分展开" in calls[0][1] and "200 到 450 字" in calls[1][1]
    assert "120 字" not in calls[1][1] and "实质问题" in calls[1][1]
    assert calls[0][2:] == ("gemini-high", "high") and "每次修订都举例" in calls[0][1]
    assert "认可同一版方案" in calls[2][1] and "缺反例" in calls[3][1] and "逐项回应打回意见" in calls[3][1]
    assert h.store.room(rid)["settings"]["agy"]["model"] == "gemini-medium"
    messages = h.store.messages(rid)
    assert "双方同意 · @Claude" in messages[1]["step"]["label"]
    assert "打回" in messages[2]["step"]["label"]
    assert not any("[提交方案]" in m["body"] for m in messages)
    last = h.continuation(rid)["id"]
    await h.close()
    h = Hub(Store(tmp_path), Speakers())
    h.factory.answers = ["同意乙\n[同意方案]", "复核了修改，已经解决。\n[复核通过]"]
    h.start(rid, "chat", resume_from=last)
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "claude"]
    assert h.continuation(rid) is None
    assert "复核通过" in h.store.messages(rid)[-1]["step"]["label"]
    await h.close()


@pytest.mark.asyncio
async def test_cannot_bypass_review_or_spend_disabled_quota(tmp_path):
    h, rid, cfg = setup(tmp_path, 2)
    h.factory.answers = ["还需要论证。\n@Claude 你怎么看？\n[继续讨论]", "我可以接受。\n[同意方案]"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["agy", "codex"]
    assert h.continuation(rid)["step"]["next"] == "lead"
    h.factory.answers = ["修订完成\n[提交方案]", "可以提交\n[同意方案]"]
    h.start(rid, "chat", resume_from=h.continuation(rid)["id"])
    await h.discussions[rid].task
    last = h.continuation(rid)
    assert last["step"]["next"] == "review"
    await h.toggle(rid, "claude", False)
    h.start(rid, "chat", resume_from=last["id"])
    await h.discussions[rid].task
    assert len(h.factory.calls) == 4 and "已跳过" in h.store.messages(rid)[-1]["body"]
    await h.toggle(rid, "claude", True)
    cfg.free_rules.on_return = "pause"
    h.store.update(rid, "试验", cfg)
    h.factory.answers = ["修改术语\n[打回修改]"]
    h.start(rid, "chat", resume_from=last["id"])
    await h.discussions[rid].task
    assert h.factory.calls[-1][0] == "claude" and h.continuation(rid)["step"]["next"] == "revise"
    await h.close()


@pytest.mark.asyncio
async def test_repeated_revisions_pause_and_notify_before_limit(tmp_path):
    hub, rid, cfg = setup(tmp_path, 8)
    hub.factory.answers = [
        "初稿\n[提交方案]",
        "缺少假设\n[建议修改]",
        "补了假设\n[提交方案]",
        "还欠证据\n[建议修改]",
    ]
    hub.start(rid, "chat")
    await hub.discussions[rid].task
    assert [n for n, *_ in hub.factory.calls] == ["agy", "codex", "agy", "codex"]
    assert "这一轮会暂停" in hub.factory.calls[-1][1]
    last = hub.continuation(rid)
    assert last["step"]["ending"] == "revisions" and last["step"]["next"] == "lead"
    notices = [a for a in alerts.since(hub.store.db, 0)["events"] if a["popup"]]
    assert len(notices) == 1 and notices[0]["title"] == "仍有分歧，讨论已暂停"
    hub.factory.answers = [
        "只补当前缺口\n[提交方案]",
        "可选实验不影响核心结论\n[同意方案]",
        "可以定稿\n[复核通过]",
    ]
    hub.start(rid, "chat", resume_from=last["id"])
    await hub.discussions[rid].task
    assert [n for n, *_ in hub.factory.calls[-3:]] == ["agy", "codex", "claude"]
    assert alerts.since(hub.store.db, 0)["events"][-1]["title"] == "复核通过，讨论已结束"
    await hub.close()


@pytest.mark.asyncio
async def test_review_can_settle_without_pretending_approval(tmp_path):
    h, rid, _ = setup(tmp_path, 8)
    h.factory.answers = ["有待验证\n[提交方案]", "只剩实际测量，先记录待验证项。\n[收束]"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert len(h.factory.calls) == 2
    last = h.continuation(rid)
    assert last["step"]["ending"] == "settled" and "通过" not in last["step"]["label"]
    assert last["step"]["pause"] and "[收束]" not in last["body"]
    notices = [e for e in alerts.since(h.store.db, 0)["events"] if e["popup"]]
    assert [m["title"] for m in notices] == ["本轮讨论已收束"]
    await h.close()


def test_custom_advisor_and_revision_preferences():
    cfg = FreeRules(mode="review", return_limit=0)
    cfg.advisor.depth = "short"
    flow = ReviewCycle(cfg)
    for _ in range(3):
        flow.advance("提交方案")
        assert "120 字" in flow.prompt("detailed")
        assert not flow.advance("建议修改")["pause"]
    flow.advance("提交方案")
    flow.interrupted = True
    assert not flow.advance("收束")["pause"]
    assert flow.returns == 0


def test_summary_and_direct_reply_do_not_start_a_cycle(tmp_path):
    h, rid, cfg = setup(tmp_path)
    cfg.summary_member = "agy"
    cfg.summary_model = "gemini"
    h.store.update(rid, "试验", cfg)
    base = "/api/rooms/" + rid
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:

        def idle():
            for _ in range(120):
                state = client.get("/api/state").json()
                if not state["jobs"]:
                    return state
                time.sleep(0.02)
            raise AssertionError("等待发言结束超时")

        assert client.post(base + "/explain").status_code == 400
        h.store.append(rid, "user", "这是前一轮讨论")
        h.store.append(rid, "codex", "更早的无关话题")
        h.store.append(rid, "user", "这是要总结的问题")
        mid = h.store.append(rid, "codex", "最新的两个结论")
        h.store.discussion_finished(rid, mid, True)
        h.factory.answers = ["用白话解释如下。", "@Claude 这点你怎么看？"]
        assert client.post(base + "/explain").is_success
        state = idle()
        assert state["continueFrom"] == mid and state["messages"][-1]["kind"] == "explanation"
        ((name, prompt, model, effort),) = h.factory.calls
        assert name == "agy" and (model, effort) == ("gemini-medium", "medium")
        assert "最新的两个结论" in prompt and "更早的无关话题" not in prompt
        assert "【通俗总结】" in prompt and "每次修订都举例" not in prompt
        assert client.post(
            base + "/talk", json={"text": "@全体成员 @Claude 只是引用", "reply_to": mid}
        ).is_success
        state = idle()
        assert [c[0] for c in h.factory.calls] == ["agy", "codex"]
        assert "单独追问" in h.factory.calls[-1][1] and "每次修订都举例" not in h.factory.calls[-1][1]
        assert not state["continueFrom"]
        client.post(base + "/members/agy", json={"enabled": False})
        assert client.post(base + "/explain").status_code == 400
        assert len(h.factory.calls) == 2


@pytest.mark.asyncio
async def test_reply_during_role_discussion_only_calls_original_author(tmp_path):
    h, rid, cfg = setup(tmp_path)
    started = asyncio.Event()
    called = []

    def factory(name, notify, write):
        class Live:
            async def run(self, cwd, prompt, model, effort):
                called.append(name)
                if name == "agy":
                    started.set()
                    await asyncio.Event().wait()
                assert "单独追问" in prompt and "最初的建议" in prompt
                return "我单独回答。"

        return Live()

    h.factory = factory
    original = h.add(rid, "codex", "最初的建议")
    h.start(rid, "chat")
    job = h.discussions[rid]
    await asyncio.wait_for(started.wait(), 3)
    assert not job.observer.allowed()
    await job.insert(
        "我问的是这一条。",
        False,
        False,
        guide=True,
        reply_to=h.store.reply_to(rid, original),
        targets=["codex", "claude"],
    )
    await asyncio.wait_for(job.task, 4)
    assert called == ["agy", "codex"] and not h.continuation(rid)
    assert h.store.messages(rid)[-1]["body"] == "我单独回答。"
    await h.close()


@pytest.mark.asyncio
async def test_room_guidance_stays_in_free_discussion(tmp_path):
    h, rid, cfg = setup(tmp_path)
    cfg.free_rules.mode = "regular"
    h.store.update(rid, "常规", cfg)
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert "每次修订都举例" in h.factory.calls[-1][1]
    assert "你现在负责" not in h.factory.calls[-1][1]
    h.start(rid, "chat", targets=["codex"])
    await h.discussions[rid].task
    assert "每次修订都举例" not in h.factory.calls[-1][1]
    other = h.store.create("其他群")
    assert not h.store.room(other)["settings"]["free_rules"]["guidance"]
    await h.close()


@pytest.mark.asyncio
async def test_custom_roles_repeat_resume_and_isolate_personal_styles(tmp_path):
    h, rid, cfg = setup(tmp_path, 2)
    h.charter.set_styles({"shared": "有依据再改口", "codex": "个人默认关注工程可行性"})
    cfg.free_rules = FreeRules(
        mode="custom",
        steps=[
            {"member": "codex", "title": "构思", "guidance": "设想两种世界观", "depth": "detailed"},
            {"member": "agy", "title": "反例", "guidance": "推翻其中一种", "effort": "high"},
            {"member": "codex", "title": "取舍", "guidance": "作出选择", "depth": "short"},
        ],
    )
    h.store.update(rid, "试验", cfg)
    h.factory.answers = ["两种选择\n[提交方案]", "试举一例\n[收束]", "选择乙\n[复核通过]"]
    h.start(rid, "chat")
    job = h.discussions[rid]
    job.observer.speaker = "codex"
    assert not job.observer.allowed()
    await job.task
    calls = h.factory.calls
    assert [c[0] for c in calls] == ["codex", "agy"]
    assert "有依据再改口" in calls[0][1] and "个人默认关注工程可行性" not in calls[0][1]
    assert "设想两种世界观" in calls[0][1] and "充分展开" in calls[0][1]
    assert "推翻其中一种" in calls[1][1] and calls[1][2:] == ("gemini-high", "high")
    last = h.continuation(rid)
    assert last["step"]["next"] == "step:2"
    h.start(rid, "chat", resume_from=last["id"])
    await h.discussions[rid].task
    assert len(calls) == 3 and calls[-1][0] == "codex"
    assert "作出选择" in calls[-1][1] and "120 字" in calls[-1][1]
    done = h.continuation(rid)
    assert done["step"]["label"] == "3/3 · 取舍"
    assert done["step"]["ending"] == "settled" and done["step"]["next"] == "step:0"
    cfg.disabled = ["agy"]
    cfg.free_rules.member_styles = True
    h.store.update(rid, "试验", cfg)
    h.start(rid, "chat", resume_from=done["id"])
    await h.discussions[rid].task
    assert [c[0] for c in calls[3:]] == ["codex", "codex"]
    assert "个人默认关注工程可行性" in calls[3][1] and "作出选择" in calls[4][1]
    assert "已跳过" in h.store.messages(rid)[-2]["body"]
    cfg.free_rules.steps.pop()
    cfg.limit = 1
    h.store.update(rid, "只剩第一位", cfg)
    h.start(rid, "chat")
    await h.discussions[rid].task
    h.start(rid, "chat", resume_from=h.continuation(rid)["id"])
    await h.discussions[rid].task
    assert [c[0] for c in calls[5:]] == ["codex", "codex"]
    await h.close()


@pytest.mark.asyncio
async def test_review_uses_reassigned_roles_and_retains_personal_style_for_direct_calls(tmp_path):
    h, rid, cfg = setup(tmp_path, 3)
    h.charter.set_styles({"shared": "独立判断", "codex": "原来的工程检查人"})
    rules = cfg.free_rules
    rules.lead.member, rules.advisor.member, rules.reviewer.member = "codex", "claude", "agy"
    cfg.watch.members = []
    h.store.update(rid, "换位", cfg)
    h.factory.answers = ["方案\n[提交方案]", "赞成\n[同意方案]", "经核验\n[复核通过]"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "claude", "agy"]
    first = h.factory.calls[0][1]
    assert "Codex 主提" in first and "原来的工程检查人" not in first and "独立判断" in first
    assert h.store.messages(rid)[-1]["step"]["ending"] == "approved"
    h.start(rid, "chat", targets=["codex"])
    await h.discussions[rid].task
    assert "原来的工程检查人" in h.factory.calls[-1][1]
    await h.close()
