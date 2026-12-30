import asyncio

import pytest
from room.cli import agy_limits
from room.dialogue import Hub
from room.participation import challenge, challenge_group, quota_reason
from room.store import Store, Settings, Choice, Watch


class Speakers:
    def __init__(self):
        self.calls = []
        self.answers = []
        self.wait = asyncio.Event()
        self.began = asyncio.Event()
        self.cancelled = False

    def __call__(self, name, notify, write):
        parent = self

        class Member:
            async def run(self, cwd, prompt, model, effort):
                parent.calls.append((name, prompt))
                ans = parent.answers.pop(0) if parent.answers else "没有补充。[收束]"
                if isinstance(ans, Exception):
                    raise ans
                if ans == "wait":
                    parent.began.set()
                    try:
                        await parent.wait.wait()
                    except asyncio.CancelledError:
                        parent.cancelled = True
                        raise
                return ans

        return Member()


@pytest.fixture
def chat(tmp_path):
    db = Store(tmp_path / "data")
    rid = db.rooms()[0]["id"]
    h = Hub(db, Speakers())
    db.update(rid, "测试", Settings(claude=Choice(model="claude-test")))
    yield h, rid
    db.db.close()


def settings(h, rid, **patch):
    cfg = Settings(**{**h.store.room(rid)["settings"], **patch})
    h.store.update(rid, "测试", cfg)


def test_explicit_challenge_and_quota():
    assert challenge_group("@Codex、@Claude 你们如何验证？", "agy") == (["codex", "claude"], "你们如何验证？")
    assert challenge("我对假设有异议。\n@Claude 你如何解释这组数据？", "codex") == (
        "claude",
        "你如何解释这组数据？",
    )
    assert challenge("[质询] @Gemini 请说明对照条件", "codex") == ("agy", "请说明对照条件")
    assert challenge("质询 @GPT：怎么验证？", "agy")[0] == "codex"
    for text in (
        "邮件 foo@Claude.test",
        "> @Claude 这是引用？",
        "我同意 @Claude 的结论。",
        "@Claude 谢谢",
        "@Codex 我？",
        "`@Claude 代码？`",
        "```\n@Claude 代码？\n```",
    ):
        assert challenge(text, "codex") is None
    assert not quota_reason({"limits": []})
    assert not quota_reason({"limits": [{"left": None}]})
    assert not quota_reason({"limits": [{"group": "other", "left": 0}, {"group": "codex", "left": 65}]})
    assert quota_reason({"limits": [{"window": "5h", "left": 0}]}) == "5 小时额度已用尽"
    assert not quota_reason(
        {
            "limits": agy_limits(
                '{"command":{"data":{"groups":[{"name":"Claude","buckets":[{"window":"5h","remaining_fraction":0.0001}]}]}}}'
            )
        }
    )


@pytest.mark.asyncio
async def test_challenge_wakes_nonregular_and_uses_next_slot(chat):
    h, rid = chat
    settings(h, rid, free_order=["codex", "agy"], limit=2)
    h.factory.answers = ["@Claude 你的依据是？", "我依据三份记录。"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "claude"]
    assert "Codex 正在质询你" in h.factory.calls[1][1]
    a, b = h.store.messages(rid)
    assert b["state"] == "reply" and b["related"] == a["id"]


@pytest.mark.asyncio
async def test_single_tail_reply_no_challenge_chain(chat):
    h, rid = chat
    settings(h, rid, limit=1)
    h.factory.answers = ["@Claude 这个结论有什么问题？", "@agy 你怎么看？"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "claude"]
    assert "最后一次答询" in h.factory.calls[1][1]
    assert h.continuation(rid)["id"] == h.store.messages(rid)[-1]["id"]


