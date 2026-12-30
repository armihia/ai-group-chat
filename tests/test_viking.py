from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from room.context_layers import Layers
from room.dialogue import Hub
from room.memory import Entry
from room.semantic import sources
from room.store import Store
from room.validity import wants_history
from room.viking import VikingPlanner


@pytest.fixture
def room(tmp_path):
    db = Store(tmp_path / "db")
    try:
        yield Hub(db), db.rooms()[0]["id"]
    finally:
        db.db.close()


def layer(room, query, vectors=None, **options):
    hub, rid = room
    return Layers(
        hub.memory, rid, hub.store.messages(rid), hub.library.catalog(rid), query, vectors or {}, **options
    )


def pad(room):
    hub, rid = room
    for _ in range(4):
        hub.add(rid, "agy", "其他主题" * 1400)


def test_quoted_opinion_is_only_in_original(room):
    hub, rid = room
    quote = "> 必须移除红色开关\n\n这和预期符合吗？"
    mid = hub.add(rid, "user", quote)
    code = hub.add(rid, "user", "```md\n必须移除红色开关\n```")
    indexed = {s.key: s for s in sources(hub.store.db, rid) if s.kind == "message"}
    assert code not in indexed
    assert indexed[mid].body == "这和预期符合吗？" and indexed[mid].revision == 2
    stale = {("message", mid): {"score": 0.98, "revision": 1, "spans": [[0, 8]]}}
    view = layer(room, "红色开关", stale)
    assert not view.episodes()
    assert "引用及代码块不代表用户主张" in view.history()
    assert quote in view.read("message", mid, 0)
    assert quote in layer(room, f"消息 #{mid}").episodes()[0]["text"]
    pad(room)
    hub.add(rid, "user", "核对预期")
    assert "红色开关" not in layer(room, "预期").history()


def test_negative_intent_blocks_old_goals_and_materials(room, tmp_path):
    hub, rid = room
    mid = hub.add(rid, "user", "失效的拍号是七拍")
    original = hub.memory.save(rid, Entry(kind="rule", title="拍号", body="七拍", sources=[mid]))
    hub.memory.save(rid, Entry(kind="rule", title="拍号", body="四拍"), base=original)
    doc = hub.save_discussion(rid, body="# 原始版本\n\n实验使用七拍节奏。", author="agy")
    hub.library.set_usage(rid, doc["file"], "history")
    query = f"上轮建议回顾旧版 v0.7，资料 #{doc['file']} 的七拍节奏"
    assert wants_history(query)
    for i, intent in enumerate(
        ("不要再按旧版 v0.7 来", f"不引用旧稿 #{doc['file']}", "只看最新版本", "继续设计")
    ):
        view = layer(room, query, intent=intent)
        assert not wants_history(intent)
        assert "失效的拍号" not in view.history()
        report, _ = hub.library.prepare(
            rid,
            tmp_path / str(i),
            [],
            question=query,
            old_files=view.validity.old_files,
            history=wants_history(intent),
            intent=intent,
        )
        assert "实验使用七拍节奏" not in report
    assert "失效的拍号" in layer(room, query, intent="请回顾旧版").history()


def test_topic_terms_and_distant_evidence_can_both_reach_context(room):
    hub, rid = room
    scores = {}
    intro = "复算中发现了罕见的双峰偏移，原假设不成立。"
    body = intro + "背景" * 600 + "上界只在恒温条件下适用。"
    key = hub.add(rid, "claude", body)
    scores["message", key] = {"score": 0.58, "spans": [[len(body) - 12, len(body)]]}
    for _ in range(8):
        other = hub.add(rid, "agy", "复算过程正常。")
        scores["message", other] = {"score": 0.73}
    pad(room)
    hub.add(rid, "user", "请查前面的说法")
    view = layer(room, "复算的时候出现双峰偏移是什么原因", scores)
    assert view.episodes()[0]["id"] == key
    candidates, _, _ = view._parts()
    chosen = candidates[0]["overview"]
    assert intro in chosen and " … " in chosen and "恒温条件" in chosen
    assert len(chosen) <= 460


@pytest.mark.asyncio
async def test_role_budgets_keep_pinned_context_and_focus(room, tmp_path):
    hub, rid = room
    fixed = hub.memory.save(rid, Entry(kind="rule", title="硬要求", body="只用已有接口"))
    long = hub.add(rid, "codex", "无" * 1100 + "中间命中的关键证据" + "无" * 30)
    other = hub.add(rid, "agy", "另一段证据")
    pad(room)
    hub.add(rid, "user", "请核对证据")
    scores = {
        ("message", long): {"score": 0.98, "spans": [[1100, 1109]]},
        ("message", other): {"score": 0.6},
    }
    planner = VikingPlanner(tmp_path)
    planner.start()
    for role, detailed, budget in [
        ("主提人", True, 3600),
        ("复核", True, 4600),
        ("旁听", False, 3200),
        ("讨论", False, 2200),
    ]:
        current = layer(room, "来源", scores, role=role, detailed=detailed)
        plain = current.history()
        if not planner.version:
            assert await current.assembled_history(planner) == plain
            assert current.trace["plannerFallback"] == "未安装"
        planner.version = "test"
        planner.allocate = AsyncMock(
            return_value={"entries": [[0, "abstract"], [1, "uri"]], "stats": {"max_tokens": budget}}
        )
        body = await current.assembled_history(planner)
        assert planner.allocate.call_args.args[1] == budget
        assert "中间命中的关键证据" in body and "另一段证据" not in body
        assert "仅索引" in body and "另一段证据" in current.read("message", other, 0)
        assert "plannerFallback" not in current.trace
        text, keys = current.memory_text(hub.memory, rid)
        assert "只用已有接口" in text and fixed in keys
        assert "只用已有接口" not in str(planner.allocate.call_args.args)
    await planner.close()


@pytest.mark.asyncio
async def test_official_planner_keeps_minority_and_removes_duplicates(room):
    planner = VikingPlanner(Path(__file__).resolve().parents[1] / ".data")
    if not (planner.runtime / "openviking").is_dir():
        pytest.skip("未安装可选 OpenViking 运行环境")
    hub, rid = room
    hub.add(rid, "user", "请判断改动是否会影响复算")
    minority = hub.add(rid, "claude", "拍号复算有分歧，不能假设撤销能倒转时间。")
    for _ in range(7):
        hub.add(rid, "agy", "拍号复算得出相同结果。")
    pad(room)
    hub.add(rid, "user", "对照拍号复算")
    view = layer(room, "拍号复算")
    assert "倒转时间" not in view.history()
    try:
        planner.start()
        await planner.task
        assert planner.version, planner.error
        record = await view.assembled_history(planner)
        assert "倒转时间" in record and record.count("得出相同结果") == 1
        assert minority in [x["id"] for x in view.trace["history"] if x["tier"] != "uri"]
        trace = view.trace["planner"]
        assert trace["deduped"] == 6
        assert trace["used_tokens"] <= trace["max_tokens"]
        assert "viking://" not in record
    finally:
        await planner.close()
