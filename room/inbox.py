"""汇总各群当前仍要处理的事项。只给出定位信息，点开后按该群最新状态处理。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from . import brief_review
from .cli import Json

if TYPE_CHECKING:
    from .dialogue import Hub


def collect(hub: Hub, rooms: list[Json], rid: str = "", cards: dict[int, Json] | None = None) -> list[Json]:
    db = hub.store.db
    result = []
    waiting = set()
    for room, mid, title, raw in db.execute(
        """SELECT m.room,m.id,m.title,d.detail FROM messages m JOIN decisions d ON d.message=m.id
           WHERE m.kind='decision' AND m.state='pending' ORDER BY m.id DESC"""
    ):
        decision = json.loads(raw)
        questions = decision.get("questions") or [decision]
        kind = (
            "approval"
            if decision.get("approval")
            else "question"
            if decision.get("workTask")
            else "decision"
        )
        result.append(
            {
                "room": room,
                "id": mid,
                "kind": kind,
                "count": len(questions),
                "text": (questions[0].get("question") or title or "查看待处理事项")[:140],
            }
        )
        waiting.add(room)
    for item in rooms:
        key = item["id"]
        flow = hub.automation.view(key)
        if flow and flow["resumable"]:
            result.append(
                {
                    "room": key,
                    "kind": "paused",
                    "text": "暂停时 · " + flow["reason"] if flow["reason"] else "全自动已暂停",
                }
            )
        if key in hub.jobs or (flow and (flow["active"] or flow["resumable"])):
            continue
        last = db.execute(
            """SELECT id,kind,state,title,substr(body,1,110) FROM messages
            WHERE room=? AND kind NOT IN ('availability','note') ORDER BY id DESC LIMIT 1""",
            (key,),
        ).fetchone()
        if last and key not in waiting:
            mid, kind, state, title, body = last
            if kind == "report":
                result.append({"room": key, "id": mid, "kind": "report", "text": title})
            elif kind == "task" and state in ("interrupted", "failed", "cancelled"):
                result.append({"room": key, "id": mid, "kind": "stopped", "text": title or body})
            elif state == "ask" and kind in ("text", "reply", "review"):
                result.append({"room": key, "id": mid, "kind": "mention", "text": body})
            elif kind == "error":
                pending = hub.continuation(key)
                if pending and pending["id"] == mid:
                    result.append({"room": key, "id": mid, "kind": "interrupted", "text": body})
        if key in waiting:
            continue
        card = (
            next(reversed(cards.values()), None)
            if key == rid and cards is not None
            else brief_review.latest(db, key)
        )
        if card and card["status"] in ("ready", "review", "revise"):
            result.append(
                {"room": key, "id": card["id"], "kind": card["status"], "text": card["title"][:140]}
            )
    return result
