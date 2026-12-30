"""围绕选定的短期目标组织发言。每遍分工由唯一的末步复核决定能否继续。"""

from __future__ import annotations

import re
from .cli import Json
from .free_rules import role_detail
from .store import LABELS, Agent, DiscussionRole, Settings


def stage_goals(entries: list[Json]) -> dict[int, str]:
    return {
        m["id"]: f"{m['title']}：{m['body']}"
        for m in entries
        if m["kind"] == "stage" and m["status"] == "active"
    }


def field(answer: str, label: str) -> str:
    fence = ""
    for line in answer.splitlines():
        if line.strip().startswith(("```", "~~~")):
            marker = line.strip()[:3]
            fence = "" if fence == marker else fence or marker
            continue
        if fence or line.lstrip().startswith(">"):
            continue
        clean = line.strip().lstrip("#- ").replace("**", "")
        match = re.fullmatch(rf"(?:{label})[ \t]*[：:][ \t]*(.+)", clean)
        if match:
            return match[1].strip()
    return ""


class GoalCycle:
    def __init__(self, cfg: Settings, regular: list[Agent], entries: list[Json], *, long_goal: str = ""):
        rules = self.rules = cfg.free_rules
        self.automatic = bool(long_goal)
        goals = stage_goals(entries)
        self.ids = [] if long_goal else list(dict.fromkeys(rules.goal_ids))
        self.goal = (
            long_goal or "\n".join([*(goals[i] for i in self.ids if i in goals), rules.goal_text]).strip()
        )
        self.roles: list[DiscussionRole]
        if rules.mode == "review":
            self.roles = [rules.lead, rules.advisor, rules.reviewer]
            self.titles = ["主提", "建议", "复核"]
        elif rules.mode == "custom":
            self.roles = list(rules.steps)
            self.titles = [s.title for s in rules.steps]
            if len(self.roles) == 1 or (rules.goal_reviewer and rules.goal_reviewer != self.roles[-1].member):
                self.roles.append(
                    DiscussionRole(
                        member=rules.goal_reviewer or self.roles[-1].member, model=rules.goal_model
                    )
                )
                self.titles.append("复核")
            elif rules.goal_model:
                self.roles[-1] = self.roles[-1].model_copy(update={"model": rules.goal_model})
        else:
            if not regular:
                raise ValueError("请先开启参与短期目标讨论的成员")
            reviewer = rules.goal_reviewer or regular[-1]
            speakers = [
                n
                for n in regular
                if n != reviewer
                or (rules.goal_model and cfg.free_models.get(n) and cfg.free_models[n] != rules.goal_model)
            ] or regular
            self.roles = [DiscussionRole(member=n, model=cfg.free_models.get(n, "")) for n in speakers]
            self.roles.append(
                DiscussionRole(member=reviewer, model=rules.goal_model or cfg.free_models.get(reviewer, ""))
            )
            self.titles = ["讨论"] * len(speakers) + ["复核"]
        self.members = [role.member for role in self.roles]
        self.plan: Json = {
            "mode": rules.mode,
            "roles": [[n, t] for n, t in zip(self.members, self.titles)],
            "ids": self.ids,
            "text": long_goal or rules.goal_text,
        }
        if any(role.model for role in self.roles):
            self.plan["models"] = [role.model for role in self.roles]
        self.index = 0
        self.reviews = 0
        self.feedback = ""
        self.submitted = False
        self.agreed = False
        self.interrupted = False
        self.stalls = 0
        self.last_change = ""

    @property
    def phase(self) -> str:
        return f"goal:{self.index}"

    @property
    def reviewing(self) -> bool:
        return self.index == len(self.roles) - 1

    @property
    def role(self) -> DiscussionRole:
        return self.roles[self.index]

    @property
    def label(self) -> str:
        return "目标复核" if self.reviewing else self.titles[self.index]

    def resume(self, step: Json | None) -> None:
        if not step or step.get("goal") != self.plan:
            return
        for i in range(len(self.roles)):
            if step.get("next") == f"goal:{i}":
                self.index = i
                self.feedback = step.get("feedback", "")
                self.submitted = bool(step.get("submitted"))
                self.agreed = bool(step.get("agreed"))
                return

    def status(self) -> Json:
        return {
            "reviewer": self.members[-1],
            "round": self.reviews + 1,
            "max": None if self.automatic else self.rules.max_reviews,
            "automatic": self.automatic,
            "target": self.goal,
            "stalls": self.stalls,
            "quotaStops": {
                name: stops for name, stops in self.rules.quota_stops.items() if name in self.members
            },
        }

    def goals_changed(self, entries: list[Json]) -> bool:
        active = stage_goals(entries)
        return any(i not in active for i in self.ids)

    def prompt(self, style: str) -> str:
        flow = " → ".join(f"{LABELS[m]}（{title}）" for m, title in zip(self.members, self.titles))
        text = (
            f"【本轮短期目标与验收条件】\n{self.goal}\n"
            f"【第 {self.reviews + 1} 轮分工】{flow}。只有末步的 {LABELS[self.members[-1]]} 核验目标。"
            f"你现在负责{self.label}。{role_detail(self.role, style)}\n【本步要求】{self.role.guidance}\n"
        )
        if self.feedback:
            text += f"【上次复核的公开反馈】\n{self.feedback}\n【反馈结束】对照反馈逐项检查，不重复已解决的问题。\n"
        if self.automatic:
            text = text.replace("【本轮短期目标与验收条件】", "【全自动模式的长期目标与验收条件】", 1)
            text += (
                "全自动模式不设复核次数上限。短期目标达成只代表一个阶段完成。"
                "分歧由成员基于证据自行处理，不提请用户裁定。遇到缺少权限的事先做其他已授权、可逆的工作，绝不能代用户授权。"
                "不要把工作回报、写好文档或提出方案当成验收通过。不能扩大项目或预算范围。"
            )
            if self.reviewing:
                if self.rules.mode == "review" and not self.agreed:
                    text += "主提和建议尚未明确同意同一版，不得宣布长期目标达成。"
                return text + (
                    "你是本轮目标复核人。核对长期目标的每一项，列出已验证、未完成和可行的下一步。"
                    "单独一行写「依据：可核查的证据及来源」。所有长期条件均满足时才在最后一行单写 [长期目标达成]。"
                    "需工程接手时提交完整的开工文档围栏并以 [交付开工] 结尾。"
                    "否则另起一行写「修改要求：下一阶段任务和验收方法」，末行写 [继续修改]。"
                    "如果卡住，换一条可验证的路线或缩小实验，不重复同一个要求。"
                )
            text += "未到复核步骤，先提出具体方案或质疑，交由复核人统一出开工稿。"
        if self.reviewing:
            if self.rules.mode == "review":
                text += (
                    "主提已提交，建议人已同意本版。"
                    if self.agreed
                    else "主提与建议人尚未明确同意同一版，只能督促修改或暂停，不得宣告达成。"
                )
            return text + (
                "你是本轮目标复核人。即使此前自己发过言，也请重新检查证据。以用户明确的短期目标为准，不擅自扩大范围。"
                "逐项说明已完成、未完成和能否继续，指出较上轮有哪些实质变化。"
                "另起一行写「依据：具体成果、出处或仍缺少的证据」。"
                "未达标时再单独写「修改要求：成员名、要改的具体内容、改法和下轮如何验证」，为参与者分派可执行的修订。"
                "最后一行单写一个标记。全部条件有证据满足写 [目标达成]。有实质进展且可继续写 [继续修改]。"
                "没有进展但有新办法可试写 [无进展]。缺少外部材料、实测或已经无法靠讨论解决写 [目标受阻]。"
                "若行动范围已定，下一步必须由项目实施或跑测试，直接附上开工文档给用户派发，"
                "不要再要求只能讨论的成员交工程结果。工程验收未完成时仍写 [目标受阻]。"
                "只有用户才能决定时，直接提问或给出决策卡。不得把目标达成当作工程授权。"
            )
        text += (
            "直接推进本步，先回应复核人交给你的修改，提供新结果或可以核查的反例。"
            "无法继续时说明缺口。不要代替最后一步宣布目标达成、提前收束或自行安排他人发言。"
        )
        if self.rules.mode == "review":
            text += (
                "提出或修订完整方案，末行写 [提交方案] 或 [继续讨论]。"
                if self.index == 0
                else "独立判断主提最新版，末行写 [同意方案] 或 [建议修改]。"
            )
        return text

    def advance(self, position: str, answer: str, *, changed: bool = False) -> Json:
        label = f"第 {self.reviews + 1} 轮目标复核" if self.reviewing else self.label
        pause = False
        ending = ""
        done = False
        status = ""
        if changed:
            self.index = 0
            pause = True
            status, ending = "阶段目标已修改，请重新选择", "goal_paused"
        elif self.interrupted:
            self.index = 0
            self.interrupted = False
            status = "已收到补充，重新核对目标"
        elif not self.reviewing:
            if self.rules.mode == "review":
                if self.index == 0:
                    self.submitted = position == "提交方案"
                else:
                    self.agreed = self.submitted and position == "同意方案"
                status = position if position in ("提交方案", "继续讨论", "同意方案", "建议修改") else ""
            self.index += 1
        else:
            self.reviews += 1
            evidence = field(answer, "依据|达成依据|验收依据|证据")
            change = field(answer, "修改要求|修订要求|下一步")
            if self.automatic:
                if position == "长期目标达成" and evidence and (self.rules.mode != "review" or self.agreed):
                    status, ending, done = "长期目标已达成", "long_goal_done", True
                else:
                    current = re.sub(r"[\W_]+", "", (change or answer).casefold())
                    self.stalls = (
                        self.stalls + 1
                        if current == self.last_change or position in ("无进展", "目标受阻")
                        else 0
                    )
                    self.last_change = current
                    status = "继续推进长期目标"
            elif position == "目标达成" and evidence and (self.rules.mode != "review" or self.agreed):
                status = "短期目标已达成"
                ending = "approved" if self.rules.mode == "review" else "goal_done"
                done = True
            elif position == "目标受阻":
                status, ending = "目标受阻，等待补充", "goal_blocked"
            elif position == "目标达成" and self.rules.mode == "review" and not self.agreed:
                status, ending = "尚未达成双方共识，已暂停", "goal_unclear"
            elif position not in ("继续修改", "打回修改", "无进展") or not change or not evidence:
                status, ending = "缺少明确结论、依据或修改要求，等待复核", "goal_unclear"
            else:
                current = re.sub(r"[\W_]+", "", change.casefold())
                repeated = bool(current and current == self.last_change)
                self.last_change = current
                self.stalls = self.stalls + 1 if position == "无进展" else 0
                if repeated or self.stalls >= 2:
                    status, ending = "修改要求重复或连续两轮无进展，已暂停", "goal_stalled"
                elif self.reviews >= self.rules.max_reviews:
                    status, ending = "已到自动复核上限，目标未达成", "goal_limit"
                else:
                    status = f"未达成，交回 {LABELS[self.members[0]]} 修改"
            pause = bool(ending)
            if ending != "goal_unclear" or (self.rules.mode == "review" and not self.agreed):
                self.feedback = answer[-4000:]
                if self.automatic and self.stalls:
                    self.feedback += (
                        "\n复核要求重复或受阻。下一轮必须给出不同方案、可执行的最小实验或新证据。"
                    )
                self.index = 0
        if not self.index:
            self.submitted = self.agreed = False
        result: Json = {
            "label": label + (f" · {status}" if status else ""),
            "goal": self.plan,
            "next": "" if done else self.phase,
            "pause": pause,
            "ending": ending,
            "feedback": self.feedback,
            "submitted": self.submitted,
            "agreed": self.agreed,
            "reviews": self.reviews,
        }
        if self.rules.mode == "review":
            result["members"] = self.members
        return result
