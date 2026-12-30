import json
from pathlib import Path
import os
import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from ui_helpers import open_settings

from room.alerts import since, save, Preferences
from room.app import make_app
from room.decisions import extract_decision
from room.dialogue import Hub
from room.store import Store

CARD = {
    "question": "原型先验证哪一个环节？",
    "options": [
        {"label": "先验证交互", "benefit": "可以尽早观察操作是否顺畅。", "cost": "暂时无法验证真实延迟。"},
        {"label": "先验证执行", "benefit": "能量到端到端延迟。", "cost": "需要先准备可运行的样例。"},
    ],
    "recommended": 1,
    "reason": "本轮首先要排除交互理解上的分歧。",
}
ANSWER = "目前还无法同时验证这两件事。\n```decision\n" + json.dumps(CARD, ensure_ascii=False) + "\n```"


def test_card_validation():
    lead, decision = extract_decision(ANSWER)
    assert decision == CARD and "同时验证" in lead
    for value in ["```decision\n{}\n```", "```decision\n{bad}\n```", "只是普通问题？"]:
        assert extract_decision(value) == (value, None)


@pytest.mark.asyncio
async def test_pauses_persists_and_remembers_choice(tmp_path):
    class Demo:
        def __init__(self, *_):
            pass

        async def run(self, cwd, prompt, model, effort):
            calls.append(prompt)
            return ANSWER

    calls = []
    db = Store(tmp_path)
    rid = db.rooms()[0]["id"]
    hub = Hub(db, Demo)
    hub.add(rid, "user", "原型验证")
    hub.start(rid, "chat")
    await hub.discussions[rid].task
    assert len(calls) == 1 and "decision" in calls[0]
    pending = db.messages(rid)[-1]
    assert pending["decision"]["options"] == CARD["options"]
    assert db.rooms()[0]["pending"] == pending["id"]
    await hub.close()
    with TestClient(
        make_app(tmp_path, False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:
        path = f"/api/rooms/{rid}/decisions/{pending['id']}"
        assert client.post(path, json={"option": 4}).status_code == 400
        assert client.post(path, json={"option": 1, "text": "先做小范围验证"}).is_success
        assert client.post(path, json={"option": 2}).status_code == 400
        state = client.get("/api/state").json()
        assert state["rooms"][0]["pending"] is None and not state["jobs"] and not state["work"]
        assert "先验证交互" in state["messages"][-1]["body"] and "小范围" in state["messages"][-1]["body"]


@pytest.mark.asyncio
async def test_repeated_questions_break_the_loop(tmp_path):
    class Debate:
        def __init__(self, name, *_):
            self.name = name

        async def run(self, *_):
            return "@agy 为什么需要这份证据？" if self.name == "codex" else "@Codex 怎样排除误差？"

    db = Store(tmp_path)
    hub = Hub(db, Debate)
    rid = db.rooms()[0]["id"]
    hub.start(rid, "chat")
    await hub.discussions[rid].task
    messages = db.messages(rid)
    assert len(messages) == 3 and messages[-1]["state"] == "pending"
    assert "证据" in messages[-1]["body"] and "误差" in messages[-1]["body"]
    assert len(messages[-1]["decision"]["options"]) == 3
    await hub.close()


def test_alerts_only_committed_events(tmp_path):
    db = Store(tmp_path)
    rid = db.rooms()[0]["id"]
    db.append(rid, "codex", "旧回复")
    start = since(db.db, None)
    assert not start["events"]
    db.append(rid, "user", "只属于用户的消息")
    db.append(rid, "system", "已开启", "availability")
    db.append(rid, "claude", "私密内容")
    task = db.append(rid, "user", "验证", "task", state="running")
    db.append(rid, "agy", "完成", "report", related=task)
    db.append(rid, "system", "执行出错", "error", related=task)
    db.append(rid, "codex", "请你确认", "decision", decision=CARD, state="pending")
    alerts = since(db.db, start["cursor"])
    assert [item["kind"] for item in alerts["events"]] == ["answer", "work", "work", "decision"]
    assert alerts["events"][1]["task"] == task and "私密内容" not in str(alerts)
    assert not since(db.db, alerts["cursor"])["events"]
    save(db.db, Preferences(work=False, preview=True, sound=False))
    events = since(db.db, start["cursor"])
    assert len(events["events"]) == 2 and events["events"][0]["body"] == "私密内容"
    assert not events["settings"]["sound"]
    db.db.close()


def test_window_close_action_is_desktop_only(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 980, "height": 680})
        page.goto(local)
        open_settings(page, "notifications")
        expect(page.locator("#desktopCloseMode")).to_have_count(0)
        page.add_init_script("""
            window.closeEvents = [];
            window.chrome.webview = {
                addEventListener() {},
                postMessage(data) {
                    if (data.type === "closeMode") window.closeEvents.push(data.mode);
                }
            };
        """)
        page.reload()
        open_settings(page, "notifications")
        mode = page.get_by_role("combobox", name="关闭窗口时")
        expect(mode).to_have_value("tray")
        assert page.evaluate("window.closeEvents") == ["tray"]
        for value in ("taskbar", "exit", "tray"):
            mode.select_option(value)
            with page.expect_request("**/api/notifications") as request:
                page.locator("[data-do=saveAlerts]").click()
            assert "desktopCloseMode" not in request.value.post_data_json
            expect(page.locator("#modal")).to_be_hidden()
            assert page.evaluate("window.closeEvents.at(-1)") == value
            page.reload()
            open_settings(page, "notifications")
            expect(mode).to_have_value(value)
            assert page.evaluate("window.closeEvents") == [value]
        browser.close()


def test_card_in_browser(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        pg = browser.new_page(viewport={"width": 1440, "height": 970})
        pg.set_default_timeout(6500)
        errors = []
        pg.on("pageerror", lambda exc: errors.append(str(exc)))
        pg.goto(local)
        expect(pg.locator("#roomName")).to_contain_text("新的讨论")
        open_settings(pg, "notifications")
        pg.locator("#alert-preview").check()
        pg.locator("[data-do=saveAlerts]").click()
        expect(pg.locator("#modal")).not_to_be_visible()
        pg.locator("#draft").fill("测试选项演示，想先验证原型。")
        assert not errors, errors
        pg.locator("#send").click()
        expect(pg.locator(".alternative")).to_have_count(2)
        expect(pg.locator("#controls")).to_be_empty()
        expect(pg.locator('[aria-pressed="true"].alternative')).to_have_count(0)
        expect(pg.locator("#pending")).to_be_visible()
        pg.locator(".alternative").first.click()
        pg.locator(".decision-card textarea").fill("只测完整的一条路径")
        if os.environ.get("HEYi_PREVIEW"):
            pg.screenshot(path=str(Path(os.environ["HEYi_PREVIEW"]) / "decide.png"))
        pg.locator("[data-do=decide][data-name=record]").click()
        expect(pg.locator("#pending")).to_be_hidden()
        expect(pg.locator("#log article.user").last).to_contain_text("只测完整的一条路径")
        pg.reload()
        expect(pg.locator("#log")).to_contain_text("已决定")
        open_settings(pg, "notifications")
        expect(pg.locator("#alert-preview")).to_be_checked()
        assert not errors, errors
        browser.close()
