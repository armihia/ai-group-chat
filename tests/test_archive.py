import sqlite3

import pytest
from fastapi.testclient import TestClient

from room.app import make_app
from room.archive import archive_intent
from room.charter import Charter
from room.dialogue import Hub
from room.store import Store, Settings, Choice
from test_discussion import Drivers


def test_intent_for_explicit_room_archiving():
    for msg in (
        "记录到文档和约定@Antigravity",
        "@Codex 请把刚才的定稿保存到讨论文档并写入本群约定",
        "记录到讨论文档和本讨论室约定",
    ):
        assert archive_intent(msg) == (True, False)
    assert archive_intent("记录到文档库") == (False, False)
    assert archive_intent("请整理一份讨论文档放入文档库 @Claude") == (False, True)
    for msg in (
        "为什么不能记录到文档和约定？",
        "先别记录到文档和约定",
        "记录到文档和全局约定",
        "`记录到文档和约定`",
        "> 记录到文档和约定",
        "存为开工文档",
    ):
        assert archive_intent(msg) is None


def test_legacy_migration_and_separate_ballots(tmp_path):
    db = sqlite3.connect(tmp_path / "example.db")
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE proposals(id INTEGER PRIMARY KEY, base INTEGER NOT NULL, author TEXT NOT NULL,
         body TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
    INSERT INTO proposals VALUES (1,0,'user','全局原文','active',0);
    """)
    charter = Charter(db)
    assert charter.current()["id"] == 1 and charter.current("a")["id"] == 0
    global_pid = charter.propose(1, "user", "全局下一版")
    a = charter.propose(0, "user", "同名提案", room="a")
    b = charter.propose(0, "user", "同名提案", room="b")
    with pytest.raises(ValueError):
        charter.propose(0, "user", "修订", replace=a, room="b")
    with pytest.raises(ValueError):
        charter.dismiss(a, "b")
    for voter in ("user", "codex", "agy"):
        charter.cast(a, voter, True, "认可", "a")
    assert not charter.current("a")["body"] and "同名提案" not in charter.instructions("codex", "a")
    charter.cast(a, "claude", True, "认可", "a")
    assert "同名提案" in charter.instructions("codex", "a") and "同名提案" not in charter.instructions(
        "codex", "b"
    )
    assert charter.current()["id"] == 1 and charter.missing(global_pid)[0] == "user"
    for voter in ("user", "codex", "agy", "claude"):
        charter.cast(global_pid, voter, True, "认可")
    assert charter.current("a")["id"] == a and charter.current()["id"] == global_pid
    assert charter.pending(b, "b")["status"] == "pending"
    assert len(charter.snapshot("a")["versions"]) == 1
    assert len(Charter(db).snapshot()["versions"]) == 2
    db.close()


def test_archive_by_chat_is_exact_idempotent_and_private(tmp_path):
    db = Store(tmp_path)
    h = Hub(db, Drivers())
    rid = db.rooms()[0]["id"]
    other = db.create("其他群")
    original = "**判断** 仅在本群使用。\n\n### 原则（定稿版）\n\n1. 保留 $x^2$\n\n### 待验证\n保留边界。"
    source = db.append(rid, "agy", original)
    path = f"/api/rooms/{rid}"
    elsewhere = f"/api/rooms/{other}"
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as c:
        result = c.post(path + "/talk", json={"text": "记录到文档和约定@Antigravity"})
        assert result.is_success, result.text
        receipt = result.json()
        state = c.get("/api/state", params={"room": rid}).json()
        assert not state["work"] and not state["jobs"] and not h.factory.calls
        m = next(m for m in state["messages"] if m["id"] == receipt["id"])
        assert m["kind"] == "discussion" and m["related"] == source and m["author"] == "agy"
        assert m["body"] == original and m["title"] == "原则（定稿版）"
        assert state["library"][0]["name"] == "原则（定稿版）.md"
        fid = receipt["file"]
        assert c.get(path + f"/library/{fid}").content == original.encode()
        (draft,) = state["roomCharter"]["versions"]
        assert draft["id"] == receipt["proposal"] and draft["votes"] == {} and draft["status"] == "pending"
        assert not state["charter"]["versions"] and not state["roomCharter"]["current"]["body"]
        assert c.post(path + "/archive", json={"source": source, "propose": True}).json()["existing"]
        assert c.post(path + "/talk", json={"text": "记录到文档和约定@Antigravity"}).json()["id"] == m["id"]
        assert len(h.library.catalog(rid)) == 1 and len(h.charter.snapshot(rid)["versions"]) == 1
        for action in ("approve", "dismiss"):
            assert c.post(elsewhere + f"/charter/{draft['id']}/{action}").status_code == 400
        assert not c.get("/api/state", params={"room": other}).json()["roomCharter"]["versions"]
        assert c.post(elsewhere + "/archive", json={"source": source}).status_code == 400
        assert c.get(elsewhere + f"/library/{fid}").status_code == 400
        assert (
            c.post(path + "/execute", json={"document": m["id"], "project": "x", "confirm": True}).status_code
            == 400
        )
        db.append(rid, "codex", "这条不是要保存的内容")
        reply = c.post(path + "/talk", json={"text": "保存到讨论文档", "reply_to": source})
        assert reply.json()["id"] == m["id"] and not h.factory.calls
        failed = c.post(
            path + "/archive",
            json={"title": "不可提交", "body": "资料", "propose": True, "clause": "大" * 8000},
        )
        assert failed.status_code == 400
        assert len(h.library.catalog(rid)) == 1 and all(m["title"] != "不可提交" for m in db.messages(rid))
    new = Hub(Store(tmp_path))
    assert new.library.file(rid, fid)["content"] == original.encode()
    assert new.charter.snapshot(rid)["versions"][0]["status"] == "pending"
    new.store.db.close()


@pytest.mark.asyncio
async def test_member_proposal_and_room_context(tmp_path):
    db = Store(tmp_path)
    cfg = Settings(claude=Choice(model="claude-test"))
    rid = db.create("本群", cfg)
    other = db.create("别群", cfg)
    drivers = Drivers()
    h = Hub(db, drivers)
    drivers.reply = "请审议。\n```本群约定\n群内专用约定甲\n```"
    h.start(rid, "chat", targets=["agy"])
    await h.discussions[rid].task
    item = h.charter.snapshot(rid)["versions"][0]
    assert item["author"] == "agy" and not h.charter.snapshot()["versions"]
    h.start(rid, "vote", document=item["id"])
    await h.discussions[rid].task
    assert h.charter.current(rid)["body"] == "群内专用约定甲"
    assert h.charter.current()["id"] == 0 and h.charter.current(other)["id"] == 0
    assert all("本讨论室使用" in prompt for _, prompt, _ in drivers.calls[-3:])
    drivers.reply = "收到"
    for room in (rid, other):
        h.start(room, "chat", targets=["codex"])
        await h.discussions[room].task
        assert ("群内专用约定甲" in drivers.calls[-1][1]) == (room == rid)
    drivers.reply = "# 试验纪要\n\n正文"
    h.start(rid, "archive", target="agy", instruction="整理我刚才的结论", propose_archive=True)
    await h.discussions[rid].task
    assert not drivers.calls[-1][2] and "整理我刚才的结论" in drivers.calls[-1][1]
    assert h.library.catalog(rid)[0]["name"] == "试验纪要.md"
    latest = h.charter.snapshot(rid)["versions"][0]
    assert (
        latest["status"] == "pending" and "群内专用约定甲" in latest["body"] and "试验纪要" in latest["body"]
    )
    await h.close()
