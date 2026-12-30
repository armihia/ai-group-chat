"""把本群公开讨论带回指定 Codex 任务。只在本人选择发送后入队，不占用原任务的写入权。"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from .cli import Codex, Json
from .context_budget import digest
from .credentials import redact
from .project_history import ordinary_codex, same_root
from .store import AGENTS, LABELS, Settings
from .task_sessions import ID, label

if TYPE_CHECKING:
    from .dialogue import Hub

MARKER = "【从AI群带回的讨论】"


class ReturnTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str = Field(pattern=ID)
    project: str


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: int = Field(default=0, ge=0, strict=True)
    selection: str = Field(default="", max_length=15000)


class SendBack(ReturnTarget):
    text: str = Field(min_length=1, max_length=16000)
    after: int = Field(ge=1, strict=True)
    confirm: Literal[True]
    link_back: bool = False


def public_recap(messages: list[Json]) -> tuple[int, str]:
    """以最新用户问题、个人决定和每位发言人的原话为依据。无额外模型调用。"""
    last_reply = next((m["id"] for m in reversed(messages) if m["kind"] == "feedback"), 0)
    rows = [
        m
        for m in messages
        if m["id"] > last_reply
        and m["author"] in (*AGENTS, "user")
        and m["kind"]
        in ("text", "reply", "resolution", "review", "report", "discussion", "brief", "explanation")
        and m["state"] not in ("deferred", "unsent", "merge_failed", "merge_request")
        and m["body"].strip()
    ]
    if not rows:
        return 0, ""
    chosen: dict[str, Json] = {}
    decisions: list[Json] = []
    for row in rows:
        if row["kind"] == "resolution":
            decisions.append(row)
        else:
            chosen[row["author"]] = row
    lines = [MARKER, "以下是这次讨论的公开摘录。请结合原任务，独立判断哪些建议值得采纳。"]
    if last_reply:
        lines[1] = "这是AI群围绕你上次答复的后续讨论。请逐项回应仍有分歧的地方，说明什么证据会改变判断。"

    def add(item: Json, who: str, limit: int):
        lines.append(f"\n{who}（AI群 #{item['id']}）\n" + digest(redact(item["body"]), limit))

    if "user" in chosen:
        latest = chosen.pop("user")
        start = next((m for m in rows if m["author"] == "user" and m["kind"] in ("text", "reply")), None)
        if start and start["id"] != latest["id"] and latest["body"] != start["body"]:
            add(start, "最初的问题", 550)
        add(latest, "我提出的问题或补充", 850)
    for item in decisions[-3:]:
        add(item, "我已确认的决定", 650)
    for item in sorted(chosen.values(), key=lambda v: v["id"]):
        name = LABELS[item["author"]]
        kind = {
            "brief": "开工稿，未代表执行授权",
            "report": "工作回报",
            "discussion": "讨论稿",
            "explanation": "总结",
        }.get(item["kind"], "观点")
        add(item, f"{name} · {kind}", 950)
    if any(m["state"] == "pending" and m.get("decision") for m in messages):
        lines.append("\n本群仍有待决定的问题，尚未作答的选项不代表我的决定。")
    lines.append(
        "\n请先说明你会采纳什么、还有什么不同意见及下一步建议。上述讨论不扩大原任务的执行、外发或付费授权。"
    )
    return rows[-1]["id"], "\n".join(lines)


def source(hub: Hub, rid: str) -> tuple[str, Path, str, str]:
    cfg = Settings(**hub.store.room(rid)["settings"])
    if cfg.mode == "reference" and cfg.reference:
        ref = cfg.reference
        sid = ref.task.id if ref.task and ref.task.source == "codex" else ""
        return ref.project, hub.projects.root(ref.project), ref.codex, sid
    if cfg.mode == "paired":
        project, native = cfg.binding("codex")
        return project, hub.projects.root(project), native.id if native else "", ""
    raise ValueError("请先选择一个项目")


def submissions(hub: Hub, rid: str, after: int) -> dict[str, str]:
    rows = hub.store.db.execute(
        """SELECT json_extract(s.detail,'$.returnTask'),m.state
        FROM discussion_steps s JOIN messages m ON m.id=s.message
        WHERE m.room=? AND m.kind='note' AND m.id>?
        AND json_extract(s.detail,'$.returnAfter')=?""",
        (rid, after, after),
    )
    return {sid: state for sid, state in rows if sid}


async def preview(hub: Hub, rid: str, selected: Selection | None = None) -> Json:
    from .project_start import recent_threads

    project, root, native, sid = source(hub, rid)
    messages = hub.store.messages(rid)
    after, text = public_recap(messages)
    if selected and selected.message:
        original = next(
            (
                m
                for m in messages
                if m["id"] == selected.message
                and m["author"] in (*AGENTS, "user")
                and m["kind"]
                in ("text", "reply", "review", "explanation", "discussion", "report", "brief", "feedback")
            ),
            None,
        )
        if not original:
            raise ValueError("找不到这条可带回的发言")
        excerpt = selected.selection or original["body"]
        if selected.selection:
            hub.store.reply_to(rid, selected.message, selected.selection)
        text = (
            MARKER
            + f"\n{LABELS[original['author']]}（AI群 #{selected.message}）\n"
            + digest(redact(excerpt), 15000)
            + "\n\n请结合原任务独立判断这条建议。这次引用不增加执行或付费授权。"
        )
    choices = []
    warning = ""
    if hub.projects.native:
        try:
            async with asyncio.timeout(12):
                options = await recent_threads(hub.store.base, sid, root=root)
                sent = submissions(hub, rid, after)
                choices = [
                    {
                        "id": r["id"],
                        "title": r["title"],
                        "updated": r["updated"],
                        "sent": r["id"] in sent,
                        "confirmed": sent.get(r["id"]) == "submitted",
                    }
                    for r in options
                    if (not sid or sid == r["id"])
                    and Path(r["path"]) == root
                    and (not r["project"] or not native or r["project"] == native)
                ]
        except (OSError, RuntimeError, TimeoutError, ValueError):
            warning = "暂时无法读取 Codex 原任务，仍可复制讨论内容。"
    if not choices and not warning:
        warning = "找不到可接收的 Codex 原任务，仍可复制讨论内容。"
    return {
        "text": text,
        "after": after,
        "project": project,
        "name": root.name,
        "task": sid,
        "choices": choices,
        "warning": warning,
        "canOpen": os.name == "nt",
    }


async def verify(cli: Codex, root: Path, native: str, sid: str) -> str:
    if native:
        project = (await cli.call("project/read", {"projectId": native}))["project"]
        if not any(same_root(r["path"], root) for r in project["roots"]):
            raise ValueError("Codex 项目位置已变化")
    thread = (await cli.call("thread/read", {"threadId": sid, "includeTurns": False}))["thread"]
    if (
        thread.get("id") != sid
        or not same_root(thread.get("cwd", ""), root)
        or native
        and thread.get("projectId") not in (None, "", native)
        or not ordinary_codex(thread)
    ):
        raise ValueError("原任务已移动、归档或不属于该项目，请重新核对")
    return label(thread.get("name") or thread.get("preview") or "", "任务 " + sid[:8])


async def deliver(hub: Hub, rid: str, form: ReturnTarget, *, origin: str = "") -> Json:
    project, root, native, sid = source(hub, rid)
    if project != form.project or (sid and sid != form.task):
        raise ValueError("讨论来源已变化，请重新核对原任务")
    if not hub.projects.native:
        raise ValueError("当前服务未连接原生任务")
    try:
        return await submit(hub, rid, form, project, root, native, sid, origin)
    except (OSError, RuntimeError, TimeoutError, KeyError) as exc:
        raise ValueError("无法连接 Codex 原任务。仍可复制讨论内容，在原任务中粘贴。") from exc


async def submit(
    hub: Hub, rid: str, form: ReturnTarget, project: str, root: Path, native: str, sid: str, origin: str
) -> Json:
    cli = Codex(lambda *_: None)
    async with cli.connected(hub.store.base, projects=True):
        title = await verify(cli, root, native, form.task)
        if (project, root, native, sid) != source(hub, rid):
            raise ValueError("讨论来源已变化，请重新打开")
        if not isinstance(form, SendBack):
            if os.name != "nt":
                raise ValueError("请在安装 Codex 的电脑上打开原任务")
            try:
                task = str(uuid.UUID(form.task))
            except ValueError:
                raise ValueError("原任务编号不支持直接打开") from None
            os.startfile("codex://threads/" + task)
            return {"opened": True}
        text = form.text.strip()
        if not text or redact(text) != text:
            raise ValueError("请填写要带回的内容，并移除密钥或密码")
        after, _ = public_recap(hub.store.messages(rid))
        if not after or after != form.after:
            raise ValueError("群里已有新的发言，请重新核对讨论内容")
        if form.task in submissions(hub, rid, after):
            raise ValueError("这轮摘录已经提交过，请先查看原任务，未重复发送")
        client = str(uuid.uuid4())
        if not text.startswith(MARKER):
            text = MARKER + "\n" + text
        # 先记录本次提交。若连接在发出后中断，原客户端仍有可能已收到。
        mid = hub.store.append(
            rid,
            "system",
            "正在提交讨论到 Codex · " + title,
            "note",
            step={
                "returnTask": form.task,
                "returnProject": project,
                "returnAfter": after,
                "client": client,
            },
        )
        if form.link_back and origin:
            text += (
                "\n\n请在最终答复末尾保留这个链接，方便我把你的意见带回原讨论。只展示链接，无需访问。\n"
                f"[回到AI群继续讨论]({origin}/#reply/{rid}/{mid})"
            )
        accepted = False
        try:
            response = await cli.call(
                "thread/queue/add",
                {
                    "threadId": form.task,
                    "clientUserMessageId": client,
                    "input": cli.input(text),
                },
            )
            entry = response.get("queuedSubmission") or {}
            accepted = bool(entry.get("id") and entry.get("clientUserMessageId") == client)
        except (OSError, RuntimeError, TimeoutError):
            pass
        finally:
            status = (
                "讨论已加入 Codex 原任务队列"
                if accepted
                else "未确认 Codex 是否收到讨论，请检查原任务，AI群不会自动重发"
            )
            with hub.store.db:
                hub.store.db.execute(
                    "UPDATE messages SET body=?,state=? WHERE id=? AND room=?",
                    (status + " · " + title, "submitted" if accepted else "unconfirmed", mid, rid),
                )
            hub.changed(True)
        return {"queued": accepted, "id": mid, "message": status}
