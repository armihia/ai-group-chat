"""按当前有效版本重建本群进展与可携带的记忆手册，不启动后台模型。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import re
from typing import cast

from .cli import Json
from .context_budget import digest
from .credentials import redact
from .free_rules import review_problem, select_model
from .goal_cycle import GoalCycle
from .memory import KINDS, own_words, sensitive
from .store import AGENTS, LABELS, Agent, DiscussionRole, Settings
from .validity import Validity


def planned_turns(settings: Json, providers: Json, automatic: bool) -> list[Json]:
    """沿用执行时的角色顺序和模型选择，不打开任何项目或创建讨论。"""
    cfg = Settings(**settings)
    rules = cfg.free_rules
    turns: list[tuple[str, DiscussionRole]]
    regular = [
        cast(Agent, n)
        for n in dict.fromkeys(cfg.free_order or AGENTS)
        if n not in cfg.disabled
        and (n != "claude" or cfg.claude.model or (not automatic and providers.get(n, {}).get("loading")))
    ]
    if cfg.rotation == "manual" and not automatic:
        return []
    if cfg.rotation == "ordered" and not automatic:
        turns = [
            (
                f"第 {i + 1} 位",
                DiscussionRole(member=name, model=cfg.order_models[i] if i < len(cfg.order_models) else ""),
            )
            for i, name in enumerate(cfg.order)
        ]
    elif automatic or rules.until_goal or rules.mode == "review":
        if not regular and rules.mode == "regular":
            return []
        cycle = GoalCycle(cfg, regular, [])
        titles = {"主提": "主提人", "复核": "复核人", "建议": "建议人"}
        turns = [
            (titles.get(t, t) if rules.mode == "review" else t, r)
            for t, r in zip(cycle.titles, cycle.roles)
        ]
    elif rules.mode == "custom":
        turns = [(step.title, step) for step in rules.steps]
    else:
        turns = [("讨论", DiscussionRole(member=n, model=cfg.free_models.get(n, ""))) for n in regular]
    answer = []
    for title, role in turns:
        n = role.member
        models = providers.get(n, {}).get("models", [])
        try:
            chosen = select_model(getattr(cfg, n), models, role.model, role.effort)
        except ValueError:
            answer.append(
                {
                    "title": title,
                    "member": n,
                    "label": role.model,
                    "effort": role.effort,
                    "unavailable": True,
                }
            )
            continue
        family: Json = next(
            (
                m
                for m in models
                if (
                    m["id"] == chosen.model or chosen.model in m.get("variants", {}).values()
                    if chosen.model
                    else m.get("primary")
                )
            ),
            {},
        )
        answer.append(
            {
                "title": title,
                "member": n,
                "label": family.get("label") or chosen.model or "CLI 默认",
                "effort": chosen.effort or family.get("default", ""),
                "unavailable": bool(chosen.model and models and not family),
            }
        )
    if answer and (cfg.rotation == "free" or automatic) and (problem := review_problem(cfg, providers)):
        answer[0]["planWarning"] = problem
    return answer


def short_title(entry: Json) -> str:
    if not re.match(r"我的决定\s*·\s*#\d+", entry["title"]):
        return entry["title"]
    text = re.sub(r"^我的逐项决定[^\n]*\n[ \t]*1[.、]\s*|^关于「", "", entry["body"])
    return re.split(r"」[，,]我的决定|[？?：:\n]", text, maxsplit=1)[0][:54].strip() or entry["title"]


def readable(text: str, size: int = 180) -> str:
    """按原文顺序保留完整短句。人读的摘要避免切进表格、代码或长链接。"""
    kept: list[str] = []
    for raw in own_words(text).splitlines():
        line = raw.strip()
        if not line or re.match(r"^(?:\||#{1,6}\s+|\[开工(?:通过|退修)|[-=]{3,}$)", line):
            continue
        line = re.sub(r"\[([^\]]+)\]\([^\n)]+\)", r"\1", line)
        line = re.sub(r"\*\*|__|\x60", "", line)
        line = re.sub(r"^(?:[-*]\s+|公开判断\s*[:：]\s*)", "", line)
        if len(line) < 4 or re.fullmatch(r"目标复核[（(].{1,36}[)）]", line):
            continue
        for phrase in re.split(r"(?<=[。！？])", line):
            phrase = phrase.strip()
            if not phrase:
                continue
            if len(" ".join([*kept, phrase])) > size:
                return " ".join(kept) if kept else phrase[: size - 1] + "…"
            kept.append(phrase)
    return " ".join(kept)


def roadmap(
    room: Json, entries: list[Json], messages: list[Json], validity: Validity, flow: Json | None = None
) -> Json:
    rules = room["settings"]["free_rules"]
    active = {e["id"]: e for e in entries if e["status"] == "active"}
    automatic = bool(flow and (flow["active"] or flow["phase"] in ("quota", "permission", "paused")))
    selected = rules["until_goal"] and room["settings"]["rotation"] == "free" and not automatic
    ids = rules["goal_ids"] if selected else []
    stages = [i for i in ids if i in active and active[i]["kind"] == "stage"]
    lost = [i for i in ids if i not in stages]
    uses: Counter[int] = Counter()
    last = {}
    for m in messages:
        info = m.get("contextInfo") or {}
        layers = info.get("layers") or {}
        included = set(info.get("memories") or [*layers.get("fixed", []), *layers.get("expanded", [])])
        for k in included:
            last[k] = m["id"]
        uses.update(included)
    for e in entries:
        e["displayTitle"] = short_title(e)
        e["usedIn"] = uses[e["id"]]
        e["lastUse"] = last.get(e["id"])
    checkpoints: dict[str, Json] = {}
    past_dispatch = False
    for m in reversed(messages):
        mid = m["id"]
        if m["kind"] in ("task", "report"):
            past_dispatch = True
        if mid in validity.old_messages or m["state"] in (
            "deferred",
            "merge_failed",
            "unsent",
        ):
            continue
        kind = m["kind"]
        step = m.get("step") or {}
        if kind == "resolution" and m["state"] == "decided" and mid not in validity.revised_sources:
            key = "决定"
        elif kind in ("text", "reply") and m["author"] == "user":
            if "决定" in checkpoints:
                continue
            key = "最近留言"
        elif kind == "report":
            key = "工作回报"
        elif kind == "discussion":
            key = "讨论文档"
        elif (
            kind == "text"
            and m["author"] in AGENTS
            and (step.get("briefReviewer") or "复核" in step.get("label", ""))
        ):
            key = "复核意见"
        elif kind == "brief" and not past_dispatch and m.get("briefStatus") not in ("superseded", "revise"):
            key = "开工稿"
        else:
            continue
        if key in checkpoints:
            continue
        content = m["title"] if kind in ("brief", "discussion") else m["body"]
        if key == "决定":
            content = re.sub(r"^我的逐项决定[^\n]*\n|^关于「|选择第 \d+ 项", "", content)
            content = re.sub(r"」[，,]我的决定是", " → ", content)
            content = re.sub(r"([?？])[ \t]*[：:]", r"\1 → ", content)
        content = readable(content) or m["title"] or ("查看原文" if kind != "text" else "")
        if not content or sensitive(content):
            continue
        verdict = (
            {
                "goal_blocked": "目标受阻",
                "goal_unclear": "结论待核实",
                "goal_stalled": "进度停滞",
                "goal_limit": "已达复核上限",
                "goal_paused": "目标变更",
                "goal_done": "阶段目标已达成",
                "long_goal_done": "长期目标已达成",
                "approved": "复核通过",
            }.get(step.get("ending", ""), "")
            if key == "复核意见"
            else ""
        )
        checkpoints[key] = {
            "id": mid,
            "author": m["author"],
            "kind": kind,
            "label": key,
            "text": redact((verdict + " · " if verdict else "") + content),
            "verdict": verdict,
            "created": m["created"],
        }
        if len(checkpoints) >= 6:
            break
    return {
        "goalText": flow["goal"] if flow and automatic else rules["goal_text"] if selected else "",
        "automaticGoal": automatic,
        "goals": [i for i, e in active.items() if e["kind"] == "goal"],
        "stages": stages,
        "missing": lost,
        "checkpoints": list(checkpoints.values()),
        "fixed": sum(bool(r["pinned"]) for r in active.values()),
        "lookup": sum(not r["pinned"] for r in active.values()),
        "pending": [r["id"] for r in entries if r["status"] == "pending"],
        "conflicts": [r["id"] for r in active.values() if r.get("checkAgainst")],
    }


def handover(
    room: Json,
    entries: list[Json],
    summary: Json,
    messages: list[Json],
    flow: Json | None,
    card: Json | None,
) -> str:
    """给新会话的接手提要。只摘录用户决定和可定位的证据，未验收的工作保留状态。"""

    def excerpt(text: str, size: int = 150) -> str:
        return " ".join(digest(redact(text), size).split())

    head = [
        f"# {room['name']} · 交接摘要",
        f"生成于 {datetime.now():%Y-%m-%d %H:%M}。以下是历史记录节选，请回原讨论核对，不继承执行、外发或付费授权。",
    ]
    goals = []
    active = [e for e in entries if e["status"] == "active"]
    if summary["goalText"]:
        goals.append(
            ("全自动目标" if summary["automaticGoal"] else "本轮目标")
            + " · "
            + excerpt(summary["goalText"], 250)
        )
    for e in active:
        if e["id"] in summary["stages"] or (e["kind"] == "goal" and not summary["automaticGoal"]):
            goals.append(f"{KINDS[e['kind']]} M{e['id']} · {excerpt(e['body'])}")
    evidence = []
    for item in summary["checkpoints"]:
        if item["label"] not in ("最近留言", "开工稿"):
            evidence.append(f"{item['label']} #{item['id']} · {LABELS[item['author']]} · {item['text']}")
    if card and card["status"] != "superseded":
        state = {"ready": "可派发，尚未执行", "review": "等待复核", "revise": "待修订，不可派发"}[
            card["status"]
        ]
        reason = f"，依据 #{card['source']}" if card.get("source") else ""
        evidence.insert(0, f"开工稿 #{card['id']} · {excerpt(card['title'], 100)}（{state}{reason}）")
    blocks = []
    review = next((c for c in summary["checkpoints"] if c["label"] == "复核意见"), None)
    if (
        review
        and review["verdict"]
        and review["verdict"] not in ("复核通过", "阶段目标已达成", "长期目标已达成")
        and not any(
            m["id"] > review["id"] and m["kind"] in ("task", "report", "resolution") for m in messages
        )
    ):
        blocks.append(f"上次复核显示{review['verdict']}，详见 #{review['id']}")
    if flow and flow["phase"] in ("quota", "permission", "paused"):
        blocks.append("全自动已暂停 · " + excerpt(flow["reason"] or "需用户处理"))
    for m in messages:
        if m["state"] == "pending" and m.get("decision"):
            d = m["decision"]
            number = len(d.get("questions") or [d])
            label = "待审批" if d.get("approval") else "开工提问" if d.get("workTask") else "待决定"
            blocks.append(f"{label} #{m['id']} · {number} 项，尚未确认")
        elif m["kind"] == "task" and m["state"] == "running":
            blocks.append(f"开工 #{m['id']} 仍在执行，等回报后再核对")
    if summary["missing"]:
        blocks.append("阶段目标已变更，请重新核对")
    if summary["conflicts"]:
        blocks.append("待核对的记忆 · " + "、".join(f"M{i}" for i in summary["conflicts"]))
    if summary["pending"]:
        blocks.append(f"另有 {len(summary['pending'])} 条记忆建议未确认，不作为要求")
    guide = [
        f"M{e['id']} · {excerpt(short_title(e), 44)}"
        for e in active
        if e["pinned"]
        and e["kind"] in ("rule", "reference")
        and e["basis"] in ("user", "team", "background")
    ]
    for label, items, limit in (
        ("目标", goals, 4),
        ("还需处理", blocks, 6),
        ("进展与依据", evidence, 5),
        ("优先回查", guide, 6),
    ):
        if items:
            head.extend(["", f"## {label}", *["- " + s for s in items[:limit]]])
            if len(items) > limit:
                head.append(f"- 另有 {len(items) - limit} 项，请查看本群进展和讨论手册")
    if not any((goals, evidence, blocks, guide)):
        head.extend(["", "本群还没有可用于交接的目标、决定或成果。"])
    return redact("\n".join(head)) + "\n"


def handbook(room: Json, entries: list[Json], summary: Json, library: list[Json], rules: str) -> str:
    """输出便于新会话定位的摘要、出处与生效正文，待确认项不进入执行要求。"""
    active = [e for e in entries if e["status"] == "active"]
    lines = [
        f"# {room['name']} · 讨论手册",
        "",
        "仅供本次项目讨论参考。按原话核对事实，当前用户指令优先。此手册不授予付费、工具或执行权限。",
        "",
        "## 当前目标与进展",
    ]
    targets = [e for e in active if e["kind"] == "goal" or e["id"] in summary["stages"]]
    for e in targets:
        lines.append(f"- {KINDS[e['kind']]} M{e['id']} · {e['title']}")
    goal = summary["goalText"]
    if goal:
        lines.append(("- 全自动目标 · " if summary["automaticGoal"] else "- 讨论目标 · ") + goal)
    for item in summary["checkpoints"]:
        if (
            item["kind"] in ("report", "text", "brief", "discussion", "resolution")
            and item["label"] != "最近留言"
        ):
            lines.append(
                f"- {item['label']} #{item['id']} · {LABELS[item['author']]}　{' '.join(item['text'].splitlines())}"
            )
    if not targets and not goal and not any(i["label"] != "最近留言" for i in summary["checkpoints"]):
        lines.append("尚未记录目标或讨论进展。")
    if summary["missing"]:
        lines.append("- 选定的阶段目标已有变化，请在本群重新核对。")
    if summary["conflicts"] or summary["pending"]:
        lines.extend(["", "## 待核对"])
        for e in active:
            if e.get("checkAgainst"):
                refs = "、".join(f"M{i}" for i in e["checkAgainst"])
                lines.append(
                    f"- M{e['id']} 提及对 {refs} 的修订。冲突部分以用户较新决定为准，其余条款待核对。"
                )
        if summary["pending"]:
            lines.append(f"- 另有 {len(summary['pending'])} 条记忆建议尚未确认，未列入本手册。")
    if rules:
        lines.extend(["", "## 本群约定", rules])
    for kind, label in KINDS.items():
        group = [e for e in active if e["kind"] == kind]
        if not group:
            continue
        lines.extend(["", f"## {label}"])
        for e in group:
            refs = "、".join(f"#{i}" for i in e["sources"])
            mode = "每轮提供" if e["pinned"] else "按需参考"
            info = [mode, e["attribution"]]
            if refs:
                info.append(f"来源 {refs}")
            if e.get("file"):
                info.append(f"资料 #{e['file']}")
            if e.get("checkWith"):
                info.append("适用范围待核对")
            if e.get("coexists"):
                info.append("已确认并存 " + "、".join(f"M{i}" for i in e["coexists"]))
            lines.extend(
                [
                    "",
                    f"### M{e['id']} · {short_title(e)}",
                    " · ".join(info),
                    "",
                    e["body"],
                ]
            )
    materials = [d for d in library if d.get("category") == "material" and not d.get("historical")]
    if materials:
        lines.extend(
            [
                "",
                "## 用户材料索引",
                *[f"- 资料 #{d['id']} · {d['name']}" for d in materials],
            ]
        )
    return redact("\n".join(lines).strip()) + "\n"
