import asyncio
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field

from . import alerts, brief_review, decisions, inbox, project_return, return_reply, web_access
from .archive import archive_intent, discuss_after, markdown_document
from .brief import MAX_BODY, import_brief
from .file_io import CHUNK, receive, stored_chunks
from .library import upload_name
from .handoff import references_pending, split_brief
from .cli import Json, read_usage
from .usage import local_usage
from .continuity import handbook, handover, planned_turns, roadmap
from .dialogue import Hub, READING_DEFAULTS
from .discussion_tools import runtime as check_runtime
from .goal_cycle import GoalCycle
from .automatic import Flow
from .turn_context import preview as preview_context
from .markup import MARKDOWN, picture
from .memory import Change, Entry
from .semantic import SemanticIndex
from .viking import VikingPlanner
from .validity import Validity
from .materials import excluded_files, focused_only, page_requests, relevant
from .notebase import CardKey, Mode as KnowledgeMode, Query
from .skills import ImportSkill, Policy
from .revisions import revision_request, continue_revision, sections
from .revision_batch import reviewed_batch, submit_draft
from .projects import Projects, Selection, Setup
from .project_start import Existing, ProjectStart, Topic
from .store import (
    AGENTS,
    LABELS,
    Agent,
    Choice,
    ClaudeChannel,
    ModelId,
    NativeProject,
    QuotaWindow,
    QuotaPercent,
    Settings,
    Store,
    mentions,
    project_root,
)
from .task_sessions import SessionCatalog, SessionRef
from .work import Template, TemplateEdit
from .work_questions import Answers, ApprovalAnswer
from .codex_access import Access, ScopeRequired, scope_draft
from .credentials import redact

ROOT = Path(__file__).resolve().parent.parent


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Title(Form):
    name: str = Field(default="新的讨论", min_length=1, max_length=60)
    temporary: bool = False


class DesktopExit(Form):
    unread: list[str] = Field(default_factory=list)


DISCUSSION_PREFERENCES = {*READING_DEFAULTS, "web_search", "quick_check", "check_limits"}


class Edit(Title):
    settings: Settings
    changed: list[str] | None = None


class Membership(Form):
    enabled: bool


class AutoReview(Form):
    enabled: bool = Field(strict=True)


class Channel(Form):
    channel: ClaudeChannel


class KnowledgeSettings(Form):
    mode: KnowledgeMode


class Lookup(Form):
    query: str = Field(min_length=1, max_length=900)
    history: bool = False


class ProjectLookup(Form):
    member: Agent
    query: str = Field(default="", max_length=900)
    refresh: bool = False
    summary: bool = False


class ProjectExcerpt(Form):
    message: int
    index: int = Field(ge=0)


class ReferenceUse(Form):
    mode: Literal["auto", "current", "history"]


class Project(Form):
    name: str = Field(default="", max_length=60)
    path: str = Field(min_length=1, max_length=1024)


class PickModel(Form):
    model: ModelId = ""


class Talk(Form):
    models: dict[Agent, ModelId] = Field(default_factory=dict)
    text: str = Field(default="", max_length=24000)
    reply_to: int | None = None
    selection: str = Field(default="", max_length=24000)
    files: list[int] = Field(default_factory=list, max_length=8)
    library: list[int] = Field(default_factory=list, max_length=8)
    task: int | None = None
    target: Agent | Literal["", "save"] = ""
    insert: Literal["normal", "live", "retry", "direct", "guide", "leave"] = "normal"


class Passage(Form):
    # 显式传 null 表示解释整条，未提供字段或空选段仍然报错。
    selection: str | None = Field(min_length=1, max_length=24000)


class ExplanationFeedback(Form):
    feedback: str = Field(default="", max_length=4000)


class ChoiceFeedback(ExplanationFeedback):
    previous: str = Field(default="", max_length=8000)


class Speakers(Form):
    members: list[Agent] = Field(default_factory=list, max_length=len(AGENTS))
    models: dict[Agent, ModelId] = Field(default_factory=dict)


class ReplyLookup(Form):
    note: int = Field(default=0, ge=0, lt=2**63, strict=True)
    turn: str = Field(default="", max_length=180)


class DiscussReply(Speakers):
    note: int = Field(ge=0, lt=2**63, strict=True)
    project: str
    task: str
    turn: str = Field(min_length=1, max_length=180)
    focus: str = Field(default="", max_length=2000)


class Proposal(Form):
    scope: Literal["global", "room"] = "global"
    body: str = Field(min_length=1, max_length=8000)
    base: int
    replace: int = 0


class Draft(PickModel):
    scope: Literal["global", "room"] = "global"
    member: Agent
    instruction: str = Field(default="", max_length=4000)


class Styles(Form):
    values: dict[str, str]


class Document(Form):
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=MAX_BODY)
    related: int | None = None


class ArchiveForm(Form):
    source: int | None = None
    title: str = Field(default="", max_length=100)
    body: str = Field(default="", max_length=MAX_BODY)
    propose: bool = False
    clause: str = Field(default="", max_length=8000)


class Organize(PickModel):
    member: Agent
    instruction: str = Field(default="", max_length=4000)
    propose: bool = False
    discuss: bool = False


class VersionBase(Form):
    base: int = Field(ge=1)


class Revision(VersionBase):
    section: str = Field(min_length=1, max_length=500)
    source: int | None = None
    body: str = Field(default="", max_length=MAX_BODY)


class Source(Form):
    source: str = Field(min_length=1, max_length=8192)


class Figure(Source):
    message: int = 0


class ExecutionTarget(Form):
    member: Agent = "codex"
    claude_channel: ClaudeChannel | None = None
    project: str = ""
    native: Selection | None = None


class Delivery(ExecutionTarget):
    handoff: int = Field(default=0, ge=0, strict=True)
    model: ModelId = ""
    codex_access: Access | None = None
    allow_owner_queue: bool = Field(default=False, strict=True)
    document: int
    memories: list[int] = Field(default_factory=list)
    charter_id: int = 0
    task_mode: Literal["new", "existing"] = "new"
    session: SessionRef | None = None
    choice: Choice | None = None
    template: Template | None = None
    confirm: Literal[True]


class QuickDelivery(Form):
    handoff: int = Field(default=0, ge=0, strict=True)
    previous: int
    codex_access: Access | None = None
    new_task: bool = Field(default=False, strict=True)
    confirm: Literal[True]
    allow_owner_queue: bool = Field(default=False, strict=True)


class AutoStart(Delivery):
    auto_handoff: bool = Field(default=False, strict=True)
    resume_after: int | None = Field(default=None, ge=0, strict=True)
    goal: str = Field(min_length=1, max_length=24000)
    document: int = Field(default=0, ge=0)
    quota_stops: dict[Agent, dict[QuotaWindow, QuotaPercent]] = Field(default_factory=dict)


class ResumeAutomatic(Form):
    after: int = Field(ge=0, strict=True)
    confirm: Literal[True]