@pytest.mark.asyncio
async def test_continue_resets_limit_without_another_user_message(chat):
    h, rid = chat
    settings(h, rid, free_order=["codex", "agy"], limit=1)
    h.add(rid, "user", "讨论依据")
    h.factory.answers = ["目前证据不足。", "还需考虑样本量。", "已经有一致意见。[收束]"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    first = h.continuation(rid)["id"]
    h.start(rid, "chat", resume_from=first)
    job = h.discussions[rid]
    assert not h.continuation(rid)
    with pytest.raises(ValueError):
        h.start(rid, "chat", resume_from=first)
    await job.task
    assert job.count == 1
    assert [n for n, p in h.factory.calls] == ["codex", "agy"]
    assert "目前证据不足" in h.factory.calls[-1][1] and "点击了继续讨论" in h.factory.calls[-1][1]
    with pytest.raises(ValueError):
        h.start(rid, "chat", resume_from=first)
    second = h.continuation(rid)["id"]
    h.start(rid, "chat", resume_from=second)
    await h.discussions[rid].task
    assert h.continuation(rid)["body"] == "已经有一致意见。"
    assert [m["author"] for m in h.store.messages(rid)] == ["user", "codex", "agy", "codex"]


@pytest.mark.asyncio
async def test_natural_close_can_resume_without_mentions(chat):
    h, rid = chat
    settings(h, rid, free_order=["codex", "agy"], limit=4)
    h.add(rid, "user", "还有哪些证据缺口？")
    h.factory.answers = ["需要补充观察。", "可以先做个小实验。\n[收束]"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "agy"]
    last = h.continuation(rid)
    assert last["body"] == "可以先做个小实验。"
    h.start(rid, "chat", resume_from=last["id"])
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "agy", "codex", "agy"]
    assert h.continuation(rid)["id"] != last["id"]
    assert sum(m["author"] == "user" for m in h.store.messages(rid)) == 1


@pytest.mark.asyncio
async def test_continue_honors_mentions_closures_and_user_stops(chat):
    h, rid = chat
    settings(h, rid, free_order=["agy", "codex"], limit=2)
    h.factory.answers = ["@Codex @Claude 你们怎样核实？", "仍然存疑。[收束]", "我查到了。"]
    h.start(rid, "chat", targets=["agy"])
    await h.discussions[rid].task
    mid = h.continuation(rid)["id"]
    h.start(rid, "chat", resume_from=mid)
    await h.discussions[rid].task
    assert [n for n, p in h.factory.calls] == ["agy", "codex", "claude"]
    assert all("Antigravity 正在质询你" in p and "你们怎样核实" in p for _, p in h.factory.calls[1:])
    assert all(m["related"] == mid for m in h.store.messages(rid)[1:])
    h.factory.answers = ["@Claude @Codex 怎么复核？", "wait"]
    h.start(rid, "chat", targets=["agy"])
    await h.discussions[rid].task
    mid = h.continuation(rid)["id"]
    await h.toggle(rid, "claude", False)
    h.start(rid, "chat", resume_from=mid)
    job = h.discussions[rid]
    await asyncio.wait_for(h.factory.began.wait(), 3)
    assert h.factory.calls[-1][0] == "codex" and "已在本讨论室关闭" in h.factory.calls[-1][1]
    job.stop(False)
    h.factory.wait.set()
    await job.task
    assert not h.continuation(rid)


