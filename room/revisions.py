"""讨论文档的章节替换、历史快照和回滚。"""

from __future__ import annotations

import difflib
import json
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .archive import Archive, markdown_document, user_request
from .brief import MAX_BODY
from .cli import Json
from .markup import MARKDOWN
from .store import LABELS

if TYPE_CHECKING:
    from .revision_batch import RevisionBatch


@dataclass
class Section:
    title: str
    key: str
    level: int
    start: int
    end: int


def section_key(title: str) -> str:
    title = title.strip().strip("*").strip()
    number = re.match(r"^(?:第\s*)?(\d+(?:\.\d+)*)(?=[.．、:：)）\s章节]|$)", title)
    return number[1] if number else title


def sections(body: str) -> list[Section]:
    lines = body.splitlines(keepends=True)
    tokens = MARKDOWN.parse(body)
    heads = [
        (t.map[0], int(t.tag[1]), tokens[i + 1].content)
        for i, t in enumerate(tokens)
        if t.type == "heading_open" and t.level == 0 and t.map
    ]
    rules = {t.map[0] for t in tokens if t.type == "hr" and t.level == 0 and t.map}
    result = []
    for i, (start, level, title) in enumerate(heads):
        end = next((row[0] for row in heads[i + 1 :] if row[1] <= level), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        if end - 1 in rules:
            end -= 1
            while end > start + 1 and not lines[end - 1].strip():
                end -= 1
        result.append(Section(title, section_key(title), level, start, end))
    return result


def find_section(body: str, target: str) -> Section:
    candidates = [s for s in sections(body) if s.level > 1 and (s.title == target or s.key == target)]
    if len(candidates) != 1:
        raise ValueError("无法唯一定位原稿章节，请核对章节编号或完整标题。原稿未改动")
    return candidates[0]


def chapter_text(text: str) -> str:
    raw = text.strip()
    if re.match(r"^#{2,6}[ \t]+\S", raw):
        return raw
    return (markdown_document(text) or raw).strip()


def replace_section(body: str, target: str, replacement: str) -> str:
    replacement = chapter_text(replacement)
    headings = sections(replacement)
    if not headings or headings[0].start != 0 or len(replacement.splitlines()) < 2:
        raise ValueError("回填稿需要从章节标题开始，含完整正文。原稿未改动")
    first = headings[0]
    original = find_section(body, target or first.key)
    if (
        first.level != original.level
        or first.key != original.key
        or any(h.level <= first.level for h in headings[1:])
    ):
        raise ValueError("回填稿与目标章节不符，或包含其他同级章节。原稿未改动")
    lines = body.splitlines(keepends=True)
    newline = "\r\n" if lines[original.start].endswith("\r\n") else "\n"
    patch = newline.join(replacement.splitlines())
    if lines[original.end - 1].endswith("\n"):
        patch += newline
    merged = "".join(lines[: original.start]) + patch + "".join(lines[original.end :])

    # 未闭合的代码块等可能把下一节标题吞进正文。
    def neighbors(text: str) -> list[tuple[int, str]]:
        return [(h.level, h.key) for h in sections(text) if h.level <= original.level]

    if neighbors(body) != neighbors(merged):
        raise ValueError("回填稿改变了相邻章节结构，请检查标题和代码块是否闭合")
    return merged


def bump_version(title: str, body: str) -> tuple[str, str]:
    new = re.sub(r"([vV]\d+(?:\.\d+)*\.)(\d+)(?=[）)\]]?\s*$)", lambda m: m[1] + str(int(m[2]) + 1), title)
    if new != title and body.startswith("# " + title) and body.splitlines()[0].rstrip() == "# " + title:
        body = "# " + new + body[len(title) + 2 :]
    return new, body


def revision_request(text: str) -> bool:
    line = user_request(text)
    if not line or re.search(
        r"(?:不(?:要|用|必|能|想|再|许|需)?|别|禁止|取消|暂缓|无须|无需).{0,10}(?:更新|替换|改写|修订|修改|回填|填回|写回|覆盖)|仅供|仅给|举例|假设要|如果|另存|新建|副本|只讨论|只给|是否|怎么|了吗|过的|可以吗|(?:更新|修订|修改|回填)(?:建议|记录|历史|方式|方案|后的|稿件|了吗)",
        line,
    ):
        return False
    return bool(
        re.search(r"回填|填回|写回|合回|改回原稿|更新原稿|替换原稿", line)
        or re.search(r"更新|替换|改写|修订|修改|补回|覆盖|合并到|整合进", line)
        and re.search(r"[#＃]\d+|原稿|原文档|讨论文档|第[\d.]+[章节]", line)
    )


def continue_revision(text: str) -> bool:
    return bool(
        re.search(
            r"(?:然后|再|接着|之后|继续|随后).{0,12}(?:讨论|补全|补后续|补充|完善|推进|细化|往下|推演|评议)",
            user_request(text),
        )
    )


class Revisions:
    def __init__(self, archive: Archive):
        self.archive = archive
        self.db = archive.db

    def current(self, rid: str, mid: int) -> Json:
        doc = self.archive.discussion(rid, mid)
        source = self.archive.source(rid, mid)
        return {**source, **doc}

    def history(self, rid: str, mid: int) -> list[Json]:
        doc = self.current(rid, mid)
        rows = [
            dict(row)
            for row in self.db.execute(
                """SELECT revision,title,author,created,source,section,restored,receipt
            FROM discussion_versions WHERE document=? ORDER BY revision DESC""",
                (mid,),
            )
        ]
        return rows or [
            {
                "revision": 1,
                "title": doc["title"],
                "author": doc["author"],
                "created": doc["created"],
                "source": doc["related"],
                "section": "",
                "restored": None,
            }
        ]

    def version(self, rid: str, mid: int, rev: int) -> Json:
        current = self.current(rid, mid)
        if current["revision"] == 1 and rev == 1:
            return {**current, "diff": ""}
        row = self.db.execute(
            "SELECT * FROM discussion_versions WHERE document=? AND revision=?", (mid, rev)
        ).fetchone()
        if not row:
            raise ValueError("找不到该文档版本")
        prev = self.db.execute(
            "SELECT body FROM discussion_versions WHERE document=? AND revision=?", (mid, rev - 1)
        ).fetchone()
        diff = (
            "\n".join(
                difflib.unified_diff(
                    prev["body"].splitlines(),
                    row["body"].splitlines(),
                    fromfile=f"第 {rev - 1} 版",
                    tofile=f"第 {rev} 版",
                    lineterm="",
                )
            )
            if prev
            else ""
        )
        return {**dict(row), "diff": diff}

    def apply(
        self,
        rid: str,
        mid: int,
        base: int,
        *,
        section: str = "",
        body: str = "",
        source: int | None = None,
        restored: int | None = None,
        author: str = "user",
        request: str = "",
        batch: RevisionBatch | None = None,
    ) -> Json:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            doc = self.current(rid, mid)
            if base != doc["revision"]:
                raise ValueError("原稿已有新版本，请重新打开文档核对后再修订")
            if restored is not None:
                if restored >= base or restored < 1:
                    raise ValueError("请选择早于当前版本的历史记录")
                old = self.version(rid, mid, restored)
                title, new = old["title"], old["body"]
                change = f"恢复自第 {restored} 版"
            else:
                if source is not None and not body:
                    src = self.archive.source(rid, source)
                    body = src["body"]
                    author = src["author"]
                if not body.strip() or len(body) > MAX_BODY:
                    raise ValueError("请提供完整的回填稿，最多 12 万字符")
                if batch:
                    updated, change = batch.merge(doc, body)
                else:
                    updated = replace_section(doc["body"], section, body)
                    change = (
                        f"替换第 {section} 节"
                        if re.fullmatch(r"\d+(?:\.\d+)*", section)
                        else f"替换「{section}」"
                    )
                if updated == doc["body"]:
                    return {"id": mid, "file": doc["file"], "revision": base, "unchanged": True}
                title, new = bump_version(doc["title"], updated)
                if len(new) > MAX_BODY:
                    raise ValueError("替换后的文档超过 12 万字符，原稿未改动")
            if base == 1:
                self.db.execute(
                    """INSERT INTO discussion_versions(document,revision,title,body,author,created,source,section)
                VALUES(?,1,?,?,?,?,?,'初稿')""",
                    (mid, doc["title"], doc["body"], doc["author"], doc["created"], doc["related"]),
                )
            file = doc["file"]
            self.db.execute(
                "UPDATE messages SET body=?,title=? WHERE id=? AND room=? AND kind='discussion'",
                (new, title, mid, rid),
            )
            self.db.execute(
                "UPDATE library_files SET name=?,body=?,content=? WHERE id=? AND room=?",
                (
                    re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", title).rstrip(". ") + ".md",
                    new,
                    new.encode("utf-8"),
                    file,
                    rid,
                ),
            )
            if request:
                self.archive.store.append(rid, "user", request, "archive_request", related=source)
            text = f"{LABELS[author]} · {change} · 第 {base} 版 → 第 {base + 1} 版 · 文档库 #{file}"
            receipt = self.archive.store.append(rid, "system", text, "revision", title=title, related=mid)
            self.db.execute(
                """INSERT INTO discussion_versions
                (document,revision,title,body,author,created,source,section,restored,receipt) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (mid, base + 1, title, new, author, time.time(), source, change, restored, receipt),
            )
            return {
                "id": mid,
                "file": file,
                "revision": base + 1,
                "receipt": receipt,
                "title": title,
                "change": change,
            }

    def resolve(
        self, rid: str, text: str, reply: int | None, files: list[int]
    ) -> tuple[Json, str, Json | None]:
        """只在当前讨论室内，根据用户指定编号、回复或相邻上下文定位目标。"""
        docs = [
            dict(r)
            for r in self.db.execute(
                """SELECT m.id,l.file FROM messages m JOIN library_links l ON l.message=m.id
            WHERE m.room=? AND m.kind='discussion'""",
                (rid,),
            )
        ]
        by_file = {d["file"]: d["id"] for d in docs}
        ids = set(by_file.values())

        def references(s):
            return [int(n) for n in re.findall(r"[#＃]\s*(\d+)", s)]

        def numbers(s):
            return set(re.findall(r"第\s*(\d+(?:\.\d+)*)\s*[章节]", s))

        line = user_request(text)
        explicit = references(line)
        candidates = set()
        for ref in explicit:
            found = {d["id"] for d in docs if ref in (d["file"], d["id"])}
            if len(found) != 1:
                raise ValueError("该编号无法唯一匹配本群讨论文档，请在原稿中选「修订原稿」")
            candidates.update(found)
        if not explicit:
            candidates.update(by_file[f] for f in files if f in by_file)
        specified = numbers(line)
        source = None
        borrowed: set[str] = set()
        history = self.db.execute(
            """SELECT m.id,m.kind,m.related,m.author,m.body,s.detail FROM messages m
            LEFT JOIN discussion_steps s ON s.message=m.id WHERE m.room=? AND m.id<=?
            ORDER BY m.id DESC LIMIT 12""",
            (rid, reply or 2**63 - 1),
        ).fetchall()
        for i, row in enumerate(history):
            if row["kind"] == "discussion":
                if not candidates and i == 0:
                    candidates.add(row["id"])
                break
            if row["kind"] == "revision":
                if not candidates and i == 0:
                    candidates.add(row["related"])
                break
            if row["author"] not in LABELS or row["author"] in ("system", "user"):
                if row["author"] == "user":
                    break
                continue
            if i == 0:
                source = dict(row)
            preface = row["body"].split("```", 1)[0]
            refs = {by_file[n] for n in references(preface) if n in by_file}
            if row["detail"]:
                linked = json.loads(row["detail"]).get("document")
                if linked in ids:
                    refs.add(linked)
            if candidates and refs and candidates.isdisjoint(refs):
                if i == 0 and markdown_document(row["body"]):
                    raise ValueError("回填稿引用的文档与指定的原稿不一致，请核对")
                break
            if not candidates and refs:
                candidates.update(refs)
            if refs and not specified and not borrowed:
                borrowed = numbers(preface)
            if candidates and (specified or borrowed):
                break
        if not candidates and len(ids) == 1:
            candidates = ids
        if len(candidates) != 1:
            raise ValueError("请指定要回填的本群文档，例如「回填文档库 #19 第 2 节」")
        doc = self.current(rid, candidates.pop())
        patch = chapter_text(source["body"]) if source else None
        if patch:
            headers = sections(patch)
            if headers and headers[0].start == 0 and headers[0].level > 1:
                if not specified:
                    specified = {headers[0].key}
            else:
                source = None
        else:
            source = None
        if not specified:
            specified = borrowed
        if len(specified) != 1:
            raise ValueError("请指定一个要回填的章节，或从原稿中选择章节")
        key = specified.pop()
        find_section(doc["body"], key)
        return doc, key, source
