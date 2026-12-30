"""AI群与官方上下文预算器之间的本机标准输入输出接口。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

from .cli import Json


class VikingPlanner:
    def __init__(self, base: Path):
        self.runtime = base.resolve() / "openviking-runtime"
        self.proc: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        self.version = ""
        self.error = ""

    def start(self) -> None:
        if self.task and not self.task.done():
            return
        if self.proc and self.proc.returncode is None:
            return
        self.version = self.error = ""
        if not (self.runtime / "openviking").is_dir():
            self.error = "未安装"
            return
        self.task = asyncio.create_task(self._load())

    def state(self) -> Json:
        if self.proc and self.proc.returncode is not None and self.version:
            self.version, self.error = "", "进程已退出"
        return {"version": self.version, "error": self.error}

    async def _load(self) -> None:
        # 不继承聊天渠道的密钥、代理配置或云端身份。
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "COMSPEC",
                "TMP",
                "TEMP",
                "SYSTEMDRIVE",
                "USERPROFILE",
                "LOCALAPPDATA",
                "LANG",
            }
        }
        env.update(
            OTEL_SDK_DISABLED="true",
            LITELLM_LOCAL_MODEL_COST_MAP="True",
            HF_HUB_OFFLINE="1",
            DO_NOT_TRACK="1",
        )
        try:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-S",
                "-X",
                "utf8",
                "-u",
                str(Path(__file__).with_name("viking_worker.py")),
                str(self.runtime),
                env=env,
                cwd=self.runtime,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert self.proc.stdout
            greeting = await asyncio.wait_for(self.proc.stdout.readline(), 180)
            self.version = json.loads(greeting)["version"]
        except Exception as exc:
            self.error = f"启动失败（{type(exc).__name__}）"
            await self._stop()

    async def allocate(self, items: list[Json], budget: int) -> Json | None:
        if not self.version or self.error or not items:
            return None
        async with self.lock:
            if not self.proc or not self.proc.stdin or not self.proc.stdout:
                return None
            try:
                request = {
                    "budget": budget,
                    "sources": [
                        {k: v for k, v in x.items() if k in ("id", "score", "full", "abstract", "overview")}
                        for x in items
                    ],
                }
                async with asyncio.timeout(3):
                    self.proc.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode())
                    await self.proc.stdin.drain()
                    raw = await self.proc.stdout.readline()
                result = json.loads(raw)
                if not result["entries"] or not isinstance(result["stats"], dict):
                    raise ValueError("分配器未返回可用内容")
                for index, level in result["entries"]:
                    if level not in ("uri", "abstract", "overview", "full") or not 0 <= index < len(items):
                        raise ValueError("上下文层级不可用")
                return result
            except asyncio.CancelledError:
                # 打断后丢弃尚未读完的答复，避免下次请求拿到上轮的索引位置。
                await self._stop()
                self.start()
                raise
            except Exception as exc:
                self.error = f"分配失败（{type(exc).__name__}）"
                await self._stop()
                return None

    async def _stop(self) -> None:
        proc, self.proc = self.proc, None
        self.version = ""
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    async def close(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self._stop()
