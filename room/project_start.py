"""从已登记的目录或原生任务进入讨论，只创建AI群里的房间。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field

from .cli import Codex, Json
from .project_history import codex_threads, timestamp
from .project_sources import linked
from .projects import Projects, folder
from .store import Agent, AGENTS, ProjectReference, ReferenceTask, Settings
from .task_sessions import SessionCatalog, SessionRef, label, valid_id

if TYPE_CHECKING:
    from .dialogue import Hub


class Existing(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    path: str = Field(min_length=1, max_length=2048)
    codex: str = Field(default="", max_length=180)
    agy: str = Field(default="", max_length=180)


class Topic(Existing):
    temporary: bool | None = None
    name: str = Field(default="", max_length=60)
    task: SessionRef | None = None
    member: Agent = "codex"
    from_room: str = ""
    room: str = ""
    files: bool = True
    history: bool = True
    invite: list[Agent] | None = Field(default=None, max_length=3)


async def recent_threads(base: Path, only: str = "", root: Path | None = None) -> list[Json]:
    """单列具体项目时包含更早的普通任务，旧版 Codex 可能只保存了工作目录。"""
    cli = Codex(lambda *_: None)
    result = []
    async with cli.connected(base, projects=True):
        rows, _, _ = await codex_threads(cli, root, only=only, limit=0 if root else 100)
    for row in rows:
        sid = row["id"]
        if not valid_id(sid):
            continue
        try:
            path = folder(row.get("cwd") or "")
            if not path.is_dir() or linked(path):
                continue
        except (ValueError, OSError, RuntimeError):
            continue
        result.append(
            {
                "member": "codex",
                "source": "codex",
                "id": sid,
                "title": label(row.get("name") or row.get("preview") or "", "Codex 任务 " + sid[:8]),
                "path": str(path),
                "project": row.get("projectId") or "",
                "updated": timestamp(row.get("updatedAt")),
            }
        )
    return result


class ProjectStart:
    def __init__(self, hub: Hub, native: Projects, sessions: SessionCatalog):
        self.hub = hub
        self.db = hub.store
        self.native = native
        self.sessions = sessions

    async def recent(self, only: str = "") -> list[Json]:
        if not self.hub.projects.native:
            return []
        return await recent_threads(self.db.base, only)

    async def browse(self, only: str = "") -> Json:
        if only and not valid_id(only):
            raise ValueError("请粘贴 Codex 任务链接或完整任务编号")

        async def threads():
            try:
                async with asyncio.timeout(12):
                    return await self.recent(only), ""
            except (RuntimeError, TimeoutError, OSError, ValueError):
                return [], "Codex 最近任务暂不可用，仍可选择已有项目"

        catalog, (recent, notice) = await asyncio.gather(self.native.catalog(), threads())
        groups: dict[Path, Json] = {}

        def group(value: str, name: str) -> Json | None:
            try:
                root = folder(value)
                if not root.is_dir() or linked(root):
                    return None
            except (OSError, RuntimeError, ValueError):
                return None
            return groups.setdefault(
                root,
                {
                    "path": str(root),
                    "name": name or root.name,
                    "codex": [],
                    "agy": [],
                    "updated": 0,
                    "tasks": [],
                },
            )

        for key in ("codex", "agy"):
            for p in catalog.get(key, []):
                if p.get("available") and (item := group(p["path"], p["name"])):
                    item[key].append({"id": p["id"], "name": p["name"]})
        for p in self.db.projects():
            group(p["path"], p["name"])
        for task in recent:
            if not (item := group(task["path"], "")):
                continue
            if task["project"] and not any(p["id"] == task["project"] for p in item["codex"]):
                continue
            item["tasks"].append(task)
            item["updated"] = max(item["updated"], task["updated"])
        warnings = [notice] if notice else []
        for provider, title in (("codex", "Codex"), ("agy", "Antigravity")):
            if provider in catalog.get("errors", {}):
                warnings.append(title + " 项目暂不可用")
        choices = [p for p in groups.values() if not only or p["tasks"]]
        return {"projects": sorted(choices, key=lambda r: -r["updated"]), "warnings": warnings}

    async def resolve(self, form: Existing) -> tuple[Path, Json]:
        single = form.task if isinstance(form, Topic) else None
        menu = await self.browse(single.id if single and single.source == "codex" else "")
        row = next((r for r in menu["projects"] if Path(r["path"]) == Path(form.path)), None)
        if not row:
            if single:
                raise ValueError("原任务不在所选项目内，或已经归档。请重新选择。")
            raise ValueError("找不到该项目，可能已移动。请刷新后选择。")
        for channel in ("codex", "agy"):
            wanted = getattr(form, channel)
            ids = [m["id"] for m in row[channel]]
            if (
                isinstance(form, Topic)
                and form.task
                and channel != ("codex" if form.member == "codex" else "agy")
            ):
                row[channel] = ids[0] if len(ids) == 1 else ""
                continue
            if not wanted and len(ids) > 1:
                raise ValueError("同一目录有多个项目，请选择要读取的那个项目")
            if wanted and wanted not in ids:
                raise ValueError("原项目编号或目录已变化，请刷新后重选")
            row[channel] = wanted or next(iter(ids), "")
        return Path(row["path"]), row

    async def tasks(self, form: Existing, member: Agent, *, cc: bool = False) -> Json:
        path, row = await self.resolve(form)
        channel = "cc" if member == "claude" and cc else member
        if member == "codex":
            tasks = row["tasks"]
            errors = []
            if self.hub.projects.native:
                try:
                    async with asyncio.timeout(12):
                        tasks = await recent_threads(self.db.base, root=path)
                except (RuntimeError, TimeoutError, OSError, ValueError):
                    errors.append("暂时只能列出最近的 Codex 任务")
            return {
                "tasks": [
                    t
                    for t in tasks
                    if Path(t["path"]) == path and (not t["project"] or t["project"] == row["codex"])
                ],
                "errors": errors,
            }
        entries, errors = await self.sessions.choices("", member, channel, path, "" if cc else row["agy"])
        return {
            "tasks": [
                {"id": t.id, "title": t.title, "source": t.source, "member": member, "updated": t.updated}
                for t in entries
                if not t.previous
            ],
            "errors": errors,
        }

    async def focus(self, form: Topic, path: Path, row: Json) -> ReferenceTask | None:
        ref = form.task
        if not ref:
            return None
        if not form.history:
            raise ValueError("选择任务时需要允许参考这条任务的对话")
        if ref.source == "codex" and form.member == "codex":
            found = [t for t in row["tasks"] if t["id"] == ref.id]
            if (
                len(found) != 1
                or found[0]["id"] != ref.id
                or Path(found[0]["path"]) != path
                or (found[0]["project"] and found[0]["project"] != row["codex"])
            ):
                raise ValueError("原任务不在所选项目内，或已经归档。请重新选择。")
            title = found[0]["title"]
        else:
            if (
                (ref.source == "cc" and form.member != "claude")
                or form.member == "codex"
                or ref.source == "codex"
            ):
                raise ValueError("原任务所属成员已变化，请重新选择")
            cc = ref.source == "cc"
            found_tasks, errors = await self.sessions.choices(
                "", form.member, "cc" if cc else form.member, path, "" if cc else row["agy"], ref
            )
            if len(found_tasks) != 1:
                raise ValueError("、".join(errors) or "原任务已移动或不可读，请重新选择")
            title = found_tasks[0].title
        return ReferenceTask(member=form.member, id=ref.id, source=ref.source, title=title)

    async def open(self, form: Topic) -> str:
        if not (form.files or form.history):
            raise ValueError("请至少选择项目文件或旧会话")
        async with self.native.lock:
            path, row = await self.resolve(form)
            task = await self.focus(form, path, row)
            if form.room:
                if self.hub.automation.active(form.room) or form.room in self.hub.jobs:
                    raise ValueError("请等当前任务或发言结束再切换讨论背景")
                current = self.db.room(form.room)
                cfg = Settings(**current["settings"])
                if cfg.mode == "paired":
                    raise ValueError("请先在项目关联中停止同步，再切换为只读讨论")
            else:
                cfg = Settings()
                if form.from_room:
                    # 只继承常用成员与模型偏好，原群的目标、记忆、自动流程和知识库都不跨群。
                    origin = Settings(**self.hub.room(form.from_room)["settings"])
                    for key in (
                        *AGENTS,
                        "style",
                        "disabled",
                        "claude_channel",
                        "claude_other",
                        "summary_member",
                        "summary_model",
                        "claude_other_summary",
                    ):
                        setattr(cfg, key, getattr(origin, key))
                if task:
                    who = list(
                        dict.fromkeys(
                            form.invite
                            if form.invite is not None
                            else [cast(Agent, m) for m in AGENTS if m != task.member]
                        )
                    )
                    cfg.order = [cast(Agent, m) for m in who if m not in cfg.disabled] or [task.member]
                    cfg.rotation = "ordered" if any(m not in cfg.disabled for m in who) else "manual"
            pid = self.db.add_project(row["name"], str(path))
            cfg.mode = "reference"
            cfg.temporary = form.temporary if form.temporary is not None else bool(task)
            cfg.archived = False
            cfg.native = {}
            cfg.codex_project = cfg.agy_project = cfg.claude_project = ""
            cfg.reference = ProjectReference(
                project=pid, name=row["name"], codex=row["codex"], agy=row["agy"], task=task
            )
            cfg.project_shared = True
            cfg.project_history = form.history
            cfg.project_files = form.files
            if form.room:
                rid = form.room
                self.db.update(rid, form.name or current["name"], cfg)
            else:
                rid = self.db.create(form.name or (task.title if task else row["name"])[:60], cfg)
            self.hub.projects.warm(rid)
            self.hub.changed(True)
            return rid
