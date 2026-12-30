"""按执行成员与项目核对可以接收开工文档的原生任务。"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .cli import Codex, Json, agy_info, process
from .project_history import acp_call, cc_sessions, same_root, timestamp
from .project_sources import private
from .store import Agent, Store

Source = Literal["codex", "agy", "agy_desktop", "cc"]
ID = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"


class SessionRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Source
    id: str = Field(pattern=ID, max_length=128)


class Session(SessionRef):
    title: str
    updated: float
    previous: int | None = None
    blocked: str = ""


def label(raw: str, fallback: str) -> str:
    text = " ".join((raw or "").split()).strip()
    if not text or private(text) or text.startswith(("<", "# AGENTS.md", "这是多人讨论室", "你是项目执行者")):
        return fallback
    return text[:90]


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(ID, value))


def model_owner(info: Json) -> str:
    model = ((info.get("models") or {}).get("currentModelId") or "").casefold()
    return "claude" if "claude" in model else "agy" if "gemini" in model else ""


def acp_args(source: str) -> list[str]:
    args = ["acp", "--sandbox", "--disable-telemetry", "--include-default-customizations=false"]
    if source == "agy_desktop":
        args += ["--app-data-dir", "antigravity"]
    return args


async def agy_catalogue(proc: asyncio.subprocess.Process, root: Path, native: str) -> list[Json]:
    init = await acp_call(
        proc,
        1,
        "initialize",
        {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "heyi", "version": "1"}},
    )
    caps = init.get("agentCapabilities") or {}
    if not caps.get("loadSession") or "list" not in (caps.get("sessionCapabilities") or {}):
        raise ValueError("当前 Antigravity 版本无法核对已有任务")
    params: Json = {"cwd": str(root)}
    result = []
    seen = set()
    number = 1
    while True:
        number += 1
        page = await acp_call(proc, number, "session/list", params)
        for item in page.get("sessions", []):
            if not valid_id(item.get("sessionId")) or not same_root(item.get("cwd", ""), root):
                continue
            if native and item.get("projectId") and item["projectId"] != native:
                continue
            if "这是多人讨论室" in (item.get("title") or ""):
                continue
            result.append(item)
        cursor = page.get("nextCursor")
        if not cursor or cursor in seen:
            return result
        params["cursor"] = cursor
        seen.add(cursor)


async def load_agy(proc: asyncio.subprocess.Process, root: Path, sid: str, number: int) -> Json:
    info = await acp_call(
        proc, number, "session/load", {"sessionId": sid, "cwd": str(root), "mcpServers": []}
    )
    if info.get("sessionId") != sid:
        raise ValueError("Antigravity 未确认原会话编号")
    return info


def cc_catalogue(root: Path) -> list[tuple[str, str, float]]:
    result = []
    for path in cc_sessions(root):
        if not valid_id(path.stem):
            continue
        try:
            with path.open("rb") as stream:
                for line in stream:
                    try:
                        msg = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if msg.get("type") != "user" or msg.get("isSidechain") or msg.get("isMeta"):
                        continue
                    if msg.get("sessionId") != path.stem or not same_root(msg.get("cwd", ""), root):
                        break
                    content = msg.get("message", {}).get("content", "")
                    if isinstance(content, list):
                        content = " ".join(x.get("text", "") for x in content if x.get("type") == "text")
                    if not isinstance(content, str) or not content.strip():
                        continue
                    if "这是多人讨论室" not in content:
                        result.append((path.stem, content, path.stat().st_mtime))
                    break
        except OSError:
            continue
    return result


class SessionCatalog:
    def __init__(self, store: Store):
        self.store = store

    def prior(self, rid: str, member: str, root: Path, native: str, source: str) -> tuple[dict, dict]:
        by_id: dict[str, sqlite3.Row] = {}
        by_number = {}
        for row in self.store.db.execute(
            """SELECT d.task,d.native_id,p.path,m.body,s.session_id,s.source FROM deliveries d
            JOIN messages m ON m.id=d.task JOIN projects p ON p.id=m.project
            LEFT JOIN delivery_sessions s ON s.task=m.id
            WHERE m.room=? AND d.member=? ORDER BY d.task DESC""",
            (rid, member),
        ):
            if Path(row["path"]) != root or (native and row["native_id"] and row["native_id"] != native):
                continue
            if row["source"] and row["source"] != source:
                continue
            if row["session_id"]:
                by_id.setdefault(row["session_id"], row)
            else:
                by_number[row["task"]] = row
        return by_id, by_number

    async def choices(
        self, rid: str, member: Agent, channel: str, root: Path, native: str, only: SessionRef | None = None
    ) -> tuple[list[Session], list[str]]:
        sources: list[Source] = (
            ["cc"] if channel == "cc" else ["codex"] if member == "codex" else ["agy", "agy_desktop"]
        )
        if only and only.source not in sources:
            raise ValueError("已有任务与执行成员或渠道不一致")
        tasks = []
        errors = []
        for source in sources:
            if only and only.source != source:
                continue
            by_id, legacy = self.prior(rid, member, root, native, source)
            try:
                async with asyncio.timeout(60):
                    if source == "codex":
                        entries = await self.codex(root, native, only, bool(legacy))
                    elif source == "cc":
                        entries = [
                            (sid, title, "", stamp, "")
                            for sid, title, stamp in await asyncio.to_thread(cc_catalogue, root)
                        ]
                    else:
                        entries = await self.agy(root, native, member, source, only)
                for sid, preview, title, updated, blocked in entries:
                    if not valid_id(sid) or (only and sid != only.id):
                        continue
                    previous = by_id.get(sid)
                    if not previous and "本次开工文档保存在" in preview:
                        # 老版本只记录了交付目录，必须精确匹配本群的编号，不能按相近时间猜测。
                        match = re.search(
                            r"(?:AI群|合议)[/\\]交付[/\\]" + re.escape(rid) + r"-(\d+)[/\\]开工文档\.md",
                            preview,
                        )
                        if match:
                            previous = legacy.get(int(match[1]))
                    if not previous and "这是多人讨论室" in preview:
                        continue
                    name = label(previous["body"] if previous else title or preview, "原生任务 " + sid[:8])
                    tasks.append(
                        Session(
                            source=source,
                            id=sid,
                            title=name,
                            updated=updated,
                            blocked=blocked,
                            previous=previous["task"] if previous else None,
                        )
                    )
            except (RuntimeError, ValueError, TimeoutError, OSError) as exc:
                origin = {
                    "codex": "Codex",
                    "cc": "Claude Code",
                    "agy": "Antigravity CLI",
                    "agy_desktop": "Antigravity 桌面",
                }[source]
                errors.append(origin + " 任务读取失败（" + type(exc).__name__ + "）")
        return sorted(tasks, key=lambda t: t.updated, reverse=True), errors

    async def resolve(
        self, rid: str, member: Agent, channel: str, root: Path, native: str, ref: SessionRef
    ) -> Session:
        tasks, errors = await self.choices(rid, member, channel, root, native, ref)
        if len(tasks) != 1:
            raise ValueError("、".join(errors) or "该任务不属于当前成员和项目、已归档或已不可用，请重新选择")
        if tasks[0].blocked:
            raise ValueError(tasks[0].blocked)
        return tasks[0]

    async def codex(self, root: Path, native: str, only: SessionRef | None, legacy: bool) -> list:
        cli = Codex(lambda *_: None)
        rows = []
        async with cli.connected(self.store.base, projects=True):
            query: Json = {
                "cwd": [str(root), "\\\\?\\" + str(root)] if root.drive else str(root),
                "useStateDbOnly": True,
                "modelProviders": [],
                "sortKey": "updated_at",
                "limit": 100,
            }
            if only:
                query["includedThreadIds"] = [only.id]
            cursors = set()
            while True:
                page = await cli.call("thread/list", query)
                for t in page.get("data", []):
                    sid = t.get("id")
                    if (
                        not valid_id(sid)
                        or (only and sid != only.id)
                        or not same_root(t.get("cwd", ""), root)
                    ):
                        continue
                    if t.get("ephemeral") or t.get("archived") or t.get("parentThreadId"):
                        continue
                    if native and t.get("projectId") and t["projectId"] != native:
                        continue
                    if isinstance(t.get("source"), dict):
                        continue
                    preview = t.get("preview") or ""
                    blocked = (
                        ""
                        if (t.get("status") or {}).get("type") in ("idle", "notLoaded")
                        else "任务正在执行或暂不可用"
                    )
                    if legacy and t.get("originator") == "heyichat" and "开工文档.md" not in preview:
                        first = await cli.call(
                            "thread/turns/list",
                            {
                                "threadId": sid,
                                "sortDirection": "asc",
                                "limit": 1,
                                "itemsView": "summary",
                                "deferImages": True,
                            },
                        )
                        preview = " ".join(
                            c.get("text", "")
                            for x in first.get("data", [])
                            for m in x.get("items", [])
                            if m.get("type") == "userMessage"
                            for c in m.get("content", [])
                            if c.get("type") == "text"
                        )
                    if only and not blocked:
                        last = await cli.call(
                            "thread/turns/list",
                            {
                                "threadId": sid,
                                "sortDirection": "desc",
                                "limit": 1,
                                "itemsView": "summary",
                                "deferImages": True,
                            },
                        )
                        if any(t.get("status") == "inProgress" for t in last["data"]):
                            blocked = "原任务仍在执行，请等它结束"
                    rows.append((sid, preview, t.get("name") or "", timestamp(t.get("updatedAt")), blocked))
                cursor = page.get("nextCursor")
                if not cursor or cursor in cursors:
                    break
                cursors.add(cursor)
                query["cursor"] = cursor
        return rows

    async def agy(self, root: Path, native: str, member: Agent, source: str, only: SessionRef | None) -> list:
        rows = []
        busy = set()
        if source == "agy":
            raw = await agy_info(root, ["conversations", "list", "--limit", "0"])
            busy = {
                line.split()[0]
                for line in raw.splitlines()
                if re.match(r"^[a-zA-Z0-9-]+\s+.*?\d\d:\d\d\s+active\b", line)
            }
        async with process("agy", acp_args(source), root) as (proc, _):
            listing = await agy_catalogue(proc, root, native)
            for i, t in enumerate(listing):
                sid = t["sessionId"]
                if only and sid != only.id:
                    continue
                if sid in busy:
                    continue
                try:
                    meta = await load_agy(proc, root, sid, 10000 + i)
                except (ValueError, RuntimeError):
                    if only:
                        raise
                    continue
                if model_owner(meta) != member:
                    continue
                blocked = "任务正在执行" if t.get("status") in ("active", "running") else ""
                rows.append((sid, t.get("title") or "", "", timestamp(t.get("updatedAt")), blocked))
        return rows