def make_app(base: Path = ROOT / ".data", probe: bool = True, hub: Hub | None = None, *, web_port: int = 0) -> FastAPI:
    hub = hub or Hub(Store(base))
    db = hub.store

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if probe:
            hub.planner = VikingPlanner(db.base)
            hub.planner.start()
            hub.semantic = SemanticIndex(db.base)
            hub.projects.native = True
            for room in db.rooms():
                hub.index_room(room["id"])
                # 临时提问的项目在打开时按需加载，重启不用回放每一间旧讨论。
                if not room["sourceProject"]:
                    hub.projects.warm(room["id"])
            hub.balances.reader = read_usage
            hub.refresh()
        hub.automation.restore()
        try:
            yield
        finally:
            await hub.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub
    native = Projects(db)
    app.state.projects = native
    sessions = SessionCatalog(db)
    app.state.sessions = sessions
    starts = ProjectStart(hub, native, sessions)
    app.state.project_start = starts
    app.state.closing = False
    access = web_access.WebAccess(db.base, web_port)
    web_access.install(app, access, hub.changed)

    @app.middleware("http")
    async def authorize(request: Request, call_next):
        response = access.check(request)
        if response is None:
            if app.state.closing:
                return JSONResponse({"detail": "讨论室正在关闭"}, status_code=503)
            response = await call_next(request)
        if request.url.path == "/static/diagram.html":
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src data:; "
                "frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
            )
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
                "form-action 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data: blob:"
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.state.remote:
            response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.url.path == "/static/diagram.html" else "DENY"
            response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(OSError)
    async def invalid(request: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/")
    async def index(request: Request):
        if request.state.remote and not request.state.device:
            return FileResponse(ROOT / "static/web-login.html")
        return FileResponse(ROOT / "static/index.html")

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(ROOT / "static/manifest.webmanifest", media_type="application/manifest+json")

    # 只复用相同原文的排版。文件、回执、审批和房间状态仍从当前讨论室读取。
    cached_html = lru_cache(maxsize=1024)(MARKDOWN.render)
    cached_document = lru_cache(maxsize=16)(MARKDOWN.render)

    def message_html(text: str) -> str:
        if len(text) <= 16000:
            return cached_html(text)
        return cached_document(text) if len(text) <= 120000 else MARKDOWN.render(text)

    def live_jobs():
        jobs = {k: j.view() for k, j in hub.discussions.items()}
        for job in jobs.values():
            for item in (job["main"], job["peer"], job.get("liveSummary") or {}):
                if item.get("text"):
                    item["html"] = MARKDOWN.render(item["text"])
        return jobs

    def live_work():
        return {k: j.view() for k, j in hub.executions.items()}

    def settings_result(rid: str, previous: int) -> Json:
        # 保存期间如果还有新发言等变化，客户端会改为拉取最新的完整状态。
        continuation = hub.continuation(rid)
        current = hub.room(rid)
        rooms = db.rooms()
        providers = {member: hub.info(rid, member) for member in AGENTS}
        return {
            "previousRevision": previous,
            "changes": {
                "revision": hub.revision,
                "rooms": rooms,
                "inbox": inbox.collect(hub, rooms),
                "room": current,
                "turns": planned_turns(current["settings"], providers, hub.automation.active(rid)),
                "automation": hub.automation.view(rid),
                "semantic": hub.index_state(rid),
                "autoMemory": hub.memory.automatic(rid),
                "continueFrom": continuation["id"] if continuation else None,
                "syncError": hub.sync_errors.get(rid),
            },
        }

    def quick_target(rid: str) -> Json | None:
        row = db.db.execute(
            """SELECT m.id,m.project,d.member,d.project_name,d.native_id,p.path,
                      s.source,s.session_id,s.resumed,s.title
               FROM messages m JOIN deliveries d ON d.task=m.id JOIN projects p ON p.id=m.project
               LEFT JOIN delivery_sessions s ON s.task=m.id
               WHERE m.room=? AND m.state='returned' AND m.kind='task' ORDER BY m.id DESC LIMIT 1""",
            (rid,),
        ).fetchone()
        if not row or not row["source"]:
            return None
        provider = hub.provider_key(rid, row["member"])
        if (provider == "cc") != (row["source"] == "cc"):
            return None
        receipt = db.db.execute(
            "SELECT c.detail FROM reply_contexts c JOIN messages m ON m.id=c.message WHERE m.room=? AND m.kind='report' AND m.related=?",
            (rid, row["id"]),
        ).fetchone()
        selected = json.loads(receipt[0]).get("model", {}) if receipt else {}
        return {
            **dict(row),
            "model": selected.get("id", "") if selected.get("explicit") else "",
        }

    @app.get("/api/rooms/{rid}/timeline-html")
    async def timeline_html(rid: str, ids: str):
        # 仅按同一讨论室的消息主键读取，不接收客户端提供的待渲染正文。
        if not re.fullmatch(r"[1-9]\d{0,17}(?:,[1-9]\d{0,17}){0,23}", ids):
            raise ValueError("每次可以读取 1 至 24 条消息")
        keys = list(dict.fromkeys(int(x) for x in ids.split(",")))
        rows = db.db.execute(
            "SELECT id,body FROM messages WHERE room=? AND kind IN ('text','reply','review','brief','report') "
            f"AND id IN ({','.join('?' for _ in keys)})",
            (rid, *keys),
        )
        return {str(row["id"]): message_html(row["body"]) for row in rows}

    @app.get("/api/state")
    async def state(request: Request, room: str = "", startup: bool = False):
        rooms = db.rooms()
        rid = (
            room
            if any(r["id"] == room and not (startup and r["archived"]) for r in rooms)
            else rooms[0]["id"]
        )
        last_seen = request.headers.get("x-heyi-through", "")
        timeline = bool(re.fullmatch(r"[0-9]{1,18}", last_seen))
        on_open = timeline and request.headers.get("x-heyi-documents") == "on-open"
        through = int(last_seen) if timeline and room == rid else 0
        messages = db.messages(rid)
        hub.memory.annotate(rid, messages)
        entries = hub.memory.entries(rid)
        catalog = hub.library.catalog(rid)
        validity = Validity.collect(db.db, rid, catalog, entries)
        for file in catalog:
            file["historical"] = validity.old_files.get(file["id"], "")
        for entry in entries:
            entry["supersedes"] = validity.supersedes.get(entry["id"], [])
        continuation = hub.continuation(rid)
        failures = hub.work.resume_failures(rid) if any(m["state"] == "failed" for m in messages) else {}
        relayed = (
            hub.work.owner_states(rid) if any(m.get("delivery", {}).get("session") for m in messages) else {}
        )
        briefs = {m["related"]: m for m in messages if m["kind"] == "brief" and m["related"]}
        cards = brief_review.timeline_cards(messages)
        pending = next(reversed(cards.values()), None)
        if pending and pending["status"] != "ready":
            pending = None
        automated = hub.automation.active(rid)
        quick = quick_target(rid) if pending and not automated else None
        linked_choices = {m["related"]: m for m in messages if m["kind"] == "decision"}
        received = {m["related"]: m["id"] for m in messages if m["kind"] == "feedback" and m["related"]}
        worker = hub.executions.get(rid)
        approvals = (
            {p.mid: p.approval for p in worker.work_questions.live.values() if p.approval} if worker else {}
        )
        for position, msg in enumerate(messages):
            if msg["kind"] == "note" and msg.get("step", {}).get("returnTask"):
                msg["codexReturn"] = True
                msg["replyMessage"] = received.get(msg["id"])
                msg.pop("step", None)
            elif msg["kind"] == "feedback":
                msg["step"] = {"label": "原任务答复"}
            if msg["kind"] == "brief" and (scope := scope_draft(msg["title"], msg["body"])):
                msg["scopeDraft"] = scope
            if worker and msg["id"] in approvals:
                msg["approvalInfo"] = {**approvals[msg["id"]], "autoReview": worker.auto_review}
            choice = linked_choices.get(msg["id"])
            if choice:
                msg["choiceId"] = choice["id"]
            elif (
                not automated
                and msg["author"] in AGENTS
                and msg["kind"] == "explanation"
                and msg["title"] not in ("发言解释", "阶段总结")
                and not msg.get("contextInfo", {}).get("reexplains")
                and not msg.get("replyTo", {}).get("selected")
            ):
                if preview := decisions.listed_choices(msg["body"]):
                    msg["choicePreview"] = preview
            if review := cards.get(msg["id"]):
                msg["briefStatus"] = review["status"]
                msg["briefVerdict"] = review["source"]
            if (
                pending
                and not automated
                and (
                    msg["id"] == pending["id"]
                    or (
                        msg["id"] > pending["id"]
                        and msg["kind"] == "text"
                        and msg["author"] in AGENTS
                        and references_pending(msg["body"], pending["id"])
                    )
                )
            ):
                msg["pendingBrief"] = pending["id"]
                msg["quickTargetId"] = quick["id"] if quick else None
            if msg["id"] in relayed and "delivery" in msg:
                msg["delivery"]["relay"] = relayed[msg["id"]]
            if msg["id"] in failures:
                msg["delivery"].update(failures[msg["id"]])
            elif msg["kind"] == "error" and msg["related"] in failures:
                msg["retryDelivery"] = True
                if failures[msg["related"]].get("writer_conflict"):
                    msg["writerConflict"] = True
                    msg["body"] = (
                        "原任务已由另一个 Codex 客户端打开，开工文档尚未发送。可以重新核对后允许排队。"
                    )
                elif msg["body"].startswith("Codex 原任务未确认本项目写入边界"):
                    msg["body"] = (
                        "原任务接续时未通过权限检查，未发送开工文档。目录识别已更新，可以重新核对后重试。"
                    )
            visible = msg.get("decision", {}).get("lead", msg["body"])
            if msg.get("decision", {}).get("explanation"):
                visible = ""
            if msg["author"] in AGENTS and msg["kind"] == "text" and (draft := split_brief(msg["body"])):
                card = briefs.get(msg["id"])
                if card and card["body"] == draft[1]:
                    visible = draft[0] or f"正文见开工文档 #{card['id']}。"
                else:
                    msg["canExtractBrief"] = True
            group = choice.get("decision", {}).get("questions") if choice else msg.get("choicePreview")
            # 聊天客户端只复用不可修改的原话。退修、审批、讨论稿版本和任务状态逐次重取。
            if (
                timeline
                and msg["id"] <= through
                and visible == msg["body"]
                and msg["kind"] in ("text", "reply", "review", "brief", "report", "resolution", "feedback")
                and not msg.get("canExtractBrief")
            ):
                msg["reuseText"] = True
            elif on_open and msg["kind"] in ("brief", "report", "discussion"):
                # 卡片先显示标题。打开时按消息编号或讨论文档版本取排版，原文始终可查找、复制。
                pass
            elif (
                timeline
                and len(messages) > 30
                and position < len(messages) - 14
                and msg["author"] != "system"
                and msg["kind"] in ("text", "reply", "review")
                and visible == msg["body"]
                and not msg.get("canExtractBrief")
            ):
                msg["deferredHtml"] = True
            elif (
                msg["kind"] == "explanation"
                and group
                and (heading := decisions.LIST_HEADING.search(visible))
            ):
                msg["html"] = (
                    message_html(visible[: heading.start()])
                    + "<details><summary>查看待决定事项原文</summary>"
                    + message_html(visible[heading.start() :])
                    + "</details>"
                )
            else:
                msg["html"] = message_html(visible)
            for file in msg.get("shared", []):
                file.pop("excerpt", None)
        current = hub.room(rid)
        providers = {member: hub.info(rid, member) for member in AGENTS}
        overview = roadmap(current, entries, messages, validity, hub.automation.view(rid))
        if timeline:
            for msg in messages:
                if msg.get("reuseText"):
                    del msg["body"]
                if msg["id"] <= through and "contextInfo" in msg:
                    del msg["contextInfo"]
                    msg["reuseContext"] = True
                if "step" in msg:
                    msg["step"] = {
                        k: v
                        for k, v in msg["step"].items()
                        if k in ("label", "document", "retryMember", "request")
                    }
        return JSONResponse(
            {
                "rooms": rooms,
                "room": current,
                "inbox": inbox.collect(hub, rooms, rid, cards),
                "turns": planned_turns(current["settings"], providers, automated),
                "messages": messages,
                "explainById": True,
                "canReexplain": True,
                "quickCheckAvailable": check_runtime() is not None,
                "continueFrom": continuation["id"] if continuation else None,
                "library": catalog,
                "memory": entries,
                "memoryLinks": validity.memory_links,
                "roadmap": overview,
                "semantic": hub.index_state(rid),
                "autoMemory": hub.memory.automatic(rid),
                "pendingBrief": pending["id"] if pending else None,
                "quickTarget": quick,
                "webDevice": request.state.device.public() if request.state.device else None,
                "automation": hub.automation.view(rid),
                "progress": hub.memory.progress(rid),
                "members": hub.roster(rid),
                "charter": hub.charter.snapshot(),
                "roomCharter": hub.charter.snapshot(rid),
                "styles": hub.charter.styles(),
                "notifications": alerts.preferences(db.db).model_dump(),
                "projects": db.projects(),
                "providers": providers,
                "jobs": live_jobs(),
                "work": live_work(),
                "templates": hub.work.templates(),
                "defaultTemplate": Template().model_dump(),
                "readingDefaults": READING_DEFAULTS,
                "syncError": hub.sync_errors.get(rid),
                "revision": hub.revision,
            }
        )

    @app.get("/api/rooms/{rid}/handbook")
    async def memory_handbook(rid: str, short: bool = False):
        room = hub.room(rid)
        entries = hub.memory.entries(rid)
        messages = db.messages(rid)
        catalog = hub.library.catalog(rid)
        validity = Validity.collect(db.db, rid, catalog, entries)
        for file in catalog:
            file["historical"] = validity.old_files.get(file["id"], "")
        cards = brief_review.timeline_cards(messages)
        for key, card in cards.items():
            if card["status"] in ("superseded", "revise"):
                validity.old_messages[key] = "稿件已退修或替代"
        summary = roadmap(room, entries, messages, validity, hub.automation.view(rid))
        rules = hub.charter.snapshot(rid).get("current") or {}
        body = (
            handover(
                room,
                entries,
                summary,
                messages,
                hub.automation.view(rid),
                next(reversed(cards.values()), None),
            )
            if short
            else handbook(room, entries, summary, catalog, rules.get("body", ""))
        )
        return {
            "body": body,
            "html": message_html(body),
            "name": room["name"] + ("-交接摘要.md" if short else "-讨论手册.md"),
        }

    @app.post("/api/rooms/{rid}/memory")
    async def save_memory(rid: str, form: Change):
        mid = hub.memory.save(
            rid, form, base=form.base, replace=form.replace, retire=form.retire, retain=form.retain
        )
        hub.index_room(rid)
        hub.changed(True)
        return {"id": mid}

    @app.post("/api/rooms/{rid}/project-context")
    async def project_context(rid: str, form: ProjectLookup):
        db.room(rid)
        return await hub.projects.retrieve(
            rid, form.member, form.query, manual=True, refresh=form.refresh, summary=form.summary
        )

    @app.post("/api/rooms/{rid}/project-context/excerpt")
    async def project_excerpt(rid: str, form: ProjectExcerpt):
        row = db.db.execute(
            "SELECT m.author,c.detail FROM reply_contexts c JOIN messages m ON m.id=c.message WHERE m.room=? AND m.id=?",
            (rid, form.message),
        ).fetchone()
        if not row:
            raise ValueError("本群没有该次项目引用")
        evidence = json.loads(row["detail"]).get("layers", {}).get("project", {})
        if evidence.get("member") != row["author"] or form.index >= len(evidence.get("sources", [])):
            raise ValueError("找不到对应的项目来源")
        hit = evidence["sources"][form.index]
        return hub.projects.preview(
            rid,
            row["author"],
            hit["key"],
            hit.get("project", evidence["project"]),
            hit.get("native", evidence["native"]),
            hit.get("channel", evidence["channel"]),
            hit["start"],
            hit["end"],
            hit["updated"],
            hit.get("owner", ""),
        )

    @app.post("/api/rooms/{rid}/memory/automatic")
    async def auto_memory(rid: str, form: Membership):
        revision = hub.revision
        db.room(rid)
        hub.memory.set_automatic(rid, form.enabled)
        hub.changed(True)
        return settings_result(rid, revision)

    @app.get("/api/rooms/{rid}/memory/{mid}")
    async def memory_history(rid: str, mid: int):
        return hub.memory.history(rid, mid)

    @app.post("/api/rooms/{rid}/memory/{mid}/archive")
    async def archive_memory(rid: str, mid: int):
        hub.memory.archive(rid, mid)
        hub.index_room(rid)
        hub.changed(True)
        return {}

    @app.get("/api/rooms/{rid}/semantic")
    async def semantic_state(rid: str):
        return hub.index_state(rid)

    @app.post("/api/rooms/{rid}/semantic/refresh")
    async def semantic_refresh(rid: str):
        hub.index_room(rid, retry=True)
        return hub.index_state(rid)

    @app.post("/api/rooms/{rid}/context/search")
    async def local_search(rid: str, form: Lookup):
        db.room(rid)
        layers = await hub.layers(rid, db.messages(rid), form.query, historical=form.history)
        memories = [
            {key: m[key] for key in ("id", "title", "attribution", "via")}
            for m in layers.memories(search=True)
            if m["score"] > 0
        ][:8]
        docs = [
            d
            for d in layers.docs
            if d["mime"] == "text/plain"
            and (d["id"] not in layers.validity.old_files or layers.past(d["id"], file=True))
        ]
        # 先按文件目录确定要定位的页，再读取正文。只读当前群已分享的资料。
        selected = set(
            page_requests(form.query, [d["id"] for d in docs if d["name"].lower().endswith(".pdf")])
        )
        if not selected and layers.file_ids and focused_only(form.query):
            selected = layers.file_ids
        excluded = excluded_files(form.query)
        files = [
            (d["id"], d["name"], hub.memory.material(rid, d["id"])["body"])
            for d in docs
            if d["id"] not in excluded and (not selected or d["id"] in selected)
        ]
        notices: list[str] = []
        revisions = {d["id"]: d["revision"] for d in docs}

        def search_text() -> tuple[list[Json], list[Json]]:
            results = relevant(
                [(key, name, redact(body)) for key, name, body in files],
                form.query,
                "",
                vectors=layers.vectors,
                revisions=revisions,
                limit=8,
                notices=notices,
            )
            return results, layers.episodes()

        results, hits = await asyncio.to_thread(search_text)
        events = [
            {"id": m["id"], "author": m["author"], "text": m["text"], "via": m["via"], "old": m["old"]}
            for m in hits
            if m["via"] != "用户要求" and m["score"] > 0
        ][:10]
        for item in results:
            item["old"] = layers.validity.old_files.get(item["id"], "")
            item["revision"] = revisions[item["id"]]
        past = []
        if form.history:
            for key, detail in db.db.execute(
                """SELECT m.id,m.detail FROM room_memory m WHERE room=?
                    AND status='active' AND EXISTS(SELECT 1 FROM room_memory n WHERE n.previous=m.id)
                    ORDER BY m.id DESC""",
                (rid,),
            ):
                record = json.loads(detail)
                if (
                    form.query.casefold() in (record["title"] + "\n" + record["body"]).casefold()
                    or form.query.casefold() == f"m{key}"
                ):
                    past.append({"id": key, "title": record["title"], "body": record["body"][:320]})
                    if len(past) == 8:
                        break
        return {
            "memory": memories,
            "messages": events,
            "files": results,
            "notices": notices,
            "mode": layers.trace["retrieval"],
            "past": past,
        }

    @app.post("/api/rooms/{rid}/skills")
    async def skills(rid: str):
        return hub.skills.listing(rid)

    @app.post("/api/rooms/{rid}/skills/settings")
    async def skill_settings(rid: str, form: Policy):
        hub.skills.configure(rid, form)
        hub.changed(True)
        return {}

    @app.post("/api/rooms/{rid}/skills/import")
    async def import_skill(rid: str, form: ImportSkill):
        key = hub.skills.add(rid, form)
        hub.changed(True)
        return {"key": key}

    @app.post("/api/rooms/{rid}/skills/preview")
    async def skill_preview(rid: str, form: dict[str, str]):
        item = hub.skills.catalog(rid).get(form.get("key", ""))
        if not item:
            raise ValueError("找不到本群的技能")
        return {"body": hub.skills.read(item)}

    @app.get("/api/rooms/{rid}/usage")
    async def usage_history(rid: str):
        db.room(rid)
        calls = hub.usage.history(rid)
        completed = {m["task"] for m in calls if m.get("task") and m.get("tokens", {}).get("input")}
        past = [item for item in hub.usage.sources(rid) if item["task"] not in completed]
        old = await asyncio.to_thread(local_usage, past) if past else {}
        for call in calls:
            if call.get("task") in old:
                call.update(old[call["task"]])
        return {"calls": calls}

    @app.get("/api/rooms/{rid}/tasks/{task}/handoff")
    async def handoff_preview(rid: str, task: int):
        info = hub.work.detail(rid, task)
        body = hub.work.handoff(rid, task, info["project"], info["member"])
        tokens = await hub.usage.task_tokens(rid, task)
        return {"body": body, "lastInput": tokens.get("lastInput"), "window": tokens.get("window")}

    @app.get("/api/notifications")
    async def notifications(after: int | None = None):
        active = {rid for rid, job in hub.discussions.items() if job.selection is None}
        return alerts.since(db.db, after, active=active)

    @app.post("/api/notifications")
    async def notification_settings(form: alerts.Preferences):
        if "archive_on_close" not in form.model_fields_set:
            form.archive_on_close = alerts.preferences(db.db).archive_on_close
        alerts.save(db.db, form)
        hub.changed(True)
        return {}

    @app.post("/api/rooms/{rid}/decisions/{mid}/revisit")
    async def revisit_decision(rid: str, mid: int):
        if hub.automation.active(rid):
            raise ValueError("全自动正在运行，暂停后可以重开暂缓的问题。")
        key = decisions.revisit(db, rid, mid)
        hub.sync(rid)
        return {"id": key}

    def continue_saved(rid: str, document: int, saved: str) -> str:
        # 决定或文档已经落库。后续开聊失败时保留成果，不让用户重复提交。
        try:
            hub.start(rid, "chat", document=document)
        except ValueError as exc:
            note = f"{saved}，后续讨论未启动。{exc}"
            hub.notice(rid, note)
            return note
        return ""

    @app.post("/api/rooms/{rid}/decisions/{mid}")
    async def decide(rid: str, mid: int, form: decisions.Resolution):
        if form.action == "continue" and rid in hub.discussions:
            raise ValueError("请等当前发言结束后继续，或只记录决定")
        document = 0
        if form.action == "continue":
            pending = decisions.pending_ruling(db, rid)
            if pending and pending != mid:
                raise ValueError("请先处理当前待裁定的分歧")
            detail = db.db.execute("SELECT detail FROM decisions WHERE message=?", (mid,)).fetchone()
            if detail:
                document = json.loads(detail[0]).get("document", 0)
        with db.db:
            if not db.db.in_transaction:
                db.db.execute("BEGIN IMMEDIATE")
            source = db.db.execute(
                """SELECT * FROM messages WHERE id=? AND room=? AND kind='explanation'
                AND NOT EXISTS (SELECT 1 FROM message_selections WHERE message=messages.id)""",
                (mid, rid),
            ).fetchone()
            if source:
                if (
                    hub.automation.active(rid)
                    or source["author"] not in AGENTS
                    or db.db.execute(
                        "SELECT 1 FROM messages WHERE room=? AND related=? AND kind='decision'", (rid, mid)
                    ).fetchone()
                ):
                    raise ValueError("这个问题已处理或暂时无法回答")
                preview = decisions.listed_choices(source["body"])
                if not preview:
                    raise ValueError("这条总结没有可逐项回答的问题")
                if source["related"] and hub.work.report_topic(rid, source["related"]):
                    document = source["related"]
                mid = db.append(
                    rid,
                    "system",
                    decisions.summary(preview),
                    "decision",
                    title=preview["question"],
                    related=mid,
                    state="pending",
                    decision={**preview, "explanation": True, "document": document},
                )
            reply = decisions.resolve(db, rid, mid, form)
            if hub.memory.automatic(rid):
                for title, content in decisions.confirmed_items(db, rid, mid):
                    hub.memory.remember(
                        rid,
                        Entry(
                            kind="decision",
                            title=title or f"我的决定 · #{reply}",
                            body=content[:24000],
                            sources=[reply],
                        ),
                        "auto",
                    )
        hub.sync(rid)
        resume = form.action == "continue" and not (form.answers and all(a.defer for a in form.answers))
        warning = ""
        if resume and db.room(rid)["settings"]["rotation"] != "manual":
            warning = continue_saved(rid, document, "决定已记录")
        return {
            "id": reply,
            **({"warning": warning} if warning else {}),
            "deferred": form.action == "defer"
            or (bool(form.answers) and all(a.defer for a in form.answers)),
        }

    @app.post("/api/rooms/{rid}/tasks/{task}/auto-review")
    async def change_auto_review(rid: str, task: int, form: AutoReview):
        worker = hub.executions.get(rid)
        if not worker or worker.mid != task:
            raise ValueError("请在本群当前执行的开工中切换审批方式")
        await worker.set_auto_review(form.enabled)
        return {"enabled": worker.auto_review}

    @app.post("/api/rooms/{rid}/tasks/{task}/approvals/{mid}")
    async def approve_work(rid: str, task: int, mid: int, form: ApprovalAnswer):
        worker = hub.executions.get(rid)
        if not worker or worker.mid != task:
            raise ValueError("该审批请求已失效或不属于本群")
        await worker.work_questions.submit(mid, form)
        return {}

    @app.post("/api/rooms/{rid}/tasks/{task}/questions/{mid}")
    async def answer_work(rid: str, task: int, mid: int, form: Answers):
        worker = hub.executions.get(rid)
        if not worker or worker.mid != task:
            raise ValueError("该开工提问已失效或不属于本群")
        await worker.work_questions.submit(mid, form)
        return {}

    @app.get("/api/events")
    async def events(request: Request):
        device = request.state.device

        async def stream():
            changed = asyncio.Event()
            hub.listeners.add(changed)
            try:
                while not app.state.closing:
                    changed.clear()
                    if device and not access.valid(device):
                        yield "event: access-ended\ndata: {}\n\n"
                        break
                    status = {"revision": hub.revision, "jobs": live_jobs(), "work": live_work()}
                    yield "data: " + json.dumps(status, ensure_ascii=False) + "\n\n"
                    try:
                        await asyncio.wait_for(changed.wait(), 15)
                        await asyncio.sleep(0.09)
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                hub.listeners.discard(changed)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    def archive_rooms(ids: list[str], archived: bool) -> None:
        if ids:
            with db.db:
                db.db.executemany(
                    "UPDATE rooms SET settings=json_set(settings,'$.archived',json(?)) WHERE id=?",
                    [(json.dumps(archived), rid) for rid in ids],
                )
            hub.changed(True)

    def in_use(rid: str) -> bool:
        return (
            rid in hub.jobs
            or hub.automation.active(rid)
            or any(r == rid for r, _, _ in hub.choice_explanations)
        )

    def archive_on_exit(unread: list[str]) -> list[str]:
        if not alerts.preferences(db.db).archive_on_close:
            return []
        keep = set(unread)
        rooms = [
            r
            for r in db.rooms()
            if r["temporary"]
            and not r["archived"]
            and not r["pending"]
            and r["id"] not in keep
            and not in_use(r["id"])
        ]
        if not rooms:
            return []
        pending = {m["room"] for m in inbox.collect(hub, rooms)}
        ids = [r["id"] for r in rooms if r["id"] not in pending]
        archive_rooms(ids, True)
        return ids

    @app.post("/api/desktop/exit")
    async def desktop_exit(form: DesktopExit):
        return {"archived": archive_on_exit(form.unread)}

    @app.post("/api/rooms/{rid}/archive-room")
    async def archive_room(rid: str, form: Membership):
        current = db.room(rid)
        if form.enabled and in_use(rid):
            raise ValueError("正在发言或开工，结束后再归档")
        if (
            form.enabled
            and db.db.execute(
                "SELECT 1 FROM messages WHERE room=? AND kind='decision' AND state='pending'", (rid,)
            ).fetchone()
        ):
            raise ValueError("请先处理待决定的问题")
        if current["settings"]["archived"] != form.enabled:
            archive_rooms([rid], form.enabled)
        return {"archived": form.enabled}

    @app.post("/api/shutdown")
    async def shutdown(desktop_exit: bool = False):
        if hub.jobs or hub.choice_explanations or native.lock.locked():
            raise ValueError("还有讨论或执行任务，请先停止或等它们结束")
        if not hasattr(app.state, "server"):
            raise ValueError("请从启动窗口关闭服务")
        if desktop_exit:
            archive_on_exit([])
        app.state.closing = True
        hub.changed()
        app.state.server.should_exit = True
        return {}

    @app.post("/api/refresh")
    async def refresh():
        hub.refresh()
        return {}

    @app.post("/api/browse")
    async def browse():
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "room/picker.py"),
            stdout=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result, _ = await proc.communicate()
        if proc.returncode:
            raise ValueError("无法打开文件夹选择器，请粘贴路径")
        return {"path": result.decode("utf-8").strip()}

    @app.post("/api/projects")
    async def add_project(form: Project):
        pid = db.add_project(form.name, form.path)
        hub.changed(True)
        return {"id": pid}

    @app.post("/api/projects/catalog")
    async def catalog():
        return await native.catalog()

    @app.post("/api/projects/existing")
    async def existing(thread: str = ""):
        return await starts.browse(thread)

    @app.post("/api/projects/existing/tasks")
    async def source_tasks(form: Existing, member: Agent, cc: bool = False):
        return await starts.tasks(form, member, cc=cc)

    @app.post("/api/projects/discuss")
    async def from_project(form: Topic, request: Request):
        if request.state.remote and form.room:
            raise ValueError("请在本机更改现有讨论的项目来源")
        return {"id": await starts.open(form)}

    @app.post("/api/rooms/{rid}/takeaway")
    async def takeaway(rid: str, request: Request, form: project_return.Selection | None = None):
        result = await project_return.preview(hub, rid, form)
        if request.state.remote:
            result["canOpen"] = False
        return result

    @app.post("/api/rooms/{rid}/takeaway/open")
    async def open_original(rid: str, form: project_return.ReturnTarget, request: Request):
        if request.state.remote:
            return JSONResponse({"detail": "请在本机打开 Codex 客户端"}, status_code=403)
        async with native.lock:
            return await project_return.deliver(hub, rid, form)

    @app.post("/api/rooms/{rid}/takeaway/send")
    async def send_to_original(rid: str, form: project_return.SendBack, request: Request):
        origin = access.origin if request.state.remote else f"http://127.0.0.1:{request.url.port or 18763}"
        async with native.lock:
            return await project_return.deliver(hub, rid, form, origin=origin)

    @app.post("/api/rooms/{rid}/takeaway/replies")
    async def original_reply(rid: str, form: ReplyLookup):
        result = await return_reply.read(hub, rid, form.note, form.turn)
        if text := result.pop("text", ""):
            result["html"] = message_html(text)
        return result

    @app.post("/api/rooms/{rid}/takeaway/discuss")
    async def discuss_original(rid: str, form: DiscussReply):
        # 再次通过原任务取回相同轮次，不信任浏览器回传的文本或发送目标。
        result = await return_reply.read(hub, rid, form.note, form.turn)
        if (
            form.task != result["task"]
            or form.project != result["project"]
            or form.turn != result.get("turn")
        ):
            raise ValueError("原任务或回复已变化，请重新查看")
        return return_reply.discuss(
            hub,
            rid,
            result,
            form.focus,
            list(dict.fromkeys(form.members)),
            {k: v for k, v in form.models.items()},
        )

    @app.post("/api/projects/preview")
    async def preview_projects(form: Setup):
        return await native.preview(form)

    @app.post("/api/projects/connect")
    async def connect_projects(form: Setup):
        rid = form.room
        if rid in hub.jobs:
            raise ValueError("请先等本轮结束再关联已有讨论")
        settings = Settings(**db.room(rid)["settings"]) if rid else Settings()
        config = await native.connect(form, settings)
        if rid:
            if rid in hub.jobs or db.room(rid)["settings"] != settings.model_dump():
                raise ValueError("讨论状态已变化。已建项目会保留，请在空闲时重新关联。")
            db.update(rid, db.room(rid)["name"], config)
            hub.sync(rid)
        else:
            rid = db.create(form.name or config.native["codex"].name[:60], config)
            hub.changed(True)
        hub.projects.warm(rid)
        return {"id": rid}

    @app.post("/api/rooms")
    async def create(form: Title):
        rid = db.create(form.name, Settings(temporary=form.temporary))
        hub.changed(True)
        return {"id": rid}

    @app.post("/api/rooms/{rid}/settings")
    async def settings(rid: str, form: Edit, request: Request):
        revision = hub.revision
        room = db.room(rid)
        previous = room["settings"]
        new = form.settings
        title = form.name
        if form.changed is None:
            # 旧客户端全量保存时，保留它未识别的提示词及工具设置，包括结构化上限。
            saved_preferences = Settings.model_validate(previous)
            for field in DISCUSSION_PREFERENCES:
                if field not in new.model_fields_set:
                    setattr(new, field, getattr(saved_preferences, field))
        else:
            # 手机和电脑可同时改不同选项。只合并这一页提交的字段，沿用此刻的其他设置。
            if not set(form.changed) <= new.model_fields_set:
                raise ValueError("请核对本次修改的设置")
            if "name" not in form.model_fields_set:
                title = room["name"]
            if new.claude_channel != previous["claude_channel"] and set(form.changed).intersection(
                {"claude", "summary_member", "summary_model", "order_models", "free_models", "free_rules", "watch"}
            ):
                raise ValueError("Claude 渠道已变化，请刷新后再修改设置")
            new = Settings(**{**previous, **new.model_dump(include=set(form.changed))})
        if request.state.remote and any(
            getattr(new, k) != previous[k] for k in ("mode", "codex_project", "agy_project", "claude_project")
        ):
            raise ValueError("请在电脑本机修改项目关联")
        if new.claude_channel != previous["claude_channel"]:
            raise ValueError("Claude 渠道已变化，请刷新后再修改设置")
        if form.changed and set(form.changed) <= DISCUSSION_PREFERENCES and title == room["name"]:
            # 讨论工具和提示词只属于当前讨论，无需重写项目副本或重建索引。
            db.update(rid, title, new)
            hub.changed(True)
            return settings_result(rid, revision)
        new.archived = previous["archived"]
        if new.mode == "paired":
            new.temporary = False
        elif previous["mode"] == "reference" and new.mode == "independent":
            new.temporary = False
        elif new.temporary is None:
            new.temporary = previous["temporary"]
        if new.mode == "reference":
            if previous["mode"] != "reference" or not previous.get("reference"):
                raise ValueError("请先从已有项目中选择讨论来源")
            new.reference = Settings(**previous).reference
            new.project_shared = True
        else:
            new.reference = None
        new.claude_other = Choice(**previous["claude_other"])
        new.knowledge_mode = previous["knowledge_mode"]
        new.claude_other_summary = previous["claude_other_summary"]
        new.disabled = Settings(**previous).disabled
        if rid in hub.jobs and any(
            getattr(new, k) != previous[k] for k in ("mode", "codex_project", "agy_project", "claude_project")
        ):
            raise ValueError("请先结束当前发言或任务，再切换项目")
        if new.mode == "independent":
            new.codex_project = new.agy_project = new.claude_project = ""
            new.project_shared = False
        elif new.mode == "reference":
            new.codex_project = new.agy_project = new.claude_project = ""
        new.native = {
            agent: link
            for agent, link in Settings(**previous).native.items()
            if new.mode == "paired" and getattr(new, agent + "_project") == previous[agent + "_project"]
        }
        db.mirrors(new)
        db.update(rid, title, new)
        if new.ask_on_dispute and hub.automation.active(rid):
            hub.automation.disable(rid, "已切换为争议时向我提问")
        if current := hub.discussions.get(rid):
            if current.goal_cycle and new.rotation == "free" and new.free_rules.until_goal:
                current.goal_cycle.rules.quota_stops = new.free_rules.quota_stops
            await current.observer.configure(new.watch)
        hub.sync(rid)
        if any(
            getattr(new, k) != previous[k]
            for k in (
                "mode",
                "codex_project",
                "agy_project",
                "claude_project",
                "project_files",
                "project_history",
                "project_shared",
                "semantic_enabled",
            )
        ):
            hub.projects.warm(rid)
        return settings_result(rid, revision)

    @app.post("/api/claude-code/status")
    async def claude_status():
        hub.refresh_cc()
        await asyncio.shield(hub.checks["cc"])
        return {"agy": hub.channel_info("claude"), "cc": hub.channel_info("cc")}

    @app.post("/api/rooms/{rid}/claude-channel")
    async def claude_channel(rid: str, form: Channel):
        room = db.room(rid)
        cfg = Settings(**room["settings"])
        if cfg.claude_channel == form.channel:
            return {}
        worker = hub.executions.get(rid)
        if rid in hub.discussions or (worker and worker.executor == "claude") or native.lock.locked():
            raise ValueError("请等本轮讨论、项目关联或 Claude 开工结束再切换渠道")
        cfg.claude, cfg.claude_other = cfg.claude_other, cfg.claude
        if cfg.summary_member == "claude":
            cfg.summary_model, cfg.claude_other_summary = cfg.claude_other_summary, cfg.summary_model
        else:
            cfg.claude_other_summary = ""
        cfg.claude_channel = form.channel
        db.update(rid, room["name"], cfg)
        hub.projects.warm(rid)
        if form.channel == "cc":
            hub.refresh_cc()
        hub.changed(True)
        return {}

    @app.post("/api/rooms/{rid}/members/{member}")
    async def membership(rid: str, member: Agent, form: Membership):
        await hub.toggle(rid, member, form.enabled)
        hub.projects.warm(rid)
        return {}

    @app.post("/api/rooms/{rid}/continue/{mid}")
    async def continue_discussion(rid: str, mid: int):
        hub.start(rid, "chat", resume_from=mid)
        return {}

    def summary_member(rid: str) -> Agent:
        cfg = Settings(**db.room(rid)["settings"])
        agent = cfg.summary_member
        if reason := hub.reason(rid, agent):
            raise ValueError(f"{LABELS[agent]} {reason}，请选择另一位成员")
        if cfg.summary_model and not any(
            m["id"] == cfg.summary_model for m in hub.info(rid, agent).get("models", [])
        ):
            raise ValueError("总结模型暂不可用，请在「设置 → 讨论偏好」重新选择默认总结模型")
        return agent

    @app.post("/api/rooms/{rid}/decisions/{mid}/questions/{number}/explain")
    async def explain_choice(rid: str, mid: int, number: int, form: ChoiceFeedback | None = None):
        answer = await hub.explain_choice(
            rid, mid, number, summary_member(rid), **(form.model_dump() if form else {})
        )
        return {"html": message_html(answer)}

    def start_explanation(rid: str, report: int = 0, source: int | None = None):
        agent = summary_member(rid)
        if not report and not any(
            m["author"] in AGENTS and m["kind"] in ("text", "review", "decision", "brief", "report")
            for m in db.messages(rid)
        ):
            raise ValueError("还没有可以总结的成员发言")
        hub.start(rid, "explain", agent, document=report, request_id=source)
        return {}

    @app.post("/api/rooms/{rid}/explain")
    async def explain(rid: str):
        if active := hub.discussions.get(rid):
            active.summarize_now(summary_member(rid))
            return {"paused": True}
        return start_explanation(rid)

    @app.post("/api/rooms/{rid}/messages/{mid}/options")
    async def options_for_message(rid: str, mid: int):
        if hub.automation.active(rid):
            raise ValueError("全自动模式运行中，请先关闭全自动再提请裁定")
        source = hub.archive.source(rid, mid)
        if source["author"] not in AGENTS or source["kind"] not in (
            "text",
            "review",
            "explanation",
            "report",
        ):
            raise ValueError("请选择本群成员的发言、总结或工作回报")
        pending = db.db.execute(
            "SELECT id FROM messages WHERE room=? AND kind='decision' AND state='pending' AND related=?",
            (rid, mid),
        ).fetchone()
        if pending:
            return {"pending": pending["id"]}
        linked = db.db.execute(
            "SELECT related FROM messages WHERE room=? AND id=? AND kind='explanation'", (rid, mid)
        ).fetchone()
        report = (
            mid
            if source["kind"] == "report"
            else linked["related"]
            if linked and linked["related"] and hub.work.report_topic(rid, linked["related"])
            else 0
        )
        return start_explanation(rid, report, mid)

    @app.post("/api/rooms/{rid}/reports/{mid}/explain")
    async def explain_report(rid: str, mid: int):
        if mid <= 0:
            raise ValueError("请选择本群的工作回报")
        return start_explanation(rid, mid)

    def original_passage(rid: str, mid: int, selection: str | None) -> Json:
        if selection is None:
            source = hub.archive.source(rid, mid)
            if not source["body"].strip() or source["kind"] not in (
                "text", "review", "feedback", "explanation"
            ):
                raise ValueError("请选择一条有正文的 AI 发言")
        else:
            source = db.reply_to(rid, mid, selection)
        name = source["author"]
        if name not in AGENTS:
            raise ValueError("请在 AI 成员的发言中选择文字")
        receipt = db.db.execute("SELECT detail FROM reply_contexts WHERE message=?", (mid,)).fetchone()
        original = json.loads(receipt[0]).get("model") if receipt else None
        if original and not original.get("owner"):
            hub.check_models(rid, {name: original["id"]}, [name])
            source["model"] = original
        if reason := hub.reason(rid, name):
            raise ValueError(f"{LABELS[name]} {reason}，暂时无法解释")
        return source

    def enqueue_explanation(rid: str, **options):
        active = hub.discussions.get(rid)
        if active and active.action == "chat" and not active.halt:
            if active.pending_explanation:
                raise ValueError("已有一条解释在排队，请先取消或等它完成")
            active.pending_explanation = options
            hub.changed()
            return {"queued": True}
        hub.start(rid, "explain", **options)
        return {"queued": False}

    @app.post("/api/rooms/{rid}/messages/{mid}/explain")
    async def explain_selection(rid: str, mid: int, form: Passage):
        source = original_passage(rid, mid, form.selection)
        return enqueue_explanation(rid, target=source["author"], selection=source)

    @app.post("/api/rooms/{rid}/messages/{mid}/reexplain")
    async def explain_again(rid: str, mid: int, form: ExplanationFeedback | None = None):
        # 从原解释的关联记录还原对象，不接受前端指定另一条原文、成员或回报。
        previous = db.db.execute(
            """SELECT e.id,e.title,e.body,e.related,s.excerpt,m.kind AS original,
                       json_extract(c.detail,'$.summaryAnchor') AS anchor
                FROM messages e LEFT JOIN message_selections s ON s.message=e.id
                LEFT JOIN messages m ON m.id=e.related AND m.room=e.room
                LEFT JOIN reply_contexts c ON c.message=e.id
                WHERE e.room=? AND e.id=? AND e.kind='explanation'""",
            (rid, mid),
        ).fetchone()
        if not previous:
            raise ValueError("请选择本群的一条解释或总结")
        retry = {
            "id": mid, "title": previous["title"], "body": previous["body"],
            "anchor": previous["anchor"] or mid, "stage": previous["title"] == "阶段总结",
            "feedback": form.feedback if form else "",
        }
        if previous["related"] and (previous["excerpt"] or previous["original"] != "report"):
            source = original_passage(rid, previous["related"], previous["excerpt"])
            return enqueue_explanation(rid, target=source["author"], selection=source, reexplanation=retry)
        return enqueue_explanation(
            rid, target=summary_member(rid), document=previous["related"] or 0, reexplanation=retry
        )

    @app.post("/api/rooms/{rid}/context/preview")
    async def draft_context(rid: str, form: Talk):
        db.room(rid)
        if form.selection and form.reply_to is None:
            raise ValueError("请先选择本群的原发言")
        reply = db.reply_to(rid, form.reply_to, form.selection) if form.reply_to is not None else None
        return await preview_context(hub, rid, form.text, reply, form.library, form.files, form.target)

    @app.post("/api/rooms/{rid}/talk")
    async def talk(rid: str, form: Talk) -> Json:
        room = db.room(rid)
        if form.selection and (form.reply_to is None or form.insert == "direct"):
            raise ValueError("请指定当前讨论室的原消息")
        if form.insert == "direct":
            worker = hub.executions.get(rid)
            if not worker or (form.task is not None and form.task != worker.mid):
                raise ValueError("原来的执行任务已经结束，补充未发送")
            if reason := hub.reason(rid, worker.executor):
                raise ValueError(f"{LABELS[worker.executor]} {reason}，无法接受新补充")
            if not form.text or form.files or form.library:
                raise ValueError("请用文字或选段明确引导当前任务")
            return {"delivery": await worker.insert(form.text, True, False)}
        reply_to = db.reply_to(rid, form.reply_to, form.selection) if form.reply_to is not None else None
        shared = await hub.work.shared(rid, form.files)
        if form.files:
            room = db.room(rid)
        hub.library.validate(rid, form.library)
        if (shared or form.library) and not form.text:
            form.text = "请一起看看这些文件。"

        def record_request(*, first: bool = False, merge: bool = False) -> int:
            # 标题、消息、附件关联和自动记忆要么一起生效，要么保留原草稿。
            with db.db:
                db.db.execute("BEGIN IMMEDIATE")
                if (
                    first
                    and room["name"] == "新的讨论"
                    and not db.db.execute(
                        "SELECT 1 FROM messages WHERE room=? AND author!='system' LIMIT 1", (rid,)
                    ).fetchone()
                ):
                    line = form.text.splitlines()[0]
                    title = re.split(r"[。！？!?]", line, maxsplit=1)[0].strip() or line
                    db.update(rid, title[:22], Settings(**room["settings"]))
                mid = db.append(
                    rid,
                    "user",
                    form.text,
                    "reply" if reply_to else "text",
                    state="merge_request" if merge else "",
                    related=form.reply_to,
                    shared=shared,
                    library=form.library,
                    selection=form.selection,
                )
                if not merge:
                    hub.memory.capture(rid, mid, form.text)
            hub.sync(rid)
            return mid

        config = room["settings"]
        rules = config["free_rules"]
        custom = config["rotation"] == "free" and rules["mode"] == "custom"
        lead = rules["steps"][0]["member"] if custom else rules["lead"]["member"]
        order = config["order"] if config["rotation"] == "ordered" else config["free_order"]
        if custom:
            order = [s["member"] for s in rules["steps"]]
        elif config["rotation"] == "free" and rules["mode"] == "review":
            order = [lead, rules["advisor"]["member"], rules["reviewer"]["member"]]
        targets: list[str] = [form.target] if form.target else mentions(form.text, order)
        if reply_to and form.target != "save" and reply_to["author"] != "user":
            targets = [reply_to["author"]]
        if reply_to and not form.text:
            raise ValueError("请输入回复内容")
        models: dict[str, str] = {k: v for k, v in form.models.items()}
        if models:
            hub.check_models(rid, models, targets)
        if (
            ((config["rotation"] == "free" and rules["until_goal"]) or config["ask_on_dispute"])
            and not targets
            and form.insert != "leave"
            and decisions.pending_ruling(db, rid)
        ):
            raise ValueError("请先点击「待你决定」裁定分歧，或选择暂不决定")
        allow_edit = form.target != "save" and form.insert != "leave"
        revise = allow_edit and revision_request(form.text)
        batch = None
        if allow_edit and not form.selection and (revise or submit_draft(form.text)):
            batch = reviewed_batch(hub.revisions, rid, form.text, form.reply_to, form.library)
        if revise or batch:
            if rid in hub.discussions:
                raise ValueError("请等本轮结束再回填，以免正在讨论的版本发生变化")
            if batch:
                doc = hub.revisions.current(rid, batch.document)
                section = batch.label
                source = None
                if not targets and config["rotation"] != "manual":
                    targets = [batch.writer]
            else:
                doc, section, source = hub.revisions.resolve(rid, form.text, form.reply_to, form.library)
            follow = continue_revision(form.text) or discuss_after(form.text)
            if (
                source
                and not form.selection
                and not shared
                and not form.library
                and not re.search(r"补齐|补充|先修改|重新写|先整理|润色|重写|先完善|再修改", form.text)
            ):
                applied = hub.revise_discussion(
                    rid, doc["id"], doc["revision"], section=section, source=source["id"], request=form.text
                )
                if follow and config["rotation"] != "manual":
                    if warning := continue_saved(rid, doc["id"], "修订已保存"):
                        applied["warning"] = warning
                return applied
            if not targets and config["rotation"] != "manual":
                targets = [doc["author"] if doc["author"] in AGENTS else lead]
            if len(targets) != 1:
                raise ValueError("请指定一位负责修订的成员")
            writer = targets[0]
            if reason := hub.reason(rid, writer):
                raise ValueError(f"{LABELS[writer]} {reason}，请选择另一位成员")
            hub.start(
                rid,
                "archive",
                writer,
                models=models,
                document=doc["id"],
                revision_section=section,
                revision_batch=batch,
                instruction=form.text,
                discuss_document=follow,
                record_request=lambda: record_request(merge=bool(batch)),
                reply_to=reply_to,
                user_text=form.text,
            )
            return {"revising": True, "file": doc["file"], "section": section, "discuss": follow}
        archive = archive_intent(form.text) if form.target != "save" else None
        if archive and form.insert not in ("leave", "direct"):
            propose_rules, organize = archive
            follow = discuss_after(form.text)
            if organize:
                if rid in hub.discussions:
                    raise ValueError("请等本轮发言结束后再整理文档，输入内容已保留")
                if not targets and config["rotation"] != "manual":
                    if config["rotation"] == "free" and rules["mode"] in ("review", "custom"):
                        targets = [lead]
                    else:
                        targets = [next((n for n in order or AGENTS if not hub.reason(rid, n)), "codex")]
                if len(targets) != 1:
                    raise ValueError("请 @ 一位成员整理讨论文档，或使用「记录到文档」直接保存原文")
                writer = targets[0]
                if reason := hub.reason(rid, writer):
                    raise ValueError(f"{LABELS[writer]} {reason}，请选择另一位成员")
                hub.start(
                    rid,
                    "archive",
                    writer,
                    models=models,
                    instruction=form.text,
                    propose_archive=propose_rules,
                    discuss_document=follow,
                    record_request=record_request,
                    reply_to=reply_to,
                    user_text=form.text,
                )
                return {"organizing": True, "discuss": follow}
            if shared or form.library:
                raise ValueError("附件可直接发送入库。需要成员处理附件内容时，请明确要求整理成讨论文档。")
            source = hub.archive.source(rid, form.reply_to)
            receipt = hub.save_discussion(
                rid,
                source=source["id"],
                body=form.selection or (source["body"] if "原样" in form.text or "原文" in form.text else ""),
                propose=propose_rules,
                request=form.text,
            )
            if follow and rid not in hub.discussions and config["rotation"] != "manual":
                if warning := continue_saved(rid, receipt["id"], "讨论文档已保存"):
                    receipt["warning"] = warning
            return receipt
        if rid in hub.discussions:
            if not form.text:
                raise ValueError("请输入要补充的话")
            result = await hub.discussions[rid].insert(
                form.text,
                False,
                form.insert == "retry",
                guide=form.insert == "guide",
                leave=form.insert == "leave" or form.target == "save",
                targets=targets,
                models=models,
                shared=shared,
                library=form.library,
                reply_to=reply_to,
            )
            return {"delivery": result}
        if form.insert != "normal":
            raise ValueError("上一轮已经结束，请确认这条补充再发送")
        if not form.text and not db.messages(rid):
            raise ValueError("先说说你想讨论的事")
        if form.target != "save" and (targets or room["settings"]["rotation"] != "manual"):
            last = hub.continuation(rid) if not form.text and not targets else None
            hub.start(
                rid,
                "chat",
                targets=targets,
                models=models,
                reply_to=reply_to,
                user_text=form.text,
                record_request=(lambda: record_request(first=True)) if form.text else None,
                resume_from=last["id"] if last and last.get("step") else None,
            )
        elif form.text:
            record_request(first=True)
        return {}

    @app.post("/api/styles")
    async def styles(form: Styles):
        hub.charter.set_styles(form.values)
        hub.changed(True)
        return {}

    @app.post("/api/rooms/{rid}/charter")
    async def propose(rid: str, form: Proposal):
        db.room(rid)
        if form.replace and any(j.proposal == form.replace for j in hub.jobs.values()):
            raise ValueError("请先停止这次表决再修订")
        scope = rid if form.scope == "room" else ""
        pid = hub.charter.propose(form.base, "user", form.body, form.replace, room=scope)
        label = "本讨论室约定" if scope else "全局约定"
        hub.add(rid, "system", f"我提出了{label}修改 #{pid}", "proposal", related=pid)
        return {"id": pid}

    @app.post("/api/rooms/{rid}/charter/draft")
    async def draft(rid: str, form: Draft):
        hub.start(
            rid,
            "draft",
            form.member,
            instruction=form.instruction,
            local_rules=form.scope == "room",
            models={form.member: form.model},
        )
        return {}

    @app.post("/api/rooms/{rid}/charter/{pid}/approve")
    async def approve(rid: str, pid: int):
        hub.start(rid, "vote", document=pid)
        return {}

    @app.post("/api/rooms/{rid}/charter/{pid}/dismiss")
    async def dismiss(rid: str, pid: int):
        db.room(rid)
        if any(j.proposal == pid for j in hub.jobs.values()):
            raise ValueError("请先停止表决")
        hub.charter.dismiss(pid, hub.charter.scope(pid, rid))
        hub.changed(True)
        return {}

    @app.post("/api/rooms/{rid}/control/{command}")
    async def control(
        rid: str,
        command: Literal["pause", "stop", "review", "cancel-explanation", "cancel-summary"],
        reviewer: Agent | None = None,
        task: int | None = None,
        form: PickModel | None = None,
    ):
        job = hub.discussions.get(rid) if task is None else hub.executions.get(rid)
        if task is not None and (not job or job.mid != task or command != "stop"):
            raise ValueError("指定的开工任务已结束")
        if not job:
            raise ValueError("本轮已经结束")
        if command == "cancel-summary":
            if job.live_summary:
                job.live_summary.cancel()
        elif command == "cancel-explanation":
            job.pending_explanation = None
            hub.changed()
        elif command == "review":
            job.review(reviewer, form.model if form else "")
        else:
            if job.auto and command == "pause":
                job.pause_after_reply = True
                hub.changed()
                return {}
            if job.auto:
                hub.automation.disable(rid, "已手动停止全自动运行")
            job.stop(command == "stop")
        return {}

    @app.post("/api/rooms/{rid}/summarize/{agent}")
    async def summarize(rid: str, agent: Agent, form: PickModel | None = None):
        if not db.messages(rid):
            raise ValueError("先说说你的想法，或直接编写开工文档")
        hub.start(rid, "brief", agent, models={agent: form.model} if form else None)
        return {}

    @app.post("/api/rooms/{rid}/library")
    async def upload(rid: str, name: str, request: Request):
        db.room(rid)
        name = upload_name(name)
        capacity = db.db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
        length = request.headers.get("content-length")
        if length and int(length) > capacity:
            raise ValueError("文件超过本机 SQLite 单条记录的容量，无法入库")
        with await receive(request.stream(), folder=db.base, storage=capacity) as stream:
            return await hub.library.upload(rid, name, stream)

    @app.post("/api/rooms/{rid}/knowledge/settings")
    async def knowledge_settings(rid: str, form: KnowledgeSettings):
        revision = hub.revision
        room = db.room(rid)
        cfg = Settings(**room["settings"])
        if cfg.knowledge_mode != form.mode:
            cfg.knowledge_mode = form.mode
            db.update(rid, room["name"], cfg)
            hub.changed(True)
        return {"mode": form.mode, **settings_result(rid, revision)}

    def check_knowledge(rid: str) -> None:
        if db.room(rid)["settings"]["knowledge_mode"] == "off":
            raise ValueError("请先在这个讨论室开启服务器知识库")

    @app.post("/api/rooms/{rid}/knowledge/search")
    async def knowledge_search(rid: str, form: Query):
        check_knowledge(rid)
        results = await hub.notebase.search(form.query)
        check_knowledge(rid)
        return results

    @app.post("/api/rooms/{rid}/knowledge/card")
    async def knowledge_card(rid: str, form: CardKey):
        check_knowledge(rid)
        result = await hub.notebase.read(form)
        check_knowledge(rid)
        return result

    @app.post("/api/rooms/{rid}/library/{fid}/discard")
    async def discard(rid: str, fid: int):
        hub.library.discard(rid, fid)
        return {}

    @app.post("/api/rooms/{rid}/library/{fid}/priority")
    async def set_priority(rid: str, fid: int, form: Membership):
        hub.library.classify(rid, fid, form.enabled)
        hub.changed(True)
        return {}

    @app.post("/api/rooms/{rid}/library/{fid}/usage")
    async def file_usage(rid: str, fid: int, form: ReferenceUse):
        hub.library.set_usage(rid, fid, form.mode)
        hub.changed(True)
        return {}

    @app.get("/api/rooms/{rid}/library/{fid}/excerpt")
    async def library_excerpt(rid: str, fid: int, revision: int, start: int, end: int):
        return hub.library.excerpt(rid, fid, revision, start, end)

    @app.get("/api/rooms/{rid}/library/{fid}/preview")
    async def preview_library(rid: str, fid: int, request: Request):
        device = request.state.device
        file = hub.library.file(
            rid, fid, shared_only=bool(device and device.permission == "view"), fields="preview"
        )
        text = file["body"]
        markdown = Path(file["name"]).suffix.lower() in {".md", ".mdx", ".markdown", ".tex"}
        return {"text": text, "html": await asyncio.to_thread(MARKDOWN.render, text) if markdown else ""}

    @app.get("/api/rooms/{rid}/library/{fid}")
    async def library_file(rid: str, fid: int, request: Request, download: bool = False):
        device = request.state.device
        file = hub.library.file(
            rid, fid, shared_only=bool(device and device.permission == "view"), fields="metadata"
        )
        inline = file["mime"].startswith("image/") and not download
        headers = {"Content-Length": str(file["size"])}
        if not inline:
            headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(file["name"])
        return StreamingResponse(
            stored_chunks(hub.library.path, "library_files", fid, file["size"]),
            media_type=file["mime"] if inline else "application/octet-stream",
            headers=headers,
        )

    @app.post("/api/rooms/{rid}/picture")
    async def load_image(rid: str, form: Figure, request: Request):
        if request.state.remote and not form.source.lower().startswith(("https://", "http://")):
            raise ValueError("本机图片请通过本群文档库分享")
        raw, mime = await picture(db, rid, form.source, form.message)
        return StreamingResponse(
            iter(lambda: raw.read(CHUNK), b""), media_type=mime, background=BackgroundTask(raw.close)
        )

    @app.post("/api/import")
    async def preview(form: Source, request: Request):
        if request.state.remote and not form.source.lower().startswith(("https://", "http://")):
            raise ValueError("请使用公开网址，或从当前设备上传文档")
        return await import_brief(form.source)

    @app.post("/api/rooms/{rid}/archive")
    async def archive_document(rid: str, form: ArchiveForm):
        return hub.save_discussion(rid, **form.model_dump())

    @app.get("/api/rooms/{rid}/archive/{mid}/preview")
    async def archive_preview(rid: str, mid: int):
        source = hub.archive.source(rid, mid)
        return {"markdown": markdown_document(source["body"]) if source["kind"] != "discussion" else None}

    @app.post("/api/rooms/{rid}/organize")
    async def organize_document(rid: str, form: Organize) -> Json:
        if reason := hub.reason(rid, form.member):
            raise ValueError(f"{LABELS[form.member]} {reason}，请选择另一位成员")
        if not db.messages(rid):
            raise ValueError("请先讨论，或直接编写讨论文档")
        hub.start(
            rid,
            "archive",
            form.member,
            models={form.member: form.model},
            instruction=form.instruction,
            propose_archive=form.propose,
            discuss_document=form.discuss,
        )
        return {"organizing": True}

    @app.get("/api/rooms/{rid}/documents/{mid}/versions")
    async def document_history(rid: str, mid: int):
        doc = hub.revisions.current(rid, mid)
        lines = doc["body"].splitlines(keepends=True)
        return {
            "revision": doc["revision"],
            "versions": hub.revisions.history(rid, mid),
            "sections": [
                {"title": part.title, "key": part.key, "body": "".join(lines[part.start : part.end])}
                for part in sections(doc["body"])
                if part.level > 1
            ],
        }

    @app.get("/api/rooms/{rid}/documents/{mid}/versions/{revision}")
    async def view_version(rid: str, mid: int, revision: int):
        item = hub.revisions.version(rid, mid, revision)
        item["html"] = MARKDOWN.render(item["body"])
        return item

    @app.post("/api/rooms/{rid}/documents/{mid}/revise")
    async def revise(rid: str, mid: int, form: Revision):
        if (form.source is not None) == bool(form.body):
            raise ValueError("请指定一个来源消息或直接填写替换章节")
        if rid in hub.discussions:
            raise ValueError("请等当前讨论结束再更新原稿")
        return hub.revise_discussion(rid, mid, **form.model_dump())

    @app.post("/api/rooms/{rid}/documents/{mid}/versions/{revision}/restore")
    async def restore(rid: str, mid: int, revision: int, form: VersionBase):
        if rid in hub.discussions:
            raise ValueError("请等当前讨论结束再恢复版本")
        return hub.revise_discussion(rid, mid, form.base, restored=revision)

    @app.post("/api/rooms/{rid}/documents/{mid}/discuss")
    async def discuss_document(rid: str, mid: int, form: Speakers | None = None):
        if mid <= 0:
            raise ValueError("请选择本群的讨论文档或工作回报")
        targets: list[str] = list(dict.fromkeys(form.members)) if form else []
        if targets and db.room(rid)["settings"]["rotation"] != "manual":
            raise ValueError("发言方式已变化，请重新发起讨论")
        hub.start(
            rid,
            "chat",
            document=mid,
            targets=targets or None,
            models={k: v for k, v in form.models.items()} if form else None,
        )
        return {}

    @app.post("/api/rooms/{rid}/documents")
    async def add_document(rid: str, form: Document):
        db.room(rid)
        if form.related:
            db.document(rid, form.related)
        mid = hub.add(rid, "user", form.body, "brief", title=form.title, related=form.related)
        return {"id": mid}

    @app.post("/api/rooms/{rid}/messages/{mid}/brief")
    async def extract_brief(rid: str, mid: int):
        return {"id": hub.recover_brief(rid, mid)}

    @app.post("/api/templates")
    async def update_template(form: TemplateEdit):
        hub.work.save(form)
        hub.changed(True)
        return {}

    @app.get("/api/rooms/{rid}/tasks/{mid}")
    async def task_detail(rid: str, mid: int):
        detail = hub.work.detail(rid, mid)
        detail["brief"]["html"] = message_html(detail["brief"]["body"])
        if detail["report"]:
            detail["report"]["html"] = message_html(detail["report"]["body"])
        return detail

    @app.post("/api/rooms/{rid}/tasks/{mid}/snapshot")
    async def snapshot(rid: str, mid: int, form: Source):
        return {"id": hub.work.snapshot(rid, mid, form.source)}

    @app.get("/api/rooms/{rid}/attachments/{aid}/preview")
    async def file_preview(rid: str, aid: int):
        file = await hub.work.file_text(rid, aid)
        file["html"] = message_html(file["text"])
        return file

    @app.get("/api/rooms/{rid}/attachments/{aid}/compare")
    async def compare_files(rid: str, aid: int, other: int):
        return await hub.work.compare_files(rid, other, aid)

    def target_config(rid: str, form: ExecutionTarget) -> Json:
        if bool(form.project) == bool(form.native):
            raise ValueError("请选定一个执行项目")
        config = hub.room(rid)["settings"]
        if form.member == "claude":
            if (form.claude_channel or "agy") != config["claude_channel"]:
                raise ValueError("Claude 渠道已变化，请重新核对交付内容")
            if config["claude_channel"] == "cc" and form.native:
                raise ValueError("Claude Code 请使用本地项目目录")
        return config

    @app.post("/api/rooms/{rid}/delivery-tasks")
    async def delivery_tasks(rid: str, form: ExecutionTarget):
        config = target_config(rid, form)
        link: NativeProject | None
        if form.native:
            root, link = await native.delivery_root(form.member, form.native)
        else:
            root = project_root(db.project(form.project)["path"])
            bound, linked = Settings(**config).binding(form.member)
            link = linked if bound == form.project else None
        if hub.busy(root, form.member, link):
            raise ValueError("本项目或其子目录正在执行任务，结束后再选择")
        channel = hub.provider_key(rid, form.member)
        tasks, errors = await sessions.choices(rid, form.member, channel, root, link.id if link else "")
        target_config(rid, form)
        return {"tasks": [task.model_dump() for task in tasks], "errors": errors}

    async def prepare_delivery(rid: str, form: Delivery) -> Json:
        if rid in hub.executions:
            raise ValueError("请先等待本讨论室的开工任务结束")
        if (form.task_mode == "existing") != (form.session is not None):
            raise ValueError("请明确选择新建任务或指定一个已有任务")
        access = form.codex_access
        if form.handoff and (form.session or form.allow_owner_queue or form.member != "codex"):
            raise ValueError("摘要交接需要在同一项目新建独立 Codex 任务")
        if (
            form.member == "codex"
            and form.document
            and not (access and (access.scope or access.mode == "offline"))
        ):
            doc = db.document(rid, form.document)
            if doc["kind"] == "brief" and scope_draft(doc["title"], doc["body"]):
                raise ScopeRequired("开工稿涉及付费，请核对本次付费接口与预算后再发放。尚未创建开工任务。")
        if access:
            if redact(access.scope) != access.scope:
                raise ValueError("付费说明疑似包含凭证，请移除密钥或密码")
            if form.member != "codex" or (access.mode == "inherit" and not form.session):
                raise ValueError("请核对 Codex 交付方式和权限")
            if access.mode == "offline" and (access.scope or access.auto_review):
                raise ValueError("离线任务不能指定付费范围或开启自动审批")
            if access.auto_review and form.allow_owner_queue:
                raise ValueError("原客户端接管后，AI群无法切换审批方式。请选直接执行或新开任务。")
            if form.session and access.mode != "inherit" and form.allow_owner_queue:
                raise ValueError("独立分支不能交回原客户端排队")
        if form.allow_owner_queue and (
            form.member != "codex" or not form.session or form.session.source != "codex"
        ):
            raise ValueError("只有选定的 Codex 已有任务可以交给原客户端排队")
        config = target_config(rid, form)
        current = Choice(**config[form.member])
        if form.model:
            hub.check_models(rid, {form.member: form.model}, [form.member])
        if form.choice is not None and form.choice != current:
            raise ValueError("成员的模型或思考强度已更改，请重新核对交付内容")
        pid, link = form.project, None
        if form.native:
            pid, link = await native.delivery_target(form.member, form.native)
        if form.handoff:
            hub.work.handoff(rid, form.handoff, pid, form.member)
        session = None
        if form.session:
            root = project_root(db.project(pid)["path"])
            bound, linked = Settings(**config).binding(form.member)
            if not link and bound == pid:
                link = linked
            if hub.busy(root, form.member, link):
                raise ValueError("目标项目正在执行，请等它结束")
            session = await sessions.resolve(
                rid,
                form.member,
                hub.provider_key(rid, form.member),
                root,
                link.id if link else "",
                form.session,
            )
        latest = target_config(rid, form)
        if current != Choice(**latest[form.member]) or (
            not form.native
            and Settings(**config).binding(form.member) != Settings(**latest).binding(form.member)
        ):
            raise ValueError("成员设置已变化，请重新核对交付内容")
        if form.template and form.template != hub.work.configured(form.member):
            raise ValueError("执行指令模板已经更改，请重新核对")
        return dict(
            target=form.member,
            models={form.member: form.model} if form.model else {},
            document=form.document,
            project=pid,
            native=link,
            session=session,
            allow_owner_queue=form.allow_owner_queue,
            codex_access=access,
            handoff_task=form.handoff,
            memories=form.memories,
            charter_id=form.charter_id,
        )

    @app.post("/api/rooms/{rid}/execute")
    async def execute(rid: str, form: Delivery):
        if hub.automation.active(rid):
            raise ValueError("全自动模式正在管理开工，请先关闭全自动再单独派发")
        db.document(rid, form.document)
        options = await prepare_delivery(rid, form)
        if hub.automation.active(rid):
            raise ValueError("全自动模式已开启，未单独派发")
        hub.start(rid, "execute", **options)
        return {}

    @app.post("/api/rooms/{rid}/documents/{mid}/quick")
    async def quick_delivery(rid: str, mid: int, form: QuickDelivery):
        if (hub.pending_brief(rid) or {}).get("id") != mid:
            raise ValueError("这份开工稿已退修、待复核或不再待派发，请核对最新卡片")
        previous = quick_target(rid)
        if not previous or previous["id"] != form.previous:
            raise ValueError("待派发文档或上次交付位置已变化，请重新核对")
        member = previous["member"]
        native = previous["native_id"]
        if form.new_task and (member != "codex" or not form.codex_access or form.allow_owner_queue):
            raise ValueError("独立新任务需要明确选择 Codex 权限，不能回到原客户端排队")
        resume = previous["resumed"] and not form.new_task
        if form.handoff and (form.handoff != previous["id"] or not form.new_task):
            raise ValueError("上次开工已变化，请重新核对交接内容")
        if not native:
            bound, link = Settings(**db.room(rid)["settings"]).binding(member)
            if link and bound == previous["project"]:
                raise ValueError("项目绑定已变化，请重新选择交付位置")
        delivery = Delivery(
            member=member,
            model=previous["model"],
            document=mid,
            confirm=True,
            codex_access=form.codex_access,
            handoff=form.handoff,
            allow_owner_queue=form.allow_owner_queue,
            claude_channel=db.room(rid)["settings"]["claude_channel"] if member == "claude" else None,
            project="" if native else previous["project"],
            native=Selection(id=native, path=previous["path"]) if native else None,
            task_mode="existing" if resume else "new",
            session=SessionRef(source=previous["source"], id=previous["session_id"]) if resume else None,
        )
        options = await prepare_delivery(rid, delivery)
        if (
            hub.automation.active(rid)
            or previous != quick_target(rid)
            or (hub.pending_brief(rid) or {}).get("id") != mid
        ):
            raise ValueError("文档或目标已变化，未重复派发")
        hub.start(rid, "execute", **options)
        return {}

    @app.post("/api/rooms/{rid}/documents/{mid}/review")
    async def review_brief(rid: str, mid: int):
        card = brief_review.latest(db.db, rid)
        if not card or card["id"] != mid or card["status"] != "review":
            raise ValueError("请先提交一份待复核的修订稿")
        cfg = Settings(**hub.room(rid)["settings"])
        regular: list[Agent] = [
            cast(Agent, n)
            for n in cfg.free_order or AGENTS
            if n not in cfg.disabled and (n != "claude" or cfg.claude.model)
        ]
        reviewer = GoalCycle(cfg, regular, hub.memory.entries(rid)).roles[-1]
        if reason := hub.reason(rid, reviewer.member):
            raise ValueError(f"{LABELS[reviewer.member]} {reason}，请调整复核人")
        hub.start(
            rid,
            "chat",
            reviewer.member,
            check_brief=mid,
            review_effort=reviewer.effort,
            models={reviewer.member: reviewer.model},
        )
        return {}

    async def automatic_target(rid: str, raw: Json) -> Json:
        form = Delivery.model_validate(raw)
        if db.document(rid, form.document)["kind"] != "brief":
            raise ValueError("只能自动派发本群开工文档")
        options = await prepare_delivery(rid, form)
        if not form.native:
            bound, link = Settings(**db.room(rid)["settings"]).binding(form.member)
            if bound == form.project and link:
                raise ValueError("项目已绑定到原生客户端，请更新自动交付位置")
        return options

    hub.automation.resolve = automatic_target

    @app.post("/api/rooms/{rid}/automation/start")
    async def start_automatic(rid: str, form: AutoStart):
        if hub.automation.active(rid):
            raise ValueError("全自动模式已在运行")
        old = hub.automation.paused(rid, form.resume_after) if form.resume_after is not None else None
        if old and rid in hub.jobs:
            raise ValueError("请等本群正在进行的发言或开工结束后继续")
        if decisions.pending_ruling(db, rid):
            raise ValueError("请先处理当前待裁定事项，或选择暂不决定")
        options = await prepare_delivery(rid, form)
        if rid in hub.executions or hub.automation.active(rid):
            raise ValueError("本群已在开工或全自动运行，请勿重复启动")
        if form.document and (hub.pending_brief(rid) or {}).get("id") != form.document:
            raise ValueError("该开工文档已派发或已被更新，请核对待派发卡片")
        room = db.room(rid)
        cfg = Settings(**room["settings"])
        cfg.ask_on_dispute = False
        cfg.free_rules.quota_stops = form.quota_stops
        target = form.model_dump(
            exclude={"goal", "quota_stops", "document", "auto_handoff", "resume_after"}
        )
        dest = db.project(options["project"])
        bound, linked = cfg.binding(form.member)
        if not form.native and bound == dest["id"] and linked:
            raise ValueError("请选择对应的原生项目，避免自动派发到其他位置")
        if form.memories:
            hub.memory.prompt(rid, [], selected=form.memories)
        if form.charter_id and hub.charter.current(rid)["id"] != form.charter_id:
            raise ValueError("讨论约定已变化，请重新核对")
        if not target["choice"]:
            target["choice"] = hub.room(rid)["settings"][form.member]
        if not target["template"]:
            target["template"] = hub.work.configured(form.member).model_dump()
        destination = LABELS[form.member] + " · " + (options["native"].name if form.native else dest["name"])
        destination += " · " + options["session"].title if options["session"] else " · 每次新建任务"
        flow = Flow(
            goal=form.goal,
            auto_handoff=form.member == "codex" and form.auto_handoff,
            start_after=db.db.execute(
                "SELECT coalesce(max(id),0) FROM messages WHERE room=?", (rid,)
            ).fetchone()[0],
            target=target,
            destination=destination,
            brief=form.document,
            phase="deliver" if form.document else "chat",
        )
        if old:
            if hub.automation.paused(rid, form.resume_after) is not old:
                raise ValueError("全自动计划已变化，请重新核对")
            hub.automation.continue_flow(rid, old, flow)
            if problem := hub.automation.plan_problem(rid, flow):
                raise ValueError(problem)
            if reason := await hub.automation.availability(rid, flow, refresh=True, stops=form.quota_stops):
                raise ValueError(reason + "，未恢复全自动。")
            if (
                rid in hub.jobs
                or hub.automation.paused(rid, form.resume_after) is not old
                or room["settings"] != db.room(rid)["settings"]
            ):
                raise ValueError("讨论或设置已变化，请重新核对")
            if problem := hub.automation.target_problem(rid, flow):
                raise ValueError(problem)
        hub.automation.cycle(rid, flow)
        db.update(rid, room["name"], cfg)
        hub.automation.start(rid, flow)
        hub.notice(
            rid,
            ("已恢复全自动模式。" if old else "已开启全自动模式。")
            + "长期目标由复核人验收，开工文档将自动派给 "
            + destination
            + "。",
        )
        return {}

    @app.get("/api/rooms/{rid}/automation/resume")
    async def preview_automatic(rid: str):
        return hub.automation.preview(rid)

    @app.post("/api/rooms/{rid}/automation/resume")
    async def resume_automatic(rid: str, form: ResumeAutomatic):
        old = hub.automation.paused(rid, form.after)
        action = hub.automation.next_action(rid, old)
        if issue := hub.automation.resume_problem(rid, old, action):
            raise ValueError(issue)
        settings = Settings(**db.room(rid)["settings"])
        request = AutoStart.model_validate(
            {
                **old.target,
                "goal": old.goal,
                "document": action["brief"] if action["kind"] == "deliver" else 0,
                "auto_handoff": old.auto_handoff,
                "resume_after": form.after,
                "confirm": True,
                "quota_stops": settings.free_rules.quota_stops,
            }
        )
        return await start_automatic(rid, request)

    @app.post("/api/rooms/{rid}/automation/pause")
    async def pause_automatic(rid: str):
        db.room(rid)
        hub.automation.pause(rid, interrupt=True)
        return {}

    @app.post("/api/rooms/{rid}/automation/stop")
    async def stop_automatic(rid: str, after: int | None = None):
        db.room(rid)
        if after is not None:
            hub.automation.paused(rid, after)
        hub.automation.disable(rid)
        return {}

    @app.get("/api/rooms/{rid}/attachments/{aid}")
    async def download(rid: str, aid: int):
        name, size = db.attachment_info(rid, aid)
        return StreamingResponse(
            stored_chunks(hub.library.path, "attachments", aid, size),
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name),
                "Content-Length": str(size),
            },
        )

    @app.get("/api/rooms/{rid}/export")
    async def export(rid: str):
        return StreamingResponse(
            iter([db.transcript(rid).encode()]),
            media_type="text/markdown",
            headers={"Content-Disposition": 'attachment; filename="discussion.md"'},
        )

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    return app
