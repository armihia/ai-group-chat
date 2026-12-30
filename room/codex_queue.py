"""AI群不能取得写入权时，经用户确认交给已打开该任务的 Codex 客户端。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING
import uuid
from .work_questions import QUESTION_HINT, QUEUE_HINT, final_question, normalize, answer_text

if TYPE_CHECKING:
    from .cli import Codex, Json

OWNER_WAITING = "开工文档已排队，等待原 Codex 客户端领取"
OWNER_WITHDRAWN = "已从原任务队列撤回本次开工文档"


class TurnFailed(RuntimeError):
    """原客户端已经明确结束了本次执行。"""


class OwnerQueue:
    def __init__(self, cli: Codex):
        self.cli = cli
        self.thread = cli.resume_id
        self.client_id = str(uuid.uuid4())
        self.queued_id = ""
        self.turn = ""
        self.claimed = False
        self.followup = ""
        self.next_question: tuple[str, list[Json]] | None = None

    def status(self, stage: str, message: str) -> None:
        self.cli.relay = stage
        self.cli.notify("relay", stage)
        self.cli.notify("step", message)

    async def pending(self) -> list[Json]:
        result = await self.cli.call("thread/queue/list", {"threadId": self.thread, "limit": 100})
        return result["data"]

    def ours(self, item: Json) -> bool:
        return item.get("clientUserMessageId") == self.client_id and (
            not self.queued_id or item.get("id") == self.queued_id
        )

    async def withdraw(self) -> bool:
        # 不按队列下标撤回。只处理两次核对都属于本次交付的条目。
        if self.claimed:
            return False
        try:
            async with asyncio.timeout(8):
                row = next((v for v in await self.pending() if self.ours(v)), None)
                if not row:
                    return False
                result = await self.cli.call(
                    "thread/queue/delete", {"threadId": self.thread, "queuedSubmissionId": row["id"]}
                )
                if result.get("deleted") is not True:
                    return False
        except (KeyError, TimeoutError, RuntimeError, OSError):
            return False
        self.status("withdrawn", OWNER_WITHDRAWN)
        return True

    async def result(self) -> str | None:
        page = await self.cli.call(
            "thread/turns/list",
            {
                "threadId": self.thread,
                "sortDirection": "desc",
                "limit": 8,
                "itemsView": "summary",
                "deferImages": True,
            },
        )
        for turn in page["data"]:
            if self.turn and turn["id"] != self.turn:
                continue
            items = turn.get("items", [])
            if not any(i.get("type") == "userMessage" and i.get("clientId") == self.client_id for i in items):
                continue
            if not self.turn:
                self.turn = turn["id"]
                self.status(
                    "claimed", "原 Codex 客户端已接手，沿用原会话权限，请在原窗口审批。正在等待工作回报"
                )
            if self.cli.questions:
                self.read_questions(items, turn.get("status") == "completed")
            # 另一进程读取未落盘完的轮次时，可能暂时显示 interrupted 且没有结束时间。
            if turn.get("status") == "failed" or (
                turn.get("status") == "interrupted" and turn.get("completedAt") is not None
            ):
                raise TurnFailed("原 Codex 任务中的本次执行已失败或中断，请在原会话核对")
            if turn.get("status") != "completed":
                return None
            answer = "\n\n".join(
                i["text"]
                for i in items
                if i.get("type") == "agentMessage"
                and i.get("phase") in ("final_answer", None)
                and i.get("text")
            ).strip()
            if not answer and not self.next_question:
                raise TurnFailed("原会话已结束本轮，但没有可回传的最终答复")
            return answer
        return None

    def read_questions(self, items: list[Json], done: bool) -> None:
        questions = self.cli.questions
        if not questions:
            return
        for i, item in enumerate(items):
            if item.get("type") != "agentMessage" or not item.get("questions"):
                continue
            key = f"owner:{self.turn}:{item.get('id', i)}"
            if any(m.get("type") == "userMessage" for m in items[i + 1 :]):
                questions.close(key)
                continue
            if item.get("phase") == "final_answer":
                self.next_question = (item.get("text", ""), normalize(item["questions"]))
            elif done:
                questions.close(key)
            elif key not in questions.seen:
                rows = normalize(item["questions"])

                async def respond(values: list[str], source: list[Json] = rows) -> None:
                    await self.check_original_turn()
                    self.followup += "\n" + answer_text(source, values)

                questions.open(key, rows, respond, lead=item.get("text", ""), queued=True)

    async def check_original_turn(self) -> None:
        recent = await self.cli.call(
            "thread/turns/list",
            {
                "threadId": self.thread,
                "sortDirection": "desc",
                "limit": 1,
                "itemsView": "summary",
                "deferImages": True,
            },
        )
        turn: Json = next(iter(recent["data"]), {})
        if turn.get("id") != self.turn:
            raise RuntimeError("原会话已有新一轮，未把这次回答投到其他轮次，请核对原会话")
        users = [i.get("clientId") for i in turn.get("items", []) if i.get("type") == "userMessage"]
        if not users or users[-1] != self.client_id:
            raise RuntimeError("原任务已有其他输入，已取消本次提问，避免重复回答")

    async def deliver(self, cwd: Path, prompt: str) -> str:
        current = self
        if self.cli.questions:
            prompt += QUESTION_HINT + QUEUE_HINT
        while True:
            result = await current.deliver_turn(cwd, prompt)
            questions = self.cli.questions
            if not questions:
                return result
            request = current.next_question or final_question(result)
            if current.followup:
                reply = current.followup
            elif request:
                lead, rows = request
                reply = await questions.wait(
                    "owner-final:" + current.turn, rows, lead, queued=True, check=current.check_original_turn
                )
            else:
                return result
            questions.close_all()
            await current.check_original_turn()
            current = OwnerQueue(self.cli)
            prompt = reply + QUEUE_HINT

    async def deliver_turn(self, cwd: Path, prompt: str) -> str:
        cli = self.cli
        if not (cli.write and cli.allow_owner_queue and self.thread):
            raise RuntimeError("未确认使用原客户端队列，未发出文档")
        check = await cli.call("thread/read", {"threadId": self.thread, "includeTurns": False})
        cli.check_thread(check["thread"], cwd)
        if await self.pending():
            raise RuntimeError("原任务已有排队消息，请先处理已有队列。未发出本次文档")
        payload = {
            "threadId": self.thread,
            "clientUserMessageId": self.client_id,
            "input": await cli.turn_input(cwd, prompt),
        }
        self.status("submitting", "检测到原客户端持有写入权，正在投递到指定任务队列")
        cli.notify("relay_id", self.client_id)
        cli.ready.set()
        try:
            result = await cli.call("thread/queue/add", payload)
            entry = result["queuedSubmission"]
            if not self.ours(entry) or not entry.get("id"):
                raise RuntimeError("无法核对排队回执，请检查原会话，避免重复提交")
            self.queued_id = entry["id"]
            if not cli.thread:
                cli.thread = self.thread
                cli.notify("session", self.thread)
            self.status("waiting", OWNER_WAITING)
            clock = asyncio.get_running_loop()
            deadline = clock.time() + 120
            while True:
                if not self.claimed:
                    if any(self.ours(q) for q in await self.pending()):
                        if clock.time() >= deadline:
                            if await self.withdraw():
                                raise RuntimeError(
                                    "原客户端两分钟内没有领取，已撤回排队文档。请检查原任务后再试"
                                )
                            raise RuntimeError("无法确认是否已被原客户端领取，请在 Codex 核对，不要重复交付")
                        await asyncio.sleep(1)
                        continue
                    self.claimed = True
                    deadline = clock.time() + 45
                    self.status("claimed", "文档已离开队列，正在核对原任务的接收记录")
                answer = await self.result()
                if self.followup:
                    return ""
                if answer is not None:
                    cli.notify("text", answer)
                    return answer
                if not self.turn and clock.time() >= deadline:
                    raise RuntimeError("未核对到这次排队文档对应的轮次，请查看原会话，AI群不会自动重发")
                await asyncio.sleep(2 if self.turn else 1)
        except asyncio.CancelledError:
            if not await self.withdraw():
                self.status("unknown", "AI群已停止跟踪，原客户端可能仍在执行。请在原 Codex 任务中核对")
            raise
        except TurnFailed:
            cli.notify("relay_id", "")
            raise
        except Exception as exc:
            if cli.relay == "withdrawn":
                raise
            if not self.claimed and await self.withdraw():
                raise RuntimeError("排队连接异常，已撤回本次文档") from exc
            self.status("unknown", "无法确认原客户端的执行结果，请查看原会话，AI群不会自动重发")
            raise RuntimeError("无法确认本次排队或执行结果，请在原 Codex 会话中核对，避免重复交付。") from exc
