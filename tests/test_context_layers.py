import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from room.app import make_app
from room.cli import Codex
from room.context_layers import Layers
from room.dialogue import Hub
from room.memory import Entry
from room.semantic import SemanticIndex, sources
from room.materials import relevant
from room.store import Store


def setup(tmp_path):
    db = Store(tmp_path)
    return Hub(db), db.rooms()[0]["id"]


def layer(h, rid, query, scores=None):
    return Layers(h.memory, rid, h.store.messages(rid), h.library.catalog(rid), query, scores or {})


def test_validity_excludes_old_sources_and_separates_opinions(tmp_path):
    h, rid = setup(tmp_path)
    mid = h.add(rid, "user", "旧条款仅限蓝色芯片")
    first = h.memory.save(rid, Entry(kind="rule", title="芯片要求", body="旧条款仅限蓝色芯片", sources=[mid]))
    newer = h.memory.save(
        rid, Entry(kind="rule", title="新条款", body="只采用新的规格", sources=[]), base=first
    )
    viewpoint = h.add(rid, "agy", "我建议激活橙色方案。")
    opinion = h.memory.save(
        rid, Entry(kind="rule", title="橙色方案", body="尚未认可的具体提议", sources=[viewpoint])
    )
    h.add(rid, "user", "讨论环境边界")
    current = layer(h, rid, "材料")
    record = current.history()
    text, ids = current.memory_text(h.memory, rid)
    assert newer in ids and first not in ids and opinion not in ids
    assert "旧条款仅限蓝色芯片" not in text + record
    assert "尚未认可的具体提议" not in text and "Antigravity 的观点" in text
    assert "尚未认可的具体提议" in current.read("memory", opinion, 0)
    assert "相关记忆已被" in current.read("message", mid, 0)
    assert current.trace["index"] == [opinion] and current.trace["fixed"] == [newer]
    with pytest.raises(ValueError):
        current.read("memory", first, 0)
    archive = layer(h, rid, "请回顾旧版蓝色芯片要求")
    assert "旧条款仅限蓝色芯片" in archive.history()
    assert archive.validity.supersedes[newer] == [first]
    other = h.store.create("隔离")
    isolated = layer(h, other, "蓝色")
    isolated.history()
    with pytest.raises(ValueError):
        isolated.read("message", mid, 0)
    h.store.db.close()


def test_opposite_wording_and_semantic_conflicts_need_user(tmp_path):
    h, rid = setup(tmp_path)
    original = h.memory.save(rid, Entry(kind="rule", title="边界", body="不允许微调模型"))
    change = h.memory.remember(rid, Entry(kind="rule", title="新的想法", body="允许微调模型"), "auto")
    items = h.memory.entries(rid)
    assert items[0]["id"] == change and items[0]["status"] == "pending" and items[0]["related"] == [original]
    assert h.memory.prompt(rid, [])[1] == [original]
    current = h.memory.save(
        rid, Entry(kind="rule", title="变更", body="允许微调模型"), base=change, replace=original
    )
    assert h.memory.prompt(rid, [])[1] == [current]
    h.store.db.close()


@pytest.mark.asyncio
async def test_historical_documents_are_readable_but_not_recommended(tmp_path):
    h, rid = setup(tmp_path / "db")
    old = h.save_discussion(rid, body="# 模型（v0.1）\n\n主张仅使用旧参数的实现。", author="codex")
    new = h.save_discussion(rid, body="# 模型（v0.2）\n\n新的参数和公式。", author="agy")
    prior = h.save_discussion(rid, body="# 先前原则\n\n这条过时要求不可默认注入。", author="agy")
    db = h.store.db
    db.execute(
        "INSERT INTO proposals(base,author,body,status,created,room) VALUES(0,'user',?,'active',1,?)",
        (f"本约定取代旧版 #{prior['file']}", rid),
    )
    db.commit()
    view = layer(h, rid, "参数")
    old_files = view.validity.old_files
    assert old["file"] in old_files and new["file"] not in old_files and prior["file"] in old_files
    text, _ = h.library.prepare(rid, tmp_path / "a", [], question="参数", old_files=old_files)
    assert "仅使用旧参数" not in text and "过时要求不可" not in text and "新的参数" in text
    assert "仅使用旧参数" in (tmp_path / "a" / f"{old['file']}.txt").read_text(encoding="utf8")
    specified, _ = h.library.prepare(rid, tmp_path / "b", [old["file"]], old_files=old_files)
    assert "仅使用旧参数" in specified and "历史资料" in specified
    h.library.set_usage(rid, old["file"], "current")
    assert old["file"] not in layer(h, rid, "参数").validity.old_files
    h.library.set_usage(rid, new["file"], "history")
    assert new["file"] in layer(h, rid, "参数").validity.old_files
    await h.close()


def test_semantic_document_localization_and_revision_rejection():
    body = "开头" * 3500 + "【PDF 第 41 页】the exact answer within the target paragraph"
    docs = [(1, "paper.pdf", body), (2, "名称.md", "提及空间和时间")]
    scores = {("file", 1): {"revision": 1, "score": 0.8, "spans": [[7013, 7040]]}}
    hit = relevant(docs, "如何发生？", "", vectors=scores)[0]
    assert "the exact answer" in hit["text"] and "第 41 页" in hit["location"] and hit["via"] == "多语语义"
    assert not relevant(docs, "如何发生？", "", vectors=scores, revisions={1: 2})
    assert relevant(docs, "查资料 #2", "", vectors=scores)[0]["id"] == 2


