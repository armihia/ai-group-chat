"""只读回放已绑定项目的公开对话。不会提交提示词、恢复工作或保存旧会话副本。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re

from .cli import Codex, Json, process
from .project_sources import Record, linked, private
from .projects import folder, check_agy_project

ROOM_TEXT = re.compile(
    "这是多人讨论室|你在群聊讨论中|【本群记忆】|【已经生效的长期讨论约定】|"
    "本次开工文档保存在|【当前讨论室文档库】|【本轮短期目标与验收条件】|【关联项目背景】"
)
INTERNAL = re.compile(
    r"<(?:environment_context|turn_aborted|system-reminder|permissions instructions|app-context|oai-mem-citation)\b|^# AGENTS\.md instructions",
    re.I,
)


def delivery_message(body: str) -> bool:
    return "本次开工文档保存在" in body or body.startswith(
        ("用户对同一份任务补充如下", "【从AI群带回的讨论】", "【从合议带回的讨论】")
    )


@dataclass
class History:
    records: dict[str, list[Record]] = field(default_factory=lambda: {"codex": [], "agy": [], "claude": []})
    skipped: int = 0
    limited: bool = False
    errors: list[str] = field(default_factory=list)

    def add(
        self,
        member: str,
        channel: str,
        sid: str,
        rows: list[tuple[str, str, str, float]],
        *,
        focused: bool = False,
    ) -> None:
        # 原生对话可能在中途被选作开工目标。保留之前的私人经历，跳过AI群追加的执行内容。
        if channel != "Codex":
            for pos, (role, body, _, _) in enumerate(rows):
                if role == "user" and delivery_message(body):
                    self.skipped += 1
                    rows = rows[:pos]
                    break
        if any(ROOM_TEXT.search(body) for role, body, _, _ in rows if role == "user"):
            self.skipped += 1
            return
        for role, body, part, stamp in rows:
            body = body.strip()
            if role == "answer":
                # 回答末尾的内部引用不共享，保留此前的公开答复。
                body = body.partition("<oai-mem-citation>")[0].rstrip()
            if not body or INTERNAL.search(body) or private(body):
                continue
            if role == "user" and re.fullmatch(
                r"(?i)继续|好的?|可以|ok|嗯|谢谢|收到|确认", body.strip("。！ ")
            ):
                continue
            if not focused and len(body) > 6000:
                body = body[:4000] + "\n…（原消息中段省略）…\n" + body[-1800:]
                self.limited = True
            self.records[member].append(
                Record(
                    f"{channel}/{sid}/{part}/{role}",
                    role,
                    f"{channel} · 会话 {sid[:8]}",
                    body,
                    stamp,
                    channel,
                    part,
                )
            )


def same_root(cwd: str, root: Path) -> bool:
    try:
        return bool(cwd) and folder(cwd) == root
    except (ValueError, OSError, RuntimeError):
        return False


def timestamp(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value) / 1000 if value > 1e12 else float(value)
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (OSError, ValueError, OverflowError):
        return 0


def codex_rows(turn: Json) -> list[tuple[str, str, str, float]]:
    if turn.get("status") not in ("completed", None):
        return []
    rows = []
    for m in turn.get("items", []):
        role = m.get("type")
        if role == "userMessage":
            text = "\n".join(
                i["text"]
                for i in m.get("content", [])
                if i.get("type") == "text" and isinstance(i.get("text"), str)
            )
            if text.startswith(("【从AI群带回的讨论】", "【从合议带回的讨论】")):
                continue
            if delivery_message(text):
                return []
            author = "user"
        elif role == "agentMessage" and m.get("phase") in ("final_answer", None):
            text = m.get("text", "")
            author = "answer"
        else:
            continue
        if text:
            rows.append(
                (
                    author,
                    text,
                    str(m.get("id") or turn["id"]),
                    timestamp(m.get("startedAtMs") or turn.get("startedAt")),
                )
            )
    return rows


async def complete_messages(cli: Codex, sid: str, turn: Json) -> list[tuple[str, str, str, float]]:
    """最近的长轮次可能有中途补充。按轮回查，丢弃命令、工具、过程稿和内部思考。"""
    if turn.get("status") != "completed" or not turn.get("id"):
        return []
    cursor = None
    messages = []
    for _ in range(6):
        page = await cli.call(
            "thread/items/list",
            {
                "threadId": sid,
                "turnId": turn["id"],
                "sortDirection": "desc",
                "cursor": cursor,
                "limit": 100,
                "deferImages": True,
                "deferOutput": {"commandExecution": True, "mcpToolCall": True},
            },
        )
        for row in page["data"]:
            item = row.get("item") or {}
            if row.get("turnId") == turn["id"] and item.get("type") in ("userMessage", "agentMessage"):
                messages.append({**item, "startedAtMs": row.get("startedAtMs") or item.get("startedAtMs")})
        cursor = page.get("nextCursor")
        if not cursor:
            break
    if cursor:
        return codex_rows(turn)
    return codex_rows({**turn, "items": list(reversed(messages))}) if messages else codex_rows(turn)


def ordinary_codex(row: Json) -> bool:
    preview = row.get("preview") or ""
    return not (
        row.get("ephemeral")
        or row.get("archived")
        or row.get("parentThreadId")
        or isinstance(row.get("source"), dict)
        or row.get("originator") == "heyichat"
        or ROOM_TEXT.search(preview)
        or delivery_message(preview)
    )


async def codex_threads(
    cli: Codex, root: Path | None = None, native: str = "", only: str = "", limit: int = 0
) -> tuple[list[Json], int, bool]:
    """最近任务、按项目找原任务、回放历史使用同一范围，避免AI群自身的记录挤掉普通任务。"""
    spec: Json = {"limit": 100, "modelProviders": [], "sortKey": "updated_at", "useStateDbOnly": True}
    if root:
        spec["cwd"] = [str(root), "\\\\?\\" + str(root)] if root.drive else str(root)
    if only:
        spec["includedThreadIds"] = [only]
    result: list[Json] = []
    seen: set[str] = set()
    cursors: set[str] = set()
    skipped = 0
    while True:
        page = await cli.call("thread/list", spec)
        for row in page["data"]:
            sid = row.get("id")
            if not sid or sid in seen or (only and sid != only):
                continue
            if root and not same_root(row.get("cwd", ""), root):
                continue
            if native and row.get("projectId") and row["projectId"] != native:
                continue
            seen.add(sid)
            if not ordinary_codex(row):
                if row.get("originator") == "heyichat" or ROOM_TEXT.search(row.get("preview") or ""):
                    skipped += 1
                continue
            result.append(row)
        cursor = page.get("nextCursor")
        if limit and len(result) >= limit:
            return result[:limit], skipped, bool(cursor or len(result) > limit)
        if only or not cursor or cursor in cursors:
            return result, skipped, bool(cursor and not only)
        cursors.add(cursor)
        spec["cursor"] = cursor


async def codex_history(root: Path, native: str, base: Path, only: str = "") -> History:
    result = History()
    cli = Codex(lambda *_: None)
    async with cli.connected(base, projects=True):
        if native:
            project = (await cli.call("project/read", {"projectId": native}))["project"]
            if not any(same_root(r["path"], root) for r in project["roots"]):
                raise ValueError("Codex 项目目录已变更")
        threads, result.skipped, result.limited = await codex_threads(cli, root, native, only, 12)
        if only and not threads:
            result.errors.append("原 Codex 任务已归档、移动或不可读取")
        for t in threads:
            rows = []
            cursor = None
            detailed = 3 if only else 0
            try:
                cursors: set[str] = set()
                while True:
                    page = await cli.call(
                        "thread/turns/list",
                        {
                            "threadId": t["id"],
                            "itemsView": "summary",
                            "limit": 40,
                            "sortDirection": "desc",
                            "deferImages": True,
                            "cursor": cursor,
                        },
                    )
                    for turn in page["data"]:
                        if only and turn.get("status") == "inProgress":
                            public = [m for m in turn.get("items", []) if m.get("type") == "userMessage"]
                            rows.extend(codex_rows({**turn, "items": public, "status": "completed"}))
                            result.errors.append("原任务还在进行，未完成的轮次只参考已经发送的提问")
                            continue
                        if detailed and turn.get("status") == "completed":
                            detailed -= 1
                            try:
                                rows.extend(await complete_messages(cli, t["id"], turn))
                                continue
                            except (RuntimeError, TimeoutError, KeyError):
                                detailed = 0
                                result.errors.append("原任务仅能读取轮次摘要，中途补充可能不完整")
                        rows.extend(codex_rows(turn))
                    cursor = page.get("nextCursor")
                    if not cursor:
                        break
                    if cursor in cursors or (not only and len(cursors) >= 5):
                        break
                    cursors.add(cursor)
                if cursor:
                    result.limited = True
                    opening = await cli.call(
                        "thread/turns/list",
                        {
                            "threadId": t["id"],
                            "itemsView": "summary",
                            "limit": 12,
                            "sortDirection": "asc",
                            "deferImages": True,
                        },
                    )
                    for turn in opening["data"]:
                        rows.extend(codex_rows(turn))
            except (RuntimeError, TimeoutError):
                result.errors.append("部分 Codex 会话未能回放")
            result.add("codex", "Codex", t["id"], rows, focused=bool(only))
    return result


async def acp_call(
    proc: asyncio.subprocess.Process,
    number: int,
    method: str,
    params: Json,
    events: list[tuple[str, str]] | None = None,
) -> Json:
    assert proc.stdin and proc.stdout

    async def write(data: Json):
        assert proc.stdin
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", **data}) + "\n").encode())
        await proc.stdin.drain()

    await write({"id": number, "method": method, "params": params})
    while line := await proc.stdout.readline():
        if not line.startswith(b"{"):
            continue
        msg = json.loads(line)
        if "method" in msg:
            if "id" in msg:
                await write({"id": msg["id"], "error": {"code": -32601, "message": "只允许列举和回放历史"}})
            if events is not None and msg["method"] == "session/update":
                update = msg.get("params", {})
                if update.get("sessionId") != params.get("sessionId"):
                    continue
                u = update.get("update", {})
                role = {"user_message_chunk": "user", "agent_message_chunk": "answer"}.get(
                    u.get("sessionUpdate", "")
                )
                content = u.get("content", {})
                if role and content.get("type") == "text" and isinstance(content.get("text"), str):
                    events.append((role, content["text"]))
        elif msg.get("id") == number:
            if msg.get("error") or not isinstance(msg.get("result"), dict):
                raise RuntimeError("Antigravity 未允许回放")
            return msg["result"]
    raise RuntimeError("Antigravity 回放中断")


async def agy_source(root: Path, source: str, result: History, native: str, only: str = "") -> None:
    desktop = source == "Antigravity 桌面"
    args = ["acp", "--disable-telemetry"]
    if desktop:
        args += ["--app-data-dir", "antigravity"]
    async with process("agy", args, root) as (proc, _):
        init = await acp_call(
            proc,
            1,
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {"name": "heyi", "version": "1"},
            },
        )
        caps = init.get("agentCapabilities") or {}
        if not caps.get("loadSession") or "list" not in (caps.get("sessionCapabilities") or {}):
            raise RuntimeError("当前版本不支持回放")
        number = 2
        params = {"cwd": str(root)}
        usable = []
        cursors: set[str] = set()
        while True:
            listing = await acp_call(proc, number, "session/list", params)
            number += 1
            for s in listing.get("sessions", []):
                if not same_root(s.get("cwd", ""), root) or not s.get("sessionId"):
                    continue
                if native and s.get("projectId") and native != s["projectId"]:
                    continue
                if only and s["sessionId"] != only:
                    continue
                if ROOM_TEXT.search(s.get("title") or ""):
                    result.skipped += 1
                    continue
                usable.append(s)
            if not listing.get("nextCursor") or len(usable) >= (1 if only else 12):
                break
            if listing["nextCursor"] in cursors or (not only and len(cursors) >= 4):
                break
            cursors.add(listing["nextCursor"])
            params["cursor"] = listing["nextCursor"]
        result.limited |= bool(not only and (listing.get("nextCursor") or len(usable) > 12))
        if only and not usable:
            result.errors.append(source + " 找不到原任务，请确认项目与任务仍然可用")
        for s in usable[:12]:
            events: list[tuple[str, str]] = []
            sid = s["sessionId"]
            try:
                number += 1
                loaded = await acp_call(
                    proc,
                    number,
                    "session/load",
                    {"sessionId": sid, "cwd": str(root), "mcpServers": []},
                    events,
                )
            except RuntimeError:
                result.errors.append(source + " 部分会话未能回放")
                continue
            if loaded.get("sessionId", sid) != sid:
                continue
            model = (loaded.get("models") or {}).get("currentModelId", "").lower()
            if "claude" in model:
                member = "claude"
            elif "gemini" in model:
                member = "agy"
            else:
                result.errors.append(source + " 存在未识别模型的会话，已跳过")
                continue
            stamp = timestamp(s.get("updatedAt"))
            if not only and len(events) > 600:
                result.limited = True
            rows = [(role, text, str(i + 1), stamp) for i, (role, text) in enumerate(events)]
            if (
                not only
                and len(rows) > 600
                and not any(ROOM_TEXT.search(t) for a, t in events if a == "user")
            ):
                rows = rows[:12] + rows[-588:]
            result.add(member, source, sid, rows, focused=bool(only))


async def agy_history(root: Path, native: str, only: str = "", channel: str = "") -> History:
    if native:
        await asyncio.to_thread(check_agy_project, native, root)
    result = History()
    for name in ("Antigravity 桌面", "Antigravity CLI"):
        if channel and channel != ("agy_desktop" if name.endswith("桌面") else "agy"):
            continue
        try:
            async with asyncio.timeout(35):
                await agy_source(root, name, result, native, only)
        except (OSError, RuntimeError, ValueError, TimeoutError):
            result.errors.append(name + " 回放暂不可用")
    return result


def cc_sessions(root: Path, home: Path | None = None) -> list[Path]:
    base = home or Path.home() / ".claude/projects"
    directory = base / re.sub(r"[^0-9a-zA-Z]", "-", str(root))
    if not directory.is_dir() or linked(directory):
        return []
    return sorted(
        (p for p in directory.glob("*.jsonl") if not linked(p) and p.is_file() and p.stat().st_nlink == 1),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def cc_history(root: Path, home: Path | None = None, *, only: str = "") -> History:
    result = History()
    sessions = cc_sessions(root, home)
    if only:
        sessions = [p for p in sessions if p.stem == only]
        if not sessions:
            result.errors.append("找不到原 Claude Code 任务")
    result.limited = len(sessions) > 12
    for path in sessions[:12]:
        rows: list[tuple[str, str, str, float]] = []
        with path.open("rb") as f:
            for line in f:
                try:
                    msg = json.loads(line)
                except (UnicodeError, ValueError):
                    continue
                if (
                    msg.get("type") not in ("user", "assistant")
                    or msg.get("isSidechain")
                    or msg.get("isMeta")
                ):
                    continue
                if msg.get("sessionId") != path.stem or not same_root(msg.get("cwd", ""), root):
                    continue
                content = msg.get("message", {}).get("content", [])
                if isinstance(content, list):
                    content = "\n".join(
                        x["text"] for x in content if x.get("type") == "text" and x.get("text")
                    )
                if isinstance(content, str) and content:
                    role = "user" if msg["type"] == "user" else "answer"
                    rows.append(
                        (
                            role,
                            content,
                            str(msg.get("uuid") or len(rows) + 1),
                            timestamp(msg.get("timestamp")),
                        )
                    )
        result.add("claude", "Claude Code", path.stem, rows, focused=bool(only))
    return result
