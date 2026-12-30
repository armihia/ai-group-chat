from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
import uuid
from contextlib import nullcontext
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing import Annotated, Literal

from .cli import Json
from .discussion_tools import CheckLimits
from .file_io import CHUNK, write_content
from .notebase import Mode as KnowledgeMode
from .markup import selection_context

LABELS = {"codex": "Codex", "agy": "Antigravity", "claude": "Claude", "user": "我", "system": "讨论室"}
DOCUMENTS = ("brief", "report")
KINDS = {
    "discussion": "讨论文档",
    "brief": "开工文档",
    "report": "工作回报",
    "review": "旁听核对",
    "task": "项目交付",
    "explanation": "通俗总结",
}
PROVIDERS = ("codex", "agy")
AGENTS = ("codex", "agy", "claude")
OUTPUT_TYPES = {".docx", ".pdf", ".xlsx", ".pptx", ".csv", ".md", ".txt", ".tex"}
Agent = Literal["codex", "agy", "claude"]
QuotaWindow = Literal["5h", "weekly"]
QuotaPercent = Annotated[float, Field(strict=True, gt=0, le=100)]

ClaudeChannel = Literal["agy", "cc"]
MODEL_ID = r"^[\w./:+-]*(?:\[1m\])?$"
ModelId = Annotated[str, Field(max_length=140, pattern=MODEL_ID)]
ReadingPrompt = Annotated[str, StringConstraints(strip_whitespace=True)]


def mentions(text: str, order: list[str] | None = None) -> list[str]:
    names = {LABELS[a].casefold(): a for a in AGENTS}
    names.update({"agy": "agy", "gemini": "agy"})
    found: list[str] = []
    fence = ""
    for line in text.splitlines():
        start = line.lstrip()
        if start.startswith(("```", "~~~")):
            if not fence:
                fence = start[:3]
            elif start.startswith(fence):
                fence = ""
            continue
        if fence or start.startswith(">"):
            continue
        line = re.sub(r"`[^`]*`", "", line)
        if re.search(r"(?<![\w.+-])[@＠](?:全体成员|所有人|全员|all(?![\w-]))", line, re.ASCII | re.I):
            return list(dict.fromkeys([*(order or []), *AGENTS]))
        for match in re.finditer(r"(?<![\w.+-])[@＠]([\w-]+)", line, flags=re.ASCII):
            name = names.get(match[1].casefold())
            if name and name not in found:
                found.append(name)
    return found


class Watch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    members: list[Agent] = Field(default_factory=list, max_length=len(AGENTS))
    models: dict[Agent, ModelId] = Field(default_factory=dict)
    interval: int = Field(default=10, ge=2, le=300)
    limit: int = Field(default=4, ge=1, le=20)


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: ModelId = ""
    effort: str = Field(default="", max_length=24, pattern=r"^[a-z]*$")


class NativeProject(BaseModel):
    id: str
    name: str


class ReferenceTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    member: Agent
    source: Literal["codex", "agy", "agy_desktop", "cc"]
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    title: str


class ProjectReference(BaseModel):
    """只指定背景来源，不给成员设置执行目录。"""

    model_config = ConfigDict(extra="forbid")
    project: str
    name: str
    codex: str = ""
    agy: str = ""
    task: ReferenceTask | None = None


