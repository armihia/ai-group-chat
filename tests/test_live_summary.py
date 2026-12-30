"""隔离测试。原发言和总结可以分别放行，不请求真实模型。"""

import asyncio
import time

from fastapi.testclient import TestClient
import pytest

from room.app import make_app
from room.cli import Agy, Codex
from room.dialogue import Hub
from room.store import Settings, Store
from test_goals import configure, DONE


class Pausable:
    def __init__(self):
        self.calls = []
        self.speaking = asyncio.Event()
        self.summarizing = asyncio.Event()
        self.finish_speaker = asyncio.Event()
        self.finish_summary = asyncio.Event()
        self.returned = asyncio.Event()
        self.error = False
        self.markers = False

    def __call__(self, name, notify, write):
        assert not write

        async def run(cwd, prompt, model, effort):
            summary = "【通俗总结】" in prompt
            self.calls.append((name, summary, prompt, model))
            if summary:
                notify("text", "正在整理已公开的部分")
                self.summarizing.set()
                await self.finish_summary.wait()
                if self.error:
                    raise RuntimeError("总结测试失败")
                return "先核对题意，再决定怎么改。"
            if not self.speaking.is_set():
                notify("text", "先看题意。")
                self.speaking.set()
                await self.finish_speaker.wait()
                notify("text", "先看题意。然后核对选项。")
                self.returned.set()
                return "先看题意。然后核对选项。"
            if self.markers and "你是本轮目标复核人" in prompt:
                return DONE
            return "再做一次访谈。"

        cli = Agy(notify) if name == "agy" else Codex(notify)
        cli.run = run
        return cli


@pytest.fixture
def session(tmp_path):
    h = Hub(Store(tmp_path), Pausable())
    rid = h.store.rooms()[0]["id"]
    h.store.update(
        rid, "临时总结", Settings(rotation="ordered", order=["codex", "agy"], summary_member="agy")
    )
    h.add(rid, "user", "怎么设计题目？")
    yield h, rid, h.factory
    h.store.db.close()


async def begin(h, rid):
    h.start(rid, "chat")
    job = h.discussions[rid]
    await asyncio.wait_for(h.factory.speaking.wait(), 5)
    assert job.can_summarize
    return job


@pytest.mark.asyncio
@pytest.mark.parametrize("member", ["codex", "agy"])
async def test_pause_keeps_original_stream_and_queue(session, member):
    h, rid, fake = session
    job = await begin(h, rid)
    job.summarize_now(member)
    await asyncio.wait_for(fake.summarizing.wait(), 4)
    with pytest.raises(ValueError, match="正在总结"):
        job.summarize_now(member)
    with pytest.raises(ValueError, match="总结"):
        job.review()
    fake.finish_speaker.set()
    await asyncio.wait_for(fake.returned.wait(), 3)
    await asyncio.sleep(0.05)
    view = job.view()
    assert view["main"]["text"] == "先看题意。"
    assert view["liveSummary"]["text"] == "正在整理已公开的部分"
    assert view["remaining"] == ["agy"] and view["count"] == 1
    assert [m["author"] for m in h.store.messages(rid)] == ["user"]
    assert len(fake.calls) == 2
    prompt = fake.calls[1][2]
    assert "怎么设计题目？" in prompt and "先看题意。" in prompt
    assert "核对选项" not in prompt and "尚未完成" in prompt
    fake.finish_summary.set()
    await asyncio.wait_for(job.task, 8)
    rows = h.store.messages(rid)
    assert [m["kind"] for m in rows] == ["text", "explanation", "text", "text"]
    assert rows[1]["title"] == "阶段总结" and rows[1]["author"] == member
    assert rows[2]["body"] == "先看题意。然后核对选项。"
    assert rows[3]["author"] == "agy"
    assert job.count == 2 and [(c[0], c[1]) for c in fake.calls] == [
        ("codex", False),
        (member, True),
        ("agy", False),
    ]
    assert job.live_summary is None and not h.jobs


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["cancel", "failure", "immediate", "stop", "after"])
async def test_resume_or_stop_on_explicit_control(session, case):
    h, rid, fake = session
    job = await begin(h, rid)
    job.summarize_now("agy")
    pause = job.live_summary
    if case != "immediate":
        await asyncio.wait_for(fake.summarizing.wait(), 4)
    if case == "stop":
        job.stop(True)
        await asyncio.wait_for(job.task, 4)
        assert not h.jobs and not job.live_summary and pause.worker.task.done()
        assert [m["kind"] for m in h.store.messages(rid)] == ["text", "note"]
        return
    if case == "after":
        job.stop(False)
        fake.finish_summary.set()
    elif case == "failure":
        fake.error = True
        fake.finish_summary.set()
    else:
        pause.cancel()
    await asyncio.wait_for(pause.done.wait(), 3)
    assert not job.live_summary and h.discussions[rid] is job
    assert job.view()["main"]["name"] == "codex"
    fake.finish_speaker.set()
    await asyncio.wait_for(job.task, 7)
    rows = h.store.messages(rid)
    assert [r["author"] for r in rows if r["kind"] == "text"] == (
        ["user", "codex"] if case == "after" else ["user", "codex", "agy"]
    )
    assert sum(m["kind"] == "explanation" for m in rows) == (case == "after")
    assert any("总结测试失败" in m["body"] for m in rows) == (case == "failure")


