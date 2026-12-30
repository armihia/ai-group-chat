import asyncio
import json
import pytest
from room.charter import Charter, parse_vote
from room.cli import Codex, Agy
from room.dialogue import Hub
from room.markup import MARKDOWN
from room.store import Settings, Store, Choice, Watch, mentions


class Drivers:
    def __init__(self):
        self.calls = []
        self.block = asyncio.Event()
        self.start = asyncio.Event()
        self.observe = ["[静默]", "[发言] 样本量的数字对不上。"]
        self.votes = {}
        self.pause = False
        self.reply = "收到"
        self.cancelled = 0
        self.steered = []

    def __call__(self, name, notify, write):
        async def run(cwd, prompt, model, effort):
            self.calls.append((name, prompt, write))
            if "请独立评议" in prompt:
                return self.votes.get(name, '{"agree":true,"reason":"有助于明确讨论目的"}')
            if "你在自动旁听" in prompt:
                return self.observe.pop(0)
            if "拟一版适用于所有讨论室" in prompt:
                return "提出质疑时说明证据。"
            if self.pause:
                self.pause = False
                notify("text", "前面已公开的片段")
                self.start.set()
                try:
                    await self.block.wait()
                except asyncio.CancelledError:
                    self.cancelled += 1
                    raise
            return self.reply

        async def steer(text):
            self.steered.append(text)
            return True

        cli = Codex(notify) if name == "codex" else Agy(notify)
        cli.run = run
        cli.steer = steer
        return cli


@pytest.fixture
def env(tmp_path):
    db = Store(tmp_path)
    rid = db.rooms()[0]["id"]
    drivers = Drivers()
    hub = Hub(db, drivers)
    db.update(rid, "测试", Settings(claude=Choice(model="claude-sonnet-low", effort="low")))
    yield hub, rid, drivers
    db.db.close()


def test_mentions():
    assert mentions("给@Claude，@agy 和 @Codex 再请 @claude") == ["claude", "agy", "codex"]
    assert mentions("名字 abc@agy.test 和 @codex_test\n> @Codex 引用\n＠agy你好") == ["agy"]
    assert mentions("没有指名") == []


def test_markdown_preserves_code_and_escapes_html():
    result = MARKDOWN.render(r"对 $\rho$ 和 \(\alpha\) 有 \[\frac{x}{y}\]，$x_i^2$。")
    assert result.count('class="math') == 4
    code = MARKDOWN.render("`$a$`\n\n```python\n$b$\n```")
    assert 'class="math' not in code and "$b$" in code
    assert "data-figure=" in MARKDOWN.render(r"\includegraphics[width=4cm]{fig.png}")
    assert "<img" not in MARKDOWN.render("![test](https://example.com/a.png)")
    assert "<script>" not in MARKDOWN.render("<script>alert(1)</script>")
    assert "math block" in MARKDOWN.render(r"\begin{tabular}{cc} a&b \\ c&d \end{tabular}")


@pytest.mark.asyncio
async def test_agreement_requires_each_vote_and_preserves_history(env):
    hub, rid, drivers = env
    rules = hub.charter
    drivers.reply = "提议把这一条长期保留。\n```讨论约定\n不盲从，给出依据。\n```"
    hub.start(rid, "chat", "agy")
    await hub.jobs[rid].task
    draft = rules.snapshot()["versions"][0]
    assert draft["author"] == "agy" and draft["status"] == "pending" and draft["votes"] == {}
    assert len(drivers.calls) == 1 and rules.current()["id"] == 0
    drivers.votes["claude"] = "同意吧"
    hub.start(rid, "vote", document=draft["id"])
    await hub.jobs[rid].task
    assert rules.missing(draft["id"]) == ["claude"]
    assert rules.current()["id"] == 0
    assert "不盲从" not in rules.instructions("agy")
    drivers.votes.clear()
    hub.start(rid, "vote", document=draft["id"])
    await hub.jobs[rid].task
    assert [x[0] for x in drivers.calls] == ["agy", "codex", "agy", "claude", "claude"]
    assert rules.current()["id"] == draft["id"]
    assert all(not write for _, _, write in drivers.calls)
    assert Charter(hub.store.db).current()["body"] == "不盲从，给出依据。"
    with pytest.raises(ValueError):
        rules.propose(0, "user", "过期修改")
    with pytest.raises(ValueError):
        parse_vote('{"agree":"true","reason":"我同意"}')
    bad = rules.propose(draft["id"], "user", "必须全都赞成")
    drivers.votes["codex"] = json.dumps({"agree": False, "reason": "限制独立判断"})
    hub.start(rid, "vote", document=bad)
    await hub.jobs[rid].task
    assert rules.current()["id"] == draft["id"]
    assert rules.snapshot()["versions"][0]["status"] == "rejected"


