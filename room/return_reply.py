"""只读查找 Codex 原任务的公开答复。查看与发起新一轮讨论分开处理。"""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING

from . import project_return
from .cli import Json
from .credentials import redact
from .project_history import INTERNAL, ROOM_TEXT, timestamp
from .project_sources import private
from .store import Settings

if TYPE_CHECKING:
    from .dialogue import Hub

# 回到AI群的链接可由 Codex 附在答复末尾，带回群里时不再重复展示。
BACK_LINK = re.compile(r"\[回到(?:AI群|合议)继续讨论\]\(https?://[a-zA-Z0-9.:-]+/#reply/[0-9a-f]{32}/\d+\)")


def origin(hub: Hub, rid: str, note: int):
    cfg = Settings(**hub.store.room(rid)["settings"])
    if not cfg.project_history or not cfg.project_shared:
        raise ValueError("本群未开启旧会话共享，请先在「项目上下文」核对读取范围")
    project, root, native, linked = project_return.source(hub, rid)
    if not note:
        if not linked:
            raise ValueError("请从本群发送到 Codex 的那条记录查看回复")
        return project, root, native, linked, ""
    row = hub.store.db.execute(
        """SELECT s.detail FROM messages m JOIN discussion_steps s ON s.message=m.id
        WHERE m.id=? AND m.room=? AND m.author='system' AND m.kind='note'""",
        (note, rid),
    ).fetchone()
    if not row:
        raise ValueError("这条发送记录不在当前讨论中")
    info = json.loads(row["detail"])
    sid, client = info.get("returnTask"), info.get("client")
    if not sid or not client or (linked and sid != linked) or info.get("returnProject", project) != project:
        raise ValueError("原任务或讨论来源已变化，请从对应的讨论查看回复")
    return project, root, native, sid, client


def imported(hub: Hub, rid: str, sid: str) -> dict[str, int]:
    return dict(
        hub.store.db.execute(
            """SELECT json_extract(s.detail,'$.sourceTurn'), m.id
        FROM discussion_steps s JOIN messages m ON s.message=m.id
        WHERE m.room=? AND m.kind='feedback' AND json_extract(s.detail,'$.sourceTask')=?""",
            (rid, sid),
        )
    )


def answer_text(items: list[Json]) -> str:
    parts = []
    for item in items:
        if item.get("type") != "agentMessage" or item.get("phase") not in ("final_answer", None):
            continue
        value = (item.get("text") or "").partition("<oai-mem-citation>")[0]
        value = redact(BACK_LINK.sub("", value)).strip()
        if value and not INTERNAL.search(value):
            parts.append(value)
    return "\n\n".join(parts)


def response_for(turn: Json, text: str, existing: dict[str, int]) -> Json:
    tid = turn["id"]
    return {
        "turn": tid,
        "text": text,
        "imported": existing.get(tid),
        "time": timestamp(turn.get("completedAt") or turn.get("startedAt")),
        "label": " ".join(text.split())[:72],
    }


