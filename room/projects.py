"""发现两端的原生项目，按目录匹配，并且只创建缺失的项目。"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import cast
from pathlib import Path
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field

from .cli import Codex, Json, process
from .project_paths import local_path
from .store import Agent, LABELS, NativeProject, Settings, Store, project_root


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(default="", max_length=180)
    path: str = Field(min_length=1, max_length=2048)


class Setup(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=60)
    codex: Selection
    agy: Selection
    claude: Selection | None = None
    room: str = ""
    project_files: bool | None = None
    project_history: bool | None = None
    project_shared: bool | None = None


def folder(value: str) -> Path:
    value = value.strip().strip('"')
    if value.lower().startswith("file://"):
        value = unquote(value[7:])
        if re.match(r"^/*[A-Za-z]:[/\\]", value):
            value = value.lstrip("/")
        elif not value.startswith("/"):
            raise ValueError("不支持远程文件夹")
    path = local_path(Path(value).expanduser())
    if path in (Path(path.anchor), Path.home()) or (path.exists() and not path.is_dir()):
        raise ValueError("请选择具体项目的文件夹")
    return path


def entry(pid: str, name: str, value: str) -> Json | None:
    try:
        root = folder(value)
        return {"id": pid, "name": name or root.name, "path": str(root), "available": root.is_dir()}
    except (OSError, RuntimeError, ValueError):
        return None


def agy_catalog(directory: Path | None = None) -> list[Json]:
    directory = directory or Path.home() / ".gemini/config/projects"
    if not directory.exists():
        return []
    entries = []
    for path in directory.iterdir():
        if path.suffix != ".json" or path.stem == "default-cli-project" or not path.is_file():
            continue
        item = json.loads(path.read_text(encoding="utf-8-sig"))
        if item.get("id") != path.stem:
            raise ValueError("Antigravity 项目登记不完整，请先检查 " + path.name)
        for resource in (item.get("projectResources") or {}).get("resources", []):
            uri = resource.get("folderUri", "")
            if uri and (row := entry(item["id"], item.get("name", ""), uri)):
                entries.append(row)
    return sorted(entries, key=lambda v: v["name"].casefold())


def check_agy_project(pid: str, cwd: Path) -> None:
    if not any(row["id"] == pid and Path(row["path"]) == cwd and row["available"] for row in agy_catalog()):
        raise ValueError("Antigravity 项目已移除或目录已变化，请重新关联项目")


class Projects:
    def __init__(self, store: Store):
        self.store = store
        self.lock = asyncio.Lock()

    async def codex_catalog(self) -> list[Json]:
        results = []
        cli = Codex(lambda *_: None)
        async with cli.connected(self.store.base, projects=True):
            cursor = None
            while True:
                page = await cli.call("project/list", {"limit": 100, "cursor": cursor})
                for project in page["data"]:
                    for root in project["roots"]:
                        if row := entry(project["id"], project["name"], root["path"]):
                            results.append(row)
                cursor = page.get("nextCursor")
                if not cursor:
                    return results

    async def catalog(self) -> Json:
        parts = await asyncio.gather(
            self.codex_catalog(), asyncio.to_thread(agy_catalog), return_exceptions=True
        )
        output: Json = {"errors": {}}
        for provider, part in zip(("codex", "agy"), parts):
            if isinstance(part, BaseException):
                output["errors"][provider] = str(part) or "读取超时"
                output[provider] = []
            else:
                output[provider] = part
        return output

    async def delivery_root(self, member: Agent, selection: Selection) -> tuple[Path, NativeProject]:
        provider = "codex" if member == "codex" else "agy"
        catalog = await self.catalog()
        if provider in catalog["errors"]:
            raise ValueError(f"{LABELS[member]} 的项目列表读取失败，请刷新后重试")
        root = project_root(selection.path)
        matches = [
            p
            for p in catalog[provider]
            if p["id"] == selection.id and Path(p["path"]) == root and p["available"]
        ]
        if not selection.id or len(matches) != 1:
            raise ValueError("所选成员的项目 ID 或目录已变化，请重新选择")
        row = matches[0]
        return root, NativeProject(id=row["id"], name=row["name"])

    async def delivery_target(self, member: Agent, selection: Selection) -> tuple[str, NativeProject]:
        root, native = await self.delivery_root(member, selection)
        return self.store.add_project(native.name, str(root)), native

    async def create_codex(self, path: Path) -> Json:
        cli = Codex(lambda *_: None)
        async with cli.connected(self.store.base, projects=True):
            result = await cli.call(
                "project/create",
                {"name": path.name, "roots": [{"path": str(path)}], "idempotencyKey": str(uuid.uuid4())},
            )
            project = result["project"]
            for root in project["roots"]:
                if folder(root["path"]) == path:
                    return {"id": project["id"], "name": project["name"], "path": str(path)}
        raise ValueError("Codex 未返回匹配的项目目录，请刷新项目列表")

    async def create_agy(self, path: Path) -> Json:
        args = [
            "--new-project",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--mode",
            "plan",
        ]
        async with process("agy", args, path) as (proc, errors):
            assert proc.stdin
            # 不发送用户消息。agy 在等待首条输入前会创建项目登记。
            proc.stdin.close()
            for _ in range(100):
                await asyncio.sleep(0.15)
                try:
                    matches = [
                        row for row in await asyncio.to_thread(agy_catalog) if Path(row["path"]) == path
                    ]
                except json.JSONDecodeError:
                    continue
                if len(matches) == 1:
                    return matches[0]
                if len(matches) > 1 or proc.returncode is not None:
                    break
        raise ValueError("Antigravity 未返回唯一匹配的新项目，请刷新列表后核对")

    async def preview(self, setup: Setup) -> Json:
        catalog = await self.catalog()
        if catalog["errors"]:
            raise ValueError(
                "无法确认已有项目，未创建任何项目。"
                + "、".join(f"{LABELS[k]} {v}" for k, v in catalog["errors"].items())
            )
        plan = {}
        cc = bool(setup.room and self.store.room(setup.room)["settings"]["claude_channel"] == "cc")
        for member in ("codex", "agy", "claude"):
            choice = getattr(setup, member)
            if choice is None:
                continue
            provider = "codex" if member == "codex" else "agy"
            root = folder(choice.path)
            if member == "claude" and cc:
                if choice.id:
                    raise ValueError("Claude Code 请指定本地文件夹")
                plan[member] = {
                    "id": "",
                    "name": root.name,
                    "path": str(root),
                    "available": root.is_dir(),
                    "local": True,
                }
                continue
            matches = [
                p
                for p in catalog[provider]
                if Path(p["path"]) == root and (not choice.id or p["id"] == choice.id)
            ]
            if len(matches) > 1:
                raise ValueError(f"{LABELS[member]} 在同一目录下有多个项目，请选定其中一个")
            if choice.id and not matches:
                raise ValueError(f"{LABELS[member]} 的项目或目录已变化，请刷新后重新选择")
            if matches and not root.is_dir():
                raise ValueError(f"{LABELS[member]} 的项目目录已不存在，请重新选择")
            plan[member] = (
                matches[0]
                if matches
                else {"id": "", "name": root.name, "path": str(root), "available": root.is_dir()}
            )
        return plan

    async def connect(self, setup: Setup, initial: Settings) -> Settings:
        async with self.lock:
            plan = await self.preview(setup)
            cfg = initial.model_copy(deep=True)
            cfg.mode = "paired"
            cfg.temporary = False
            cfg.archived = False
            cfg.reference = None
            if setup.project_shared is not None:
                cfg.project_shared = setup.project_shared
            if setup.project_files is not None:
                cfg.project_files = setup.project_files
            if setup.project_history is not None:
                cfg.project_history = setup.project_history
            cfg.native = {}
            cfg.claude_project = ""
            created: dict[tuple[str, Path], Json] = {}
            for member, row in plan.items():
                root = Path(row["path"])
                if not row["available"]:
                    root.mkdir(parents=True, exist_ok=True)
                if project_root(str(root)) != root:
                    raise ValueError("目录在关联时已变化，请重新核对")
                provider = "codex" if member == "codex" else "agy"
                if row.get("local"):
                    cfg.claude_project = self.store.add_project(row["name"], str(root))
                    continue
                if not row["id"]:
                    key = (provider, root)
                    if key not in created:
                        make = self.create_codex if provider == "codex" else self.create_agy
                        try:
                            created[key] = await make(root)
                        except (RuntimeError, TimeoutError, OSError, ValueError) as exc:
                            raise ValueError(
                                f"{LABELS[member]} 创建失败，已建项目会保留，重试时按目录复用。{exc}"
                            ) from exc
                    row = created[key]
                local = self.store.add_project(row["name"], str(root))
                setattr(cfg, member + "_project", local)
                cfg.native[cast(Agent, member)] = NativeProject(id=row["id"], name=row["name"])
            return cfg
