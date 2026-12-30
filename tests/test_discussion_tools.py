"""只在临时目录使用模拟成员。算例通过已安装的 Monty 执行。"""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from room import discussion_tools as dt
from room.app import make_app
from room.cli import Agy, Codex
from room.claude_code import ClaudeCode
from room.dialogue import Hub
from room.store import Store
from ui_helpers import open_settings


@pytest.mark.asyncio
async def test_isolated_python_limits(tmp_path):
    if not dt.runtime():
        pytest.skip("未安装可选的小规模验证环境")
    assert await dt.run_example("import math\nprint([math.isqrt(i) for i in (15, 16)])") == (True, "[3, 4]")
    assert await dt.run_example("print('你好')") == (True, "你好")
    target = tmp_path / "host.txt"
    target.write_text("宿主文件", "utf8")
    for code in (
        f"print(open({str(target)!r}).read())",
        f"open({str(target)!r}, 'w').write('覆盖')",
        "import socket",
        "import subprocess",
        "while True: pass",
        "print('x' * 9000)",
        "print('x' * 50000000)",
        " " * 4100,
    ):
        ok, output = await asyncio.wait_for(dt.run_example(code), 7)
        assert not ok and "宿主文件" not in output and len(output) <= dt.MAX_OUTPUT
    assert target.read_text("utf8") == "宿主文件"


@pytest.mark.asyncio
async def test_codex_tools_check_turn_and_leave_work_alone(tmp_path, monkeypatch):
    client = Codex(lambda *_: None)
    client.library = tmp_path
    monkeypatch.setattr(dt, "runtime", lambda: True)
    client.discussion.configure(True, True, "")
    starts = []

    @asynccontextmanager
    async def connected(_):
        yield

    async def call(method, params):
        if method == "thread/start":
            starts.append(params)
            return {"thread": {"id": "thread"}}
        assert method == "turn/start"
        client.finals["a"] = "完成"
        client.finished.set_result({"status": "completed"})
        return {"turn": {"id": "turn"}}

    monkeypatch.setattr(client, "connected", connected)
    monkeypatch.setattr(client, "call", call)
    await client.run(tmp_path, "核查官方文档", "", "")
    info = starts[0]
    assert info["config"]["web_search"] == "live"
    assert info["sandbox"] == "read-only" and info["approvalPolicy"] == "never"
    assert any(t["name"] == "run_small_python" for t in info["dynamicTools"])
    event = {"item": {"id": "s1", "type": "webSearch", "query": "仅供检索"}}
    client.event("item/completed", event)
    client.event("item/completed", event)
    assert len(client.discussion.records) == 1 and "仅供检索" not in str(client.discussion.records)

    async def result(code):
        assert code == "print(4)"
        return True, "4"

    monkeypatch.setattr(dt, "run_example", result)
    request = {"threadId": "thread", "turnId": "turn", "tool": "run_small_python", "arguments": {"code": "print(4)"}}
    for other in ({"threadId": "other"}, {"turnId": "other"}, {"namespace": "other"}, {"arguments": {"code": "42", "cwd": "."}}):
        assert not (await client.library_call({**request, **other}))["success"]
    assert (await client.library_call(request))["success"]
    assert not (await client.library_call(request))["success"]
    assert client.discussion.records[-1]["output"] == "4"
    client.discussion.configure(True, True, "这次只想离线回答，不要跑代码")
    await client.run(tmp_path, "继续", "", "")
    assert starts[-1]["config"]["web_search"] == "disabled"
    assert not any(t["name"] == "run_small_python" for t in starts[-1]["dynamicTools"])


