"""自由讨论中的提案、建议和独立复核。"""

from __future__ import annotations

import re

from .cli import Json
from .store import Choice, DiscussionRole, DiscussionStep, FreeRules, LABELS, Settings


def review_problem(cfg: Settings, providers: Json) -> str:
    """角色跟随成员默认型号时，修改成员设置也会改变实际分工。"""
    rules = cfg.free_rules
    if rules.mode != "review":
        return ""
    assigned: dict[tuple[str, str], str] = {}
    for title, role in (("主提人", rules.lead), ("建议人", rules.advisor), ("复核人", rules.reviewer)):
        selected = role.model or getattr(cfg, role.member).model
        family: Json = next(
            (
                m
                for m in providers.get(role.member, {}).get("models", [])
                if m["id"] == selected
                or selected in m.get("variants", {}).values()
                or (not selected and m.get("primary"))
            ),
            {},
        )
        identity = (role.member, family.get("id", selected))
        if identity in assigned:
            model = family.get("label") or selected or "默认模型"
            return f"{assigned[identity]}和{title}使用了同一模型（{LABELS[role.member]} · {model}）。请在「发言与分工」中为其中一个角色更换模型。"
        assigned[identity] = title
    return ""


def choose_effort(choice: Choice, models: list[Json], effort: str, family: str = "") -> Choice:
    """按当前模型实际支持的档位选取变体，不改写成员设置。"""
    if not effort and not family:
        return choice
    selected = family or choice.model
    model = next(
        (m for m in models if m["id"] == selected or selected in m.get("variants", {}).values()), None
    )
    if not model and not selected:
        model = next((m for m in models if m.get("primary")), None)
    if not model:
        return choice
    supported = model.get("efforts", [])
    if not family and effort not in supported:
        return choice
    level = effort if effort in supported else model.get("default", "")
    variants = model.get("variants", {})
    if variants and level not in variants:
        level = "medium" if "medium" in variants else next(iter(variants))
    return Choice(model=variants.get(level, model["id"]), effort=level)


def select_model(choice: Choice, models: list[Json], family: str, effort: str = "") -> Choice:
    """分工保存模型系列，调用时才按当前渠道与思考档位选择 CLI 的具体型号。"""
    if not family:
        return choose_effort(choice, models, effort)
    if not any(item["id"] == family for item in models):
        raise ValueError(f"指定的模型 {family} 在当前成员或渠道中不可用，请重新选择")
    return choose_effort(choice, models, effort or choice.effort, family)


MARKER = re.compile(
    r"(?:^|\n)[ \t]*\[(提交方案|继续讨论|同意方案|建议修改|复核通过|目标达成|长期目标达成|交付开工|打回修改|继续修改|无进展|目标受阻|请用户裁定)\][ \t]*$"
)
ROLES = {"lead": "主提", "revise": "修订", "advise": "建议", "assess": "建议", "review": "复核"}


def parse_position(answer: str) -> tuple[str, str]:
    text = answer.strip()
    marker = MARKER.search(text)
    if not marker:
        return text, ""
    body = text[: marker.start()].rstrip()
    if not body or len(re.findall(r"(?m)^\s*(?:```|~~~)", body)) % 2 or MARKER.search(body):
        return text, ""
    return body, marker[1]


def role_detail(role: DiscussionRole, style: str) -> str:
    depth = style if role.depth == "follow" else role.depth
    return {
        "short": "只说最关键的一两点，尽量在 120 字以内。",
        "balanced": "有实质问题时用约 200 到 450 字展开一两个关键论点，讲清楚为什么和怎么改。简单确认时不必凑字数。",
        "detailed": "充分展开公开判断、关键依据和反例。按问题的复杂度决定篇幅，通常 500 到 900 字，避免复述。",
    }[depth]


class CustomCycle:
    """逐步运行用户指定的分工。重复出场的同一位成员也可以承担不同职责。"""

    def __init__(self, rules: FreeRules):
        self.rules = rules
        self.index = 0
        self.last_count = 0
        self.members = [s.member for s in rules.steps]
        self.sequence = [
            {"member": s.member, "title": s.title, **({"model": s.model} if s.model else {})}
            for s in rules.steps
        ]

    @property
    def phase(self) -> str:
        return f"step:{self.index}" if self.index < len(self.rules.steps) else ""

    def resume(self, step: Json | None) -> None:
        if not step or step.get("sequence") != self.sequence:
            return
        for i in range(len(self.members)):
            if step.get("next") == f"step:{i}":
                self.index = i
                return

    @property
    def role(self) -> DiscussionStep:
        return self.rules.steps[self.index]

    @property
    def label(self) -> str:
        return f"{self.index + 1}/{len(self.members)} · {self.role.title}"

    def prompt(self, style: str) -> str:
        flow = " → ".join(f"{LABELS[s.member]}（{s.title}）" for s in self.rules.steps)
        return (
            f"本轮按用户安排依次发言，顺序为 {flow}。\n"
            f"当前步骤 {self.label}。只完成本步，按当前分工发言，不沿用其他轮次或个人风格中的角色。"
            f"{role_detail(self.role, style)}\n【本角色要求】\n{self.role.guidance}\n"
            "回应用户的问题和已有的公开发言，不替其他人同意或声称复核通过。"
            "系统会安排下一步，无需自行点名、编写流程标记或重复全文。需要用户决策时直接向用户提问。"
        )

    def advance(self, position: str, *, count: int = 0, limit: int = 0) -> Json:
        label = self.label
        self.index += 1
        # 一整遍都没能发言时停止，防止不可用成员之间空转。
        if (
            not self.phase
            and self.rules.repeat_steps
            and position != "收束"
            and self.last_count < count < limit
        ):
            self.index = 0
            self.last_count = count
        return {
            "label": label,
            "next": self.phase or "step:0",
            "sequence": self.sequence,
            "pause": not self.phase,
            "ending": "" if self.phase else "settled",
        }


