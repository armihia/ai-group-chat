from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from room.app import make_app
from room.cli import Agy, Codex, agy_limits, agy_members, agy_models, codex_limits
from room.dialogue import Hub, context
from room.store import Settings, Store


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "data")
    yield db
    db.db.close()


def test_public_stream_only():
    seen = []
    codex = Codex(lambda k, v: seen.append((k, v)))
    codex.event("item/reasoning/textDelta", {"delta": "私有内容"})
    codex.event("item/reasoning/summaryTextDelta", {"itemId": "s", "delta": "公开摘要"})
    codex.event("item/completed", {"item": {"type": "reasoning", "content": ["私有内容"]}})
    codex.event("item/agentMessage/delta", {"itemId": "a", "delta": "感谢"})
    codex.event("item/completed", {"item": {"type": "agentMessage", "id": "a", "text": "感谢补充"}})
    agy = Agy(lambda k, v: seen.append((k, v)))
    for kind, text in [("thinking", "私有内容"), ("agent_response", "我同意")]:
        agy.event(
            {"event": "step_update", "step_update": {"step_type": kind, "step_index": 1, "text_delta": text}}
        )
    assert agy.event({"event": "result", "result": {"status": "SUCCESS", "response": "我同意"}}) == "我同意"
    assert seen == [("summary", "公开摘要"), ("text", "感谢"), ("text", "感谢补充"), ("text", "我同意")]
    with pytest.raises(RuntimeError):
        agy.event({"event": "result", "result": {"status": "ERROR", "response": "半截答复"}})


def test_quota_and_models():
    rows = agy_models(
        "Fetching...\ngemini-4-low\tGemini 4 (Low)\ngemini-4-high\tGemini 4 (High)\nother\tOther"
    )
    assert rows[0]["variants"] == {"low": "gemini-4-low", "high": "gemini-4-high"}
    assert rows[1]["id"] == "other"
    agy = {"name": "Gemini", "buckets": [{"window": "5h", "remaining_fraction": 0.333}]}
    assert agy_limits(json.dumps({"command": {"data": {"groups": [agy]}}}))[0]["left"] == 33.3
    limit = {"usedPercent": 62, "windowDurationMins": 10080, "resetsAt": 12345}
    assert codex_limits({"rateLimits": {"secondary": limit}})[0] == {
        "group": "codex",
        "left": 38,
        "window": "weekly",
        "reset": 12345,
    }
    windows = codex_limits(
        {"rateLimits": {"primary": {"usedPercent": 25, "windowDurationMins": 300}, "secondary": limit}}
    )
    assert [(w["window"], w["left"]) for w in windows] == [("5h", 75), ("weekly", 38)]


def three_members():
    return agy_members(
        {
            "models": agy_models(
                "gemini-neon-high\tGemini Neon (High)\nclaude-opus-low\tClaude Opus (Low)\n"
                "claude-sonnet-medium\tClaude Sonnet (Medium)\nclaude-sonnet-high\tClaude Sonnet (High)"
            ),
            "limits": [
                {"group": group, "window": window, "left": n}
                for group, n in [("Gemini Models", 80), ("Claude and GPT models", 65)]
                for window in ("weekly", "5h")
            ],
        }
    )


def test_claude_catalog_and_legacy_settings(store):
    members = three_members()
    assert [m["id"] for m in members["agy"]["models"]] == ["gemini-neon"]
    assert [m["id"] for m in members["claude"]["models"]] == ["claude-opus", "claude-sonnet"]
    assert [r["left"] for r in members["claude"]["limits"]] == [65, 65]
    assert [r["left"] for r in members["agy"]["limits"]] == [80, 80]
    rid = store.rooms()[0]["id"]
    old = {"agy": {"model": "claude-opus-low", "effort": "low"}, "order": ["agy", "codex"]}
    store.db.execute("update rooms set settings=? where id=?", (json.dumps(old), rid))
    cfg = store.room(rid)["settings"]
    assert cfg["claude"] == old["agy"] and not cfg["agy"]["model"]
    assert cfg["order"] == old["order"]


