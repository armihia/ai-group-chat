"""讨论中插入一次通俗总结。保留原发言和轮次，只发布点击时已公开的部分。"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from . import decisions
from .cli import Json, clean_error
from .store import LABELS

if TYPE_CHECKING:
    from .dialogue import Job


def public_fragments(main: Json, peer: Json) -> str:
    blocks = []
    for current in (main, peer):
        name = current.get("name")
        if not name:
            continue
        parts = [current.get("summary", "").strip(), current.get("text", "").strip()]
        if any(parts):
            blocks.append(f"【{LABELS[name]} 尚未完成的公开片段】\n" + "\n".join(filter(None, parts)))
    return "\n\n".join(blocks)


class LiveSummary:
    def __init__(self, owner: Job, worker: Job, member: str, prompt: str, visible: Json):
        self.owner = owner
        self.worker = worker
        self.member = member
        self.main = visible["main"]
        self.peer = visible["peer"]
        self.done = asyncio.Event()
        self.cancelling = False
        worker.task = asyncio.create_task(self._run(prompt))
        # 即使创建后立即取消、协程还没有进入 try，也要释放原发言和旁听。
        worker.task.add_done_callback(self._release)

    def view(self) -> Json:
        return {
            **self.worker.main,
            "name": self.member,
            "step": "正在取消" if self.cancelling else "正在梳理要点",
            "cancelling": self.cancelling,
        }

    def cancel(self) -> None:
        if not self.cancelling and not self.worker.task.done():
            self.cancelling = True
            self.worker.task.cancel()
            self.owner.hub.changed()

    def _release(self, _: asyncio.Task[None]) -> None:
        if self.owner.live_summary is self:
            self.owner.live_summary = None
        self.done.set()
        self.owner.hub.changed(True)

    async def _run(self, prompt: str) -> None:
        hub = self.owner.hub
        rid = self.owner.rid
        try:
            result = await self.worker.invoke(self.member, "explain", snapshot=prompt)
            if self.cancelling or hub.discussions.get(rid) is not self.owner:
                return
            # 阶段小结不代替复核人的决定，也不把未完发言转成审批或开工任务。
            text, _ = decisions.extract_decision(result)
            if not text.strip():
                raise ValueError("总结模型没有返回正文")
            mid = hub.add(rid, self.member, text.strip(), "explanation", title="阶段总结")
            hub.memory.receipt(mid, self.worker.context_info)
        except Exception as exc:
            if not self.cancelling:
                hub.add(rid, "system", "本次总结未完成，已恢复讨论。" + clean_error(str(exc)), "note")
