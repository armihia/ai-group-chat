"""Claude Code 的本机登录检查、模型目录与流式调用。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
import time

from .cli import Json, Notify, StreamCLI, clean_error, encode, process
from .store import MODEL_ID


def model_choices(items: list[Json]) -> list[Json]:
    models = []
    for item in items:
        name = item.get("value")
        if not name or not re.fullmatch(MODEL_ID, name) or name.startswith("-"):
            continue
        levels = [
            e
            for e in item.get("supportedEffortLevels") or []
            if e in ("low", "medium", "high", "xhigh", "max")
        ]
        models.append(
            {
                "id": name,
                "label": "Claude Code 默认" if name == "default" else item.get("displayName") or name,
                "efforts": levels,
                "default": "medium" if "medium" in levels else "",
                "primary": name == "default",
            }
        )
    return models


class ClaudeCode(StreamCLI):
    binary = "claude"

    def __init__(self, notify: Notify, write: bool = False):
        super().__init__(notify, write)
        self.usage: Json = {}
        self.streaming = False

    def arguments(self, model: str, effort: str) -> list[str]:
        tools = "Read,Glob,Grep"
        if self.write:
            tools += ",Edit,Write"
        elif self.discussion.web:
            tools += ",WebSearch,WebFetch"
        args = [
            "-p",
            "--safe-mode",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--verbose",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--include-partial-messages",
            "--permission-mode",
            "acceptEdits" if self.write else "dontAsk",
            "--tools",
            tools,
        ]
        if not self.write:
            args.append("--no-session-persistence")
            if self.discussion.web:
                args.extend(["--allowedTools", "WebSearch,WebFetch"])
        elif self.resume_id:
            args += ["--resume", self.resume_id]
        if model and model != "default":
            args += ["--model", model]
        if effort:
            args += ["--effort", effort]
        if self.library and not self.write:
            args += ["--add-dir", str(self.library)]
        return args

    def message(self, prompt: str) -> Json:
        self.streaming = False
        return {"type": "user", "message": {"role": "user", "content": prompt}, "parent_tool_use_id": None}

    def event(self, packet: Json) -> str | None:
        kind = packet.get("type")
        windows = packet.get("rate_limits")
        if isinstance(windows, dict):
            for period in ("five_hour", "seven_day"):
                window = windows.get(period) or {}
                used = window.get("used_percentage") if isinstance(window, dict) else None
                if isinstance(used, (int, float)) and 0 <= used <= 100:
                    self.record_usage(
                        {
                            "rateLimitType": period,
                            "utilization": used / 100,
                            "resets_at": window.get("resets_at"),
                        }
                    )
        if kind == "rate_limit_event":
            self.record_usage(packet.get("rate_limit_info") or {})
        elif kind == "stream_event":
            event = packet.get("event") or {}
            delta = event.get("delta") or {}
            if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                self.streaming = True
                self.parts[0] = self.parts.get(0, "") + delta.get("text", "")
                self.notify("text", self.parts[0])
            elif (
                event.get("type") == "content_block_start"
                and event.get("content_block", {}).get("type") == "tool_use"
            ):
                tool = event["content_block"].get("name")
                if self.discussion.web and tool in ("WebSearch", "WebFetch"):
                    key = event["content_block"].get("id") or str(event.get("index", tool))
                    self.discussion.web_event(key, "web" if tool == "WebSearch" else "page")
                    self.notify("step", "正在查询公开资料" if tool == "WebSearch" else "正在阅读公开网页")
                    return None
                self.notify("step", "正在修改项目文件" if tool in ("Edit", "Write") else "正在核对资料")
        elif kind == "assistant" and not self.streaming:
            blocks = (packet.get("message") or {}).get("content") or []
            visible = "\n\n".join(
                b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
            )
            if visible:
                self.notify("text", visible)
        elif kind == "result":
            self.tokens.result(packet.get("usage") or {}, claude=True)
            answer = (packet.get("result") or "").strip()
            if packet.get("is_error") or packet.get("subtype") != "success":
                detail = answer or " ".join(str(s) for s in packet.get("errors", []))
                raise RuntimeError("Claude Code 调用失败，" + clean_error(detail or "请核对登录、订阅和额度"))
            if not answer:
                raise RuntimeError("Claude Code 没有返回最终答复")
            return answer
        return None

    def record_usage(self, info: Json) -> None:
        window = str(info.get("rateLimitType") or info.get("rate_limit_type") or "当前窗口")
        period = {"five_hour": "5h", "seven_day": "weekly"}.get(window, window)
        used = info.get("utilization")
        reset = info.get("resetsAt") or info.get("resets_at")
        if not isinstance(reset, (int, float)):
            reset = None
        if info.get("status") == "rejected":
            self.usage["denied"] = (
                "Claude Code 需要充值"
                if info.get("errorCode") == "credits_required"
                else "Claude Code 额度已用尽"
            )
            used = 1
        if isinstance(used, (int, float)) and 0 <= used <= 1:
            row = {
                "group": "Claude Code",
                "window": period,
                "left": round(100 * (1 - used), 2),
                "reset": reset,
            }
            old = self.usage.get("limits", [])
            self.usage["limits"] = [r for r in old if r["window"] != period] + [row]


async def describe_cc(cwd: Path) -> Json:
    """只发初始化控制包，不发送用户消息。"""
    try:
        async with asyncio.timeout(30):
            async with process("claude", ["auth", "status", "--json"], cwd) as (proc, _):
                assert proc.stdout and proc.stdin
                proc.stdin.close()
                status = json.loads(await proc.stdout.read())
                if await proc.wait() or not status.get("loggedIn"):
                    return {
                        "models": [],
                        "limits": [],
                        "loggedIn": False,
                        "denied": "Claude Code 未登录",
                        "error": "请在本机运行 claude auth login 完成登录，再检查渠道。",
                    }
            cli = ClaudeCode(lambda *_: None)
            async with process("claude", cli.arguments("", ""), cwd) as (proc, _):
                assert proc.stdout and proc.stdin
                init = {
                    "type": "control_request",
                    "request_id": "init",
                    "request": {"subtype": "initialize", "hooks": {}},
                }
                proc.stdin.write(encode(init))
                await proc.stdin.drain()
                proc.stdin.close()
                async for line in proc.stdout:
                    packet = json.loads(line)
                    if packet.get("type") == "rate_limit_event":
                        cli.event(packet)
                        continue
                    if packet.get("type") != "control_response":
                        continue
                    response = packet.get("response") or {}
                    details = response.get("response") or {}
                    models = model_choices(details.get("models", []))
                    if models:
                        cli.event({"rate_limits": details.get("rate_limits")})
                        preferred = next((m for m in models if m["id"] == "sonnet"), models[0])
                        return {
                            "models": models,
                            "limits": [],
                            **cli.usage,
                            "loggedIn": True,
                            "subscription": status.get("subscriptionType") or "",
                            "updated": time.time(),
                            "preferred": {"model": preferred["id"], "effort": preferred["default"]},
                        }
    except (OSError, RuntimeError, ValueError, TimeoutError):
        pass
    return {
        "models": [],
        "limits": [],
        "denied": "Claude Code 不可用",
        "error": "请检查本机 Claude Code 安装和登录状态，刷新后重试。",
    }