@pytest.mark.asyncio
async def test_refresh_once_and_early_claude_mention(store, monkeypatch):
    calls = []

    async def describe(name, cwd):
        calls.append(name)
        await asyncio.sleep(0.01)
        models = agy_models("claude-sonnet-medium\tClaude Sonnet (Medium)") if name == "agy" else []
        return {"models": models, "limits": []}

    monkeypatch.setattr("room.dialogue.describe", describe)
    hub = Hub(store, Fake())
    hub.refresh()
    rid = store.rooms()[0]["id"]
    hub.start(rid, "chat", "claude")
    await hub.jobs[rid].task
    assert sorted(calls) == ["agy", "codex"]
    assert store.messages(rid)[-1]["author"] == "claude"
    assert hub.factory.calls[0][4:] == ("claude-sonnet-medium", "medium")


def test_loopback_and_manual_controls(store, tmp_path):
    hub = Hub(store)
    app = make_app(hub=hub, probe=False)
    headers = {"X-Heyi": "local"}
    with TestClient(app, base_url="http://127.0.0.1:18763") as client:
        assert client.get("/api/state", headers={"Host": "example.org"}).status_code == 403
        assert client.post("/api/rooms", json={}).status_code == 403
        assert (
            client.post("/api/rooms", headers={**headers, "Origin": "https://other.net"}, json={}).status_code
            == 403
        )
        client.headers.update(headers)
        rid = client.get("/api/state").json()["room"]["id"]
        path = f"/api/rooms/{rid}"
        assert client.post(
            path + "/settings", json={"name": "讨论", "settings": {"rotation": "manual"}}
        ).is_success
        assert client.post(path + "/talk", json={"text": "<script>alert(1)</script>"}).is_success
        s = client.get("/api/state").json()
        assert not s["jobs"] and "<script>" not in s["messages"][0]["html"]
        assert client.post(path + "/settings", json={"settings": {"mode": "paired"}}).status_code == 400
        pid = client.post("/api/projects", json={"path": str(tmp_path)}).json()["id"]
        doc = client.post(path + "/documents", json={"title": "开工", "body": "确认项"}).json()["id"]
        delivery = {"project": pid, "document": doc}
        assert client.post(path + "/execute", json=delivery).status_code == 422
        other = client.post("/api/rooms", json={}).json()["id"]
        assert (
            client.post(f"/api/rooms/{other}/execute", json={**delivery, "confirm": True}).status_code == 400
        )
        assert not (tmp_path / "AI群").exists()
        assert client.get(path + "/export").content.decode().startswith("# 讨论")


class Fake:
    def __init__(self):
        self.calls = []
        self.sent = []
        self.block = asyncio.Event()
        self.wait = False
        self.replied = asyncio.Event()
        self.error = False

    def __call__(self, name, notify, write):
        async def run(cwd, prompt, model, effort):
            self.calls.append((name, cwd, prompt, write, model, effort))
            notify("step", "正在组织回答")
            if self.error:
                raise RuntimeError("调用失败")
            if "我请你旁听一次" in prompt:
                self.replied.set()
                return "请核对样本量。"
            if self.wait:
                self.wait = False
                await self.block.wait()
            if write:
                return "已检查 " + cwd.name
            if "仅输出文档正文" in prompt:
                return "## 目标\n检验假设"
            notify("summary", "公开依据")
            return name + " 的回复\n[收束]"

        async def steer(text):
            self.sent.append(text)
            return True

        obj = Codex(notify) if name == "codex" else Agy(notify)
        obj.run = run
        obj.steer = steer
        return obj


async def started(hub, rid):
    job = hub.jobs[rid]
    for _ in range(50):
        if job.cli and job.main.get("step") == "正在组织回答":
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"发言未启动，最后一项为 {hub.store.messages(rid)[-1:]!r}")