async def find(cli, sid: str, client: str, selected: str, existing: dict[str, int]) -> Json:
    """发送记录只能按 clientId 对应。手动选其他答复仅限已绑定的同一条 Codex 任务。"""
    query: Json = {
        "threadId": sid,
        "sortDirection": "desc",
        "limit": 24,
        "itemsView": "summary",
        "deferImages": True,
    }
    cursors: set[str] = set()
    choices: list[Json] = []
    current: Json = {}
    while True:
        page = await cli.call("thread/turns/list", query)
        for turn in page["data"]:
            items = turn.get("items", [])
            if not turn.get("id"):
                continue
            users = [i for i in items if i.get("type") == "userMessage"]
            status = turn.get("status")
            if client:
                if not any(u.get("clientId") == client for u in users):
                    continue
                if selected and selected != turn["id"]:
                    raise ValueError("本次发送与答复不匹配，请重新查看")
                if status in ("failed", "interrupted") and (
                    status == "failed" or turn.get("completedAt") is not None
                ):
                    return {"status": "stopped", "message": "原任务的这轮已中断或失败，没有完整回复。"}
                if status != "completed":
                    return {"status": "running", "message": "Codex 已接手，正在回答。完成后再刷新。"}
            elif (
                status != "completed"
                or not users
                or any(
                    ROOM_TEXT.search(c.get("text") or "")
                    for u in users
                    for c in u.get("content", [])
                    if c.get("type") == "text"
                )
            ):
                continue
            text = answer_text(items)
            if not text or private(text):
                if client:
                    return {"status": "empty", "message": "这轮没有可安全带回的公开答复，请到原任务核对。"}
                continue
            reply = response_for(turn, text, existing)
            if client:
                return {"status": "ready", **reply}
            choices.append({k: reply[k] for k in ("turn", "time", "label", "imported")})
            if (selected and selected == turn["id"]) or (not selected and not current):
                current = reply
        if client and not cursors:
            # 刚发送时可能还没被领取。先查队列，免得把很长的任务翻到底。
            queue = await cli.call("thread/queue/list", {"threadId": sid, "limit": 100})
            if any(r.get("clientUserMessageId") == client for r in queue["data"]):
                return {"status": "queued", "message": "还在原任务队列中，等待 Codex 接收。无需重复发送。"}
        cursor = page.get("nextCursor")
        if not client or not cursor or cursor in cursors:
            break
        cursors.add(cursor)
        query["cursor"] = cursor
    if client:
        return {
            "status": "missing",
            "message": "还没有找到与这次发送对应的答复。请稍后刷新，或到原任务核对。",
        }
    if selected and not current:
        raise ValueError("这条回复已不在最近记录里，请重新选择")
    if not current:
        return {"status": "empty", "message": "这条原任务还没有可选的完整答复。"}
    return {"status": "ready", "choices": choices, **current}


async def read(hub: Hub, rid: str, note: int, turn: str = "") -> Json:
    if not hub.projects.native:
        raise ValueError("当前服务未连接 Codex 原任务")
    binding = origin(hub, rid, note)
    project, root, native, sid, client = binding
    cli = project_return.Codex(lambda *_: None)
    try:
        async with asyncio.timeout(20), cli.connected(hub.store.base, projects=True):
            title = await project_return.verify(cli, root, native, sid)
            result = await find(cli, sid, client, turn, imported(hub, rid, sid))
    except (OSError, RuntimeError, TimeoutError, KeyError) as exc:
        raise ValueError("暂时无法读取 Codex 原任务，请稍后重试") from exc
    if binding != origin(hub, rid, note):
        raise ValueError("项目来源已变化，请重新打开")
    return {"project": project, "task": sid, "title": title, "note": note, **result}


def discuss(
    hub: Hub, rid: str, reply: Json, focus: str, members: list[str], models: dict[str, str]
) -> Json:
    if reply["status"] != "ready":
        raise ValueError(reply["message"])
    sid, tid = reply["task"], reply["turn"]
    if previous := imported(hub, rid, sid).get(tid):
        return {"id": previous, "existing": True}
    if hub.automation.active(rid):
        raise ValueError("请先暂停本群全自动，再围绕原任务回复讨论")
    cfg = Settings(**hub.store.room(rid)["settings"])
    if cfg.rotation == "manual":
        if not members:
            raise ValueError("请至少选择一位发言成员")
        for name in members:
            if reason := hub.reason(rid, name):
                raise ValueError(f"所选成员当前无法发言，{reason}")
    elif members or models:
        raise ValueError("发言安排已变化，请重新查看")
    if redact(focus) != focus:
        raise ValueError("请移除补充里的密钥或密码")

    def record() -> int:
        store = hub.store
        with store.db:
            store.db.execute("BEGIN IMMEDIATE")
            mid = store.append(
                rid,
                "codex",
                reply["text"],
                "feedback",
                related=reply["note"] or None,
                step={"label": "原任务答复", "sourceTask": sid, "sourceTurn": tid},
            )
            if focus:
                store.append(rid, "user", focus)
        hub.sync(rid)
        return mid

    hub.start(rid, "chat", targets=members or None, models=models, record_request=record)
    return {"id": hub.discussions[rid].request_id, "existing": False}
