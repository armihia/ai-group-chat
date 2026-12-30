"""将一次 Codex 开工里的业务提问和原请求绑定。不会代答或授予额外权限。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
import re
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from .credentials import redact

if TYPE_CHECKING:
    from .dialogue import Job

Json = dict[str, Any]
Reply = Callable[[list[str]], Awaitable[None]]

QUESTION_HINT = """
【AI群开工提问】
只有需要用户决定产品取舍、范围或提供缺少的信息时才提问。给出具体问题和可选方案，说明区别，不代替用户选择。
不得索取密钥、密码、验证码或请求放宽执行权限。问题和答案会在本讨论室公开。"""
QUEUE_HINT = """
你由AI群投递到原客户端。请不要通过桌面端提问工具收集选择。需要用户作答时先暂停工作，用最后一条答复说明原因，末尾单独附上下列 heyi_question 块，等待原任务收到用户选择再继续。它只表示提问，不是工作回报。没有问题就正常提交工作回报。
```heyi_question
{"questions":[{"title":"这里写具体问题","options":["方案一及其取舍","方案二及其取舍"]}]}
```"""
BLOCK = re.compile(r"(?:^|\n)```heyi_question[ \t]*\r?\n(.*?)\r?\n```\s*$", re.S | re.I)


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    option: int = Field(default=0, ge=0, strict=True)
    text: str = Field(default="", max_length=4000)


class Answers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[Answer] = Field(min_length=1, max_length=20)


class ApprovalAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow: bool = Field(strict=True)
    auto_review: bool = Field(default=False, strict=True)


def normalize(questions: Any, *, native: bool = False) -> list[Json]:
    if not isinstance(questions, list) or not 1 <= len(questions) <= 20:
        raise ValueError("没有可回答的问题")
    rows = []
    ids = set()
    for index, item in enumerate(questions):
        if not isinstance(item, dict) or item.get("isSecret"):
            raise ValueError("AI群不接收保密输入")
        ident = item.get("id") if native else str(index)
        title = item.get("question") or item.get("title")
        if (
            not isinstance(ident, str)
            or not ident
            or ident in ids
            or not isinstance(title, str)
            or not title.strip()
        ):
            raise ValueError("问题缺少唯一编号或题目")
        ids.add(ident)
        options = []
        choices = item.get("options") or []
        if not isinstance(choices, list):
            raise ValueError("选项应为列表")
        for value in choices:
            value = {"label": value} if isinstance(value, str) else value
            if (
                not isinstance(value, dict)
                or not isinstance(value.get("label"), str)
                or not value["label"].strip()
            ):
                raise ValueError("选项格式不完整")
            options.append({"label": value["label"], "description": str(value.get("description") or "")})
        rows.append(
            {
                "id": ident,
                "header": str(item.get("header") or ""),
                "question": title.strip(),
                "other": not options or bool(item.get("isOther", not native)),
                "options": options,
            }
        )
    return rows


def final_question(text: str) -> tuple[str, list[Json]] | None:
    match = BLOCK.search(text)
    if not match:
        return None
    try:
        data = json.loads(match[1])
        return text[: match.start()].strip(), normalize(
            data.get("questions") if isinstance(data, dict) else None
        )
    except (ValueError, TypeError):
        raise RuntimeError("原任务提交了无法识别的开工提问，请在原任务核对") from None


def answer_text(rows: list[Json], values: list[str]) -> str:
    pairs = "\n".join(
        f"{i}. {row['question']}\n用户回答：{value}" for i, (row, value) in enumerate(zip(rows, values), 1)
    )
    return (
        "【AI群用户对本次开工的回答】\n"
        + pairs
        + "\n请结合回答继续原任务，保留原交付目录和操作边界。回答不扩展工具权限，不重复已完成的工作。"
    )


@dataclass
class Pending:
    mid: int
    rows: list[Json]
    send: Reply
    approval: Json | None = None
    sending: bool = False


class WorkQuestions:
    def __init__(self, job: Job):
        self.job = job
        self.live: dict[str, Pending] = {}
        self.seen: set[str] = set()

    def open(
        self,
        key: str,
        rows: list[Json],
        send: Reply,
        *,
        lead: str = "",
        queued: bool = False,
        approval: Json | None = None,
    ) -> None:
        job = self.job
        if key in self.seen:
            return
        if (
            not job.mid
            or job.halt
            or (job.auto and not approval)
            or job.hub.executions.get(job.rid) is not job
        ):
            raise ValueError("本次执行已停止或不接受人工提问")
        self.seen.add(key)
        question = approval["title"] if approval else rows[0]["question"]
        title = f"开工 #{job.mid} · {question[:100]}"
        body = question if approval else "\n".join(row["question"] for row in rows)
        mid = job.hub.add(
            job.rid,
            job.executor,
            body,
            "decision",
            state="pending",
            title=title,
            related=job.mid,
            decision={
                "workTask": job.mid,
                **({"approval": True} if approval else {}),
                "question": question,
                "questions": rows,
                "options": [],
                "lead": lead[:1600],
                "queued": queued,
                "recommended": 0,
                "reason": "",
            },
        )
        self.live[key] = Pending(mid, rows, send, approval)
        status = "等待你审批" if approval else "等待你回答开工提问"
        job.hub.work.event(job.mid, f"{status} #{mid} · {question[:140]}")
        job.hub.changed(True)

    def close(self, key: str) -> None:
        entry = self.live.pop(key, None)
        if entry:
            self.job.store.state(entry.mid, "expired")
            self.job.hub.changed(True)

    def close_all(self) -> None:
        for key in list(self.live):
            self.close(key)

    async def wait(
        self,
        key: str,
        rows: list[Json],
        lead: str,
        *,
        queued: bool = False,
        check: Callable[[], Awaitable[None]] | None = None,
    ) -> str:
        if key in self.seen:
            raise ValueError("本次开工提问已处理")
        response: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        async def accept(values: list[str]) -> None:
            if response.done():
                raise ValueError("本次提问已结束")
            if check:
                try:
                    await check()
                except (RuntimeError, OSError, TimeoutError) as exc:
                    if not response.done():
                        response.set_exception(exc)
                    raise
                if response.done():
                    raise ValueError("本次提问已结束")
            response.set_result(answer_text(rows, values))

        self.open(key, rows, accept, lead=lead, queued=queued)
        try:
            while check and not response.done():
                await asyncio.wait([response], timeout=8)
                if not response.done():
                    await check()
            return await response
        finally:
            if not response.done():
                response.cancel()
            self.close(key)

    async def submit(self, mid: int, form: Answers | ApprovalAnswer) -> None:
        job = self.job
        key = next((k for k, v in self.live.items() if v.mid == mid), None)
        if not key or job.halt or job.hub.executions.get(job.rid) is not job:
            raise ValueError("本次开工提问已经处理或失效")
        entry = self.live[key]
        if entry.approval or isinstance(form, ApprovalAnswer):
            if not entry.approval or not isinstance(form, ApprovalAnswer) or entry.sending:
                raise ValueError("请使用对应的权限审批卡片")
            if form.auto_review and not form.allow:
                raise ValueError("拒绝本次申请不会启用自动审批")
            entry.sending = True
            try:
                if form.auto_review:
                    await job.set_auto_review(True)
                    if (
                        self.live.get(key) is not entry
                        or job.halt
                        or job.hub.executions.get(job.rid) is not job
                    ):
                        raise ValueError("原审批请求已失效")
                await entry.send(["allow" if form.allow else "deny"])
            except (RuntimeError, OSError, TimeoutError) as exc:
                self.close(key)
                raise ValueError("本次审批已失效，请核对开工状态") from exc
            finally:
                entry.sending = False
            self.live.pop(key, None)
            status = "已允许" if form.allow else "已拒绝"
            job.store.state(mid, "approved" if form.allow else "denied")
            job.hub.work.event(job.mid, f"{status} · {entry.approval['title']} #{mid}")
            if job.auto and not form.allow:
                job.hub.automation.pause_access(
                    job.rid, job.auto, f"已拒绝开工 #{job.mid} 的权限申请，不再自动派发。"
                )
            job.hub.changed(True)
            return
        if entry.sending or len(form.answers) != len(entry.rows):
            raise ValueError("请逐项回答，不要重复提交")
        values = []
        for item, a in zip(entry.rows, form.answers):
            if a.option > len(item["options"]) or (not a.option and (not item["other"] or not a.text)):
                raise ValueError("请为每个问题选择一项或填写回答")
            if a.option and a.text:
                raise ValueError("请在选项和自填回答中二选一")
            values.append(item["options"][a.option - 1]["label"] if a.option else a.text)
        if any(redact(value) != value for value in values):
            raise ValueError("回答疑似包含凭证，请去掉密钥或密码后再提交")
        entry.sending = True
        try:
            await entry.send(values)
        except (RuntimeError, OSError, TimeoutError) as exc:
            self.close(key)
            raise ValueError("无法确认原任务已接收，请先核对原会话，避免重复回答") from exc
        finally:
            entry.sending = False
        if self.live.pop(key, None) is None:
            raise ValueError("本次开工提问已结束，请核对原任务")
        text = f"给开工 #{job.mid} 的回答\n" + "\n".join(f"{i}. {value}" for i, value in enumerate(values, 1))
        job.hub.add(job.rid, "user", text, "work_answer", related=mid, state="decided")
        job.hub.work.event(job.mid, f"已回答开工提问 #{mid}")
        job.hub.changed(True)
