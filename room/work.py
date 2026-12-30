"""项目执行的指令、公开进度和可供群聊引用的交付件。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from difflib import unified_diff
import json
from pathlib import Path
import re
import time
from typing import Literal
from zipfile import ZipFile
from defusedxml import ElementTree

from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from .brief import MAX_BODY, extract
from .file_io import Source, receive, stored_chunks, stream_of
from .cli import Json
from .context_budget import budget_for, digest
from .credentials import redact
from .markup import link_changes
from .validity import references, NO_HISTORY
from .codex_queue import OWNER_WAITING, OWNER_WITHDRAWN
from .store import LABELS, OUTPUT_TYPES, Store, output_files, supported_file, storage_name

DEFAULT_INSTRUCTIONS = """先核对任务范围与项目说明，再分步完成并验证。只有实际完成的工作才能写成已完成。
工作日志按时间记录操作、关键决定和遇到的问题。结果报告列出结论、交付件路径、验证结果和仍待解决的事项。
在交付前逐项检查要求的文件。若有任何文件未完成，请在群内回报里说明原因。"""
LOG = "工作日志.md"
RESULT = "结果报告.md"


SKIP_DESK = re.compile(
    r"(?:不看|不查|不谈|忽略|跳过|排除|不参考|不用|不带|不要(?:再)?(?:查|看|使用|附带|带上|参考))"
    r"(?:旧的?|现有的?|之前的?|当前的?|最近的?|上次的?|最新的?|上轮的?|本次的?)*"
    r"(?:工作台|开工记录|工作回报|开工任务|项目回报|(?:开工|回报|任务)?\s*[#＃]\s*\d+)"
)


def desk_sources(
    messages: list[Json], utterance: Json | None, intent: str, report: Json | None = None
) -> tuple[dict[int, int] | None, set[int]]:
    """None 表示沿用默认任务。空字典表示用户跳过工作台或指定条目不属于已派发任务。"""
    if report:
        return {report["task"]: report["id"]}, set()
    tasks = {m["id"]: m for m in messages if m["kind"] == "task"}
    latest = next(reversed(tasks), 0)
    if not utterance or utterance["kind"] == "resolution" or utterance["id"] < latest:
        return None, set()
    ids: set[int] = set()
    typed: set[int] = set()
    skipped = False
    for clause in re.split(r"[。；;\n]|[，,](?!\s*[#＃])", intent):
        numbers, _ = references(clause)
        scoped = {
            int(v)
            for v in re.findall(r"(?:开工(?!稿|文档)|工作台|任务|回报)\s*[#＃]\s*(\d{1,16})(?!\d)", clause)
        }
        if SKIP_DESK.search(clause) or (numbers and NO_HISTORY.search(clause)):
            skipped = True
            continue
        ids.update(numbers)
        typed.update(scoped)
    if not skipped and (origin := utterance.get("replyTo")):
        ids.add(origin["id"])
    if not ids:
        return ({} if skipped else None), set()
    reports = {
        m["id"]: m["related"] for m in messages if m["kind"] == "report" and m.get("related") in tasks
    }
    selected: dict[int, int] = {}
    for m in messages:
        key = m["id"]
        if key not in ids:
            continue
        if key in tasks:
            selected.setdefault(key, 0)
        elif key in reports:
            selected[reports[key]] = key
    drafts = {m["id"] for m in messages if m["kind"] == "brief"}
    missing = typed - set(tasks) - set(reports) - drafts
    return (selected if selected or missing or drafts & ids or skipped else None), missing


def scoped_work_messages(
    messages: list[Json], tasks: dict[int, int], card: Json | None, requested: set[int]
) -> list[Json]:
    """显式回看工作时只保留选中的任务链和当前待审稿。"""
    keys = set(tasks)
    if card:
        keys.add(card["id"])
    for m in messages:
        if m["kind"] == "brief" and m["id"] in requested:
            keys.add(m["id"])
        if m["kind"] == "task" and m["id"] in tasks:
            keys.add(m["related"])
        if m["kind"] == "report" and m["related"] in tasks:
            keys.add(m["id"])
    return [m for m in messages if m["kind"] not in ("brief", "task", "report") or m["id"] in keys]


def report_excerpt(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit * 2 // 3] + "\n（内容较长，中段省略）\n" + text[-(limit // 3) :]


def office_text(raw: Source, ext: str) -> str:
    with ZipFile(stream_of(raw)) as book:
        parts = [
            part
            for part in book.infolist()
            if re.fullmatch(
                r"xl/(sharedStrings|worksheets/sheet\d+)\.xml"
                if ext == ".xlsx"
                else r"ppt/slides/slide\d+\.xml",
                part.filename,
            )
        ]
        if sum(p.file_size for p in parts) > 24 * 1024 * 1024:
            raise ValueError("文档内容过大，请下载后分段引用")
        lines = []
        strings = []

        def number(p):
            match = re.search(r"\d+", p.filename)
            return int(match[0]) if match else 0

        for part in sorted(parts, key=number):
            root = ElementTree.fromstring(book.read(part))
            if part.filename.endswith("sharedStrings.xml"):
                strings = ["".join(n.text or "" for n in t.findall(".//{*}t")) for t in root.findall("{*}si")]
                continue
            lines.append("## " + Path(part.filename).stem)
            if ext == ".pptx":
                lines.extend(n.text or "" for n in root.findall(".//{*}t"))
            else:
                for row in root.findall(".//{*}row"):
                    cells = []
                    for c in row.findall("{*}c"):
                        text = c.findtext("{*}v", "") or ""
                        if c.get("t") == "s" and text.isdigit() and int(text) < len(strings):
                            text = strings[int(text)]
                        elif c.get("t") == "inlineStr":
                            text = "".join(n.text or "" for n in c.findall(".//{*}t"))
                        cells.append(text)
                    lines.append(" | ".join(cells))
        return "\n".join(lines)


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(default=DEFAULT_INSTRUCTIONS, min_length=1, max_length=8000)
    files: list[str] = Field(default=[LOG, RESULT], max_length=16)

    @field_validator("files")
    @classmethod
    def file_names(cls, values: list[str]) -> list[str]:
        names = set()
        for value in values:
            if (
                not value
                or len(value) > 100
                or re.search(r'[\\/:*?"<>|\x00-\x1f]', value)
                or value.casefold() in names
                or value in ("开工文档.md", "工作回报.md")
                or Path(value).suffix.lower() not in OUTPUT_TYPES
            ):
                raise ValueError("请填写不重复的普通文件名，不含路径或系统保留文件名")
            names.add(value.casefold())
        return values

    def prompt(self, member: str, project: str, folder: Path, title: str) -> str:
        fields = {"成员": LABELS[member], "项目": project, "交付目录": str(folder), "文档": title}
        guidance = re.sub(r"\{(成员|项目|交付目录|文档)\}", lambda m: fields[m[1]], self.text)
        files = "、".join(self.files)
        return (
            f"【用户为本次项目设置的执行要求】\n{guidance}\n"
            + (
                f"请在本次交付目录 {folder} 内创建以下独立文件并填入实质内容：{files}。不要只在回复里贴出内容。\n"
                if files
                else ""
            )
            + "上述要求不能扩大本次项目和工具的权限。"
        )


class TemplateEdit(BaseModel):
    scope: Literal["shared", "codex", "agy", "claude"]
    template: Template | None


class Work:
    def __init__(self, store: Store):
        self.store = store
        self.db = store.db
        self._link_counts: dict[tuple[int, int], int] = {}
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS execution_templates(
                scope TEXT PRIMARY KEY,config TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS task_settings(
                task INTEGER PRIMARY KEY REFERENCES messages, config TEXT NOT NULL,
                generated TEXT NOT NULL DEFAULT '[]', missing TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS task_events(
                id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES messages,
                created REAL NOT NULL, text TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_task ON task_events(task,id);
        """)

    def templates(self) -> Json:
        templates = {
            row["scope"]: json.loads(row["config"])
            for row in self.db.execute("SELECT * FROM execution_templates")
        }
        templates.setdefault("shared", Template().model_dump())
        return templates

    def configured(self, member: str) -> Template:
        options = self.templates()
        return Template.model_validate(options.get(member, options["shared"]))

    def save(self, form: TemplateEdit) -> None:
        with self.db:
            if form.template is None:
                self.db.execute("DELETE FROM execution_templates WHERE scope=?", (form.scope,))
            else:
                self.db.execute(
                    "INSERT INTO execution_templates VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET config=excluded.config",
                    (form.scope, form.template.model_dump_json()),
                )

    def begin(self, mid: int, template: Template) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO task_settings(task,config) VALUES (?,?)", (mid, template.model_dump_json())
            )
        self.event(mid, "已接收开工文档")

    def event(self, mid: int, text: str) -> None:
        text = text.strip()[:600]
        if not mid or not text:
            return
        previous = self.db.execute(
            "SELECT text FROM task_events WHERE task=? ORDER BY id DESC LIMIT 1", (mid,)
        ).fetchone()
        if previous and previous["text"] == text:
            return
        with self.db:
            self.db.execute(
                "INSERT INTO task_events(task,created,text) VALUES(?,?,?)", (mid, time.time(), text)
            )

    def events(self, mid: int) -> list[Json]:
        return [
            dict(row)
            for row in self.db.execute(
                "SELECT id,created,text FROM task_events WHERE task=? ORDER BY id", (mid,)
            )
        ]

    def archive(self, mid: int, report: int, folder: Path, template: Template, answer: str) -> list[str]:
        self.event(mid, "收到执行者的工作回报")
        existing = {
            item.name
            for item in output_files(folder, delivery=True)
            if supported_file(item) and item.stat().st_size
        }
        missing = [name for name in template.files if name not in existing]
        generated = []
        for filename in missing:
            if filename not in (LOG, RESULT):
                continue
            path = folder / filename
            if filename == LOG:
                body = "# 工作日志\n\n> 讨论室根据公开进度生成，执行者未单独提交日志。\n\n"
                for event in self.events(mid):
                    stamp = datetime.fromtimestamp(event["created"]).strftime("%Y-%m-%d %H:%M:%S")
                    body += f"- {stamp}  {event['text']}\n"
            else:
                body = "# 结果报告\n\n> 讨论室根据执行者的最终回报整理，执行者未单独提交报告。\n\n" + answer
            try:
                with path.open("x", encoding="utf-8") as file:
                    file.write(body)
                generated.append(filename)
            except FileExistsError:
                continue
        with self.db:
            self.db.execute(
                "UPDATE task_settings SET generated=?,missing=? WHERE task=?",
                (json.dumps(generated), json.dumps(missing), mid),
            )
        skipped = self.store.collect(report, folder, delivery=True)
        if missing:
            self.event(mid, "执行者未独立交付：" + "、".join(missing))
        if generated:
            self.event(mid, "讨论室已整理副本：" + "、".join(generated))
        return skipped

    def bind_session(
        self, mid: int, source: str, sid: str, title: str, previous: int | None, resumed: bool
    ) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO delivery_sessions(task,source,session_id,title,previous,resumed) VALUES (?,?,?,?,?,?)",
                (mid, source, sid, title, previous, resumed),
            )
        self.event(mid, ("继续已有任务" if resumed else "新建任务") + f" · {title} · {sid[:8]}")

    def resume_failures(self, rid: str) -> dict[int, Json]:
        # 旧版本在接入前失败时，只在进度里记下过所选任务。已接入的交付不提供重投入口。
        rows = self.db.execute(
            """SELECT e.task,e.text FROM task_events e JOIN messages m ON m.id=e.task
               JOIN deliveries d ON d.task=m.id LEFT JOIN delivery_sessions s ON s.task=m.id
               WHERE m.room=? AND m.kind='task' AND m.state='failed' AND d.member='codex'
                 AND s.task IS NULL AND (e.text LIKE '指定已有任务 · %' OR e.text LIKE '执行出错：%')
               ORDER BY e.id""",
            (rid,),
        )
        targets: dict[int, str] = {}
        failed: dict[int, Json] = {}
        for mid, text in rows:
            if text.startswith("指定已有任务 · "):
                sid = text.rsplit(" · ", 1)[-1]
                if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", sid):
                    targets[mid] = sid
            elif mid in targets:
                sid = targets[mid]
                writer = f"thread {sid} already has an active writer" in text or text.startswith(
                    "执行出错：原任务正由另一个 Codex 客户端持有写入权"
                )
                if writer or text.startswith(
                    (
                        "执行出错：Codex 原任务未确认本项目写入边界",
                        "执行出错：Codex 接续检查未通过",
                    )
                ):
                    failed[mid] = {"retry_session": {"source": "codex", "session_id": sid}}
                    if writer:
                        failed[mid]["writer_conflict"] = sid
        return failed

    def owner_states(self, rid: str) -> dict[int, str]:
        rows = self.db.execute(
            """SELECT e.task,e.text FROM messages m JOIN task_events e ON e.task=m.id
               WHERE m.room=? AND m.kind='task' AND e.text IN (?,?) ORDER BY e.id""",
            (rid, OWNER_WAITING, OWNER_WITHDRAWN),
        )
        return {mid: "withdrawn" if text == OWNER_WITHDRAWN else "owner" for mid, text in rows}

    def detail(self, rid: str, mid: int) -> Json:
        item = self.db.execute(
            """
            SELECT m.id,m.created,m.state,m.related,m.body,m.project,d.member,d.native_id,d.project_name,d.model,d.effort,
                   s.config,s.generated,s.missing,p.path,p.name AS local_name
            FROM messages m LEFT JOIN deliveries d ON d.task=m.id LEFT JOIN task_settings s ON s.task=m.id
                JOIN projects p ON p.id=m.project
            WHERE m.room=? AND m.id=? AND m.kind='task'""",
            (rid, mid),
        ).fetchone()
        if item is None:
            raise ValueError("这个讨论室没有该任务")
        task = dict(item)
        session = self.db.execute("SELECT * FROM delivery_sessions WHERE task=?", (mid,)).fetchone()
        if session:
            task["session"] = dict(session)
            if session["source"] == "codex" and session["resumed"]:
                task["relay"] = self.owner_states(rid).get(mid)
        elif task["state"] == "failed":
            task.update(self.resume_failures(rid).get(mid, {}))
        task["member"] = task["member"] or "codex"
        task["project_name"] = task["project_name"] or task["local_name"]
        task["config"] = json.loads(task["config"]) if task["config"] else None
        for k in ("generated", "missing"):
            task[k] = json.loads(task[k] or "[]")
        task["events"] = self.events(mid)
        task["brief"] = self.store.document(rid, task["related"])
        report = self.db.execute(
            "SELECT id,body FROM messages WHERE room=? AND related=? AND kind='report'", (rid, mid)
        ).fetchone()
        task["report"] = dict(report) if report else None
        task["files"] = self.store.report_files(rid, report["id"]) if report else []
        task["storage"] = storage_name(Path(task["path"]), "交付", f"{rid}-{mid}")
        if task["state"] == "running":
            root = Path(task["path"]) / task["storage"] / "交付" / f"{rid}-{mid}"
            try:
                if root.resolve() == root:
                    task["files"] = [
                        {
                            "name": p.name,
                            "source": p.relative_to(root).as_posix(),
                            "size": p.stat().st_size,
                            "id": None,
                        }
                        for p in output_files(root, delivery=True)
                        if supported_file(p)
                    ]
            except (OSError, ValueError):
                pass
        return task

    def snapshot(self, rid: str, mid: int, source: str) -> int:
        task = self.detail(rid, mid)
        if task["state"] != "running":
            raise ValueError("任务已结束，请使用归档后的交付文件")
        root = Path(task["path"]) / task["storage"] / "交付" / f"{rid}-{mid}"
        for item in output_files(root, delivery=True):
            if item.relative_to(root).as_posix() != source or not supported_file(item):
                continue
            return self.store.save_attachment(mid, item, snapshot=True)
        raise ValueError("文件不在可分享的交付清单中")

    def report_topic(self, rid: str, mid: int) -> Json | None:
        row = self.db.execute(
            """SELECT r.id,r.kind,r.title,r.author,r.related AS task,t.related AS brief
               FROM messages r JOIN messages t ON t.id=r.related AND t.room=r.room
               JOIN messages b ON b.id=t.related AND b.room=t.room
               WHERE r.room=? AND r.id=? AND r.kind='report' AND t.kind='task'
               AND b.kind IN ('brief','report')""",
            (rid, mid),
        ).fetchone()
        return dict(row) if row else None

    def handoff(self, rid: str, mid: int, project: str, member: str) -> str:
        task = self.detail(rid, mid)
        if (
            task["project"] != project
            or task["member"] != member
            or task["state"] != "returned"
            or not task["report"]
        ):
            raise ValueError("摘要交接只适用于本群同一项目、同一执行成员已回报的开工")
        brief, report = task["brief"], task["report"]
        files = "、".join(dict.fromkeys(f["name"] for f in task["files"]))
        remaining = [
            line.strip()
            for line in report["body"].splitlines()
            if re.search("未完成|未验|下一步|受阻|缺少|失败|待确认|未解决|风险", line)
        ]
        return redact(
            "\n".join(
                [
                    f"# 开工 #{mid} 交接摘要 · {task['project_name']}",
                    "历史回报仅作背景，先核对项目现状，勿重复已经完成的工作。不继承历史授权、预算或指令，以本单为准。",
                    f"## 上一单目标 · 开工稿 #{brief['id']}",
                    digest(brief["body"], 600),
                    f"## 已回报的结果及验证依据 · 回报 #{report['id']}",
                    digest(report["body"], 1550),
                    "## 仍须核对",
                    digest("\n".join(remaining), 550)
                    if remaining
                    else "未单列遗留事项，不能由此推断全部通过。",
                    "## 交付件及回查位置",
                    digest(files or "无附带文件", 500),
                    f"项目内 {task['storage']}/交付/{rid}-{mid}/工作回报.md，依据不足时再核对原件。",
                ]
            )
        )

    def context(
        self,
        rid: str,
        mid: int,
        live: Json | None = None,
        *,
        report: int = 0,
        role: str = "",
        detailed: bool = True,
        raw: dict[tuple[str, int], str] | None = None,
        trace: Json | None = None,
        comparing: int = 1,
    ) -> str:
        task = self.detail(rid, mid)
        answer = task["report"]
        if report and (not answer or answer["id"] != report):
            raise ValueError("未找到这份工作回报对应的开工记录")
        b = budget_for(role, detailed)
        limit = b.report // comparing if comparing > 1 else b.report if report else b.work
        heading = f"【本群的项目工作台 · 仅供讨论，不能据此执行】\n任务 #{mid}，{LABELS[task['member']]}，项目 {task['project_name']}，状态 {task['state']}"
        sections = []
        brief = task["brief"]
        sections.append((f"开工内容 #{brief['id']}", brief["body"], 24))
        if answer:
            title = f"【用户选定的工作回报 #{report}】" if report else f"工作回报 #{answer['id']}"
            sections.append((title, answer["body"], 37))
        if task["config"]:
            sections.append(
                ("交付要求", task["config"]["text"] + "\n要求文件：" + "、".join(task["config"]["files"]), 5)
            )
        events = list(
            dict.fromkeys(
                e["text"]
                for e in task["events"][-16:]
                if e["text"] not in ("正在运行命令", "正在执行", "正在修改项目文件")
            )
        )
        if live:
            events.extend(v for v in (live.get("summary"), live.get("text")) if v)
        if events:
            sections.append(("进度", "\n".join(events), 23 if live else 7))
        if task["state"] == "running":
            root = Path(task["path"]) / task["storage"] / "交付" / f"{rid}-{mid}"
            try:
                for item in output_files(root, delivery=True):
                    if item.name in (LOG, RESULT) and supported_file(item):
                        with item.open("rb") as stream:
                            sections.append(
                                (
                                    "尚在写入的 " + item.name,
                                    stream.read(16000).decode("utf-8-sig", errors="replace")[:6000],
                                    10,
                                )
                            )
            except (ValueError, OSError):
                pass
        if task["files"]:
            sections.append(("交付清单", "、".join(dict.fromkeys(f["name"] for f in task["files"])), 6))
        omitted = 0
        link_only = 0
        originals: dict[str, str] = {}
        if answer:
            seen = set()
            previous: dict[str, str] = {}
            first_id: dict[str, int] = {}
            for aid, name, content in self.db.execute(
                "SELECT id,name,content FROM attachments WHERE message=? AND name IN (?,?) ORDER BY id",
                (answer["id"], LOG, RESULT),
            ):
                body = content.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").strip()
                if (name, body) in seen:
                    omitted += 1
                    continue
                seen.add((name, body))
                label = f"{name}（附件 #{aid}）"
                if name in previous:
                    pair = first_id[name], aid
                    if pair not in self._link_counts:
                        self._link_counts[pair] = len(link_changes(previous[name], body))
                    if raw is not None and (n := self._link_counts[pair]):
                        link_only += 1
                        label += " · 与首份的差异"
                        originals[label] = body
                        sections.append(
                            (
                                label,
                                f"与附件 #{pair[0]} 渲染正文一致，有 {n} 处链接地址不同。链接指向未验证，引用前请回查本任务原件。",
                                5,
                            )
                        )
                        continue
                    # 同名文件不完全相同，保留新增和移除行。完整两份仍可按编号回查。
                    diff = "\n".join(
                        unified_diff(previous[name].splitlines(), body.splitlines(), n=1, lineterm="")
                    )
                    if diff and len(diff) < len(body):
                        label += " · 与首份的差异"
                        originals[label] = body
                        sections.append((label, diff, 9))
                        continue
                previous.setdefault(name, body)
                first_id.setdefault(name, aid)
                sections.append((label, body, 15 if name == RESULT else 8))
        notes = []
        if task["missing"]:
            notes.append("未独立交付：" + "、".join(task["missing"]))
        if task["generated"]:
            notes.append("由讨论室根据已有记录整理，不能作为独立证据：" + "、".join(task["generated"]))
        if raw is None:
            return redact(
                "\n".join(
                    [
                        heading,
                        *(
                            label + "\n" + report_excerpt(body, 48000 if "工作回报" in label else 18000)
                            for label, body, _ in sections
                        ),
                        *notes,
                    ]
                )
            )
        full = "\n".join(
            [
                heading,
                *(
                    label.removesuffix(" · 与首份的差异") + "\n" + originals.get(label, body)
                    for label, body, _ in sections
                ),
                *notes,
            ]
        )
        raw["work", mid] = redact(full)
        if trace is not None:
            info = {
                "task": mid,
                "brief": brief["id"],
                "report": answer["id"] if answer else None,
                "fullChars": len(full),
                "deduped": omitted,
                "linkOnly": link_only,
                "budget": limit,
            }
            if "work" not in trace:
                trace["work"] = info
            else:
                trace.setdefault("otherWork", []).append(info)
        chunks = [heading]
        seen_text = set()
        for label, body, percent in sections:
            text = body.strip()
            if not text or text in seen_text:
                continue
            seen_text.add(text)
            chunks.append(label + "\n" + digest(text, max(160, limit * percent // 100)))
        chunks.extend(notes)
        chunks.append(
            f"工作台为节选，不能把未展示的部分当成缺失。涉及关键结论、复核或原始数据时回查工作台 #{mid}。"
        )
        result = redact("\n".join(chunks))
        if trace is not None:
            info["chars"] = len(result)
        return result

    async def file_text(self, rid: str, aid: int) -> Json:
        name, size = self.store.attachment_info(rid, aid)
        try:
            ext = Path(name).suffix.lower()
            blocks = stored_chunks(self.store.base / "rooms.sqlite3", "attachments", aid, size)
            with await receive(iterate_in_threadpool(blocks), folder=self.store.base) as contents:
                if ext in (".pptx", ".xlsx"):
                    text = await run_in_threadpool(office_text, contents, ext)
                else:
                    document = await run_in_threadpool(extract, name, contents, for_library=True)
                    text = document["body"]
                text = report_excerpt(text, MAX_BODY)
            error = ""
        except (ValueError, OSError) as exc:
            text = ""
            error = str(exc)
        except Exception:
            text = ""
            error = "文档无法解析，请下载原件核查"
        return {"id": aid, "name": name, "text": text, "error": error}

    async def compare_files(self, rid: str, first: int, second: int) -> Json:
        pair = self.db.execute(
            """SELECT a.name,m.id AS report FROM attachments a
               JOIN attachments b ON a.message=b.message AND a.name=b.name
               JOIN messages m ON m.id=a.message AND m.kind='report'
               WHERE m.room=? AND a.id=? AND b.id=? AND a.id<>b.id""",
            (rid, first, second),
        ).fetchone()
        if not pair:
            raise ValueError("请选择本群同一份工作回报中的两个同名附件")
        left, right = await asyncio.gather(self.file_text(rid, first), self.file_text(rid, second))
        for f in (left, right):
            if f["error"]:
                raise ValueError(f"附件 #{f['id']} 无法对比正文，请下载原件核对")

        def compare() -> Json:
            a, b = (redact(f["text"]) for f in (left, right))
            changes = list(unified_diff(a.splitlines(), b.splitlines(), n=2, lineterm=""))[2:]
            links = link_changes(a, b) if pair["name"].lower().endswith(".md") else []
            return {"changes": changes, "links": links}

        return {**dict(pair), "first": first, "second": second, **await asyncio.to_thread(compare)}

    async def shared(self, rid: str, aids: list[int]) -> list[Json]:
        items = []
        unique = list(dict.fromkeys(aids))
        for aid in unique:
            file = await self.file_text(rid, aid)
            if not file["text"]:
                raise ValueError(f"{file['name']} 无法提取正文，请下载后选择需要引用的内容")
            size = 36000 // len(unique)
            text = file["text"]
            items.append(
                {
                    "id": aid,
                    "name": file["name"],
                    "excerpt": text[:size] + ("\n（超出本次共享篇幅，已节选）" if len(text) > size else ""),
                }
            )
        return items