@pytest.mark.asyncio
async def test_paired_context_and_order(store, tmp_path):
    fake = Fake()
    hub = Hub(store, fake)
    rid = store.rooms()[0]["id"]
    roots = [tmp_path / x for x in ["甲", "乙"]]
    for p in roots:
        p.mkdir()
    a, b = [store.add_project("", str(p)) for p in roots]
    cfg = Settings(mode="paired", codex_project=a, agy_project=b, rotation="ordered", order=["agy", "codex"])
    store.update(rid, "话题", cfg)
    hub.add(rid, "user", "共同问题")
    hub.start(rid, "chat")
    await hub.jobs[rid].task
    assert [c[1] for c in fake.calls] == list(reversed(roots))
    assert "agy 的回复" in fake.calls[1][2] and "公开依据" in fake.calls[1][2]
    for folder in roots:
        assert (folder / "AI群" / "讨论" / (rid + ".md")).read_text(encoding="utf-8") == store.transcript(rid)
    store.update(rid, "切回独立模式", Settings())
    hub.add(rid, "user", "新的资料")
    assert "新的资料" not in (roots[0] / "AI群" / "讨论" / (rid + ".md")).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_free_discussion_and_short_answer(store):
    fake = Fake()
    hub = Hub(store, fake)
    rid = store.rooms()[0]["id"]
    hub.add(rid, "user", "嗨")
    hub.start(rid, "chat")
    await hub.jobs[rid].task
    assert [c[0] for c in fake.calls] == ["codex", "agy"]
    assert "短答" in fake.calls[0][2]
    assert "[收束]" not in store.transcript(rid)
    assert not hub.jobs
    assert all(not c[1].exists() for c in fake.calls)


@pytest.mark.asyncio
async def test_three_speakers_and_claude_project(store, tmp_path):
    fake = Fake()
    hub = Hub(store, fake)
    hub.providers.update(three_members())
    rid = store.rooms()[0]["id"]
    a, b = tmp_path / "c", tmp_path / "g"
    a.mkdir()
    b.mkdir()
    settings = Settings(
        mode="paired", codex_project=store.add_project("", str(a)), agy_project=store.add_project("", str(b))
    )
    store.update(rid, "三人讨论", settings)
    hub.start(rid, "chat")
    await hub.jobs[rid].task
    assert [c[0] for c in fake.calls] == ["codex", "agy", "claude"]
    assert fake.calls[2][1] == b and fake.calls[2][4:] == ("claude-sonnet-medium", "medium")
    assert "agy 的回复" in fake.calls[2][2] and "你是 Claude" in fake.calls[2][2]
    assert "## Claude" in store.transcript(rid)
    hub.start(rid, "brief", "claude")
    await hub.jobs[rid].task
    assert store.messages(rid)[-1]["author"] == "claude"


@pytest.mark.asyncio
async def test_choose_one_reviewer_and_reask_claude(store):
    fake = Fake()
    fake.wait = True
    hub = Hub(store, fake)
    hub.providers.update(three_members())
    rid = store.rooms()[0]["id"]
    hub.start(rid, "chat", "agy")
    job = await started(hub, rid)
    with pytest.raises(ValueError):
        job.review("agy")
    job.review("claude")
    with pytest.raises(ValueError):
        job.review("codex")
    fake.block.set()
    await job.task
    assert [c[0] for c in fake.calls] == ["agy", "claude"]
    assert "正在发言的 Antigravity" in fake.calls[-1][2]
    fake.block.clear()
    fake.wait = True
    hub.start(rid, "chat", "claude")
    job = await started(hub, rid)
    assert await job.insert("看看新依据", False, True) == "reask_claude"
    await job.task
    assert fake.calls[-1][0] == "claude" and "看看新依据" in fake.calls[-1][2]


@pytest.mark.asyncio
async def test_steering_and_one_review(store):
    fake = Fake()
    fake.wait = True
    hub = Hub(store, fake)
    rid = store.rooms()[0]["id"]
    hub.start(rid, "chat", "codex")
    job = await started(hub, rid)
    job.review()
    assert job.review_requested
    with pytest.raises(ValueError):
        job.review()
    assert await job.insert("只看样本量", False, False) == "steered"
    assert len(fake.sent) == 1
    job.cli.notify("text", "这是一条足够长的公开观点，下面是关于样本量是否足以支持目前结论的判断。")
    await asyncio.wait_for(fake.replied.wait(), 2)
    assert "足够长" in fake.calls[1][2] and "只看样本量" in fake.calls[1][2]
    with pytest.raises(ValueError):
        job.review()
    fake.block.set()
    await job.task
    assert [c[0] for c in fake.calls] == ["codex", "agy"]
    assert len(fake.sent) == 2
    assert "请核对样本量" in store.transcript(rid)