@pytest.mark.asyncio
async def test_goal_progress_is_not_advanced_by_summary(session):
    h, rid, fake = session
    configure(h, rid)
    fake.markers = True
    job = await begin(h, rid)
    cycle = job.goal_cycle
    before = cycle.status()
    job.summarize_now("codex")
    await asyncio.wait_for(fake.summarizing.wait(), 4)
    fake.finish_summary.set()
    await asyncio.wait_for(job.live_summary.done.wait(), 3)
    assert job.goal_cycle is cycle and job.goal_cycle.status() == before
    fake.finish_speaker.set()
    await asyncio.wait_for(job.task, 9)
    assert job.count == 3
    assert h.store.messages(rid)[-1]["step"]["ending"] == "goal_done"


def test_live_summary_api_can_cancel_without_cancelling_discussion(session):
    h, rid, fake = session
    base = f"/api/rooms/{rid}"
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:

        def wait_for(check):
            for _ in range(220):
                state = client.get("/api/state").json()
                if check(state):
                    return state
                time.sleep(0.02)
            raise AssertionError("等待讨论状态超时")

        client.post(base + "/talk", json={"text": "请开始"}).raise_for_status()
        wait_for(lambda s: s["jobs"].get(rid, {}).get("main", {}).get("text"))
        assert client.post(base + "/explain").json() == {"paused": True}
        state = wait_for(lambda s: (s["jobs"][rid]["liveSummary"] or {}).get("text"))
        assert state["jobs"][rid]["liveSummary"]["name"] == "agy"
        assert client.post(base + "/explain").status_code == 400
        client.post(base + "/control/cancel-summary").raise_for_status()
        wait_for(lambda s: s["jobs"][rid]["canSummarize"])
        client.portal.call(fake.finish_speaker.set)
        wait_for(lambda s: s["jobs"][rid].get("waiting"))
        assert client.post(base + "/explain").json() == {"paused": True}
        client.portal.call(fake.finish_summary.set)
        final = wait_for(lambda s: not s["jobs"])
        assert [m["kind"] for m in final["messages"]][-3:] == ["text", "explanation", "text"]
        assert final["messages"][-1]["author"] == "agy"


def test_in_progress_summary_stream_and_resume_in_browser(local, monkeypatch):
    import threading

    from playwright.sync_api import expect, sync_playwright

    from room.dialogue import Job

    main_ready = threading.Event()
    summary_ready = threading.Event()
    calls = []

    async def controlled(self, name, action, snapshot, execution, speaker, extra_query=""):
        calls.append((name, action))
        self.main = {
            "name": name,
            "text": "先看题意。" if action == "chat" else "先用白话说清题意。",
            "step": "生成中",
        }
        self.hub.changed()
        ready = main_ready if action == "chat" else summary_ready
        while not ready.is_set():
            await asyncio.sleep(0.025)
        if action == "explain":
            return "先确认题意，再核对数据。"
        self.main["text"] += "不要遗漏条件。"
        self.hub.changed()
        return self.main["text"]

    monkeypatch.setattr(Job, "_invoke", controlled)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1370, "height": 790})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(local)
            expect(page.locator("#roomName")).not_to_be_empty()
            page.locator("#draft").fill("@Codex 请指出问题")
            page.locator("#send").click()
            expect(page.locator("#live .message")).to_contain_text("先看题意")
            button = page.locator("#explain")
            expect(button).to_be_enabled()
            page.locator("#draft").fill("这条草稿还没发")
            button.click()
            expect(button).to_have_text("取消总结")
            expect(page.locator("#controls")).to_contain_text("讨论已暂停")
            expect(page.locator("#live article").last).to_contain_text("先用白话说清题意")
            main_ready.set()
            page.wait_for_timeout(200)
            expect(page.locator("#live article").first).not_to_contain_text("不要遗漏")
            expect(page.locator("#log article.codex")).to_have_count(0)
            page.set_viewport_size({"width": 360, "height": 760})
            assert page.locator(".toolbar").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            summary_ready.set()
            expect(page.locator("#log article.codex")).to_have_count(2)
            expect(page.locator("#log article.codex").first).to_contain_text("先确认题意")
            expect(page.locator("#log article.codex").last).to_contain_text("不要遗漏条件")
            expect(page.locator("#draft")).to_have_value("这条草稿还没发")
            expect(button).to_have_text("总结")
            expect(page.locator("#controls")).to_be_empty()
            expect(page.locator("#explainRecent")).to_be_visible()
            assert calls == [("codex", "chat"), ("codex", "explain")]
            assert not errors
        finally:
            main_ready.set()
            summary_ready.set()
            browser.close()
