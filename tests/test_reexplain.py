"""只用模拟模型核对重讲对象、一次性反馈和草稿。"""

import time

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from room.app import make_app
from room.dialogue import Hub
from room.store import Store
from test_free_rules import Speakers
from test_report_actions import make_report
from test_room import Fake


@pytest.mark.parametrize("kind", ["全文", "选句", "回报", "回报选句", "总结", "阶段总结"])
def test_reexplain_original_and_followup(tmp_path, kind):
    db = Store(tmp_path / "data")
    h = Hub(db, Speakers())
    rid = db.rooms()[0]["id"]
    other = db.create("另一群")
    h.add(rid, "user", "想弄懂这个问题")
    original = h.add(rid, "agy", "春天容易下雨。**相关**不代表因果。")
    base = f"/api/rooms/{rid}"
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:

        def ask(path, answer, **fields):
            h.factory.answers = [answer]
            client.post(base + path, json=fields).raise_for_status()
            for _ in range(160):
                state = client.get("/api/state", params={"room": rid}).json()
                if rid not in state["jobs"]:
                    break
                time.sleep(0.02)
            last = state["messages"][-1]
            assert last["body"] == answer and last["kind"] == "explanation"
            return last

        first = "原先的解释"
        if kind in ("全文", "选句"):
            a = ask(f"/messages/{original}/explain", first, selection="相关" if kind == "选句" else None)
        elif kind in ("回报", "回报选句"):
            report = make_report(h, rid, tmp_path, "原任务")
            if kind == "回报选句":
                a = ask(f"/messages/{report}/explain", first, selection="原任务的最终风险")
            else:
                a = ask(f"/reports/{report}/explain", first)
        elif kind == "阶段总结":
            a = {"id": h.add(rid, "codex", first, "explanation", title="阶段总结")}
        else:
            a = ask("/explain", first)
        h.add(rid, "user", "新问题甲乙丙")
        h.add(rid, "codex", "后来讨论了无关话题")
        path = f"/messages/{a['id']}/reexplain"
        assert client.post(base.replace(rid, other) + path).status_code == 400
        assert client.post(f"{base}/messages/{original}/reexplain").status_code == 400
        assert client.post(base + path, json={"feedback": "字" * 4001}).status_code == 422
        assert client.post(base + path, json={"target": "agy"}).status_code == 422
        b = ask(path, "第二版讲解", feedback="请举个生活中的例子")
        who, prompt, *_ = h.factory.calls[-1]
        assert who == ("agy" if kind in ("全文", "选句") else "codex")
        assert first in prompt and "请举个生活中的例子" in prompt
        assert "后来讨论了无关话题" not in prompt and "新问题甲乙丙" not in prompt
        assert b["contextInfo"]["reexplains"] == a["id"]
        if kind in ("全文", "选句"):
            assert b["replyTo"]["id"] == original
            if kind == "选句":
                assert b["replyTo"]["excerpt"] == "相关" and "【用户选中的原句】\n相关\n" in prompt
            else:
                assert "春天容易下雨" in prompt and b["title"] == "发言解释"
        elif kind == "回报":
            assert b["replyTo"]["id"] == report and "原任务的工作日志" in prompt
        elif kind == "回报选句":
            assert b["replyTo"]["excerpt"] == "原任务的最终风险"
            assert "原任务的工作日志" not in prompt and "【用户选中的原句】" in prompt
        else:
            assert "春天容易下雨" in prompt
        c = ask(f"/messages/{b['id']}/reexplain", "第三版讲解")
        prompt = h.factory.calls[-1][1]
        assert c["contextInfo"]["reexplains"] == b["id"]
        assert c["contextInfo"]["summaryAnchor"] == a["id"]
        assert "第二版讲解" in prompt and "请举个生活中的例子" not in prompt
        assert "后来讨论了无关话题" not in prompt and "新问题甲乙丙" not in prompt
        assert not any(m["kind"] == "decision" for m in db.messages(rid))


def test_queued_retry_can_be_cancelled_or_run_after_chat(tmp_path):
    db = Store(tmp_path)
    cli = Fake()
    cli.wait = True
    hub = Hub(db, cli)
    rid = db.rooms()[0]["id"]
    original = hub.add(rid, "agy", "请区分频率和强度。")
    mid = hub.add(rid, "agy", "之前的解释", "explanation", related=original, selection="频率")
    root = f"/api/rooms/{rid}"
    path = f"{root}/messages/{mid}/reexplain"
    with TestClient(
        make_app(hub=hub, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:
        client.post(root + "/talk", json={"text": "@Codex 回答另一个问题"}).raise_for_status()
        for _ in range(150):
            if cli.calls:
                break
            time.sleep(0.02)
        assert client.post(path, json={"feedback": "撤回这句"}).json()["queued"]
        assert client.post(path).status_code == 400
        client.post(root + "/control/cancel-explanation").raise_for_status()
        assert client.post(path, json={"feedback": "举个例子"}).json()["queued"]
        assert len(cli.calls) == 1
        client.portal.call(cli.block.set)
        for _ in range(150):
            state = client.get("/api/state").json()
            if not state["jobs"]:
                break
            time.sleep(0.02)
        assert not state["jobs"] and [call[0] for call in cli.calls] == ["codex", "agy"]
        assert "举个例子" in cli.calls[-1][2] and "撤回这句" not in cli.calls[-1][2]
        assert state["messages"][-1]["replyTo"]["excerpt"] == "频率"
        assert state["continueFrom"] == state["messages"][-2]["id"]


def test_retry_buttons_keep_draft_and_previous_answer(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1220, "height": 850})
        calls = []
        page.on("request", lambda r: calls.append(r.post_data_json) if r.url.endswith("/reexplain") else None)
        page.goto(local)
        expect(page.locator("#roomName")).not_to_be_empty()
        page.locator("#draft").fill("请看一下这道题")
        page.locator("#send").click()
        expect(page.locator("#log article.codex")).to_have_count(1)
        expect(page.locator("#controls")).to_be_empty(timeout=14000)
        page.locator("#explain").click()
        rows = page.locator("#log .retry-actions")
        expect(rows).to_have_count(1)
        page.locator("#draft").fill("我还没说完")
        rows.first.get_by_text("重新解释", exact=True).click()
        expect(rows).to_have_count(2)
        assert calls == [{"feedback": ""}]
        page.set_viewport_size({"width": 390, "height": 830})
        rows.last.get_by_text("补充反馈").click()
        box = page.locator(".retry-dialog")
        expect(box).to_be_visible()
        assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        box.locator("textarea").fill("不要发送")
        page.keyboard.press("Escape")
        expect(box).to_have_count(0)
        assert len(calls) == 1
        rows.last.get_by_text("补充反馈").click()
        box.locator("textarea").fill("换个例子")
        box.get_by_text("重新解释", exact=True).click()
        expect(rows).to_have_count(3)
        expect(rows.last).to_contain_text("上一版 #")
        expect(page.locator("#draft")).to_have_value("我还没说完")
        assert calls[-1] == {"feedback": "换个例子"}
        browser.close()