@pytest.mark.asyncio
async def test_drafting_revision_and_styles(env):
    hub, rid, drivers = env
    rules = hub.charter
    rules.set_styles({"shared": "共同指导", "codex": "工程约束", "agy": "自由想象"})
    hub.start(rid, "draft", target="codex", instruction="提案方向")
    await hub.jobs[rid].task
    old = rules.snapshot()["versions"][0]
    assert "工程约束" in drivers.calls[0][1] and "提案方向" in drivers.calls[0][1]
    rules.cast(old["id"], "user", True, "同意")
    current = rules.propose(0, "user", "换一版", old["id"])
    with pytest.raises(ValueError):
        rules.cast(old["id"], "agy", True, "可以")
    assert len(rules.missing(current)) == 4
    hub.start(rid, "vote", document=current)
    await hub.jobs[rid].task
    assert all("共同指导" not in prompt for _, prompt, _ in drivers.calls[1:])
    other = hub.store.create("其他讨论")
    hub.start(other, "chat", "agy")
    await hub.jobs[other].task
    prompt = drivers.calls[-1][1]
    assert "共同指导" in prompt and "自由想象" in prompt and "工程约束" not in prompt
    assert "换一版" in prompt and "提案方向" not in prompt


@pytest.mark.asyncio
async def test_watch_rotation_silence_and_limit(env):
    hub, rid, drivers = env
    drivers.pause = True
    cfg = Settings(
        claude=Choice(model="claude-sonnet"),
        watch=Watch(members=["codex", "agy", "claude"], interval=2, limit=2),
    )
    hub.store.update(rid, "旁听", cfg)
    hub.start(rid, "chat", "codex")
    job = hub.jobs[rid]
    await drivers.start.wait()
    await asyncio.sleep(2.15)
    assert job.observer.checks == 1 and job.observer.busy == ""
    assert hub.store.messages(rid) == [] and drivers.calls[-1][0] == "agy"
    job.cli.notify("text", "补充第二段")
    await job.observer.consider("补充第二段")
    assert drivers.calls[-1][0] == "claude"
    assert job.observer.spoke == "claude" and not drivers.steered
    assert hub.store.messages(rid)[0]["body"] == "样本量的数字对不上。"
    await job.observer.consider("新的内容")
    assert job.observer.checks == 2
    drivers.block.set()
    await job.task
    assert not job.observer.task and not hub.jobs


@pytest.mark.asyncio
async def test_watch_unchanged_and_live_disable(env):
    hub, rid, drivers = env
    drivers.pause = True
    hub.start(rid, "chat", "codex")
    job = hub.jobs[rid]
    await drivers.start.wait()
    await job.observer.configure(Watch(members=["agy"]))
    await job.observer.consider("第一段")
    await job.observer.consider("第一段")
    assert job.observer.checks == 1
    await job.observer.configure(Watch())
    await job.observer.consider("第二段")
    assert job.observer.checks == 1 and job.observer.task is None
    drivers.block.set()
    await job.task


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["agy", "claude", "codex"])
async def test_live_guidance(env, name):
    hub, rid, drivers = env
    drivers.pause = True
    hub.start(rid, "chat", name)
    job = hub.jobs[rid]
    await drivers.start.wait()
    await job.insert("稍后参考", False, False, leave=True)
    assert not drivers.steered and drivers.cancelled == 0
    result = await job.insert("现在请换个角度", False, False, guide=True)
    if name == "codex":
        assert result == "steered" and drivers.steered and drivers.cancelled == 0
        drivers.block.set()
    else:
        assert result.startswith("reask")
    await job.task
    if name != "codex":
        assert drivers.cancelled == 1 and len(drivers.calls) == 2
        assert "前面已公开的片段" in drivers.calls[1][1] and "现在请换个角度" in drivers.calls[1][1]
    assert len([m for m in hub.store.messages(rid) if m["author"] == name]) == 1