@pytest.mark.asyncio
async def test_continue_order_and_wait_for_user(chat):
    h, rid = chat
    settings(h, rid, rotation="ordered", order=["agy"])
    h.factory.answers = ["还需要核对。", "@我 请你选择一个方案？"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    mid = h.continuation(rid)["id"]
    settings(h, rid, rotation="manual")
    assert not h.continuation(rid)
    settings(h, rid, rotation="ordered", order=["claude", "agy"])
    h.start(rid, "chat", resume_from=mid)
    await h.discussions[rid].task
    assert [n for n, p in h.factory.calls] == ["agy", "claude"]
    assert not h.continuation(rid)


@pytest.mark.parametrize("disabled", [True, False])
@pytest.mark.asyncio
async def test_skips_and_shares_unavailable_challenge(chat, disabled):
    h, rid = chat
    if disabled:
        await h.toggle(rid, "claude", False)
        expected = "已在本讨论室关闭"
    else:
        h.providers["claude"] = {"limits": [{"window": "weekly", "left": 0}]}
        expected = "每周额度已用尽"
    settings(h, rid, limit=2)
    h.factory.answers = ["@Claude 为什么这个建议合理？", "知道了"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["codex", "agy"]
    assert expected in h.factory.calls[0][1]
    assert "质询了 Claude" in h.factory.calls[1][1]
    assert any(m["kind"] == "availability" and expected in m["body"] for m in h.store.messages(rid))
    h.start(rid, "chat", targets=["claude"])
    await h.discussions[rid].task
    assert len(h.factory.calls) == 2


@pytest.mark.asyncio
async def test_ordered_and_user_mentions_precede_agent(chat):
    h, rid = chat
    settings(h, rid, rotation="ordered", order=["agy", "codex", "agy"])
    h.factory.answers = ["@Claude 能说明一下吗？", "同意。[收束]", "完成"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["agy", "codex", "agy"]
    settings(h, rid, rotation="free")
    h.factory.answers = ["@Claude 为什么？"]
    h.start(rid, "chat", targets=["agy"])
    await h.discussions[rid].task
    assert len(h.factory.calls) == 4


@pytest.mark.asyncio
async def test_disable_while_speaking_and_reenable(chat):
    h, rid = chat
    settings(h, rid, rotation="ordered", order=["claude", "agy", "claude"])
    h.factory.answers = ["wait", "好。"]
    h.start(rid, "chat")
    job = h.discussions[rid]
    await asyncio.wait_for(h.factory.began.wait(), 2)
    await h.toggle(rid, "claude", False)
    await job.task
    assert h.factory.cancelled
    assert [c[0] for c in h.factory.calls] == ["claude", "agy"]
    assert not any(m["author"] == "claude" for m in h.store.messages(rid))
    assert "claude" in h.store.room(rid)["settings"]["disabled"]
    assert not h.store.room(h.store.create("另一个讨论"))["settings"]["disabled"]
    await h.toggle(rid, "claude", True)
    h.start(rid, "chat", "claude")
    await h.discussions[rid].task
    assert h.factory.calls[-1][0] == "claude"


@pytest.mark.asyncio
async def test_unavailable_cannot_watch_vote_or_execute(chat, tmp_path):
    h, rid = chat
    await h.toggle(rid, "claude", False)
    settings(h, rid, watch=Watch(members=["claude"], interval=2).model_dump())
    h.factory.answers = ["wait"]
    h.start(rid, "chat", "codex")
    j = h.discussions[rid]
    await h.factory.began.wait()
    assert not j.observer.allowed()
    j.review("claude")
    assert not j.reviewer
    h.factory.wait.set()
    await j.task
    draft = h.charter.propose(0, "user", "测试约定")
    h.factory.answers = ['{"agree":true,"reason":"好"}'] * 2
    h.start(rid, "vote", document=draft)
    await h.discussions[rid].task
    assert h.charter.missing(draft) == ["claude"] and h.charter.current()["id"] == 0
    doc = h.add(rid, "user", "测试", "brief", title="测试")
    project = h.store.add_project("项目", str(tmp_path))
    with pytest.raises(ValueError, match="关闭"):
        h.start(rid, "execute", "claude", doc, project)
    assert not (tmp_path / "AI群").exists()
    assert not any(name == "claude" for name, _ in h.factory.calls)


@pytest.mark.asyncio
async def test_after_each_reply_quota_update_and_last_good_values(chat):
    h, rid = chat
    calls = []

    async def read(name, base):
        calls.append(name)
        if len(calls) == 3:
            raise OSError("读取失败")
        if name == "agy":
            return {
                "limits": [
                    {"group": "Gemini Models", "window": "5h", "left": 73},
                    {"group": "Claude and GPT models", "window": "weekly", "left": 0},
                ]
            }
        return {"limits": [{"group": "codex", "window": "weekly", "left": 43}]}

    h.balances.reader = read
    settings(h, rid, rotation="ordered", order=["codex", "agy", "claude", "codex"])
    h.start(rid, "chat")
    await h.discussions[rid].task
    await asyncio.gather(*h.balances.running.values())
    assert calls == ["codex", "agy", "codex"]
    assert [c[0] for c in h.factory.calls] == ["codex", "agy", "codex"]
    assert h.providers["codex"]["limits"][0]["left"] == 43 and h.providers["codex"]["stale"]
    assert h.providers["agy"]["limits"][0]["left"] == 73
    assert h.providers["claude"]["limits"][0]["left"] == 0
    assert "额度已用尽" in h.store.transcript(rid)


@pytest.mark.asyncio
async def test_quota_error_does_not_end_other_members(chat):
    h, rid = chat
    h.factory.answers = [RuntimeError("quota_exhausted"), "其余成员仍能回答"]
    settings(h, rid, rotation="ordered", order=["claude", "agy", "claude"])
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert [c[0] for c in h.factory.calls] == ["claude", "agy"]
    assert "Claude" in h.store.transcript(rid) and "其余成员仍能回答" in h.store.transcript(rid)
