"""自动旁听只取主讲者的公开片段。一个讨论轮次共用一份调用预算。"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from .cli import Json
from .participation import Unavailable
from .store import LABELS, Watch

if TYPE_CHECKING:
    from .dialogue import Job


class Observer:
    def __init__(self, job: Job):
        self.job = job
        self.config = job.cfg.watch
        self.task: asyncio.Task[None] | None = None
        self.checks = 0
        self.cursor = 0
        self.busy = ""
        self.spoke = ""
        self.error = ""
        self.last_check = time.monotonic()
        self.seen: dict[str, str] = {}
        self.speaker = ""

    def view(self) -> Json:
        return {"checks": self.checks, "busy": self.busy, "spoke": self.spoke, "error": self.error}

    def allowed(self) -> list[str]:
        if (
            self.job.action != "chat"
            or self.job.solo
            or self.job.halt
            or self.job.reviewer
            or (self.job.goal_cycle and self.job.goal_cycle.reviewing)
            or self.error
            or self.spoke
            or self.checks >= self.config.limit
            or not self.speaker
        ):
            return []
        return [
            n
            for n in dict.fromkeys(self.config.members)
            if n != self.speaker
            and n in self.job.members
            and not self.job.reason(n)
            and (
                not self.job.cycle
                or (
                    n in self.job.cycle.members
                    if self.job.cycle.rules.mode == "custom" or self.job.goal_cycle
                    else n != self.job.cycle.rules.reviewer.member
                )
            )
            and not (self.job.goal_cycle and n == self.job.goal_cycle.members[-1])
        ]

    async def stop(self) -> None:
        if self.task:
            task, self.task = self.task, None
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def configure(self, config: Watch) -> None:
        if self.config == config:
            return
        await self.stop()
        self.config = config
        self.error = ""
        self.last_check = time.monotonic()
        if self.job.active and not self.job.active.done() and self.allowed():
            self.task = asyncio.create_task(self.listen())
        self.job.hub.changed()

    def start(self, name: str) -> None:
        self.speaker = name
        self.spoke = ""
        self.seen.clear()
        self.last_check = time.monotonic()
        if self.allowed():
            self.task = asyncio.create_task(self.listen())

    async def listen(self) -> None:
        while self.allowed() and self.job.active and not self.job.active.done():
            await asyncio.sleep(self.config.interval)
            await self.job.wait_for_summary()
            if not self.job.active or self.job.active.done():
                return
            main = self.job.main
            content = "\n".join((main.get("summary", ""), main.get("text", ""))).strip()
            if content:
                await self.consider(content)

    async def consider(self, snapshot: str) -> None:
        if self.job.goal_cycle and self.job.goal_cycle.rules.quota_stops and await self.job.goal_blocker():
            return
        allowed = self.allowed()
        if not allowed or self.busy:
            return
        limited = snapshot[-6000:]
        for offset in range(len(allowed)):
            idx = (self.cursor + offset) % len(allowed)
            name = allowed[idx]
            if self.seen.get(name) != limited:
                self.cursor = idx + 1
                break
        else:
            return
        self.seen[name] = limited
        self.checks += 1
        self.last_check = time.monotonic()
        self.busy = name
        self.job.hub.changed()
        try:
            async with asyncio.timeout(60):
                decision = await self.job.invoke(name, "watch", limited, speaker=self.speaker)
            if self.job.halt or self.job.restart or self.job.reviewer:
                return
            marker = "[发言]"
            if decision.strip().startswith(marker):
                comment = decision.strip()[len(marker) :].strip()
                if comment:
                    self.spoke = name
                    mid = self.job.hub.add(self.job.rid, name, comment[:500], "review")
                    self.job.hub.memory.receipt(mid, self.job.side_context.pop("watch", {}))
        except Unavailable as exc:
            self.job.skipped(name, str(exc))
        except Exception:
            self.error = f"{LABELS[name]} 旁听失败，本轮已暂停自动旁听"
            self.job.hub.add(self.job.rid, "system", self.error, "note")
        finally:
            self.busy = ""
            self.job.hub.changed()

    async def finish(self, answer: str) -> None:
        if self.busy and self.task:
            self.job.waiting = "等待旁听判断"
            self.job.hub.changed()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.stop()
        # 有些 CLI 一次返回完整答复，经过一个间隔才允许查看这份答复。
        if self.allowed() and not self.seen and time.monotonic() - self.last_check >= self.config.interval:
            self.job.waiting = "等待旁听判断"
            self.task = asyncio.create_task(self.consider(answer))
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self.job.waiting = ""