@pytest.mark.asyncio
async def test_context_tool_only_exposes_scoped_public_content(tmp_path):
    h, rid = setup(tmp_path / "db")
    mid = h.add(rid, "user", "原文" + "甲" * 9500 + "末尾")
    h.add(rid, "system", "私密错误", "error")
    h.memory.save(rid, Entry(kind="reference", title="索引", body="补充材料"))
    view = layer(h, rid, "原文")
    view.history()
    view.memory_text(h.memory, rid)
    cli = Codex(lambda *_: None)
    cli.read_context = view.read
    cli.library = tmp_path
    cli.thread, cli.turn = "T", "r"
    params = {
        "threadId": "T",
        "turnId": "r",
        "tool": "read_context",
        "arguments": {"kind": "message", "id": mid, "offset": 9000},
    }
    output = await cli.library_call(params)
    assert output["success"] and "末尾" in str(output)
    assert view.trace["read"] == [params["arguments"]]
    for overrides in (
        {"threadId": "stale"},
        {"arguments": {"kind": "message", "id": mid + 1}},
        {"arguments": {"kind": "message", "id": mid, "path": "file"}},
        {"arguments": {"kind": "memory", "id": 999}},
    ):
        assert not (await cli.library_call({**params, **overrides}))["success"]
    cli.write = True
    assert not (await cli.library_call(params))["success"]
    await h.close()


@pytest.mark.asyncio
async def test_index_is_incremental_and_invalidated(tmp_path, monkeypatch):
    h, rid = setup(tmp_path)
    db = h.store
    other = db.create("其他群")
    secret = h.add(other, "user", "其他群内容")
    h.add(rid, "user", "第一条")
    f = await h.library.upload(rid, "草稿.txt", b"not published")
    doc = h.save_discussion(rid, body="# 讨论稿\n\n## 1. 结论\n\n第一稿", author="agy")
    mid = h.memory.save(rid, Entry(kind="rule", title="限制", body="采用本机接口"))
    index = SemanticIndex(tmp_path)
    index.model = tmp_path
    planned, count = index._plan(rid)
    assert count == 3 and not any(
        s.key == secret and s.kind == "message" or s.kind == "file" and s.key == f["id"] for s in planned
    )
    assert not any(s.body == "其他群内容" for s in sources(db.db, rid))
    with sqlite3.connect(index.path) as cache:
        cache.executemany(
            "INSERT INTO vectors VALUES(?,?,?,?,?,?,?)",
            [(rid, s.kind, s.key, s.revision, index.model_id, "[]", b"") for s in planned],
        )
    assert not index._plan(rid)[0]
    h.memory.archive(rid, mid)
    h.revise_discussion(rid, doc["id"], 1, section="1", body="## 1. 结论\n\n第二稿")
    changed, _ = index._plan(rid)
    assert [(s.key, s.revision) for s in changed if s.kind == "file"] == [(doc["file"], 2)]
    assert cache.execute("select count(*) from vectors where kind='memory'").fetchone()[0] == 0
    cache.close()

    async def failing(*a, **k):
        raise RuntimeError("模型断开")

    index.ready = True
    monkeypatch.setattr(index, "_encode", failing)
    assert await index.search(rid, "本机") == {} and index.state(rid)["status"] == "offline"
    await index.close()
    await h.close()


def test_manual_scope_search_api(tmp_path):
    h, rid = setup(tmp_path)
    other = h.store.create("另一个房间")
    h.add(other, "user", "旧题不能被找到")
    m = h.memory.save(rid, Entry(kind="goal", title="旧题", body="早期设想"))
    h.memory.save(rid, Entry(kind="goal", title="现行版", body="更新后的项目"), base=m)
    h.add(rid, "user", "现行版的问题")
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as c:
        api = f"/api/rooms/{rid}/context/search"
        assert not c.post(api, json={"query": "旧题"}).json()["past"]
        found = c.post(api, json={"query": "旧题", "history": True}).json()
        assert found["past"][0]["id"] == m and not found["messages"]
        assert c.post(api, json={"query": "现行版"}).json()["memory"][0]["title"] == "现行版"
        assert c.post(api, json={"query": "现行版", "room": other}).status_code == 422


def test_context_panel_and_memory_policy(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1370, "height": 920})
        page.set_default_timeout(12000)
        page.goto(local)
        page.locator("#toggleInfo").click()
        page.locator("#memoryTab").click()
        page.locator("#memoryPane .heading [data-do=memoryNew]").click()
        page.locator("#memTitle").fill("需求理论")
        page.locator("#memBody").fill("研究需求与选择之间的联系")
        page.locator("#memAuthority").select_option("opinion")
        page.locator("#memDelivery").select_option("relevant")
        page.locator("[data-do=memorySave]").click()
        expect(page.locator("#memoryList")).to_contain_text("按需展开")
        page.locator("#draft").fill("@Codex 需求理论")
        page.locator("#send").click()
        page.locator("#log .receipt-badge").click()
        expect(page.locator("#modal")).to_contain_text("按话题展开")
        if folder := os.environ.get("HEYi_PREVIEW"):
            page.screenshot(path=str(Path(folder) / "layer-receipt.png"))
        page.keyboard.press("Escape")
        page.locator("#memoryPane [data-do=contextSearch]").click()
        page.locator("#contextQuery").fill("需求理论")
        page.locator("#contextQuery").press("Enter")
        expect(page.locator("#contextResults")).to_contain_text("需求理论")
        expect(page.locator("#contextResults")).to_contain_text("历史发言")
        if folder := os.environ.get("HEYi_PREVIEW"):
            page.screenshot(path=str(Path(folder) / "layer-search.png"))
        page.set_viewport_size({"width": 390, "height": 745})
        assert page.locator("#modal").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        page.locator("#contextResults [data-do=memoryEdit]").first.click()
        expect(page.locator("#memAuthority")).to_have_value("opinion")
        page.keyboard.press("Escape")
        browser.close()
