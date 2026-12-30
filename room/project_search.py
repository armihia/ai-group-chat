"""项目内按段检索。文件和原生会话的检索数据仅在本机内存保留。"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from .cli import Json
from .materials import COMMON, terms
from .project_sources import Record

OVERVIEW = re.compile(
    r"总体架构|项目概述|产品定位|项目介绍|概览|^readme\.|架构设计|overview|architecture|入门|总体设计", re.I
)
PROGRESS = re.compile(r"修复记录|进展|版本|验收|交接|阶段|变更|changelog|progress|release", re.I)
CONSTRAINT = re.compile(
    r"不要|必须|我要求|明确要求|始终|绝不|禁止|只允许|不接受|不允许|我的目标|我们决定|定稿|背景原则|严禁"
)
FAILURE = re.compile(r"曾经|失败|教训|复发|误判|回退|问题在于|根因|不应该|缺陷|卡住|没解决|仍然没有|遗留问题")
DECISION = re.compile(
    r"我决定|我选择|就按|就用|采用方案|同意采用|最终决定|结论是|已确定|已确认|决定采用|定稿"
)
SKIP_WORDS = {
    "项目",
    "工作",
    "大家",
    "一下",
    "以前",
    "哪些",
    "之前",
    "之后",
    "结果",
    "问题",
    "这个",
    "他人",
}
KINDS = {"doc": "项目文档", "code": "源码", "user": "历史用户发言", "answer": "历史成员答复"}


def point(record: Record, start: int, via: str, size: int = 550) -> Json:
    text = record.body
    start = max(0, min(start, len(text) - 1))
    end = min(start + size, len(text))
    if end < len(text):
        stop = max(text.rfind(m, start, end) for m in "。！？\n")
        if stop > start + size * 0.62:
            end = stop + 1
    line = 1 + text.count("\n", 0, start)
    until = line + text.count("\n", start, end - 1)
    location = (
        f"第 {line}–{until} 行"
        if not record.origin
        else f"{datetime.fromtimestamp(record.updated):%Y-%m-%d} · {KINDS[record.kind]} {record.position[:10]}"
    )
    return {
        "key": record.key,
        "name": record.name,
        "kind": record.kind,
        "updated": record.updated,
        "location": location,
        "via": via,
        "start": start,
        "end": end,
        "text": text[start:end],
    }


def outline(record: Record) -> str:
    if record.kind in ("user", "answer"):
        return record.body[:200]
    heading = re.findall(r"(?m)^#{1,3}\s+(.{3,72})$|^(?:class|def|function)\s+(\w+)", record.body[:10000])
    titles = " ".join(a or b for a, b in heading[:6])
    return f"{record.name} {titles[:95]} {record.body[:100]}"


def words(text: str) -> set[str]:
    return terms(text) - COMMON - SKIP_WORDS


class Corpus:
    def __init__(self, records: list[Record]):
        self.sources = {r.key: r for r in records}
        self.vectors: dict[str, bytes] = {}
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute(
            "CREATE VIRTUAL TABLE passages USING fts5(name,body,source UNINDEXED,offset UNINDEXED)"
        )

        def parts():
            for r in self.sources.values():
                title = " ".join(words(r.name)) if not r.origin else ""
                for a in range(0, len(r.body), 680):
                    yield title, " ".join(words(r.body[a : a + 800])), r.key, a

        with self.db:
            self.db.executemany("INSERT INTO passages VALUES(?,?,?,?)", parts())
        self.fixed = self.background()

    def background(self) -> list[Json]:
        docs = sorted(
            (r for r in self.sources.values() if r.kind == "doc"),
            key=lambda r: (r.name.count("/"), -r.updated),
        )
        items = []
        if docs:
            overview = next((r for r in docs if OVERVIEW.search(r.name)), docs[0])
            items.append(point(overview, 0, "项目概况", 420))
            recent = sorted(
                (r for r in docs if r != overview and PROGRESS.search(r.name)), key=lambda r: -r.updated
            )
            if recent:
                items.append(point(recent[0], 0, "近期进度", 370))
        history = sorted(
            (r for r in self.sources.values() if r.origin),
            key=lambda r: (-r.updated, -int(r.position) if r.position.isdecimal() else 0),
        )
        for label, pattern in (("曾提要求", CONSTRAINT), ("决策线索", DECISION), ("问题与教训", FAILURE)):
            pool = [r for r in history if r.kind == "user" or label != "曾提要求"]
            if not history and label == "曾提要求":
                pool = [r for r in docs if re.search(r"约束|原则|规范|AGENTS\.md", r.name, re.I)]
                label = "项目约束"
            for r in pool:
                hit = pattern.search(r.body)
                if hit and not any(v["key"] == r.key for v in items):
                    items.append(point(r, max(0, hit.start() - 85), label, 280))
                    break
        return items

    def lookup(self, query: str, vector: bytes = b"", limit: int = 12) -> list[Json]:
        scores: dict[str, float] = {}
        offsets: dict[str, int] = {}
        routes = {}
        tokens = sorted(words(query[:1000]))[:160]
        if tokens:
            expr = " OR ".join('"' + s + '"' for s in tokens)
            rows = self.db.execute(
                """SELECT source,offset,bm25(passages,2.5,1.0) AS score
                       FROM passages WHERE passages MATCH ? ORDER BY score LIMIT 120""",
                (expr,),
            ).fetchall()
            best = max((-score for _, _, score in rows), default=0)
            for key, start, score in rows:
                if key in scores:
                    continue
                scores[key] = -score / max(best, 1e-9)
                offsets[key] = start
                routes[key] = "关键词"
        if vector and self.vectors:
            import numpy as np

            needle = np.frombuffer(vector, dtype="<f4").reshape(-1, 384)
            for key, blob in tuple(self.vectors.items()):
                matrix = np.frombuffer(blob, dtype="<f4").reshape(-1, 384)
                similarity = float(np.einsum("ij,kj->ik", matrix, needle).max())
                if similarity < 0.38:
                    continue
                routes[key] = "语义与关键词" if key in scores else "多语语义"
                scores[key] = scores.get(key, 0) * 0.75 + similarity * 0.9
        folded = query.casefold().strip()
        literal = re.search(r'[“「"]([^”」"\n]{2,64})[”」"]', folded)
        phrase = literal[1] if literal else folded if 3 <= len(folded) <= 64 else ""
        for r in self.sources.values():
            if not r.origin and r.name.split("/")[-1].casefold() in folded:
                scores[r.key] = 5
                routes[r.key] = "点名文件"
            elif phrase:
                body = r.body if phrase.upper() == phrase.lower() else r.body.casefold()
                best_start = offsets.get(r.key, 0)
                at = body.find(phrase, best_start, best_start + 800)
                if at < 0:
                    at = body.find(phrase)
                if at < 0:
                    continue
                scores[r.key] = 2 + scores.get(r.key, 0)
                offsets[r.key] = max(0, at - 190)
                routes[r.key] = "原文匹配"
        result = []
        for key in sorted(scores, key=lambda k: -scores[k]):
            r = self.sources[key]
            pos = offsets.get(key, 0)
            section = r.body[pos : pos + 800].casefold()
            locations = [(section.find(term), term) for term in tokens if term in section]
            if scores[key] < 0.14 and len(locations) < 2:
                continue
            if locations and routes[key] != "原文匹配":
                # 取命中最集中的位置，避免长段落的后半部被截掉。
                center = max(
                    (offset for offset, _ in locations),
                    key=lambda c: sum(abs(c - o) < 175 for o, _ in locations),
                )
                pos += max(0, center - 220)
            result.append(point(r, pos, routes[key], 660))
            if len(result) >= limit:
                break
        return result