@pytest.mark.asyncio
async def test_stream_check_is_one_conversation_and_not_ordinary_markdown(monkeypatch, tmp_path):
    cli = Agy(lambda *_: None)
    cli.discussion.web = cli.discussion.python = True
    calls = []
    packets = []
    args = cli.arguments("", "")
    perms = json.loads(args[args.index("--settings") + 1])["permissions"]
    assert {"write_file(*)", "command(*)", "execute_url(*)", "download_url(*)", "mcp(*)"} <= set(perms["deny"])
    assert "read_url(docs.python.org)" in perms["allow"] and "read_url(*)" not in perms["allow"]
    assert "allow" not in json.loads(Agy(lambda *_: None, True).arguments("", "")[-2])["permissions"]
    cc = ClaudeCode(lambda *_: None)
    cc.discussion.web = True
    assert "Read,Glob,Grep,WebSearch,WebFetch" in cc.arguments("", "")
    assert "Read,Glob,Grep,Edit,Write" in ClaudeCode(lambda *_: None, True).arguments("", "")

    class Pipe:
        def write(self, raw):
            packets.append(json.loads(raw)["message"]["content"])

        async def drain(self):
            pass

        def close(self):
            pass

    async def respond():
        for state in ("running", "done"):
            yield json.dumps({"event": "step_update", "step_update": {
                "step_index": 1, "step_type": "tool", "tool_name": "search_web", "state": state
            }})
        for text in ("```python-check\nprint(3 + 4)\n```", "算例输出 7。"):
            yield json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": text}})

    @asynccontextmanager
    async def process(*args):
        calls.append(args[0])
        yield SimpleNamespace(stdin=Pipe(), stdout=respond()), []

    async def run_example(code):
        assert code == "print(3 + 4)"
        return True, "7"

    monkeypatch.setattr(dt, "run_example", run_example)
    monkeypatch.setattr("room.cli.process", process)
    assert await cli.run(tmp_path, "验证", "", "") == "算例输出 7。"
    assert calls == ["agy"] and packets[0] == "验证" and "运行完成\n7" in packets[1]
    assert [e["kind"] for e in cli.discussion.records] == ["web", "python"]
    assert not dt.REQUEST.fullmatch("```python\nprint(1)\n```")
    assert not dt.REQUEST.fullmatch("示例\n```python-check\nprint(1)\n```")


def test_old_settings_and_disabled_tools_remain_local(tmp_path):
    root = tmp_path / "store"
    db = Store(root)
    rid = db.rooms()[0]["id"]
    db.db.execute("UPDATE rooms SET settings='{}' WHERE id=?", (rid,))
    db.db.commit()
    db.append(rid, "user", "保留原群")
    other = db.create("另一群")
    with TestClient(make_app(hub=Hub(db), probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}) as client:
        old = client.get("/api/state", params={"room": rid}).json()["room"]
        assert old["settings"]["web_search"] and old["settings"]["quick_check"]
        path = f"/api/rooms/{rid}/settings"
        off = {"web_search": False, "quick_check": False}
        client.post(path, json={"changed": list(off), "settings": off}).raise_for_status()
        client.post(path, json={"name": old["name"], "settings": {"style": "detailed"}}).raise_for_status()
        assert db.room(other)["settings"]["web_search"]
    reopened = Store(root)
    try:
        cfg = reopened.room(rid)["settings"]
        assert not cfg["web_search"] and not cfg["quick_check"]
        assert reopened.messages(rid)[0]["body"] == "保留原群"
    finally:
        reopened.db.close()


def test_ui_toggles_and_receipt(local, monkeypatch):
    monkeypatch.setattr(dt, "runtime", lambda: True)
    seen = []

    async def simulate(self, cwd, prompt, model, effort):
        seen.append((self.discussion.web, self.discussion.python))
        if self.discussion.web:
            self.discussion.web_event("web1", "web")
        if self.discussion.python:
            await self.discussion.verify("print(2**3)")
        return "结果为 8。"

    async def compute(_):
        return True, "8"

    monkeypatch.setattr(dt, "run_example", compute)
    from room import app as backend
    monkeypatch.setattr(backend, "check_runtime", lambda: True)
    from room.dialogue import Job
    original = Job._invoke

    async def wrap(self, *args, **kwargs):
        self.hub.factory = lambda name, notify, write: Codex(notify, write)
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(Job, "_invoke", wrap)
    monkeypatch.setattr(Codex, "run", simulate)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1200, "height": 860})
        page.set_default_timeout(8000)
        page.goto(local)
        expect(page.locator("#roomName")).not_to_be_empty()
        page.locator("#draft").fill("@Codex 验证")
        page.locator("#send").click()
        receipt = page.locator(".receipt-badge").last
        expect(receipt).to_contain_text("联网查询")
        expect(receipt).to_contain_text("算例已运行")
        receipt.click()
        expect(page.locator("#modal")).to_contain_text("print(2**3)")
        page.keyboard.press("Escape")
        open_settings(page, "preferences")
        for name in ("discussionWeb", "discussionCheck"):
            with page.expect_response("**/settings") as result:
                page.locator("#" + name).click()
            assert result.value.ok
            expect(page.locator("#" + name)).to_have_attribute("aria-checked", "false")
        page.keyboard.press("Escape")
        page.locator("#draft").fill("@Codex 再说一句")
        page.locator("#send").click()
        expect(page.locator("#log article.codex")).to_have_count(2)
        assert seen == [(True, True), (False, False)]
        browser.close()
