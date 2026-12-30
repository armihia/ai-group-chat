import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from room.app import make_app
from room.dialogue import Hub, reply_context
from room.store import Choice, Settings, Store
from test_room import Fake


def test_explain_original_by_id_uses_one_copy_and_keeps_continuation(tmp_path):
    db = Store(tmp_path)
    cli = Fake()
    hub = Hub(db, cli)
    rid = db.create("解释长消息", Settings(summary_member="codex"))
    other = db.create("另一个群")
    text = "原发言开头。" + "证据。" * 9000 + "最后一个条件。"
    original = db.append(rid, "agy", text)
    own = db.append(rid, "user", "我的发言")
    latest = db.append(rid, "codex", "最近的新话题")
    db.discussion_finished(rid, latest, True)
    path = f"/api/rooms/{rid}/messages/{original}/explain"
    with TestClient(
        make_app(hub=hub, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:
        form = {"selection": None}
        assert client.post(path, json={}).status_code == 422
        assert client.post(path.replace(rid, other), json=form).status_code == 400
        assert client.post(f"/api/rooms/{rid}/messages/{own}/explain", json=form).status_code == 400
        assert not cli.calls
        assert client.post(path, json=form).is_success
        for _ in range(120):
            state = client.get("/api/state", params={"room": rid}).json()
            if rid not in state["jobs"]:
                break
            time.sleep(0.02)
        assert len(cli.calls) == 1 and cli.calls[0][0] == "agy"
        prompt = cli.calls[0][2]
        assert prompt.count(text) == 1 and "最近的新话题" not in prompt
        msg = state["messages"][-1]
        assert msg["title"] == "发言解释" and msg["replyTo"]["id"] == original
        assert len(msg["replyTo"]["excerpt"]) <= 600 and not msg["replyTo"].get("selected")
        assert state["continueFrom"] == latest


def test_explain_uses_author_and_selected_passage_and_keeps_continuation(tmp_path):
    db = Store(tmp_path)
    cli = Fake()
    hub = Hub(db, cli)
    cfg = Settings(
        summary_member="codex",
        summary_model="arbitrary-model",
        agy=Choice(model="gemini-high", effort="high"),
    )
    rid = db.create("解释测试", cfg)
    other = db.create("其他讨论室")
    old = db.append(rid, "agy", "有一条结论。\n\n这是**相关**，不等于因果。\n\n这个假设还需验证。")
    own = db.append(rid, "user", "我的问题")
    latest = db.append(rid, "codex", "后来的另一个话题")
    db.discussion_finished(rid, latest, True)
    root = f"/api/rooms/{rid}"
    path = f"{root}/messages/{old}/explain"
    part = "相关，不等于因果"
    with TestClient(
        make_app(hub=hub, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:

        def idle():
            for _ in range(120):
                state = client.get("/api/state", params={"room": rid}).json()
                if rid not in state["jobs"]:
                    return state
                time.sleep(0.02)
            raise AssertionError("未能结束发言")

        assert client.post(path, json={"selection": " "}).status_code == 422
        assert client.post(path, json={"selection": "从没说过的话"}).status_code == 400
        assert client.post(path, json={"selection": part, "member": "codex"}).status_code == 422
        assert (
            client.post(f"{root}/messages/{own}/explain", json={"selection": "我的问题"}).status_code == 400
        )
        assert client.post(path.replace(rid, other), json={"selection": part}).status_code == 400
        assert not cli.calls
        assert client.post(path, json={"selection": part}).is_success
        state = idle()
        assert len(cli.calls) == 1
        name, folder, prompt, write, model, effort = cli.calls[0]
        assert (name, model, effort, write) == ("agy", "gemini-high", "high", False)
        assert f"你的原消息 #{old}" in prompt and f"【用户选中的原句】\n{part}" in prompt
        assert "后来的另一个话题" not in prompt and "【通俗总结】" not in prompt
        msg = state["messages"][-1]
        assert msg["kind"] == "explanation" and msg["author"] == "agy" and msg["replyTo"]["excerpt"] == part
        assert msg["replyTo"]["id"] == old and state["continueFrom"] == latest
        assert (
            client.post(root + "/talk", json={"text": "具体说一下", "selection": part}).status_code == 400
        )
        assert client.post(
            root + "/talk", json={"text": "@全体成员 解释下", "reply_to": old, "selection": part}
        ).is_success
        state = idle()
        assert [c[0] for c in cli.calls] == ["agy", "agy"]
        assert f"以下选句回复】\n{part}" in cli.calls[-1][2]
        assert "有一条结论" not in reply_context(db.reply_to(rid, old, part), "具体说一下")
        assert client.post(root + "/members/agy", json={"enabled": False}).is_success
        assert client.post(path, json={"selection": part}).status_code == 400
        assert len(cli.calls) == 2
    reopened = Store(tmp_path)
    linked = [m["replyTo"] for m in reopened.messages(rid) if m.get("replyTo")]
    assert [r["excerpt"] for r in linked] == [part, part]
    assert all(r["id"] == old and r["selected"] for r in linked)
    reopened.db.close()


@pytest.mark.asyncio
async def test_selection_survives_live_reply(tmp_path):
    db = Store(tmp_path)
    cli = Fake()
    hub = Hub(db, cli)
    rid = db.rooms()[0]["id"]
    original = db.append(rid, "codex", "第一句。这里是重点。最后一句。")
    source = db.reply_to(rid, original, "这里是重点")
    cli.wait = True
    hub.start(rid, "chat", targets=["codex"])
    job = hub.discussions[rid]
    for _ in range(80):
        if cli.calls:
            break
        await asyncio.sleep(0.01)
    assert await job.insert("这里为什么？", False, False, guide=True, reply_to=source) == "steered"
    assert "这里是重点" in cli.sent[-1] and "第一句" not in cli.sent[-1]
    cli.block.set()
    await job.task
    assert db.messages(rid)[1]["replyTo"]["excerpt"] == "这里是重点"
    await hub.close()


def test_queue_selection_after_current_round_and_cancel(tmp_path):
    db = Store(tmp_path)
    rid = db.rooms()[0]["id"]
    cli = Fake()
    hub = Hub(db, cli)
    original = db.append(rid, "agy", "把频率和强度区分开来。")
    root = f"/api/rooms/{rid}"
    path = f"{root}/messages/{original}/explain"
    with TestClient(
        make_app(hub=hub, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:

        def wait_for(f):
            for _ in range(150):
                status = client.get("/api/state").json()
                if f(status):
                    return status
                time.sleep(0.02)
            raise AssertionError("等待状态变化超时")

        cli.wait = True
        assert client.post(root + "/talk", json={"text": "@Codex 继续说"}).is_success
        wait_for(lambda _: bool(cli.calls))
        assert client.post(path, json={"selection": "频率"}).json()["queued"]
        assert client.post(path, json={"selection": "强度"}).status_code == 400
        assert client.post(root + "/control/cancel-explanation").is_success
        assert client.post(path, json={"selection": "强度"}).json()["queued"]
        assert len(cli.calls) == 1
        client.portal.call(cli.block.set)
        final = wait_for(lambda s: not s["jobs"])
        assert [c[0] for c in cli.calls] == ["codex", "agy"]
        assert final["messages"][-1]["replyTo"]["excerpt"] == "强度"
        assert final["continueFrom"] == final["messages"][-2]["id"]