class ReviewCycle:
    def __init__(self, rules: FreeRules):
        self.rules = rules
        self.phase = "lead"
        self.members = [rules.lead.member, rules.advisor.member, rules.reviewer.member]
        self.interrupted = False
        self.returns = 0

    def resume(self, step: Json | None) -> None:
        if step and step.get("members") == self.members and step.get("next") in ROLES:
            self.phase = step["next"]

    @property
    def role(self) -> DiscussionRole:
        if self.phase == "review":
            return self.rules.reviewer
        if self.phase in ("advise", "assess"):
            return self.rules.advisor
        return self.rules.lead

    @property
    def label(self) -> str:
        return ROLES[self.phase]

    def prompt(self, style: str) -> str:
        role = self.role
        lead, advisor, reviewer = (LABELS[n] for n in self.members)
        detail = role_detail(role, style)
        if self.phase == "review":
            action = (
                "双方已明确认可同一版方案。请独立复核是否回答了用户当前的问题。"
                "能成立就概括结论和仍需验证的边界。只在发现足以推翻核心结论或使方案不可行的问题时打回，说明最小改法。"
                "末行单独写 [复核通过] 或 [打回修改]。"
            )
        elif self.phase in ("advise", "assess"):
            action = (
                ("主提人已明确提交本版。" if self.phase == "assess" else "主提人仍在探索，先帮它检查方案。")
                + "先正面回应用户最后的问题，再对主提人的最新版给出自己的判断。"
                "有分歧就针对具体主张解释影响，用例子、证据或替代做法帮助对方判断。不要另写整套方案。"
                "本轮要解决的核心问题已达成一致时，末行写 [同意方案]。"
                "可选优化、措辞和后续实验可以随同意意见一起保留，不必为此退修。"
                "只有仍有影响当前结论的实质问题且主提人现在能解决时，才写 [建议修改]，一次列清关键修改及满足条件。"
            )
        else:
            action = (
                "请逐项回应打回意见，修订后重新征求建议。"
                if self.phase == "revise"
                else "正面回答用户当前的问题，提出有依据的具体方案。"
            ) + (
                "若已有方案，先回应上次的关键分歧，只说明改动、理由和剩余问题。"
                "除非用户要求定稿或全文，不重贴整版、不扩充无关的检查项。"
                "你明确支持本版并愿意提交复核时末行写 [提交方案]，否则写 [继续讨论]。"
            )
        if self.rules.return_limit and self.returns + 1 >= self.rules.return_limit:
            action += "若仍需退修，这一轮会暂停。请把已经确定的内容、剩余分歧和最值得做的下一步一并说清。"
        if self.phase != "lead" or self.returns:
            action += (
                "如果没有新的实质信息可讨论，或只能靠补材料、做实验才能推进，"
                "可简述目前结论、保留意见和下一步，末行单写 [收束] 暂停。收束不等于同意或复核通过。"
                "双方已经明确同意时仍按正常流程送审，复核人明确认可时直接通过。"
            )
        return (
            f"本轮由 {lead} 主提，{advisor} 给建议，双方同意同一版后才请 {reviewer} 复核。"
            f"你现在负责{self.label}。以本次分工为准，不沿用旧角色。{detail}\n【本角色要求】\n{role.guidance}\n"
            f"【本次任务】{action}先写公开理由，再给唯一的末行标记。系统按标记安排下一位，"
            "不要自行点名或代人同意。若需要用户决策，直接向用户提问或提交决策卡，省略标记。"
        )

    def advance(self, position: str) -> Json:
        stage = self.phase
        lead, advisor, reviewer = (LABELS[n] for n in self.members)
        pause = False
        ending = ""
        if self.interrupted:
            status, following = "用户补充，重新讨论", "lead"
            self.returns = 0
        elif position == "收束" and (stage != "lead" or self.returns):
            status, following = "本轮收束", "review" if stage == "review" else "lead"
            pause, ending = True, "settled"
        elif stage in ("lead", "revise"):
            ready = position == "提交方案"
            status, following = ("提交方案", "assess") if ready else ("继续讨论", "advise")
        elif stage in ("advise", "assess"):
            if stage == "assess" and position == "同意方案":
                status, following = f"双方同意 · @{reviewer} 复核", "review"
            else:
                status = "建议修改" if position == "建议修改" else "请主提人确认"
                following = "lead"
        elif position == "复核通过":
            status, following = "复核通过", ""
            ending = "approved"
        elif position == "打回修改":
            status, following = f"打回 · @{lead} 修订", "revise"
            pause = self.rules.on_return == "pause"
        else:
            status, following = "复核未明确，等待继续", "review"
            pause = True
        if not self.interrupted and (
            (stage in ("advise", "assess") and position == "建议修改") or following == "revise"
        ):
            self.returns += 1
            if not pause and self.rules.return_limit and self.returns >= self.rules.return_limit:
                status = f"已退修 {self.returns} 次，暂未达成一致"
                pause, ending = True, "revisions"
        self.phase = following
        self.interrupted = False
        return {
            "label": f"{ROLES[stage]} · {status}",
            "next": following,
            "members": self.members,
            "pause": pause,
            "ending": ending,
        }
