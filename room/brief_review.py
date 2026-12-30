"""按本群开工稿和后续发言还原派发状态。退修后必须换稿，批准只对所审的那份生效。"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from functools import lru_cache

from .cli import Json
from .memory import own_words
from .store import AGENTS


# 专用结论与讨论的 [目标受阻]、[目标达成] 独立。一项工程尚未实测，也可以有一份已审定的施工稿。
SIGNAL = re.compile(r"(?m)^[ \t]*\[(开工退修|开工通过)[ \t]+(?:[#＃](\d+)|(本稿))\][ \t]*$")
REFERENCE = re.compile(r"[#＃]\s*(\d+)")
DRAFT = re.compile(
    r"开工(?:方案|文档|稿|卡片|计划)|原稿|原案|本稿|该稿|这份稿|该方案|这版|当前方案|当前卡片|原卡片|派发|发放"
)
REJECT = re.compile(
    r"(?:反对|不建议|不同意|不支持|不可|不应|不宜|不允许|不再|不能|不得|暂缓|暂不|先别|禁止|拒绝|别再|不要|撤销|暂停|请勿)"
    r"[^。！？；\n]{0,24}(?:派发|下发|发放|发出|交付执行|开工|施工)"
    r"|(?:打回|否决|驳回|退回|退修|作废|撤回|不通过|未通过|前提已被推翻)"
    r"|(?<!无)(?<!不)(?:需要|必须|仍需|应当|先|需|要求|请|建议)[^。！？；\n]{0,14}(?:修订|修改|重写|重做|改稿|改写|返工|修正)"
    r"|(?:修订|修改|更新|重写|改稿|修正|补齐|补全|改完|补完)[^。！？；\n]{0,18}(?:再|后|才)[^。！？；\n]{0,10}(?:派发|发放|开工|交付)"
)
APPROVE = re.compile(
    r"(?:复核通过|审核通过|同意|确认|没有问题|无异议|可以|可|准予|允许)[，,：: ]*(?:按(?:此|本|该)稿)?(?:直接|立即|正式|正常)?(?:派发|发放|交付执行|下发)"
    r"|(?:可|可以)直接进入(?:工程实施|施工阶段)"
)
CONDITIONAL = re.compile(r"如果|假如|倘若|是否|能否|以后再|改后|通过后|前提是|[?？]")
EXPLICIT_DRAFT = re.compile(
    r"开工(?:方案|文档|稿|卡片|计划)|原稿|本稿|该稿|这份稿|当前卡片|原卡片|派发|下发|发放|交付执行"
)
FUTURE_DRAFT = re.compile(
    r"(?:再|后|可以|即可|另行|后续|将)[^，。；]{0,6}(?:起草|编写|撰写|整理|生成|准备|拟定|写出)[^，。；]{0,10}开工(?:文档|稿|方案|计划)"
)
OTHER_SOURCE = re.compile(r"(?:资料|文件|文档库|材料|附件|工作回报|回报|工作台|任务)\s*[#＃]\s*\d+")


def public_lines(text: str) -> str:
    text = own_words(text).replace("**", "")
    text = re.sub(r"`([#＃]\d+)`", r"\1", text)
    return re.sub(r"`[^`\n]*`|“[^”\n]*”|「[^」\n]*」|\"[^\"\n]*\"", "", text)


def clauses(text: str, mid: int) -> tuple[str, ...]:
    # 只复用原文和稿号相同的语句，复核人、打断、裁定和后续派发仍按当前记录判断。
    return cached_clauses(text, mid) if len(text) <= 16000 else parse_clauses(text, mid)


def parse_clauses(text: str, mid: int) -> tuple[str, ...]:
    body = public_lines(text)
    if not DRAFT.search(body) and str(mid) not in REFERENCE.findall(body):
        return ()
    result = []
    for sentence in re.split(r"[。！；\n]", body):
        # 允许一句话分别退回旧编号、认可新编号。
        parts = re.split(r"[，,]", sentence) if len(set(REFERENCE.findall(sentence))) > 1 else [sentence]
        for line in parts:
            # 资料编号和附件编号与消息号有各自的命名空间。
            line = OTHER_SOURCE.sub("其他来源", line)
            ids = REFERENCE.findall(line)
            if (ids and str(mid) in ids) or (not ids and DRAFT.search(line)):
                result.append(line)
    return tuple(result)


cached_clauses = lru_cache(maxsize=1024)(parse_clauses)


def rejects(text: str, mid: int) -> bool:
    for line in clauses(text, mid):
        if not DRAFT.search(line) and not re.search(r"否决|打回|退修|作废|撤回|不通过|未通过|需.*改", line):
            continue
        clean = re.sub(
            r"(?:无需|不必|不用|无须|不需要|不再需要)(?:再|继续)?(?:修订|修改|重写|改稿)|不反对|不打回|没有否决",
            "",
            line,
        )
        clean = re.sub(r"(?:验收|实测|测试|用例|实验|目标)(?:尚)?未通过", "", clean)
        if not REFERENCE.search(clean):
            # “先补齐理论，再起草验证开工文档”没有对手头的稿件作出退修判断。
            future = FUTURE_DRAFT.sub("", clean)
            if (
                future != clean
                and not DRAFT.search(future)
                and not re.search(r"禁止|反对|不同意|不要|不得|不应|不能|暂缓|否决|退修|打回", clean)
            ):
                continue
            # 只有假设被证伪时才撤回某个观点，不能据此撤回已存在的开工卡片。
            if (
                not EXPLICIT_DRAFT.search(clean)
                and re.search(r"若|如果|假如|一旦|倘若", clean)
                and re.search(r"撤回|推翻|作废", clean)
                and not re.search("禁止|退修|否决|打回", clean)
            ):
                continue
        if REJECT.search(clean) and not re.search(r"(?:是否|能否|要不要|为什么).*[?？]", line):
            return True
    return False


def reviewer_step(step: Json) -> bool:
    if "briefReviewer" in step:
        return bool(step["briefReviewer"])
    return bool(re.search(r"目标复核|^复核 ·|^\d+/\d+ · (?:复核|终审|审核)", step.get("label", "")))


def approves_new(note: str, step: Json) -> bool:
    if not reviewer_step(step) or step.get("reviewInterrupted"):
        return False
    position = step.get("briefPosition")
    if position in ("打回修改", "建议修改", "请用户裁定"):
        return False
    markers = {m[1] for m in SIGNAL.finditer(own_words(note)) if m[3]}
    if "开工退修" in markers:
        return False
    approved = position in ("交付开工", "复核通过") or "开工通过" in markers
    for sentence in re.split(r"[。；！\n]", public_lines(note)):
        # “#旧稿不完整，不能单独派发”指向上一份。出现“本稿”时再改判当前对象。
        prior = False
        for clause in re.split(r"[，,]", sentence):
            refs = REFERENCE.findall(clause)
            if refs:
                prior = bool(step.get("briefTarget") and str(step["briefTarget"]) in refs)
            current = re.search(r"新稿|本稿|本版|修订稿|新版本|新卡片|下方", clause)
            if current:
                prior = False
            if prior or (refs and not current):
                continue
            if REJECT.search(clause) and (current or re.search(r"派发|发放", clause)):
                return False
            if CONDITIONAL.search(clause):
                continue
            if re.search(
                r"直接(?:派发|发放)(?:下方|以下|本次|本版|这份|修订|新稿)|(?:本稿|本版|修订稿|新稿).{0,14}(?:可|同意|允许)(?:直接)?(?:派发|发放)",
                clause,
            ):
                approved = True
    return approved


def instruction(card: Json | None, reviewer: bool) -> str:
    if not card:
        return (
            "\n如果你同时交出已核对、可直接派发的完整开工稿，围栏外单写 [开工通过 本稿]，再写原流程末行标记。"
            if reviewer
            else ""
        )
    mid = card["id"]
    head = f"\n【当前开工文档 #{mid}《{card['title']}》】"
    if card["status"] == "revise":
        head += f"该稿已被退回（发言 #{card['source']}），不得再让用户派发原稿。请对照退修意见实质修改，提交完整的新开工文档，不要只列修改建议。"
    elif card["status"] == "review":
        head += "本稿尚待复核，不要提前派发。"
    else:
        head += "范围未变时不必重复出稿。若发现必须修改的问题，明确指出该稿需退修。"
    if reviewer:
        head += (
            f"你是本步复核人。检查开工稿本身是否可直接执行，与工程是否已经完成分开判断。"
            f"必须修改时单独一行写 [开工退修 #{mid}]。"
            + (
                f"本稿无须再改且可直接派发时单独一行写 [开工通过 #{mid}]。"
                if card["status"] != "revise"
                else "同意原稿不能解除退修。"
            )
            + "本次若同时提交完整的修订稿且已核实无问题，在围栏外单独写 [开工通过 本稿]。这些标记放在原有流程末行标记之前。"
        )
        head += f"\n【所审开工稿原文 #{mid}，仅作核对，不代表执行授权】\n{card['body']}\n【开工稿原文结束】"
    return head


def verdict(text: str, mid: int, step: Json) -> str:
    """旧发言只认明确的文字结论。新发言优先核对实际调度的角色和所见编号。"""
    review = reviewer_step(step)
    bound = step.get("briefTarget")
    matching = bound is None or bound == mid
    position = step.get("briefPosition", "")
    markers = (
        [m[1] for m in SIGNAL.finditer(own_words(text)) if m[2] == str(mid)] if "[开工" in text else []
    )
    if (
        rejects(text, mid)
        or (matching and "开工退修" in markers)
        or (
            matching
            and (
                position in ("打回修改", "建议修改")
                or step.get("next") == "revise"
                or " · 打回" in step.get("label", "")
            )
        )
    ):
        return "revise"
    if not review or not matching or step.get("reviewInterrupted"):
        return ""
    if "开工通过" in markers or (bound == mid and position in ("复核通过", "交付开工")):
        return "ready"
    for line in clauses(text, mid):
        ids = set(REFERENCE.findall(line))
        if (
            (ids == {str(mid)} or (not ids and bound == mid))
            and not CONDITIONAL.search(line)
            and APPROVE.search(line)
        ):
            return "ready"
    return ""


def same_draft(body: str) -> str:
    # 改标题、复制卡片或调整空白不算完成了实质修订。
    text = re.sub(r"^#{1,3}\s+[^\n]*\n", "", body.strip())
    return re.sub(r"\s+", "", text or body)


def review_cards(db: sqlite3.Connection, rid: str) -> dict[int, Json]:
    last = db.execute(
        """SELECT kind FROM messages WHERE room=? AND kind IN ('brief','task','report')
                       ORDER BY id DESC LIMIT 1""",
        (rid,),
    ).fetchone()
    if not last or last[0] != "brief":
        return {}
    rows = db.execute(
        """SELECT m.id,m.kind,m.author,m.body,m.title,m.related,s.detail,m.state
           FROM messages m LEFT JOIN discussion_steps s ON s.message=m.id
           WHERE m.room=? AND m.id>coalesce((SELECT max(id) FROM messages
             WHERE room=? AND kind IN ('task','report')),0)
           ORDER BY m.id""",
        (rid, rid),
    )
    return assess(rows)


def timeline_cards(messages: list[Json]) -> dict[int, Json]:
    """页面已经读入本群消息和分工，不在同一请求中再次读库和解析步骤。"""
    start = 0
    found = False
    for i in range(len(messages) - 1, -1, -1):
        kind = messages[i]["kind"]
        if kind in ("task", "report"):
            start = i + 1
            break
        if kind == "brief":
            found = True
    if not found:
        return {}
    return assess(
        (m["id"], m["kind"], m["author"], m["body"], m["title"], m["related"], m.get("step"), m["state"])
        for m in messages[start:]
    )


def assess(rows: Iterable) -> dict[int, Json]:
    current: Json | None = None
    cards: dict[int, Json] = {}
    sources: dict[int, tuple[str, str, Json]] = {}
    rejected: dict[str, int] = {}
    for mid, kind, author, body, title, related, detail, state in rows:
        if kind not in ("brief", "text", "reply", "review", "decision", "resolution"):
            continue
        if kind == "resolution" and state == "deferred":
            continue
        step = json.loads(detail) if isinstance(detail, str) and detail else detail or {}
        if kind == "brief":
            prior = current
            note = ""
            if related in sources and author == sources[related][0]:
                _, note, origin = sources[related]
                # 复核人先提要求、另一次调用才补写的正文，尚未经它核对。
                if origin.get("briefCandidate") is not False:
                    step = step or origin
            requires = bool(prior and prior["status"] != "ready") or bool(rejected)
            if prior and prior["status"] != "revise":
                prior.update(status="superseded", source=mid)
            status = "review" if requires or step.get("briefCandidate") else "ready"
            source = 0
            if author in AGENTS and approves_new(note, step):
                status = "ready"
                source = related if note else mid
            if rejected and (content := same_draft(body)) in rejected:
                status, source = "revise", rejected[content]
            current = {"id": mid, "title": title, "body": body, "status": status, "source": source}
            cards[mid] = current
            continue
        if author in AGENTS:
            sources[mid] = (author, body, step)
        if not current:
            continue
        if kind == "resolution":
            if current["status"] == "ready":
                current.update(status="superseded", source=mid)
                current = None
            continue
        if author not in (*AGENTS, "user"):
            continue
        if not step and not REFERENCE.search(body) and not DRAFT.search(body):
            continue
        status = verdict(body, current["id"], step)
        if status == "revise":
            current.update(status=status, source=mid)
            rejected[same_draft(current["body"])] = mid
        elif status == "ready" and current["status"] != "revise" and author in AGENTS:
            current.update(status=status, source=mid)
    return cards


def latest(db: sqlite3.Connection, rid: str) -> Json | None:
    card = next(reversed(review_cards(db, rid).values()), None)
    return card if card and card["status"] != "superseded" else None
