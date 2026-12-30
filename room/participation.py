"""讨论成员的可用性、发言后的额度更新和定向质询。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
import re
import time
from typing import TYPE_CHECKING

from .cli import Json, agy_members
from .store import AGENTS, LABELS, QuotaWindow

if TYPE_CHECKING:
    from .dialogue import Hub

OFF = "已在本讨论室关闭"
WINDOWS = {"5h": "5 小时", "weekly": "每周"}


class Unavailable(Exception):
    pass


def regular_limits(info: Json) -> list[Json]:
    limits = info.get("limits", [])
    regular = [q for q in limits if q.get("group", "").lower() == "codex"]
    return regular or limits


def quota_reason(info: Json) -> str:
    if info.get("denied"):
        return info["denied"]
    for item in regular_limits(info):
        left = item.get("left")
        if isinstance(left, (float, int)) and left <= 0:
            window = WINDOWS.get(item.get("window", ""), "")
            return window + "额度已用尽"
    return "常规额度不可用" if info.get("blocked") else ""


def remaining_quota(info: Json) -> dict[str, float]:
    """仅采用成员栏对应的有效读数。未返回的周期不按零处理。"""
    if info.get("stale"):
        return {}
    remaining: dict[str, float] = {}
    now = time.time()
    for row in regular_limits(info):
        window = row.get("window", "")
        left = row.get("left")
        if window not in WINDOWS or isinstance(left, bool) or not isinstance(left, (int, float)):
            continue
        if not 0 <= left <= 100:
            continue
        deadline = reset_timestamp(row.get("reset"))
        if deadline is None or deadline > now:
            remaining.setdefault(window, left)
    return remaining


def quota_stop_reason(info: Json, stops: dict[QuotaWindow, float]) -> str:
    remaining = remaining_quota(info)
    for window, threshold in stops.items():
        left = remaining.get(window)
        if left is not None and left < threshold:
            return f"{WINDOWS[window]}额度剩余 {left:g}%，低于设定的 {threshold:g}%"
    return ""


def quota_error(error: Exception) -> bool:
    return (
        re.search(
            r"usage[_ ]limit[_ ](?:reached|exceeded)|(?:hit|reached|exceeded) (?:your |the )?"
            r"(?:account |weekly |daily |model )?(?:usage limit|quota)|(?:insufficient|exhausted)[_ ]quota|"
            r"quota[_ ](?:limit[_ ])?(?:exhausted|exceeded|depleted)|no (?:remaining )?quota|"
            r"(?:用量|额度|配额)(?:已)?(?:不足|耗尽|用尽|超出|达到上限)|已达到.{0,10}(?:额度|用量)上限",
            str(error),
            re.I,
        )
        is not None
    )


def challenge_group(answer: str, speaker: str) -> tuple[list[str], str] | None:
    """仅从已完成的正文识别直接提问，略过引用、代码及普通提及。"""
    aliases = {LABELS[a].casefold(): a for a in AGENTS}
    aliases.update({"agy": "agy", "gemini": "agy", "gpt": "codex"})
    fence = ""
    for line in answer.splitlines():
        line = line.strip()
        if line.startswith(("```", "~~~")):
            if not fence:
                fence = line[:3]
            elif line.startswith(fence):
                fence = ""
            continue
        if not line or fence or line.startswith(">"):
            continue
        line = re.sub(r"`[^`]*`", "", line).replace("**", "")
        line = re.sub(r"^(?:[-*+] |\d+\. )\s*", "", line)
        line = re.sub(r"^[【\[]质询\s*[@＠]([\w-]+)[】\]]", r"质询 @\1 ", line)
        explicit = re.match(r"^(?:\[质询\]|【质询】|质询)\s*[：:]?\s*", line)
        if explicit:
            line = line[explicit.end() :]
        targets = []
        while match := re.match(r"^[@＠]([A-Za-z0-9_-]+)\s*[，,：:、]?\s*", line):
            target = aliases.get(match[1].casefold())
            if not target:
                break
            if target != speaker and target not in targets:
                targets.append(target)
            line = line[match.end() :]
        if targets and line and (explicit or "？" in line or "?" in line):
            return targets, line[:1600]
    return None


def challenge(answer: str, speaker: str) -> tuple[str, str] | None:
    called = challenge_group(answer, speaker)
    return (called[0][0], called[1]) if called else None


def reset_timestamp(reset: object) -> float | None:
    if isinstance(reset, (int, float)):
        return reset / 1000 if reset >= 1e12 else float(reset)
    if isinstance(reset, str):
        try:
            return datetime.fromisoformat(reset).timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def reset_time(info: Json) -> float | None:
    return min(
        (
            ts
            for row in info.get("limits", [])
            if row.get("left") == 0 and (ts := reset_timestamp(row.get("reset"))) is not None
        ),
        default=None,
    )


class Balances:
    def __init__(self, hub: Hub):
        self.hub = hub
        self.reader: Callable | None = None
        self.running: dict[str, asyncio.Task[None]] = {}
        self.requested: dict[str, set[str]] = {}
        self.timers: dict[str, asyncio.TimerHandle] = {}
        self.closed = False

    def track(self, name: str) -> None:
        timer = self.timers.pop(name, None)
        if timer:
            timer.cancel()
        if self.closed or not self.reader:
            return
        info = self.hub.providers.get(name, {})
        if not quota_reason(info):
            return
        deadline = reset_time(info)
        if deadline and deadline > time.time():
            self.timers[name] = asyncio.get_running_loop().call_later(
                deadline - time.time() + 2, self.schedule, name, ""
            )

    def schedule(self, name: str, rid: str):
        if self.closed or not self.reader:
            return
        provider = "codex" if name == "codex" else "agy"
        self.requested.setdefault(provider, set()).add(rid)
        if provider not in self.running or self.running[provider].done():
            self.running[provider] = asyncio.create_task(self._read(provider))

    async def _read(self, provider: str) -> None:
        await asyncio.sleep(0)
        members = ("codex",) if provider == "codex" else ("agy", "claude")
        initial = self.hub.checks.get(provider)
        if initial and not initial.done():
            await asyncio.shield(initial)
        while self.requested.get(provider) and not self.closed:
            rooms = self.requested.pop(provider)
            waiting = {name: self.hub.usage.pending.pop(name, []) for name in members}
            for name in members:
                self.hub.providers.setdefault(name, {})["updating"] = True
            self.hub.changed(True)
            try:
                assert self.reader
                result = await self.reader(provider, self.hub.store.base)
                rows = agy_members({**result, "models": []}) if provider == "agy" else {"codex": result}
                for name in members:
                    info = self.hub.providers[name]
                    latest = rows[name]
                    before = quota_reason(info)
                    if latest.get("limits") or latest.get("blocked"):
                        info.update(
                            limits=latest["limits"],
                            updated=time.time(),
                            blocked=latest.get("blocked", False),
                            error=latest.get("error", ""),
                            denied="",
                            stale=False,
                        )
                    else:
                        info.update(stale=True, error="本次未取得该成员额度，保留上次读数")
                    self.hub.usage.observed(waiting[name], info)
                    reason = quota_reason(info)
                    if bool(before) != bool(reason):
                        for rid in rooms:
                            if rid and self.hub.provider_key(rid, name) == name:
                                self.hub.notice(
                                    rid, LABELS[name] + (" " + reason if reason else " 的额度已恢复")
                                )
                    self.track(name)
            except Exception:
                for name in members:
                    self.hub.providers[name].update(stale=True, error="额度刷新失败，保留上次读数")
                    self.track(name)
            finally:
                for name in members:
                    self.hub.providers[name]["updating"] = False
                self.hub.changed(True)

    async def ready(self, name: str) -> None:
        provider = "codex" if name == "codex" else "agy"
        for task in (self.hub.checks.get(provider), self.running.get(provider)):
            if task and not task.done():
                await asyncio.shield(task)

    def close(self) -> list[asyncio.Task[None]]:
        self.closed = True
        for timer in self.timers.values():
            timer.cancel()
        return list(self.running.values())
