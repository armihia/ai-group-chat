"""记录还没成功发言的那一步，不复制历史正文、工具权限或任何执行请求。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .cli import Json, clean_error
from .credentials import redact
from .free_rules import CustomCycle, ReviewCycle
from .goal_cycle import GoalCycle
from .store import AGENTS, LABELS

if TYPE_CHECKING:
    from .dialogue import Job


def snapshot(job: Job, speaker: str) -> Json:
    cycle = job.cycle
    step: Json = {
        "label": f"{LABELS[speaker]} 发言中断",
        "ending": "turn_failed",
        "retryMember": speaker,
        "document": job.topic["id"] if job.topic else 0,
        "request": job.request_id,
        "remaining": [speaker, *job.queue],
        "ordered": job.ordered,
        "free": job.free,
        "count": max(0, job.count - 1),
        "models": job.models,
        "spoken": sorted(job.spoken),
        "question": job.question,
        "pendingQuestions": job.pending_questions,
        "groupTalk": job.group_talk,
        "solo": job.solo,
    }
    if cycle:
        step["next"] = cycle.phase
        step["interrupted"] = cycle.interrupted if not isinstance(cycle, CustomCycle) else False
        if isinstance(cycle, GoalCycle):
            step.update(
                goal=cycle.plan,
                feedback=cycle.feedback,
                reviews=cycle.reviews,
                submitted=cycle.submitted,
                agreed=cycle.agreed,
                stalls=cycle.stalls,
                lastChange=cycle.last_change,
            )
        elif isinstance(cycle, ReviewCycle):
            step.update(members=cycle.members, returns=cycle.returns)
        elif isinstance(cycle, CustomCycle):
            step.update(sequence=cycle.sequence, lastCount=cycle.last_count)
    elif job.ordered:
        step["order"] = job.cfg.order
        step["orderModels"] = job.cfg.order_models
    elif job.free:
        step.update(rotation=job.rotation_sequence, scheduled=job.scheduled)
    return step


def save_failure(job: Job, speaker: str, exc: Exception) -> None:
    raw = redact(clean_error(str(exc)))
    if (
        isinstance(exc, (BrokenPipeError, ConnectionResetError))
        or getattr(exc, "winerror", None) in (109, 232)
        or "[WinError 109]" in raw
    ):
        raw = "本机命令行连接已中断"
    text = f"{LABELS[speaker]} 未完成这次发言。{raw}"
    mid = job.hub.add(job.rid, "system", text, "error", step=snapshot(job, speaker))
    job.store.discussion_finished(job.rid, mid, True)


def restore(job: Job, step: Json) -> None:
    actor = step["retryMember"]
    if actor not in AGENTS or not step.get("remaining") or step["remaining"][0] != actor:
        raise ValueError("缺少原来的发言位置，请重新点名")
    if reason := job.reason(actor):
        raise ValueError(f"{LABELS[actor]} {reason}，请恢复可用后再重试")
    changed = "发言分工或目标已变化，请按新安排发起讨论"
    cycle = job.cycle
    if step.get("next"):
        if not cycle:
            raise ValueError(changed)
        if isinstance(cycle, GoalCycle):
            if step.get("goal") != cycle.plan:
                raise ValueError(changed)
            cycle.reviews = step["reviews"]
            cycle.stalls = step["stalls"]
            cycle.last_change = step["lastChange"]
        elif isinstance(cycle, ReviewCycle):
            if step.get("members") != cycle.members:
                raise ValueError(changed)
            cycle.returns = step["returns"]
        elif isinstance(cycle, CustomCycle):
            if step.get("sequence") != cycle.sequence:
                raise ValueError(changed)
            cycle.last_count = step["lastCount"]
        cycle.resume(step)
        if cycle.phase != step["next"] or cycle.role.member != actor:
            raise ValueError(changed)
        if not isinstance(cycle, CustomCycle):
            cycle.interrupted = step["interrupted"]
    elif cycle or (
        step.get("ordered")
        and (
            not job.ordered
            or step.get("order") != job.cfg.order
            or step.get("orderModels", job.cfg.order_models) != job.cfg.order_models
        )
    ):
        raise ValueError(changed)
    if step.get("free") and not job.free:
        raise ValueError(changed)
    job.continuing = True
    job.queue = list(step["remaining"])
    job.count = step["count"]
    job.spoken = set(step["spoken"])
    job.next_question = step.get("question")
    job.pending_questions = step.get("pendingQuestions", {})
    job.solo = step["solo"]
    job.group_talk = step["groupTalk"]
    if "rotation" in step:
        job.rotation_sequence = step["rotation"]
        job.scheduled = step["scheduled"]
