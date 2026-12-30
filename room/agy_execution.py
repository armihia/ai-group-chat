"""在已核对的 Antigravity 原会话中执行。只处理本次工作产生的公开文本和工具状态。"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

from .cli import Agy, Json, clean_error, encode, process
from .project_history import acp_call
from .task_sessions import acp_args, agy_catalogue, load_agy, model_owner


async def configure(proc, sid: str, info: Json, model: str, effort: str) -> None:
    # 先核对本机可用选项。不同版本的模型名可能将思考强度附在末尾。
    options = info.get("configOptions", [])
    family = model.removesuffix("-" + effort) if effort else model
    for number, (name, value) in enumerate(
        (("model", family), ("thought_level", effort), ("mode", "accept-edits")), 20002
    ):
        if not value:
            continue
        option = next((item for item in options if item.get("id") == name), None)
        if not option:
            raise RuntimeError("当前任务不支持核对所选模型、思考强度或编辑模式")
        if option.get("currentValue") == value:
            continue
        if value not in [item.get("value") for item in option.get("options", [])]:
            raise RuntimeError("该任务不支持当前模型或思考强度，请重新选择")
        response = await acp_call(
            proc, number, "session/set_config_option", {"sessionId": sid, "configId": name, "value": value}
        )
        options = response.get("configOptions", [])
        if not any(o.get("id") == name and o.get("currentValue") == value for o in options):
            raise RuntimeError("未能确认原任务的执行设置，已停止交付")


class AgyExecutor(Agy):
    async def run(self, cwd: Path, prompt: str, model: str, effort: str) -> str:
        if not self.resume_id:
            return await super().run(cwd, prompt, model, effort)
        sid = self.resume_id
        if not self.write or self.resume_source not in ("agy", "agy_desktop"):
            raise RuntimeError("只允许在确认开工后接续已有任务")
        async with process("agy", acp_args(self.resume_source), cwd) as (proc, _):
            assert proc.stdin and proc.stdout
            self.notify("step", "正在核对 Antigravity 原任务")
            sessions = await agy_catalogue(proc, cwd, self.project_id)
            if not any(
                s["sessionId"] == sid and s.get("status") not in ("active", "running") for s in sessions
            ):
                raise RuntimeError("原任务已不可用或正在执行")
            info = await load_agy(proc, cwd, sid, 20001)
            if model_owner(info) != ("claude" if model.lower().startswith("claude-") else "agy"):
                raise RuntimeError("原任务的模型归属已变化")
            await configure(proc, sid, info, model, effort)
            self.notify("session", sid)
            self.notify("step", "正在原任务中执行")
            self.accepting = True
            try:
                number = 20005
                while True:
                    result = await self.prompt_turn(proc, sid, number, prompt)
                    if not self.updates:
                        return result
                    updates = self.updates[:]
                    prompt = "用户对同一份任务补充如下。只补充未完成部分，返回完整工作回报。\n" + "\n\n".join(
                        t for _, t in updates
                    )
                    number += 1
                    del self.updates[: len(updates)]
                    for mid, _ in updates:
                        self.notify("sent", str(mid))
                    self.notify("step", "正在原任务中处理补充")
            except asyncio.CancelledError:
                with contextlib.suppress(OSError, RuntimeError):
                    proc.stdin.write(
                        encode({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
                    )
                    await proc.stdin.drain()
                raise
            finally:
                self.accepting = False
                for mid, _ in self.updates:
                    self.notify("unsent", str(mid))
                self.updates.clear()

    async def prompt_turn(self, proc, sid: str, number: int, prompt: str) -> str:
        text = ""
        proc.stdin.write(
            encode(
                {
                    "jsonrpc": "2.0",
                    "id": number,
                    "method": "session/prompt",
                    "params": {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]},
                }
            )
        )
        await proc.stdin.drain()
        async for line in proc.stdout:
            if not line.startswith(b"{"):
                continue
            packet = json.loads(line)
            method = packet.get("method")
            params = packet.get("params") or {}
            if method and "id" in packet:
                # 不授予额外权限，也不向原生进程提供文件或终端代理。
                reply: Json = {"jsonrpc": "2.0", "id": packet["id"]}
                if method == "session/request_permission":
                    reply["result"] = {"outcome": {"outcome": "cancelled"}}
                    self.notify("step", "已拒绝额外权限请求")
                else:
                    reply["error"] = {"code": -32601, "message": "不支持该操作"}
                proc.stdin.write(encode(reply))
                await proc.stdin.drain()
            elif method == "session/update" and params.get("sessionId") == sid:
                event = params.get("update", {})
                content = event.get("content") or {}
                if event.get("sessionUpdate") == "agent_message_chunk" and content.get("type") == "text":
                    text += content.get("text", "")
                    self.notify("text", text)
                elif event.get("sessionUpdate") == "tool_call":
                    self.notify("step", "正在原任务中处理项目文件")
            elif not method and packet.get("id") == number:
                self.tokens.result((packet.get("result") or {}).get("usage") or {})
                if packet.get("error"):
                    raise RuntimeError(clean_error(packet["error"].get("message", "原任务执行失败")))
                if (packet.get("result") or {}).get("stopReason") != "end_turn" or not text.strip():
                    raise RuntimeError("原任务未完整返回工作回报，请核对原会话")
                return text.strip()
        raise RuntimeError("Antigravity 原任务连接中断")
