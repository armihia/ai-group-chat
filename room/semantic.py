"""可重建的本地向量索引。原文与生效状态只从当前讨论室取得。"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import importlib
import json
import os
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .cli import Json
from .library import SHARED
from .memory import message_source, sensitive

MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
PROJECT_BATCH = 4
DOCUMENT_BATCH = 6


@dataclass(frozen=True)
class Source:
    kind: str
    key: int
    revision: int
    title: str
    body: str


def model_folder() -> Path | None:
    explicit = os.getenv("HEYI_EMBED_MODEL")
    if explicit:
        path = Path(explicit)
        return path.resolve() if (path / "model.safetensors").is_file() else None
    root = Path(os.getenv("HF_HUB_CACHE", Path.home() / ".cache/huggingface/hub")) / (
        "models--sentence-transformers--" + MODEL
    )
    candidates = sorted(
        (root / "snapshots").glob("*/model.safetensors"), key=lambda f: f.stat().st_mtime, reverse=True
    )
    return candidates[0].parent if candidates else None


def interpreter() -> str:
    custom = os.getenv("HEYI_EMBED_PYTHON")
    if custom:
        return custom
    env = Path(sys.prefix) / "envs" / "AgentMemory" / "python.exe"
    return str(env) if env.is_file() else sys.executable


def sources(db: sqlite3.Connection, rid: str) -> list[Source]:
    result = []
    for key, title, body, rev in db.execute(
        f"""SELECT f.id,f.name,f.body, coalesce(
            (SELECT max(v.revision) FROM discussion_versions v JOIN library_links l ON l.message=v.document
             WHERE l.file=f.id),1) FROM library_files f WHERE f.room=? AND f.mime='text/plain'
            AND {SHARED} ORDER BY f.id""",
        (rid,),
    ):
        result.append(Source("file", key, rev, title, body))
    for key, detail in db.execute(
        """SELECT m.id,m.detail FROM room_memory m WHERE room=? AND status='active'
         AND NOT EXISTS (SELECT 1 FROM room_memory n WHERE n.previous=m.id)""",
        (rid,),
    ):
        m = json.loads(detail)
        result.append(Source("memory", key, 1, m["title"], m["body"]))
    for key, author, body in db.execute(
        """SELECT id,author,body FROM messages WHERE room=?
            AND kind IN ('text','reply','review','resolution') AND state NOT IN ('deferred','merge_failed','merge_request')
            AND author!='system' ORDER BY id DESC""",
        (rid,),
    ):
        revision, text = message_source(author, body)
        if text.strip() and not sensitive(body):
            result.append(Source("message", key, revision, "", text))
    return result


def rank(path: Path, model: str, rid: str, query: bytes) -> dict[tuple[str, int], Json]:
    import numpy as np

    needles = np.frombuffer(query, dtype="<f4").reshape(-1, 384)
    results: dict[tuple[str, int], Json] = {}
    if not len(needles):
        return results
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for kind, key, rev, spans, blob in db.execute(
            "SELECT kind,source,revision,spans,vectors FROM vectors WHERE room=? AND model=?", (rid, model)
        ):
            offsets = json.loads(spans)
            if not offsets or len(blob) != len(offsets) * 384 * 4:
                continue
            vectors = np.frombuffer(blob, dtype="<f4").reshape(-1, 384)
            scores = np.einsum("ij,kj->ik", vectors, needles).max(axis=1)
            ranked = sorted(range(len(offsets)), key=lambda i: -scores[i])
            top = ranked[0]
            passages: list[list[int]] = []
            for i in ranked:
                start, end = offsets[i]
                if start < 0 or any(start < b and end > a for a, b in passages):
                    continue
                passages.append([start, end])
                if len(passages) == 2:
                    break
            results[kind, key] = {"revision": rev, "score": float(scores[top]), "spans": passages}
    return results


class SemanticIndex:
    def __init__(self, base: Path):
        self.base = base.resolve()
        self.path = self.base / "semantic.sqlite3"
        self.model = model_folder()
        self.model_id = f"{MODEL}/{self.model.name}" if self.model else ""
        self.proc: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.background = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.pending: set[str] = set()
        self.counts: dict[str, tuple[int, int]] = {}
        self.error = ""
        self.closed = False
        self.ready = False
        self.recent: dict[str, tuple[str, bytes]] = {}

    def state(self, rid: str) -> Json:
        have, total = self.counts.get(rid, (0, 0))
        state = (
            "offline"
            if self.error or not self.model
            else "empty"
            if not total and rid in self.counts
            else "loading"
            if not self.ready
            else "building"
            if have < total
            else "ready"
        )
        return {
            "status": state,
            "model": MODEL,
            "indexed": have,
            "total": total,
            "error": self.error or ("" if self.model else "未找到本地多语模型，使用关键词检索"),
        }

    def schedule(self, rid: str, *, retry: bool = False) -> None:
        if retry:
            self.error = ""
            if not self.model:
                self.model = model_folder()
                if self.model:
                    self.model_id = f"{MODEL}/{self.model.name}"
        if self.closed or not self.model or self.error:
            return
        self.pending.add(rid)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._build())

    async def _start(self) -> None:
        if self.proc and self.proc.returncode is None and self.ready:
            return
        if not self.model:
            raise RuntimeError("缺少模型")
        env = {
            **os.environ,
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HUB_DISABLE_PROGRESS_BARS": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "OMP_NUM_THREADS": "3",
            "MKL_NUM_THREADS": "3",
            "OPENBLAS_NUM_THREADS": "1",
        }
        self.proc = await asyncio.create_subprocess_exec(
            interpreter(),
            "-I",
            "-B",
            "-X",
            "utf8",
            "-u",
            str(Path(__file__).with_name("embedding_worker.py")),
            str(self.model),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
            limit=32 * 1024 * 1024,
        )
        assert self.proc.stdout
        line = await asyncio.wait_for(self.proc.stdout.readline(), 150)
        if not line or not json.loads(line).get("ready"):
            raise RuntimeError("模型未加载")
        await asyncio.to_thread(importlib.import_module, "numpy")
        self.ready = True

    async def _request(self, payload: Json | list[str] | str, *, interactive: bool = False) -> Json:
        if interactive:
            # 让讨论优先于后台索引。正在编码超长资料时，本次先走关键词。
            try:
                await asyncio.wait_for(self.lock.acquire(), 0.6)
            except TimeoutError:
                return {"spans": [], "data": ""}
        else:
            await self.lock.acquire()
        try:
            await self._start()
            assert self.proc and self.proc.stdin and self.proc.stdout
            self.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
            await self.proc.stdin.drain()
            line = await asyncio.wait_for(self.proc.stdout.readline(), 8 if interactive else 180)
            return json.loads(line)
        except asyncio.CancelledError:
            # 终止未读完的管道，防止迟到的向量在下一次请求中被误用。
            await self._stop()
            if not self.closed and self.counts:
                self.schedule(next(iter(self.counts)))
            raise
        finally:
            self.lock.release()

    async def _encode(
        self, title: str, body: str, *, interactive: bool = False, passages: list[str] | None = None
    ) -> tuple[str, bytes]:
        if interactive:
            answer = await self._request([title, body], interactive=True)
            return json.dumps(answer["spans"]), base64.b64decode(answer["data"])
        # 后台批次在模型外排队。前台查询只需等正在编码的那一批，仍保留 0.6 秒回退。
        request = {"index": [title, body, passages], "batch": PROJECT_BATCH if passages else DOCUMENT_BATCH}
        async with self.background:
            offsets = []
            vectors = bytearray()
            answer = await self._request(request)
            while True:
                offsets.extend(answer["spans"])
                vectors.extend(base64.b64decode(answer["data"]))
                if not answer.get("more"):
                    return json.dumps(offsets), bytes(vectors)
                answer = await self._request("next")
                if answer.get("restart"):
                    # 前台查询被打断可能导致进程重启，重新计算本份资料，不拼接丢失的片段。
                    offsets.clear()
                    vectors.clear()
                    answer = await self._request(request)

    async def project_batch(self, passages: list[str]) -> list[bytes]:
        """共享本机编码进程，项目向量不写入群聊或其他成员的索引。"""
        if self.closed or self.error or not passages or not self.ready:
            return []
        width = 384 * 4
        _, raw = await self._encode("", "", passages=passages)
        if len(raw) != len(passages) * width:
            return []
        return [raw[i : i + width] for i in range(0, len(raw), width)]

    async def _document(self, item: Source) -> tuple[str, bytes]:
        if len(item.body) <= 160000:
            return await self._encode(item.title, item.body)
        offsets: list[list[int]] = []
        blob = bytearray()
        for start in range(0, len(item.body), 60000):
            parts, vectors = await self._encode(
                item.title if not start else "", item.body[start : start + 60200]
            )
            offsets.extend([a + start, b + start] if a >= 0 else [a, b] for a, b in json.loads(parts))
            blob.extend(vectors)
        return json.dumps(offsets), bytes(blob)

    def _plan(self, rid: str) -> tuple[list[Source], int]:
        origin = (self.base / "rooms.sqlite3").as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(origin, uri=True)) as db:
            items = sources(db, rid)
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS vectors(
                room TEXT NOT NULL, kind TEXT NOT NULL, source INTEGER NOT NULL,revision INTEGER NOT NULL,
                model TEXT NOT NULL,spans TEXT NOT NULL,vectors BLOB NOT NULL, PRIMARY KEY(room,kind,source))""")
            cached = {
                (k, i): rev
                for k, i, rev, m in db.execute(
                    "SELECT kind,source,revision,model FROM vectors WHERE room=?", (rid,)
                )
                if m == self.model_id
            }
            live = {(s.kind, s.key) for s in items}
            db.executemany(
                "DELETE FROM vectors WHERE room=? AND kind=? AND source=?",
                [(rid, k, i) for k, i in cached.keys() - live],
            )
        return [s for s in items if cached.get((s.kind, s.key)) != s.revision], len(items)

    async def _build(self) -> None:
        try:
            while self.pending and not self.closed:
                rid = self.pending.pop()
                missing, total = await asyncio.to_thread(self._plan, rid)
                have = total - len(missing)
                self.counts[rid] = (have, total)
                if not total:
                    continue
                async with self.lock:
                    await self._start()
                with contextlib.closing(sqlite3.connect(self.path)) as db:
                    for item in missing:
                        if self.closed:
                            return
                        spans, blob = await self._document(item)
                        with db:
                            db.execute(
                                "INSERT OR REPLACE INTO vectors VALUES(?,?,?,?,?,?,?)",
                                (rid, item.kind, item.key, item.revision, self.model_id, spans, blob),
                            )
                        have += 1
                        self.counts[rid] = (have, total)
                        await asyncio.sleep(0)
        except Exception as exc:
            self.error = f"本机多语索引暂不可用（{type(exc).__name__}），已切换关键词"
            await self._stop()

    async def query_vector(self, rid: str, query: str) -> bytes:
        if not self.ready or self.closed or self.error or not query.strip():
            return b""
        try:
            cached = self.recent.get(rid)
            if cached and cached[0] == query:
                vector = cached[1]
            else:
                _, vector = await self._encode("", query[:900], interactive=True)
                if not vector:
                    return b""
                self.recent[rid] = (query, vector)
            return vector
        except Exception as exc:
            self.error = f"本机语义查询暂不可用（{type(exc).__name__}），已切换关键词"
            await self._stop()
            return b""

    async def search(self, rid: str, query: str) -> dict[tuple[str, int], Json]:
        vector = await self.query_vector(rid, query)
        if not vector:
            return {}
        try:
            return await asyncio.to_thread(rank, self.path, self.model_id, rid, vector)
        except Exception as exc:
            self.error = f"本机语义查询暂不可用（{type(exc).__name__}），已切换关键词"
            return {}

    async def _stop(self) -> None:
        proc, self.proc = self.proc, None
        self.ready = False
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    async def close(self) -> None:
        self.closed = True
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self._stop()
