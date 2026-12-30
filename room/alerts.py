"""只从已保存的消息生成提醒，流式片段不触发提醒。"""

import json
import sqlite3

from pydantic import BaseModel, ConfigDict

from .cli import Json
from .brief_review import review_cards
from .store import LABELS


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archive_on_close: bool = True
    answer: bool = True
    finished: bool = True
    badge: bool = True
    work: bool = True
    decision: bool = True
    popup: bool = True
    sound: bool = True
    background: bool = False
    preview: bool = False


def preferences(db: sqlite3.Connection) -> Preferences:
    row = db.execute("SELECT preferences FROM alert_settings WHERE id=1").fetchone()
    return Preferences.model_validate_json(row[0]) if row else Preferences()


def save(db: sqlite3.Connection, prefs: Preferences) -> None:
    with db:
        db.execute(
            "INSERT INTO alert_settings VALUES(1,?) ON CONFLICT(id) DO UPDATE SET preferences=excluded.preferences",
            (prefs.model_dump_json(),),
        )


def since(db: sqlite3.Connection, after: int | None, active: set[str] | None = None) -> Json:
    prefs = preferences(db)
    latest = db.execute("SELECT coalesce(max(id),0) FROM alert_events").fetchone()[0]
    result: Json = {"cursor": latest, "settings": prefs.model_dump(), "events": []}
    if after is None or after >= latest:
        return result
    events = []
    for m in db.execute(
        """
        SELECT a.kind AS category,m.id,m.room,m.kind,m.state,m.author,m.title,m.related,
            substr(m.body,1,180) AS excerpt,r.name AS room_name,s.detail AS step,d.detail AS decision
        FROM alert_events a JOIN messages m ON m.id=a.message JOIN rooms r ON r.id=m.room
        LEFT JOIN discussion_steps s ON s.message=m.id
        LEFT JOIN decisions d ON d.message=m.id
        WHERE a.id>? AND a.id<=? ORDER BY a.id
    """,
        (after, latest),
    ):
        kind = m["category"]
        actor = LABELS.get(m["author"], "成员")
        if not getattr(prefs, kind):
            continue
        if kind == "decision":
            if m["kind"] == "decision" and m["state"] != "pending":
                continue
            title = "需要你做决定" if m["kind"] == "decision" else f"{actor} 请你回应"
            if m["decision"]:
                decision = json.loads(m["decision"])
                if decision.get("approval"):
                    title = f"开工 #{decision['workTask']} 等你审批权限"
                elif decision.get("workTask"):
                    title = f"开工 #{decision['workTask']} 等你回答"
                elif decision.get("dispute"):
                    title = "讨论有分歧，请你裁定"
                elif decision.get("explanation"):
                    title = "总结中有事项等你决定"
        elif kind == "finished":
            if active and m["room"] in active:
                continue
            step = json.loads(m["step"]) if m["step"] else {}
            ending = step.get("ending", "")
            title = {
                "settled": "本轮讨论已收束",
                "approved": "短期目标已达成" if step.get("goal") else "复核通过，讨论已结束",
                "revisions": "仍有分歧，讨论已暂停",
                "goal_done": "短期目标已达成",
                "long_goal_done": "长期目标已达成，全自动已结束",
                "automatic_quota": "额度触发停止条件，全自动已暂停",
                "automatic_permission": "需要核对执行权限，全自动已暂停",
                "goal_stalled": "讨论未推进，已暂停",
                "goal_limit": "已到自动复核上限",
                "goal_blocked": "目标受阻，等待补充",
                "goal_unclear": "复核结论不完整，已暂停",
                "goal_paused": "目标讨论已暂停",
            }.get(ending, "本轮讨论已结束")
            if m["kind"] == "brief":
                status = review_cards(db, m["room"]).get(m["id"], {}).get("status", "")
                title = {
                    "revise": "开工稿待修订",
                    "review": "开工稿待复核",
                    "ready": "开工文档已就绪，待你派发",
                }.get(status, "开工文档已保存")
        elif kind == "work":
            title = {"report": f"{actor} 已提交工作回报", "error": "项目执行失败", "note": "项目已停止"}[
                m["kind"]
            ]
        else:
            title = f"{actor} 已提交开工文档" if m["kind"] == "brief" else f"{actor} 回复了讨论"
        value = m["title"] or m["excerpt"]
        events.append(
            {
                "id": m["id"],
                "room": m["room"],
                "kind": kind,
                "title": title,
                "task": m["related"]
                if m["related"]
                and (
                    kind == "work"
                    or (kind == "decision" and m["decision"] and json.loads(m["decision"]).get("workTask"))
                )
                else 0,
                "body": " ".join(value.split())[:110] if prefs.preview else "点击查看讨论",
                "roomName": m["room_name"] if prefs.preview else "AI群",
                "popup": kind != "answer",
                "sound": kind != "finished" or not prefs.answer,
            }
        )
    result["events"] = events
    return result
