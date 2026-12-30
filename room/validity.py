"""从版本、引用和已生效的约定判断适用范围，不按相似度自动废止一项要求。"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field

from .cli import Json
from .store import AGENTS, LABELS

VERSION = re.compile(r"^(.*?)[\s（(_-]*[vV](\d+(?:\.\d+)+)[）)]?\s*(?:\.\w+)?$")
HISTORICAL = re.compile(
    r"旧版|旧稿|旧模型|旧公理|早期|原先|之前的版本|历史版本|回顾|溯源|曾经|对比.*版本|当时|取代了|被否决|撤回|old version|previous version",
    re.I,
)
NO_HISTORY = re.compile(
    r"(?:不要|不再|不用|别|不必|忽略|排除|禁止|不引用|不参考|不使用)[^。？!！\n]{0,16}"
    r"(?:旧版|旧稿|过时|旧模型|历史(?:版本|资料|材料)|被替代|[#＃]\d+|v\d+\.\d+)"
    r"|(?:只|仅)(?:看|采用|依据|参考|使用|按|查)(?:当前|现行|最新|生效)"
    r"|\b(?:ignore|exclude|skip|do not use)\s+(?:the )?(?:old|previous|archived)\b",
    re.I,
)


def wants_history(query: str) -> bool:
    return bool(HISTORICAL.search(query) and not NO_HISTORY.search(query))


NUMBERED_REF = re.compile(
    r"(?:(消息|发言|第|开工文档|开工稿?|工作台|任务|回报|选择题|决定|资料|文档库|文件|材料|附件)\s*[#＃]?\s*|[#＃]\s*)(\d{1,16})(?!\d)"
)
FILE_LABELS = ("资料", "文档库", "文件", "材料")
SERIES = re.compile(r"(?:[\s、,，和与及或/]|以及|还有|对比|比较|对照|或者|vs\.?)+", re.I)
PAGE_AFTER = re.compile(
    r"\s*(?:的\s*)?(?:第\s*\d{1,6}\s*[、,，~～\-–—至到页]|(?:pp?|pages?)\.?\s*\d)", re.I
)


def numbered_references(query: str) -> Iterator[tuple[re.Match[str], str | None]]:
    """并列引用沿用前一个编号的类型。没有类型和页码的独立编号仍保留两种解释。"""
    end = 0
    previous = None
    for match in NUMBERED_REF.finditer(query):
        label = match[1]
        if label == "第" and not re.match(r"\s*条", query[match.end() :]):
            continue
        if not label:
            if PAGE_AFTER.match(query, match.end()):
                label = "资料"
            elif previous and SERIES.fullmatch(query[end : match.start()]):
                label = previous
        end = match.end()
        previous = label
        yield match, label


def references(query: str) -> tuple[set[int], set[int]]:
    """同一数字可同时是消息号、资料号。带类型的引用只能命中对应来源。"""
    messages: set[int] = set()
    files: set[int] = set()
    for match, label in numbered_references(query):
        number = int(match[2])
        if label == "附件":
            continue
        if label in FILE_LABELS:
            files.add(number)
        else:
            messages.add(number)
            if not label:
                files.add(number)
    return messages, files


def origin(row: Json, authors: dict[int, str]) -> str:
    first = authors.get(next(iter(row.get("sources", [])), 0))
    if row.get("authority") not in (None, "auto"):
        return row["authority"]
    if row["author"] == "history":
        return "background" if row["kind"] == "reference" else "user"
    if row["status"] == "pending":
        return "opinion"
    if first in AGENTS:
        return "opinion"
    if row["kind"] == "reference":
        return "background"
    return "user"


AUTHORITY = {
    "user": "用户要求",
    "team": "本群共识",
    "opinion": "成员观点",
    "background": "背景资料",
}

# 只提示带明确编号的替代关系，不能由一句自然语言直接废止记忆。
_GROUP = r"([Mm]\d{1,16}(?:[、，,和及与或/\s]{1,12}[Mm]\d{1,16}){0,59})"
_CHANGE = re.compile(
    r"(?:废止|废除|撤回|撤销|替代|取代|作废|替换|修订|不再使用|取消)(?:原来的|原有的|原|旧|记忆|条目|[\s：:])*"
    + _GROUP
    + "|"
    + _GROUP
    + r"\s*(?:(?:已被|应被|标记为已被).{0,48}?(?:取代|替代|替换|废止|撤销)|(?:现已|已)?(?:作废|失效)|不再适用|与.{1,15}冲突)"
)


def changed_ids(text: str) -> list[int]:
    found: list[int] = []
    for group in _CHANGE.finditer(text):
        before = text[max(0, group.start() - 5) : group.start()]
        if re.search(r"(?:不|未|无须|不要|不可|不能|暂不|并未|无需|不应|不建议)\s*$", before):
            continue
        found.extend(int(i) for i in re.findall(r"[Mm](\d+)", group[1] or group[2]))
    return list(dict.fromkeys(found))


def describe(entries: list[Json], authors: dict[int, str]) -> None:
    for r in entries:
        source = authors.get(next(iter(r.get("sources", [])), 0))
        scope = origin(r, authors)
        r["basis"] = scope
        r["attribution"] = (
            LABELS[source] + " 的观点" if scope == "opinion" and source in AGENTS else AUTHORITY[scope]
        )
        # 存量手动指定和明确的目标、决定不随话题截断。观点和参考仅按需展开。
        r["pinned"] = (
            r.get("reading") == "full"
            or r.get("delivery") == "always"
            or (
                r.get("delivery", "auto") == "auto"
                and (scope in ("user", "team") or r["kind"] in ("goal", "stage"))
            )
        )
    active = {r["id"]: r for r in entries if r["status"] == "active"}
    for r in entries:
        if r["status"] == "archived":
            continue
        refs = changed_ids(r["title"] + "\n" + r["body"])
        r["checkAgainst"] = [
            i for i in refs if i in active and i != r["id"] and i not in r.get("coexists", [])
        ]
        if r["status"] == "active" and r["basis"] in ("user", "team"):
            for i in r["checkAgainst"]:
                if i < r["id"]:
                    active[i].setdefault("checkWith", []).append(r["id"])


@dataclass
class Validity:
    old_messages: dict[int, str] = field(default_factory=dict)
    old_files: dict[int, str] = field(default_factory=dict)
    tentative: set[int] = field(default_factory=set)
    revised_sources: dict[int, list[int]] = field(default_factory=dict)
    supersedes: dict[int, list[int]] = field(default_factory=dict)
    memory_links: dict[int, Json] = field(default_factory=dict)

    def explicit(self, key: int, query: str) -> bool:
        messages, files = references(query)
        return not NO_HISTORY.search(query) and bool(
            key in messages or (HISTORICAL.search(query) and not (messages or files))
        )

    @classmethod
    def collect(cls, db: sqlite3.Connection, rid: str, docs: list[Json], entries: list[Json]) -> "Validity":
        view = cls()
        supported = {mid for entry in entries if entry["status"] == "active" for mid in entry["sources"]}
        versions = {
            i: (old, status, json.loads(detail))
            for i, old, status, detail in db.execute(
                "SELECT id,previous,status,detail FROM room_memory WHERE room=?", (rid,)
            )
        }
        heads = {r["id"]: r for r in entries}
        owners = {key: key for key in heads}
        for row in entries:
            key = row["id"]
            prev = row["previous"]
            while prev in versions:
                owners[prev] = key
                view.supersedes.setdefault(key, []).append(prev)
                previous, prior_status, detail = versions[prev]
                for mid in detail.get("sources", []):
                    if prior_status == "active" and mid not in supported:
                        view.old_messages[mid] = f"相关记忆已被 M{key} 修订"
                    elif (
                        prior_status == "active"
                        and row["status"] == "active"
                        and mid in row["sources"]
                        and detail["body"] != row["body"]
                    ):
                        revised = view.revised_sources.setdefault(mid, [])
                        if key not in revised:
                            revised.append(key)
                prev = previous
            if row["status"] == "pending":
                view.tentative.update(set(row["sources"]) - supported)
            elif row["status"] == "archived":
                for mid in row["sources"]:
                    if mid not in supported:
                        view.old_messages[mid] = "关联记忆已归档"
            elif row["file"] and re.search("仅供对照|仅供历史参考|已废止|仅作旧稿", row["title"]):
                view.old_files[row["file"]] = f"M{key} 标为历史参考"

        # 明确归档并替代后，新要求也可能被继续修订。按本群记录跟到当前版本。
        for old, head in owners.items():
            if head == old and heads[head]["status"] == "active":
                continue
            dest = head
            visited = set()
            while dest not in visited and heads[dest]["status"] == "archived":
                visited.add(dest)
                replacement = owners.get(heads[dest].get("retired_by"))
                if replacement is None:
                    break
                dest = replacement
            current = dest if heads[dest]["status"] == "active" else None
            _, status, detail = versions[old]
            if current and dest != head and status == "active":
                view.supersedes.setdefault(current, []).append(old)
            view.memory_links[old] = {
                "status": status,
                "title": detail["title"],
                "current": current,
                "head": head,
            }

        # 只合并同名、显式版本号的讨论稿，用户上传的同名论文保持独立。
        families: dict[str, list[tuple[tuple[int, ...], int]]] = {}
        for doc in docs:
            match = VERSION.fullmatch(doc["name"])
            if doc["category"] == "discussion" and match and match[1].strip():
                version = tuple(map(int, match[2].split(".")))
                families.setdefault(match[1].strip(), []).append((version, doc["id"]))
        for family in families.values():
            newest, latest = max(family)
            for version, key in family:
                if version < newest:
                    view.old_files[key] = f"同系列有更新稿 #{latest}"
        for i, body in db.execute("SELECT id,body FROM proposals WHERE room=? AND status='active'", (rid,)):
            for key in re.findall(
                r"(?:取代|替代|废止|废除|替换)(?:了|原有|原|旧版|旧稿|文档库|资料|\s)*[#＃]\s*(\d+)", body
            ):
                view.old_files[int(key)] = f"已被本群约定 #{i} 取代"
            cutoff = db.execute(
                "SELECT max(id) FROM messages WHERE room=? AND kind='proposal' AND related=? AND body LIKE '%生效%'",
                (rid, i),
            ).fetchone()[0]
            if cutoff and view.old_files:
                for mid, text in db.execute(
                    "SELECT id,body FROM messages WHERE room=? AND id<? AND author IN ('agy','claude','codex') AND kind IN ('text','review')",
                    (rid, cutoff),
                ):
                    if any(int(key) in view.old_files for key in re.findall(r"[#＃](\d{1,15})(?!\d)", text)):
                        view.old_messages.setdefault(mid, "旧约定期间对历史材料的讨论")
        for doc in docs:
            fid = doc["id"]
            if doc.get("use") == "history":
                view.old_files[fid] = "用户指定为历史材料"
            if doc.get("use") == "current":
                view.old_files.pop(fid, None)
            if doc.get("message") and fid in view.old_files:
                view.old_messages[doc["message"]] = view.old_files[fid]
        return view