@pytest.mark.asyncio
async def test_retry_pause_stop_and_failure(store):
    fake = Fake()
    fake.wait = True
    hub = Hub(store, fake)
    rid = store.rooms()[0]["id"]
    hub.start(rid, "chat", "agy")
    job = await started(hub, rid)
    assert await job.insert("先记下", False, False) == "next"
    assert await job.insert("请重新考虑", False, True) == "reask"
    await job.task
    assert len(fake.calls) == 2 and "先记下" in fake.calls[1][2] and "重新考虑" in fake.calls[1][2]
    for immediate in (False, True):
        fake.wait = True
        hub.start(rid, "chat")
        job = await started(hub, rid)
        job.stop(immediate)
        if not immediate:
            fake.block.set()
        await job.task
        fake.block.clear()
        assert not hub.jobs
    assert len(fake.calls) == 4
    fake.error = True
    hub.start(rid, "chat")
    await hub.jobs[rid].task
    assert len(fake.calls) == 5 and store.messages(rid)[-1]["kind"] == "error"


@pytest.mark.asyncio
async def test_dispatch_isolated_then_redeliver_and_discuss(store, tmp_path):
    fake = Fake()
    hub = Hub(store, fake)
    rid = store.rooms()[0]["id"]
    hub.add(rid, "user", "群内资料不交付")
    hub.start(rid, "brief", "agy")
    await hub.jobs[rid].task
    document = store.messages(rid)[-1]
    assert document["kind"] == "brief"
    for name in ["项目一", "项目二"]:
        folder = tmp_path / name
        folder.mkdir()
        pid = store.add_project("", str(folder))
        fake.wait = True
        fake.block.clear()
        hub.start(rid, "execute", document=document["id"], project=pid)
        job = await started(hub, rid)
        assert fake.calls[-1][0] == "codex" and fake.calls[-1][1] == folder
        assert document["body"] in fake.calls[-1][2] and "群内资料" not in fake.calls[-1][2]
        assert await job.insert("普通群消息", False, False) == "next"
        assert not fake.sent
        fake.block.set()
        await job.task
        report = store.messages(rid)[-1]
        assert report["kind"] == "report" and report["related"] == job.mid
        assert store.messages(rid)[-3]["state"] == "returned"
        assert next(folder.rglob("工作回报.md")).read_text(encoding="utf-8").strip() == report["body"]
        assert not list(folder.rglob("讨论"))
        document = report
    assert len(fake.calls) == 3
    hub.start(rid, "chat", "agy")
    await hub.jobs[rid].task
    assert "已检查 项目一" in fake.calls[-1][2] and "已检查 项目二" in fake.calls[-1][2]


def test_restart_and_long_history(tmp_path):
    db = Store(tmp_path)
    rid = db.rooms()[0]["id"]
    for phrase in ["初始方向", "a" * 52000, "最新补充"]:
        db.append(rid, "user", phrase)
    db.append(rid, "user", "开工", "task", state="running")
    db.db.close()
    reopened = Store(tmp_path)
    messages = reopened.messages(rid)
    prompt = context(messages)
    assert "初始方向" in prompt and "最新补充" in prompt and "已省略" in prompt
    assert messages[-1]["state"] == "interrupted"
    assert len(reopened.transcript(rid)) > 52000
    reopened.db.close()


def test_only_snapshot_new_document_attachments(store, tmp_path):
    rid = store.rooms()[0]["id"]
    mid = store.append(rid, "codex", "完成", "report")
    outputs = tmp_path / "附件"
    outputs.mkdir()
    (outputs / "示例.md").write_bytes(b"example")
    (outputs / "script.cmd").write_bytes(b"ignored")
    assert store.collect(mid, outputs) == ["script.cmd"]
    (outputs / "示例.md").write_bytes(b"changed")
    aid = store.messages(rid)[-1]["files"][0]["id"]
    assert store.attachment(rid, aid) == ("示例.md", b"example")
    with pytest.raises(ValueError):
        store.attachment(store.create("另一个讨论"), aid)
