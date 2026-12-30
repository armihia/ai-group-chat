"""按讨论室保存全自动进度。交付前和恢复时都按原文档编号核对任务。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel

from .cli import Json, clean_error
from .codex_access import ScopeRequired
from .credentials import redact
from .free_rules import review_problem
from .goal_cycle import GoalCycle
from .participation import quota_error, quota_reason, quota_stop_reason, remaining_quota
from .store import AGENTS, LABELS, Agent, QuotaWindow, Settings

if TYPE_CHECKING:
    from .dialogue import Hub


class Flow(BaseModel):
    goal: str
    target: Json
    destination: str
    auto_handoff: bool = False
    phase: Literal["chat", "deliver", "working", "permission", "quota", "paused", "done", "off"] = "chat"
    brief: int = 0
    start_after: int = 0
    task: int = 0
    report: int = 0
    last: int = 0
    reviews: int = 0
    cycles: int = 0
    failures: int = 0
    reason: str = ""
    retry_at: float = 0
    feedback: str = ""
    owner_message: str = ""
    step: Json | None = None

    @property
    def active(self) -> bool:
        return self.phase in ("chat", "deliver", "working")

    @property
    def resumable(self) -> bool:
        return self.phase in ("paused", "quota", "permission")

    @property
    def executor(self) -> Agent:
        return self.target["member"]

    def view(self) -> Json:
        return {
            **self.model_dump(exclude={"step", "owner_message", "feedback", "target"}),
            "active": self.active,
            "resumable": self.resumable,
        }


class Automatic:
    def __init__(self, hub: Hub):
        self.hub = hub
        self.db = hub.store.db
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS automatic_runs(room TEXT PRIMARY KEY REFERENCES rooms, detail TEXT NOT NULL)"
        )
        self.flows = {
            rid: Flow.model_validate_json(raw)
            for rid, raw in self.db.execute("SELECT room,detail FROM automatic_runs")
        }
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.resolve: Callable[[str, Json], Awaitable[Json]] | None = None

    def view(self, rid: str) -> Json | None:
        flow = self.flows.get(rid)
        return flow.view() if flow else None

    def active(self, rid: str) -> bool:
        flow = self.flows.get(rid)
        return bool(flow and flow.active)

    def save(self, rid: str, flow: Flow) -> None:
        if self.flows.get(rid) is not flow:
            return
        with self.db:
            self.db.execute(
                """INSERT INTO automatic_runs(room,detail) VALUES(?,?)
                ON CONFLICT(room) DO UPDATE SET detail=excluded.detail""",
                (rid, flow.model_dump_json()),
            )
        self.hub.changed(True)

    def start(self, rid: str, flow: Flow) -> None:
        if self.active(rid):
            raise ValueError("本群已在全自动运行")
        self.flows[rid] = flow
        self.save(rid, flow)
        self.launch(rid, flow)

    def launch(self, rid: str, flow: Flow) -> None:
        task = self.tasks.get(rid)
        if task and not task.done():
            task.cancel()
        self.tasks[rid] = asyncio.create_task(self.run(rid, flow))

    def restore(self) -> None:
        for rid, flow in self.flows.items():
            if flow.active:
                if self.hub.store.room(rid)["settings"]["ask_on_dispute"]:
                    self.disable(rid, "已切换为争议时向我提问")
                else:
                    self.launch(rid, flow)

    def disable(self, rid: str, reason: str = "已手动关闭全自动模式") -> None:
        flow = self.flows.get(rid)
        if not flow or (not flow.active and not flow.resumable):
            return
        flow.phase = "off"
        flow.reason = reason
        flow.retry_at = 0
        self.save(rid, flow)
        task = self.tasks.get(rid)
        if task and task != asyncio.current_task():
            task.cancel()
        job = self.hub.discussions.get(rid)
        if job and job.auto is flow:
            job.stop(False)

    def pause(self, rid: str, reason: str = "已手动暂停", *, interrupt: bool = False) -> None:
        flow = self.flows.get(rid)
        if not flow or not flow.active:
            return
        flow.phase = "paused"
        flow.reason = reason
        flow.retry_at = 0
        self.save(rid, flow)
        task = self.tasks.get(rid)
        if task and task != asyncio.current_task():
            task.cancel()
        job = self.hub.discussions.get(rid)
        if interrupt and job and job.auto is flow:
            job.stop(True)
        self.finish(
            rid,
            "全自动已暂停。"
            + reason
            + "。"
            + (
                "已发出的开工仍会继续，回报保留在本群。"
                if rid in self.hub.executions
                else "可以从「进展」接着上次继续。"
            ),
            "automatic_paused",
        )

    async def close(self) -> None:
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

    def quota(self, rid: str, flow: Flow, reason: str) -> None:
        if not flow.active:
            return
        flow.phase = "quota"
        flow.reason = reason
        flow.retry_at = 0
        self.save(rid, flow)
        self.finish(rid, "全自动已暂停。" + reason, "automatic_quota")

    def pause_access(self, rid: str, flow: Flow, reason: str) -> None:
        if not flow.active or self.flows.get(rid) is not flow:
            return
        flow.phase = "permission"
        flow.reason = reason
        flow.retry_at = 0
        self.save(rid, flow)
        self.finish(rid, "全自动已暂停。" + reason, "automatic_permission")

    def finish(self, rid: str, text: str, ending: str) -> None:
        mid = self.hub.add(rid, "system", text, "availability", step={"label": text, "ending": ending})
        self.hub.store.discussion_finished(rid, mid, False)

    def cycle(self, rid: str, flow: Flow) -> GoalCycle:
        cfg = Settings(**self.hub.room(rid)["settings"])
        regular = [
            cast(Agent, n)
            for n in cfg.free_order or AGENTS
            if n not in cfg.disabled and (n != "claude" or cfg.claude.model)
        ]
        goal = GoalCycle(cfg, regular, [], long_goal=flow.goal)
        goal.reviews = flow.reviews
        goal.resume(flow.step)
        if flow.feedback:
            goal.feedback = flow.feedback
        return goal

    async def availability(
        self,
        rid: str,
        flow: Flow,
        *,
        refresh: bool = False,
        stops: dict[Agent, dict[QuotaWindow, float]] | None = None,
    ) -> str:
        goal = self.cycle(rid, flow)
        if stops is not None:
            goal.rules.quota_stops = stops
        members = list(dict.fromkeys([*goal.members, flow.executor]))
        for name in members:
            if self.hub.provider_key(rid, name) == "cc":
                continue
            info = self.hub.info(rid, name)
            if refresh or (
                goal.rules.quota_stops.get(name) and time.time() - (info.get("updated") or 0) > 90
            ):
                self.hub.balances.schedule(name, rid)
        for name in members:
            key = self.hub.provider_key(rid, name)
            if key == "cc":
                task = self.hub.checks.get("cc")
                if task and not task.done():
                    await asyncio.shield(task)
            else:
                await self.hub.balances.ready(name)
        for name in members:
            info = self.hub.info(rid, name)
            member_stops = goal.rules.quota_stops.get(name, {})
            reason = quota_stop_reason(info, member_stops) or quota_reason(info)
            if reason and ("额度" in reason or quota_error(RuntimeError(reason))):
                return f"{LABELS[name]} {reason}"
            if problem := self.hub.reason(rid, name):
                raise ValueError(f"{LABELS[name]} {problem}")
            for period in member_stops:
                if period not in remaining_quota(info):
                    raise ValueError(
                        f"{LABELS[name]} 暂无{'每周' if period == 'weekly' else '5 小时'}额度读数，等待刷新"
                    )
        return ""

    async def check(self, rid: str, flow: Flow, *, refresh: bool = False) -> None:
        if reason := await self.availability(rid, flow, refresh=refresh):
            self.quota(rid, flow, reason)

    def plan_problem(self, rid: str, flow: Flow) -> str:
        """只识别需要用户更改的配置，网络故障和未返回的额度继续自动重试。"""
        cfg = Settings(**self.hub.room(rid)["settings"])
        try:
            members = set(self.cycle(rid, flow).members) | {flow.executor}
        except ValueError as exc:
            return str(exc)
        disabled = [LABELS[m] for m in AGENTS if m in members and m in cfg.disabled]
        if disabled:
            return "、".join(disabled) + " 已关闭，请启用或调整分工"
        if conflict := review_problem(cfg, {m: self.hub.info(rid, m) for m in AGENTS}):
            return conflict
        return ""

    def target_problem(self, rid: str, flow: Flow) -> str:
        """旧的交付配置不能悄悄换成新的成员、约定或记忆。"""
        target = flow.target
        cfg = self.hub.room(rid)["settings"]
        name = flow.executor
        if name == "claude" and (target.get("claude_channel") or "agy") != cfg["claude_channel"]:
            return "Claude 渠道已切换，请核对执行渠道"
        if target.get("choice") and target["choice"] != cfg[name]:
            return "执行成员的模型或思考强度已变化，请重新核对"
        if target.get("template") and target["template"] != self.hub.work.configured(name).model_dump():
            return "执行模板已更新，请核对新模板"
        if target.get("charter_id") and target["charter_id"] != self.hub.charter.current(rid)["id"]:
            return "本群约定已有新版，请重新选择要共享的约定"
        if target.get("memories"):
            active = {m["id"] for m in self.hub.memory.entries(rid) if m["status"] == "active"}
            missing = [f"M{i}" for i in target["memories"] if i not in active]
            if missing:
                return "、".join(missing) + " 已修订或归档，请重新核对交付背景"
        return ""

    def paused(self, rid: str, after: int | None = None) -> Flow:
        flow = self.flows.get(rid)
        if not flow or not flow.resumable:
            raise ValueError("这次全自动没有可恢复的暂停进度")
        if after is not None and after != self.latest_id(rid):
            raise ValueError("暂停后有新消息，请重新打开「进展」核对下一步")
        return flow

    def latest_id(self, rid: str) -> int:
        # 刷新额度时可能自动发出“额度已恢复”，它没有改变已核对的计划。
        return self.db.execute(
            """SELECT coalesce(max(id),0) FROM messages m WHERE room=?
               AND (kind!='availability' OR author!='system' OR EXISTS(
                   SELECT 1 FROM discussion_steps s WHERE s.message=m.id))""",
            (rid,),
        ).fetchone()[0]

    def next_action(self, rid: str, flow: Flow) -> Json:
        """恢复时按在库的任务及回报判断，不信任上次中断前的阶段名。"""
        existing = self.delivered(rid, flow)
        if existing:
            task = existing["id"]
            if existing["report"]:
                return {"kind": "report", "report": existing["report"], "task": task}
            if existing["state"] == "running" and rid in self.hub.executions:
                return {"kind": "working", "task": task}
            return {"kind": "recover" if flow.owner_message else "interrupted", "task": task}
        if flow.task:
            return {"kind": "interrupted", "task": flow.task}
        if flow.brief:
            if (self.hub.pending_brief(rid) or {}).get("id") == flow.brief:
                return {"kind": "deliver", "brief": flow.brief}
            return {"kind": "revise", "brief": flow.brief}
        return {"kind": "chat", "report": flow.report}

    def preview(self, rid: str) -> Json:
        flow = self.paused(rid)
        action = self.next_action(rid, flow)
        target = flow.target
        access = target.get("codex_access") or {}
        info = {
            k: target.get(k)
            for k in (
                "member",
                "model",
                "project",
                "native",
                "memories",
                "charter_id",
                "task_mode",
                "session",
                "handoff",
                "claude_channel",
                "choice",
                "allow_owner_queue",
            )
        }
        if info.get("handoff") and action["kind"] == "report":
            info["handoff"] = action["task"]
        if flow.executor == "codex":
            info["access"] = {
                "mode": access.get("mode") or ("inherit" if target.get("session") else "offline"),
                "auto_review": bool(access.get("auto_review")),
                "scope": redact(access.get("scope") or ""),
            }
        problem = self.plan_problem(rid, flow)
        if not problem:
            cycle = self.cycle(rid, flow)
            if action["kind"] == "chat":
                action["speaker"] = cycle.role.member
                action["role"] = cycle.label
                action["orderChanged"] = bool(flow.step and flow.step.get("goal") != cycle.plan)
        return {
            **flow.view(),
            "after": self.latest_id(rid),
            "next": action,
            "settings": info,
            "planProblem": problem,
            "targetProblem": self.resume_problem(rid, flow, action),
        }

    def needs_access(self, rid: str, flow: Flow, report: int) -> bool:
        return flow.executor == "codex" and self.hub.store.document(rid, report)["body"].rstrip().endswith(
            "[需要补充授权]"
        )

    def resume_problem(self, rid: str, flow: Flow, action: Json) -> str:
        # 暂停调度不会中止已派出的开工，回报可能在暂停后才到。
        if flow.phase == "permission" or (
            action["kind"] == "report" and self.needs_access(rid, flow, action["report"])
        ):
            return "上次开工需要补充授权，请点「调整后继续」核对权限与交付范围"
        return self.target_problem(rid, flow)

    def continue_flow(self, rid: str, old: Flow, new: Flow) -> None:
        """把旧计划的进度转入已核对的交付设置，已发出的任务始终以原记录为准。"""
        action = self.next_action(rid, old)
        if new.brief and (action["kind"] != "deliver" or action["brief"] != new.brief):
            raise ValueError("这份开工稿不在上次的待发计划里，请先接续原进度或重新设置")
        new.cycles = old.cycles
        new.reviews = old.reviews
        if action["kind"] == "working":
            raise ValueError("已派出的开工仍在进行，请等回报后继续")
        if action["kind"] == "recover":
            if (
                old.target.get("session") != new.target.get("session")
                or old.executor != new.executor
                or old.target.get("project") != new.target.get("project")
                or old.target.get("native") != new.target.get("native")
            ):
                raise ValueError("这次开工还在等原客户端回报，请沿用原项目与任务核对结果")
            new.phase = "working"
            new.owner_message = old.owner_message
            new.task = action["task"]
            new.brief = old.brief
            return
        if action["kind"] == "report":
            new.report = action["report"]
            new.cycles += 1
            if (
                new.target.get("handoff")
                and new.target.get("project") == old.target.get("project")
                and new.target.get("native") == old.target.get("native")
            ):
                new.target["handoff"] = action["task"]
            return
        if action["kind"] == "interrupted":
            new.feedback = (
                f"开工 #{action['task']} 未交回报告，请先核对已有改动，不能假设任务完成或重复发放。"
            )
            return
        new.report = old.report
        if action["kind"] == "revise":
            new.feedback = f"开工稿 #{old.brief} 已发生变化，请核对最新意见，待复核通过再交付。"
        elif new.phase == "chat" and old.goal == new.goal and action["kind"] == "chat":
            new.step = old.step
            new.feedback = old.feedback
            new.last = old.last
            new.start_after = old.start_after

    def delivered(self, rid: str, flow: Flow) -> Json | None:
        if not flow.brief:
            return None
        row = self.db.execute(
            """SELECT t.id,t.state,r.id AS report FROM messages t LEFT JOIN messages r
               ON r.related=t.id AND r.room=t.room AND r.kind='report'
               WHERE t.room=? AND t.kind='task' AND t.related=? ORDER BY t.id DESC LIMIT 1""",
            (rid, flow.brief),
        ).fetchone()
        return dict(row) if row else None

    def after_report(self, rid: str, flow: Flow, report: int) -> None:
        if self.needs_access(rid, flow, report):
            self.pause_access(rid, flow, f"开工回报 #{report} 标明需要补充授权，请核对后重新选择交付范围。")
            return
        flow.phase = "chat"
        flow.report = report
        if flow.target.get("handoff") and flow.task:
            flow.target["handoff"] = flow.task
        flow.cycles += 1
        flow.brief = flow.task = flow.last = 0
        flow.owner_message = flow.reason = flow.feedback = ""
        flow.step = None
        flow.failures = 0
        flow.retry_at = 0
        self.save(rid, flow)

    def retry(self, rid: str, flow: Flow, reason: str) -> None:
        if not flow.active:
            return
        flow.failures += 1
        flow.reason = clean_error(reason)
        flow.retry_at = time.time() + min(180, 5 * 2 ** min(6, flow.failures - 1))
        self.save(rid, flow)

    def dispatchable(self, rid: str, flow: Flow) -> bool:
        if (self.hub.pending_brief(rid) or {}).get("id") == flow.brief:
            return True
        flow.feedback = (
            f"开工文档 #{flow.brief} 已退修、待复核或被替代。核对最新意见，修订后由复核人明确确认才可派发。"
        )
        flow.phase = "chat"
        flow.brief = 0
        flow.step = None
        self.save(rid, flow)
        return False

    async def check_handoff(self, rid: str, flow: Flow) -> None:
        if not flow.auto_handoff or flow.target.get("handoff") or not flow.report or flow.executor != "codex":
            return
        task = self.hub.store.document(rid, flow.report).get("related")
        if not task:
            return
        tokens = await self.hub.usage.task_tokens(rid, task)
        if not flow.active or (tokens.get("lastInput") or 0) < 100000:
            return
        access = flow.target.get("codex_access")
        if access and access["mode"] == "inherit":
            access["mode"] = "ask"
        flow.target.update(handoff=task, session=None, task_mode="new", allow_owner_queue=False)
        flow.destination = (
            flow.destination.split(" · ")[0]
            + " · "
            + self.hub.work.detail(rid, task)["project_name"]
            + " · 摘要交接"
        )
        self.save(rid, flow)

    async def run(self, rid: str, flow: Flow) -> None:
        # 不依赖浏览器轮询。用户关闭时只撤销后续调度，已发出的工作仍走原有停止入口。
        while self.flows.get(rid) is flow and flow.active:
            try:
                if flow.retry_at > time.time():
                    await asyncio.sleep(flow.retry_at - time.time())
                if rid in self.hub.jobs:
                    await asyncio.sleep(1)
                    continue
                existing = self.delivered(rid, flow)
                if existing:
                    flow.task = existing["id"]
                    if existing["report"]:
                        self.after_report(rid, flow, existing["report"])
                        continue
                    if flow.owner_message:
                        flow.phase = "working"
                        report = await self.hub.recover_auto_report(rid, flow)
                        if report:
                            self.after_report(rid, flow, report)
                        else:
                            self.retry(rid, flow, "正在重新核对原 Codex 会话的回报，不会重复发放")
                        continue
                    # 本机服务中断时，执行者可能已经落盘。绝不重投同一张卡片。
                    flow.feedback = f"开工 #{flow.task} 未交回报告。先核对项目已有改动与工作台错误，不能假设成功或重复已经完成的工作。"
                    flow.brief = flow.task = flow.report = 0
                    flow.phase = "chat"
                    flow.step = None
                    self.save(rid, flow)
                if issue := self.plan_problem(rid, flow):
                    self.pause(rid, issue)
                    break
                await self.check(rid, flow, refresh=True)
                if not flow.active:
                    break
                if rid in self.hub.jobs:
                    continue
                if flow.phase == "deliver":
                    if not self.dispatchable(rid, flow):
                        continue
                    if issue := self.target_problem(rid, flow):
                        self.pause(rid, issue)
                        break
                    if not self.resolve:
                        raise ValueError("交付服务尚未准备好")
                    await self.check_handoff(rid, flow)
                    if not flow.active:
                        break
                    args = await self.resolve(rid, {**flow.target, "document": flow.brief})
                    if not flow.active or rid in self.hub.jobs or self.delivered(rid, flow):
                        continue
                    await self.check(rid, flow)
                    if not flow.active or rid in self.hub.jobs or self.delivered(rid, flow):
                        continue
                    if not self.dispatchable(rid, flow):
                        continue
                    self.hub.start(rid, "execute", automatic=flow, **args)
                    job = self.hub.executions[rid]
                elif flow.phase == "working":
                    raise ValueError("正在核对已派发任务，未确认前不重复发放")
                else:
                    self.hub.start(rid, "chat", document=flow.report, automatic=flow)
                    job = self.hub.discussions[rid]
                flow.retry_at = 0
                flow.reason = ""
                self.save(rid, flow)
                await asyncio.shield(job.task)
                if not flow.active:
                    break
                if job.auto_error:
                    if quota_error(RuntimeError(job.auto_error)):
                        self.quota(rid, flow, job.auto_error)
                    else:
                        self.retry(rid, flow, job.auto_error)
                elif flow.phase == "chat" and not job.halt:
                    self.retry(rid, flow, "正在继续核对长期目标")
                else:
                    await asyncio.sleep(0.3)
            except ScopeRequired as exc:
                self.pause_access(rid, flow, str(exc))
            except asyncio.CancelledError:
                worker = asyncio.current_task()
                if not flow.active or not worker or worker.cancelling():
                    raise
                self.retry(rid, flow, "当前调用意外中断，将从已保存的进度继续")
            except Exception as exc:
                self.retry(rid, flow, str(exc))