class DiscussionRole(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    member: Agent
    model: ModelId = ""
    guidance: str = Field(default="", max_length=2000)
    depth: Literal["follow", "short", "balanced", "detailed"] = "follow"
    effort: str = Field(default="", max_length=24, pattern=r"^[a-z]*$")


class DiscussionStep(DiscussionRole):
    title: str = Field(min_length=1, max_length=40)


class FreeRules(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["regular", "review", "custom"] = "regular"
    steps: list[DiscussionStep] = Field(default_factory=list, max_length=12)
    member_styles: bool = False
    until_goal: bool = False
    repeat_steps: bool = False
    goal_text: str = Field(default="", max_length=4000)
    goal_ids: list[int] = Field(default_factory=list)
    goal_reviewer: Agent | None = None
    goal_model: ModelId = ""
    quota_stops: dict[Agent, dict[QuotaWindow, QuotaPercent]] = Field(default_factory=dict)
    max_reviews: int = Field(default=10, ge=1, le=9007199254740991)
    guidance: str = Field(default="", max_length=4000)
    on_return: Literal["revise", "pause"] = "revise"
    return_limit: int = Field(default=2, ge=0, le=12)
    lead: DiscussionRole = DiscussionRole(
        member="agy",
        depth="detailed",
        effort="high",
        guidance="负责提出和修订方案。展开核心机制、备选思路、反例和验证方法，说明采纳或拒绝建议的理由。",
    )
    advisor: DiscussionRole = DiscussionRole(
        member="codex",
        depth="balanced",
        guidance="独立评议主提人的论点，说明判断依据、具体反例或取舍，以及建议会怎样改变结论。不接管主提人的方案。",
    )
    reviewer: DiscussionRole = DiscussionRole(
        member="claude", guidance="从独立视角审查双方同意的方案。通过时说明依据，打回时给出可验证的修改要求。"
    )

    @model_validator(mode="after")
    def unique_members(self):
        if self.until_goal and not (self.goal_text or self.goal_ids):
            raise ValueError("请指定短期目标或选择本群阶段目标")
        if self.mode == "custom" and not self.steps:
            raise ValueError("自定义分工至少需要一个步骤")
        if (
            self.mode == "review"
            and len({(role.member, role.model) for role in (self.lead, self.advisor, self.reviewer)}) != 3
        ):
            raise ValueError("同一成员承担多个角色时，请为每个角色选择不同的模型")
        return self


class DocumentList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["all", "fold", "hide"] = "fold"
    keep: int = Field(default=2, ge=0, le=9999)
    days: int = Field(default=0, ge=0, le=36500)
    pinned: list[int] = Field(default_factory=list)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["independent", "paired", "reference"] = "independent"
    temporary: bool | None = None
    archived: bool = False
    reference: ProjectReference | None = None
    project_shared: bool = False
    codex_project: str = ""
    agy_project: str = ""
    claude_project: str = ""
    native: dict[Agent, NativeProject] = Field(default_factory=dict)
    style: Literal["short", "detailed"] = "short"
    rotation: Literal["free", "ordered", "manual"] = "free"
    order: list[Agent] = Field(default=["codex", "agy", "claude"], min_length=1, max_length=12)
    order_models: list[ModelId] = Field(default_factory=list, max_length=12)
    free_order: list[Agent] = Field(default_factory=list, max_length=len(AGENTS))
    free_models: dict[Agent, ModelId] = Field(default_factory=dict)
    free_rules: FreeRules = Field(default_factory=FreeRules)
    ask_on_dispute: bool = False
    semantic_enabled: bool = True
    web_search: bool = True
    quick_check: bool = True
    check_limits: CheckLimits = Field(default_factory=CheckLimits)
    project_files: bool = True
    project_history: bool = True
    summary_member: Agent = "codex"
    knowledge_mode: KnowledgeMode = "off"
    claude_channel: ClaudeChannel = "agy"
    claude_other: Choice = Field(default_factory=Choice)
    claude_other_summary: str = Field(default="", max_length=140, pattern=MODEL_ID)
    summary_model: ModelId = ""
    summary_prompt: ReadingPrompt = ""
    explanation_prompt: ReadingPrompt = ""
    disabled: list[Agent] = Field(default_factory=list, max_length=len(AGENTS))
    limit: int = Field(default=4, ge=1, le=9007199254740991)
    codex: Choice = Field(default_factory=Choice)
    agy: Choice = Field(default_factory=Choice)
    claude: Choice = Field(default_factory=Choice)
    watch: Watch = Field(default_factory=Watch)
    document_list: DocumentList = Field(default_factory=DocumentList)

    def binding(self, member: Agent) -> tuple[str, NativeProject | None]:
        if self.mode != "paired":
            return "", None
        if member == "claude" and self.claude_channel == "cc":
            return self.claude_project or self.agy_project, None
        if member == "claude" and not self.claude_project:
            member = "agy"
        return getattr(self, member + "_project"), self.native.get(member)


def new_id() -> str:
    return uuid.uuid4().hex


def project_root(path: str) -> Path:
    folder = Path(path.strip().strip('"')).expanduser()
    if not folder.is_absolute() or str(folder).startswith("\\\\"):
        raise ValueError("请填写本机项目的绝对路径")
    folder = folder.resolve(strict=True)
    if not folder.is_dir() or folder == Path(folder.anchor) or folder == Path.home():
        raise ValueError("请选一个具体的项目文件夹")
    return folder


def storage_name(parent: Path, kind: str, key: str) -> str:
    # 已有群的同步文件与旧交付件继续使用原位置，不移动用户的项目。
    if (parent / "合议" / kind / key).exists() and not (parent / "AI群" / kind / key).exists():
        return "合议"
    return "AI群"


def subdirectory(parent: Path, *parts: str) -> Path:
    for part in parts:
        child = parent / part
        child.mkdir(exist_ok=True)
        if child.resolve(strict=True) != child:
            raise ValueError("交付或同步目录指向其他位置，请检查目录链接")
        parent = child
    return parent


def publish(folder: Path, name: str, body: str) -> None:
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=folder, delete=False)
    temporary = Path(f.name)
    try:
        with f:
            f.write(body)
        os.replace(temporary, folder / name)
    finally:
        temporary.unlink(missing_ok=True)


def public_message(message: Json) -> str:
    kind = message["kind"]
    if kind in ("error", "note", "partial", "proposal", "archive_request"):
        return ""
    name = LABELS[message["author"]]
    if step := message.get("step"):
        name += f" · {step['label']}"
    if original := message.get("replyTo"):
        action = "解释" if kind == "explanation" else "回复"
        name += f" {action} #{original['id']} {LABELS[original['author']]} ·「{original['excerpt']}」"
    if kind in KINDS:
        name += " · " + (
            "选句解释"
            if original and original.get("selected") and kind == "explanation"
            else message.get("title") or KINDS[kind]
        )
    summary = f"\n\n公开摘要\n\n{message['summary']}" if message["summary"] else ""
    materials = "".join(
        f"\n\n【共享资料 · {f['name']}，仅供讨论】\n{f['excerpt']}\n【资料结束】"
        for f in message.get("shared", [])
    )
    materials += "".join(f"\n\n【文档库 #{f['id']} · {f['name']}】" for f in message.get("library", []))
    return f"## {name}\n\n{message['body']}{summary}{materials}"


def output_files(folder: Path, *, delivery: bool = False) -> list[Path]:
    candidates = []
    directories = [folder, folder / "附件"] if delivery else [folder]
    for directory in directories:
        if not directory.exists():
            continue
        if directory.resolve(strict=True) != directory or not directory.is_dir():
            raise ValueError("交付目录不可用或指向其他位置")
        for path in sorted(directory.iterdir()):
            if delivery and directory == folder and path.name in ("开工文档.md", "工作回报.md", "附件"):
                continue
            candidates.append(path)
    return candidates


def supported_file(item: Path) -> bool:
    return (
        item.suffix.lower() in OUTPUT_TYPES
        and not item.is_symlink()
        and item.resolve(strict=True) == item
        and item.is_file()
        and item.stat().st_nlink == 1
    )


class Store:
    def __init__(self, base: Path):
        self.base = base.resolve()
        self.base.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(self.base / "rooms.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS rooms(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, settings TEXT NOT NULL, updated REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS projects(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms, author TEXT NOT NULL,
                kind TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL, title TEXT NOT NULL,
                summary TEXT NOT NULL, related INTEGER, project TEXT NOT NULL, state TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_room ON messages(room,id);
            CREATE TABLE IF NOT EXISTS message_selections(
                message INTEGER PRIMARY KEY REFERENCES messages, excerpt TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attachments(
                id INTEGER PRIMARY KEY, message INTEGER NOT NULL REFERENCES messages,
                name TEXT NOT NULL, content BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS deliveries(
                task INTEGER PRIMARY KEY REFERENCES messages, member TEXT NOT NULL,
                project_name TEXT NOT NULL, native_id TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS delivery_sessions(
                task INTEGER PRIMARY KEY REFERENCES deliveries(task), source TEXT NOT NULL,
                session_id TEXT NOT NULL, title TEXT NOT NULL, previous INTEGER REFERENCES deliveries(task),
                resumed INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS shared_files(
                message INTEGER NOT NULL REFERENCES messages, attachment INTEGER NOT NULL REFERENCES attachments,
                excerpt TEXT NOT NULL, PRIMARY KEY(message,attachment)
            );
            CREATE TABLE IF NOT EXISTS library_files(
                id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL REFERENCES rooms,
                name TEXT NOT NULL, mime TEXT NOT NULL, created REAL NOT NULL,
                content BLOB NOT NULL, body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS library_links(
                message INTEGER NOT NULL REFERENCES messages, file INTEGER NOT NULL REFERENCES library_files,
                PRIMARY KEY(message,file)
            );
            CREATE INDEX IF NOT EXISTS library_by_file ON library_links(file);
            CREATE INDEX IF NOT EXISTS library_by_room ON library_files(room,id);
            CREATE TABLE IF NOT EXISTS decisions(
                message INTEGER PRIMARY KEY REFERENCES messages, detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alert_settings(
                id INTEGER PRIMARY KEY, preferences TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alert_events(
                id INTEGER PRIMARY KEY, message INTEGER NOT NULL REFERENCES messages, kind TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS discussion_continuations(
                room TEXT PRIMARY KEY REFERENCES rooms, message INTEGER REFERENCES messages
            );
            CREATE TABLE IF NOT EXISTS discussion_steps(
                message INTEGER PRIMARY KEY REFERENCES messages, detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS discussion_versions(
                document INTEGER NOT NULL REFERENCES messages, revision INTEGER NOT NULL,
                title TEXT NOT NULL, body TEXT NOT NULL, author TEXT NOT NULL, created REAL NOT NULL,
                source INTEGER REFERENCES messages, section TEXT NOT NULL, restored INTEGER,
                receipt INTEGER UNIQUE REFERENCES messages, PRIMARY KEY(document,revision)
            );
        """)
        if not self.rooms():
            self.create("新的讨论")
        with self.db:
            self.db.execute("UPDATE messages SET state='interrupted' WHERE state='running'")
            self.db.execute("""UPDATE messages SET state='expired' WHERE kind='decision' AND state='pending'
                AND id IN (SELECT message FROM decisions WHERE json_extract(detail,'$.workTask') IS NOT NULL)""")
            self.db.execute("UPDATE messages SET state='unsent' WHERE state='queued'")

    def create(self, name: str, settings: Settings | None = None) -> str:
        rid = new_id()
        with self.db:
            self.db.execute(
                "INSERT INTO rooms VALUES (?,?,?,?)",
                (rid, name, (settings or Settings()).model_dump_json(), time.time()),
            )
        return rid

    def rooms(self) -> list[Json]:
        return [
            dict(row)
            for row in self.db.execute("""
            SELECT id,name,updated,
            (json_extract(settings,'$.mode') IN ('paired','reference')) AS hasProject,
            coalesce(json_extract(settings,'$.archived'),0) AS archived,
            coalesce(json_extract(settings,'$.temporary'),json_extract(settings,'$.reference.task.id') IS NOT NULL) AS temporary,
            json_extract(settings,'$.reference.task.id') AS sourceTask,
            json_extract(settings,'$.reference.task.source') AS sourceChannel,
            json_extract(settings,'$.reference.project') AS sourceProject,
            (SELECT max(id) FROM messages WHERE room=rooms.id AND kind='decision' AND state='pending') AS pending,
            (SELECT count(*) FROM messages WHERE room=rooms.id) AS count,
            (SELECT CASE WHEN title='' THEN substr(body,1,50) ELSE title END FROM messages
                WHERE room=rooms.id ORDER BY id DESC LIMIT 1) AS preview
            FROM rooms ORDER BY archived,updated DESC
        """)
        ]

    def room(self, rid: str) -> Json:
        row = self.db.execute("SELECT * FROM rooms WHERE id=?", (rid,)).fetchone()
        if row is None:
            raise ValueError("找不到讨论室")
        settings = json.loads(row["settings"])
        if settings.get("temporary") is None:
            settings["temporary"] = bool((settings.get("reference") or {}).get("task"))
        if "claude" not in settings and settings.get("agy", {}).get("model", "").startswith("claude-"):
            settings["claude"] = settings.pop("agy")
        return {**dict(row), "settings": Settings(**settings).model_dump()}

    def update(self, rid: str, name: str, settings: Settings) -> None:
        with nullcontext() if self.db.in_transaction else self.db:
            self.db.execute(
                "UPDATE rooms SET name=?,settings=?,updated=? WHERE id=?",
                (name, settings.model_dump_json(), time.time(), rid),
            )

    def add_project(self, name: str, path: str) -> str:
        root = project_root(path)
        for project in self.projects():
            if Path(project["path"]) == root:
                return str(project["id"])
        pid = new_id()
        with self.db:
            self.db.execute("INSERT INTO projects VALUES(?,?,?)", (pid, name or root.name, str(root)))
        return pid

    def projects(self) -> list[Json]:
        return [dict(r) for r in self.db.execute("SELECT * FROM projects ORDER BY rowid DESC")]

    def project(self, pid: str) -> Json:
        row = self.db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise ValueError("请选择项目目录")
        path = project_root(row["path"])
        if path != Path(row["path"]):
            raise ValueError("项目路径已经变化，请重新选择")
        return dict(row)

    def report_files(self, rid: str, report: int = 0) -> list[Json]:
        """只折叠同一回报内同名且字节完全一致的附件，所有原件仍可按编号查看。"""
        rows = self.db.execute(
            """SELECT a.message,a.id,a.name,length(a.content) AS size
               FROM attachments a JOIN messages m ON m.id=a.message
               WHERE m.room=? AND m.kind='report' AND (?=0 OR a.message=?) ORDER BY a.id""",
            (rid, report, report),
        )
        result: list[Json] = []
        originals: dict[tuple[int, str], list[Json]] = {}
        for row in rows:
            item = dict(row)
            result.append(item)
            group = originals.setdefault((item["message"], item["name"]), [])
            for previous in group:
                if (
                    previous["size"] == item["size"]
                    and self.db.execute(
                        """SELECT a.content=b.content FROM attachments a,attachments b
                    WHERE a.id=? AND b.id=?""",
                        (previous["id"], item["id"]),
                    ).fetchone()[0]
                ):
                    item["copyOf"] = previous["id"]
                    break
            else:
                if group:
                    group[0]["hasVariants"] = item["hasVariants"] = True
                    item["compareTo"] = group[0]["id"]
                group.append(item)
        return result

    def messages(self, rid: str) -> list[Json]:
        rows = [
            dict(row) for row in self.db.execute("SELECT * FROM messages WHERE room=? ORDER BY id", (rid,))
        ]
        originals = {m["id"]: m for m in rows}
        selections = dict(
            self.db.execute(
                """SELECT s.message,s.excerpt FROM message_selections s
            JOIN messages m ON m.id=s.message WHERE m.room=?""",
                (rid,),
            )
        )
        for msg in rows:
            if msg["kind"] in ("reply", "explanation") and msg["related"] in originals:
                msg["replyTo"] = self.reference(originals[msg["related"]])
                if msg["id"] in selections:
                    msg["replyTo"].update(excerpt=selections[msg["id"]], selected=True)
        tasks = {r["id"]: r for r in rows if r["kind"] == "task"}
        if tasks:
            for delivery in self.db.execute(
                "SELECT d.* FROM deliveries d JOIN messages m ON m.id=d.task WHERE m.room=?", (rid,)
            ):
                tasks[delivery["task"]]["delivery"] = dict(delivery)
            for session in self.db.execute(
                "SELECT s.* FROM delivery_sessions s JOIN messages m ON m.id=s.task WHERE m.room=?", (rid,)
            ):
                tasks[session["task"]]["delivery"]["session"] = dict(session)
        reports = {r["id"]: r for r in rows if r["kind"] == "report"}
        if reports:
            for attachment in self.report_files(rid):
                reports[attachment["message"]].setdefault("files", []).append(attachment)
        by_id = originals
        for version in self.db.execute(
            """SELECT v.document,v.revision,v.receipt, v.source, v.created,v.author FROM discussion_versions v
            JOIN messages m ON m.id=v.document WHERE m.room=? AND v.receipt IS NOT NULL ORDER BY v.revision""",
            (rid,),
        ):
            by_id[version["document"]].update(revision=version["revision"], updated=version["created"])
            by_id[version["receipt"]].update(revision=version["revision"], source=version["source"])
        for step in self.db.execute(
            "SELECT s.* FROM discussion_steps s JOIN messages m ON m.id=s.message WHERE m.room=?", (rid,)
        ):
            by_id[step["message"]]["step"] = json.loads(step["detail"])
        for decision in self.db.execute(
            "SELECT d.* FROM decisions d JOIN messages m ON m.id=d.message WHERE m.room=?", (rid,)
        ):
            by_id[decision["message"]]["decision"] = json.loads(decision["detail"])
        for file in self.db.execute(
            """SELECT s.message,a.id,a.name,s.excerpt FROM shared_files s
            JOIN attachments a ON a.id=s.attachment JOIN messages m ON m.id=s.message
            WHERE m.room=? ORDER BY s.rowid""",
            (rid,),
        ):
            by_id[file["message"]].setdefault("shared", []).append(dict(file))
        for file in self.db.execute(
            """SELECT l.message,f.id,f.name,f.mime,length(f.content) AS size FROM library_links l
            JOIN library_files f ON f.id=l.file JOIN messages m ON m.id=l.message
            WHERE m.room=? AND f.room=m.room ORDER BY l.rowid""",
            (rid,),
        ):
            by_id[file["message"]].setdefault("library", []).append(dict(file))
        return rows

    @staticmethod
    def reference(message: Json) -> Json:
        return {
            "id": message["id"],
            "author": message["author"],
            "excerpt": (message["title"] or message["body"])[:600],
        }

    def reply_to(self, rid: str, mid: int, selection: str = "") -> Json:
        row = self.db.execute(
            "SELECT id,author,title,body,summary FROM messages WHERE room=? AND id=? AND author!='system'",
            (rid, mid),
        ).fetchone()
        if not row:
            raise ValueError("原消息不在本讨论室中")
        source = self.reference(dict(row))
        if selection:
            source.update(
                text=selection,
                excerpt=selection,
                selection=selection,
                context=selection_context(row["body"], row["summary"], selection),
            )
            return source
        source["text"] = row["body"]
        if row["title"] and row["title"] != row["body"]:
            source["text"] = row["title"] + "\n" + row["body"]
        for shared in self.db.execute(
            "SELECT excerpt FROM shared_files WHERE message=? ORDER BY rowid", (mid,)
        ):
            source["text"] += "\n" + shared["excerpt"]
        for file in self.db.execute(
            """SELECT f.id,f.name FROM library_links l JOIN library_files f ON f.id=l.file
            WHERE l.message=? AND f.room=? ORDER BY l.rowid""",
            (mid, rid),
        ):
            source["text"] += f"\n【文档库 #{file['id']} · {file['name']}】"
            source.setdefault("library", []).append(file["id"])
        return source

    def collect(self, mid: int, folder: Path, *, delivery: bool = False) -> list[str]:
        skipped = []
        for item in output_files(folder, delivery=delivery):
            if not supported_file(item):
                skipped.append(item.name)
                continue
            try:
                self.save_attachment(mid, item)
            except (ValueError, OSError):
                skipped.append(item.name)
        return skipped

    def save_attachment(self, mid: int, item: Path, *, snapshot: bool = False) -> int:
        name = ("过程快照 · " if snapshot else "") + item.name
        with item.open("rb") as stream:
            size = stream.seek(0, 2)
            if size > self.db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH):
                raise ValueError("文件超过本机数据库单条记录容量，原件保留在项目中")
            if snapshot:
                if not size:
                    raise ValueError("文件还没有内容，请稍后再试")
                candidates = self.db.execute(
                    "SELECT id FROM attachments WHERE message=? AND name=? AND length(content)=?",
                    (mid, name, size),
                )
                for (aid,) in candidates:
                    stream.seek(0)
                    with self.db.blobopen("attachments", "content", aid, readonly=True) as previous:
                        if all(
                            previous.read(CHUNK) == stream.read(CHUNK) for _ in range(0, size, CHUNK)
                        ) and not stream.read(1):
                            return int(aid)
            try:
                with self.db:
                    row = self.db.execute(
                        "INSERT INTO attachments(message,name,content) VALUES (?,?,zeroblob(?))",
                        (mid, name, size),
                    )
                    assert row.lastrowid is not None
                    write_content(self.db, "attachments", row.lastrowid, stream)
                    return row.lastrowid
            except sqlite3.DataError as exc:
                raise ValueError("文件超过本机数据库单条记录容量，原件保留在项目中") from exc
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_FULL:
                    raise ValueError("磁盘空间不足，附件未保存") from exc
                raise

    def attachment_info(self, rid: str, aid: int) -> tuple[str, int]:
        row = self.db.execute(
            """SELECT a.name,length(a.content) FROM attachments a
            JOIN messages m ON m.id=a.message WHERE m.room=? AND a.id=?""",
            (rid, aid),
        ).fetchone()
        if row is None:
            raise ValueError("在本讨论室找不到该附件")
        return row[0], row[1]

    def attachment(self, rid: str, aid: int) -> tuple[str, bytes]:
        row = self.db.execute(
            """
            SELECT a.name,a.content FROM attachments a JOIN messages m ON m.id=a.message
            WHERE a.id=? AND m.room=?
        """,
            (aid, rid),
        ).fetchone()
        if row is None:
            raise ValueError("在本讨论室找不到该附件")
        return row["name"], row["content"]

    def document(self, rid: str, mid: int) -> Json:
        row = self.db.execute("SELECT * FROM messages WHERE id=? AND room=?", (mid, rid)).fetchone()
        if not row or row["kind"] not in DOCUMENTS:
            raise ValueError("请从本讨论室选择一份文档")
        return dict(row)

    def append(
        self,
        rid: str,
        author: str,
        body: str,
        kind: str = "text",
        *,
        title: str = "",
        summary: str = "",
        related: int | None = None,
        project: str = "",
        state: str = "",
        delivery: Json | None = None,
        shared: list[Json] | None = None,
        library: list[int] | None = None,
        decision: Json | None = None,
        step: Json | None = None,
        selection: str = "",
    ) -> int:
        now = time.time()
        with nullcontext() if self.db.in_transaction else self.db:
            if kind in ("resolution", "work_answer"):
                updated = self.db.execute(
                    "UPDATE messages SET state=? WHERE id=? AND room=? AND kind='decision' AND state='pending'",
                    (state, related, rid),
                )
                if updated.rowcount != 1:
                    raise ValueError("这项决策已经处理")
            if kind == "report" and related:
                self.db.execute(
                    "UPDATE messages SET state='returned' WHERE id=? AND room=? AND kind='task'",
                    (related, rid),
                )
            row = self.db.execute(
                "INSERT INTO messages VALUES (NULL,?,?,?,?,?,?,?,?,?,?)",
                (rid, author, kind, body, now, title, summary, related, project, state),
            )
            category = None
            if selection:
                self.db.execute("INSERT INTO message_selections VALUES (?,?)", (row.lastrowid, selection))
            if author in AGENTS or (author == "system" and kind == "decision"):
                if kind == "decision" or state == "ask":
                    category = "decision"
                elif kind == "report":
                    category = "work"
                elif kind in ("text", "review", "brief", "explanation") or (
                    kind == "discussion" and not related
                ):
                    category = "answer"
            elif author == "system" and kind in ("error", "note") and related:
                category = "work"
            if category:
                self.db.execute(
                    "INSERT INTO alert_events(message,kind) VALUES(?,?)", (row.lastrowid, category)
                )
            if step is not None:
                self.db.execute(
                    "INSERT INTO discussion_steps VALUES (?,?)",
                    (row.lastrowid, json.dumps(step, ensure_ascii=False)),
                )
            if decision is not None:
                self.db.execute(
                    "INSERT INTO decisions VALUES(?,?)",
                    (row.lastrowid, json.dumps(decision, ensure_ascii=False)),
                )
            if delivery is not None:
                self.db.execute(
                    "INSERT INTO deliveries VALUES (:task,:member,:project_name,:native_id,:model,:effort)",
                    {**delivery, "task": row.lastrowid},
                )
            if shared:
                self.db.executemany(
                    "INSERT INTO shared_files VALUES (?,?,?)",
                    [(row.lastrowid, file["id"], file["excerpt"]) for file in shared],
                )
            for fid in dict.fromkeys(library or []):
                link = self.db.execute(
                    """INSERT INTO library_links(message,file)
                    SELECT ?,id FROM library_files WHERE room=? AND id=?""",
                    (row.lastrowid, rid, fid),
                )
                if not link.rowcount:
                    raise ValueError("附件已失效或不属于本讨论室，请重新添加")
            # 归档只整理列表。有新消息时恢复原群，包括从 Codex 原任务接回的答复。
            self.db.execute(
                """UPDATE rooms SET updated=?,settings=CASE WHEN json_extract(settings,'$.archived')
                   THEN json_set(settings,'$.archived',json('false')) ELSE settings END WHERE id=?""",
                (now, rid),
            )
        assert row.lastrowid is not None
        return row.lastrowid

    def state(self, mid: int, state: str) -> None:
        with self.db:
            self.db.execute("UPDATE messages SET state=? WHERE id=?", (state, mid))

    def discussion_finished(self, rid: str, mid: int, resumable: bool, *, notification: int = 0) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO alert_events(message,kind) VALUES(?,'finished')", (notification or mid,)
            )
            if not mid:
                return
            self.db.execute(
                """INSERT INTO discussion_continuations(room,message) VALUES(?,?)
                ON CONFLICT(room) DO UPDATE SET message=excluded.message""",
                (rid, mid if resumable else None),
            )

    def continuation(self, rid: str) -> Json | None:
        marker = self.db.execute(
            "SELECT message FROM discussion_continuations WHERE room=?", (rid,)
        ).fetchone()
        last = self.db.execute(
            """SELECT id,author,kind,state,body FROM messages WHERE room=?
            AND (id=? OR kind NOT IN ('review','proposal','availability','task','report','explanation','discussion','archive_request','revision','work_answer'))
            AND NOT (kind='decision' AND id IN (SELECT message FROM decisions WHERE json_extract(detail,'$.workTask') IS NOT NULL))
            AND NOT (kind IN ('note','error') AND related IS NOT NULL)
            ORDER BY id DESC LIMIT 1""",
            (rid, marker["message"] if marker else None),
        ).fetchone()
        if not last:
            return None
        paused = last["author"] == "system" and last["kind"] == "availability"
        failed = last["author"] == "system" and last["kind"] == "error" and marker is not None
        if not (paused or failed) and (
            last["author"] not in AGENTS or last["kind"] != "text" or last["state"] == "ask"
        ):
            return None
        if marker is not None:
            if marker["message"] != last["id"]:
                return None
            step = self.db.execute(
                "SELECT detail FROM discussion_steps WHERE message=?", (last["id"],)
            ).fetchone()
            detail = json.loads(step["detail"]) if step else None
            if paused and (not detail or detail.get("ending") != "goal_paused"):
                return None
            if failed and (
                not detail
                or detail.get("ending") != "turn_failed"
                or detail.get("retryMember") not in AGENTS
            ):
                return None
            return {**dict(last), "step": detail}
        # 旧版本只记录了本轮结束，无法区分收束与次数用尽。
        finished = self.db.execute(
            "SELECT 1 FROM alert_events WHERE message=? AND kind='finished'", (last["id"],)
        ).fetchone()
        return dict(last) if finished else None

    def transcript(self, rid: str) -> str:
        name = self.room(rid)["name"]
        lines = [public_message(m) for m in self.messages(rid)]
        return f"# {name}\n\n" + "\n\n---\n\n".join(x for x in lines if x) + "\n"

    def mirrors(self, settings: Settings) -> list[Path]:
        if settings.mode != "paired":
            return []
        return list(
            dict.fromkeys(
                Path(self.project(pid)["path"])
                for pid in [
                    settings.codex_project,
                    settings.agy_project,
                    settings.claude_project or settings.agy_project,
                ]
            )
        )

    def sync(self, rid: str, occupied: tuple[Path, ...] = ()) -> bool:
        settings = Settings(**self.room(rid)["settings"])
        deferred = False
        if settings.mode == "paired":
            body = self.transcript(rid)
            for path in self.mirrors(settings):
                if any(path.is_relative_to(root) or root.is_relative_to(path) for root in occupied):
                    deferred = True
                    continue
                publish(
                    subdirectory(path, storage_name(path, "讨论", rid + ".md"), "讨论"), rid + ".md", body
                )
        return deferred

    def delivery(self, pid: str, rid: str, mid: int) -> Path:
        root = Path(self.project(pid)["path"])
        key = f"{rid}-{mid}"
        return subdirectory(root, storage_name(root, "交付", key), "交付", key)
