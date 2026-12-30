"""按实际发起的模型调用记录计量数据，不保存提示词、命令或回答正文。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from typing import Any

from .project_paths import same_directory

Json = dict[str, Any]
WINDOWS = ("5h", "weekly")


def _count(data: Json, *names: str) -> int | None:
    if not isinstance(data, dict):
        return None
    for key in names:
        value = data.get(key)
        if type(value) is int and value >= 0:
            return value
    return None


@dataclass
class Tokens:
    totals: Json = field(default_factory=dict)
    last_total: int | None = None

    def codex(self, last: Json, total: Json, window: int | None = None) -> None:
        seq = _count(total, "totalTokens", "total_tokens")
        if seq is not None and seq == self.last_total:
            return
        incoming = _count(last, "inputTokens", "input_tokens")
        outgoing = _count(last, "outputTokens", "output_tokens")
        if incoming is None or outgoing is None or not incoming + outgoing:
            return
        self.last_total = seq
        cached = _count(last, "cachedInputTokens", "cached_input_tokens")
        if "input" in self.totals and ("cached" in self.totals) != (cached is not None):
            self.totals["cacheIncomplete"] = True
        for k, n in (
            ("input", incoming),
            ("cached", cached),
            ("output", outgoing),
            ("reasoning", _count(last, "reasoningOutputTokens", "reasoning_output_tokens")),
        ):
            if n is not None:
                self.totals[k] = self.totals.get(k, 0) + n
        self.totals.update(lastInput=incoming, requests=self.totals.get("requests", 0) + 1)
        self.totals.setdefault("firstInput", incoming)
        if type(window) is int and window > 0:
            self.totals["window"] = window

    def result(self, data: Json, *, claude: bool = False) -> None:
        """只使用客户端明确提供的计数。Claude 将缓存读写单列。"""
        if not isinstance(data, dict):
            return
        incoming = _count(data, "input_tokens", "inputTokens", "promptTokenCount", "prompt_tokens")
        cached = _count(
            data,
            "cache_read_input_tokens",
            "cached_input_tokens",
            "cachedInputTokens",
            "cachedContentTokenCount",
        )
        outgoing = _count(data, "output_tokens", "outputTokens", "candidatesTokenCount", "completion_tokens")
        if incoming is not None:
            if "input" in self.totals and ("cached" in self.totals) != (cached is not None):
                self.totals["cacheIncomplete"] = True
            if claude or "cache_read_input_tokens" in data:
                incoming += (cached or 0) + (_count(data, "cache_creation_input_tokens") or 0)
            self.totals["input"] = self.totals.get("input", 0) + incoming
        if cached is not None:
            if incoming is None:
                self.totals["cacheIncomplete"] = True
            self.totals["cached"] = self.totals.get("cached", 0) + cached
        if outgoing is not None:
            self.totals["output"] = self.totals.get("output", 0) + outgoing


def balances(info: Json) -> Json:
    if info.get("stale"):
        return {}
    rows = info.get("limits") or []
    regular = [r for r in rows if str(r.get("group", "")).lower() == "codex"] or rows
    return {
        r["window"]: {"left": r["left"], "reset": r.get("reset"), "group": r.get("group", "")}
        for r in regular
        if r.get("window") in WINDOWS and isinstance(r.get("left"), (float, int))
    }


def change(before: Json, after: Json) -> Json:
    result = {}
    for key, a in before.items():
        b = after.get(key)
        if not b or a["group"] != b["group"]:
            continue
        x, y = a["reset"], b["reset"]
        if x != y and not (isinstance(x, (int, float)) and isinstance(y, (int, float)) and abs(x - y) < 5):
            continue
        if b["left"] <= a["left"]:
            result[key] = [a["left"], b["left"]]
    return result


def context_amounts(trace: Json) -> Json:
    """只统计有记录的正文分项。旧回执缺少固定记忆字数时，保留原来的合计。"""
    total = trace.get("memoryChars")
    fixed = trace.get("fixedChars")
    memory = {}
    if type(total) is int and type(fixed) is int and 0 <= fixed <= total:
        memory = {"fixedMemory": fixed, "topicMemory": total - fixed}
    elif type(total) is int:
        memory = {"memory": total}
    work = [trace.get("work") or {}, *(trace.get("otherWork") or [])]
    return {
        k: v
        for k, v in {
            "history": trace.get("historyChars"),
            "brief": trace.get("briefChars"),
            "work": sum(row.get("chars") or 0 for row in work) or None,
            "project": trace.get("projectChars"),
            **memory,
            "materials": trace.get("materialsChars"),
            "knowledge": trace.get("knowledgeChars"),
        }.items()
        if type(v) is int and v >= 0
    }


class UsageLog:
    def __init__(self, db) -> None:
        self.db = db
        self.pending: dict[str, list[tuple[int, Json]]] = {}
        db.execute("""CREATE TABLE IF NOT EXISTS usage_calls(
          id INTEGER PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms, started REAL NOT NULL,
          task INTEGER, detail TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS usage_room ON usage_calls(room,started)")

    def save(
        self, rid: str, started: float, task: int | None, detail: Json, before: Json, after: Json, wait: bool
    ) -> int:
        if after:
            detail["quota"] = change(before, after)
        with self.db:
            cur = self.db.execute(
                "INSERT INTO usage_calls(room,started,task,detail) VALUES(?,?,?,?)",
                (rid, started, task, json.dumps(detail, ensure_ascii=False)),
            )
        key = cur.lastrowid
        if wait and before:
            self.pending.setdefault(detail["channel"], []).append((key, before))
        return key

    def observed(self, rows: list[tuple[int, Json]], info: Json) -> None:
        end = balances(info)
        if rows and end:
            with self.db:
                self.db.executemany(
                    "UPDATE usage_calls SET detail=json_set(detail,'$.quota',json(?)) WHERE id=?",
                    [(json.dumps(change(before, end)), key) for key, before in rows],
                )

    def history(self, rid: str) -> list[Json]:
        records = {}
        for row in self.db.execute(
            "SELECT * FROM usage_calls WHERE room=? ORDER BY started DESC LIMIT 500", (rid,)
        ):
            records[row["id"]] = {
                **json.loads(row["detail"]),
                "id": row["id"],
                "started": row["started"],
                "task": row["task"],
            }
        old = []
        for r in self.db.execute(
            """SELECT m.id,m.author,m.kind,m.related,coalesce(t.created,m.created) AS created,
                      c.detail,d.model,d.effort
            FROM messages m LEFT JOIN reply_contexts c ON c.message=m.id
            LEFT JOIN messages t ON m.kind='report' AND t.room=m.room AND t.id=m.related AND t.kind='task'
            LEFT JOIN deliveries d ON d.task=t.id
            WHERE m.room=? AND (c.message IS NOT NULL OR t.id IS NOT NULL) ORDER BY m.id DESC LIMIT 500""",
            (rid,),
        ):
            detail = json.loads(r["detail"] or "{}")
            key = detail.get("usageId")
            trace = detail.get("layers") or {}
            breakdown = context_amounts(trace)
            if key:
                if key in records:
                    records[key]["message"] = r["id"]
                    records[key].update(breakdown)
                continue
            if not trace.get("inputChars") and r["kind"] != "report":
                continue
            model = detail.get("model") or {}
            old.append(
                {
                    "message": r["id"],
                    "task": r["related"] if r["kind"] == "report" else None,
                    "member": r["author"],
                    "started": r["created"],
                    "action": "execute" if r["kind"] == "report" else "chat",
                    "role": trace.get("role", ""),
                    "model": model.get("label") or model.get("id") or r["model"],
                    "effort": model.get("effort") or r["effort"],
                    "chars": trace.get("inputChars"),
                    **breakdown,
                    "legacy": True,
                }
            )
        return sorted([*records.values(), *old], key=lambda x: x["started"], reverse=True)[:500]

    def sources(self, rid: str) -> list[Json]:
        # 只定位本群交付过的会话，时间取本轮开工至对应回报，不使用整条线程的累计用量。
        return [
            dict(r)
            for r in self.db.execute(
                """SELECT t.id task,t.room,t.created started,r.created ended,
               s.session_id sid,p.path FROM messages t JOIN delivery_sessions s ON s.task=t.id
               JOIN messages r ON r.room=t.room AND r.related=t.id AND r.kind='report'
               JOIN projects p ON p.id=t.project
               WHERE t.kind='task' AND t.room=? AND s.source='codex' ORDER BY t.id DESC LIMIT 20""",
                (rid,),
            )
        ]

    async def task_tokens(self, rid: str, task: int) -> Json:
        row = self.db.execute(
            "SELECT detail FROM usage_calls WHERE room=? AND task=? ORDER BY id DESC LIMIT 1", (rid, task)
        ).fetchone()
        tokens = (json.loads(row[0]).get("tokens") if row else None) or {}
        if tokens.get("lastInput"):
            return tokens
        records = [s for s in self.sources(rid) if s["task"] == task]
        return (await asyncio.to_thread(local_usage, records)).get(task, {}).get("tokens", {})


def local_usage(rows: list[Json]) -> dict[int, Json]:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    results = {}
    for r in rows:
        sid = r["sid"]
        if not re.fullmatch(r"[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}", sid):
            continue
        try:
            when = datetime.fromtimestamp(int(sid.replace("-", "")[:12], 16) / 1000)
            folder = home / when.strftime("%Y/%m/%d")
            path = next(folder.glob(f"rollout-*-{sid}.jsonl"), None)
            if path and path.resolve().is_relative_to(home.resolve()) and not path.is_symlink():
                found = _archived(path, r["room"], r["task"], r["started"], r["ended"], r["path"])
                if found:
                    results[r["task"]] = found
        except (OSError, OverflowError, ValueError):
            continue
    return results


@lru_cache(maxsize=128)
def _archived(path: Path, rid: str, task: int, start: float, end: float, project: str) -> Json:
    marker = f"{rid}-{task}/开工文档.md"
    counts = Tokens()
    active = False
    valid = False
    first = None
    last = {}
    with path.open("rb") as f:
        # 长会话只看最近一段，找不到本单的原始交付标识就不估算。
        if f.seek(0, 2) > 48 * 1024 * 1024:
            f.seek(-48 * 1024 * 1024, 2)
            f.readline()
        else:
            f.seek(0)
        for line in f:
            if not any(
                k in line[:220] for k in (b'"type":"turn_context"', b'"role":"user"', b'"type":"token_count"')
            ):
                continue
            try:
                row = json.loads(line)
                ts = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            if ts < start:
                continue
            if ts > end:
                break
            p = row.get("payload")
            if row.get("type") == "turn_context":
                valid = (
                    isinstance(p, dict)
                    and isinstance(p.get("cwd"), str)
                    and bool(p["cwd"])
                    and same_directory(p["cwd"], Path(project))
                )
                continue
            if not isinstance(p, dict):
                continue
            if (
                valid
                and row.get("type") == "response_item"
                and p.get("role") == "user"
                and isinstance(p.get("content"), list)
            ):
                if any(
                    marker in v["text"].replace("\\", "/")
                    for v in p["content"]
                    if isinstance(v, dict) and isinstance(v.get("text"), str)
                ):
                    active = True
            elif valid and active and p.get("type") == "token_count":
                info = p.get("info") or {}
                if not isinstance(info, dict):
                    continue
                counts.codex(
                    info.get("last_token_usage") or {},
                    info.get("total_token_usage") or {},
                    info.get("model_context_window"),
                )
                limits = p.get("rate_limits") or {}
                if not isinstance(limits, dict):
                    continue
                for label in ("primary", "secondary"):
                    period = limits.get(label) or {}
                    if not isinstance(period, dict) or type(period.get("window_minutes")) is not int:
                        continue
                    window = {300: "5h", 10080: "weekly"}.get(period.get("window_minutes", 0))
                    if window and type(period.get("used_percent")) in (float, int):
                        last[window] = {
                            "left": 100 - period["used_percent"],
                            "reset": period.get("resets_at"),
                            "group": limits.get("limit_id"),
                        }
                if first is None and last:
                    first = last.copy()
    return (
        {"tokens": counts.totals, "quota": change(first or {}, last), "source": "local"}
        if counts.totals
        else {}
    )
