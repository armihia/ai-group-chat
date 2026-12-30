"""区分发言中的开工稿、讨论材料与需要工程接手的复核结论。"""

from __future__ import annotations

import re
from functools import lru_cache

from .archive import document_block, title_from
from .brief import MAX_BODY
from .memory import own_words
from .brief_review import rejects

SHARING_HINT = (
    "【开工稿的材料与费用】用户允许执行者在任务所需的 CLI、模型、API 之间共享非凭证材料。"
    "代码、文档、实际画面、选项、记忆与复核材料均可用。不得发送密钥、密码等凭证。"
    "不要从旧文档继承材料禁令，也不要把单次空样例连通性测试的输入要求扩展到正式任务。"
    "计费接口与预算另列。讨论中不执行这些操作。"
)

CHAT_HINT = """【把开工文档交给用户】
当本轮方案已经明确，下一步需要项目改代码、跑测试或交回工程证据时，主动把可独立派发的完整开工文档交给用户。不要只分派口头任务、让用户手动复制或等用户再索要。
用户直接索要开工稿时也这样做。仍待讨论、缺用户决定或外部材料、只要求解释或复核报告、用户要求暂不出稿时不要生成。同一范围已有待派发稿或正在执行时不要重复出稿。
简短说明放在外面。用单独一个标为「开工文档」的 Markdown 围栏，第一行是 # 项目名与任务名。文档不受聊天字数限制。保留用户最新裁定和禁区，写清工作范围、步骤、验收证据和交付件。不要把建议写成授权，未实测不能写已通过。
AI群会把正文保存成可交付的开工文档卡片。只有用户能选择项目并确认派发。不要声称已经执行。若本轮有复核标记，放在围栏外最后一行。"""

BRIEF_HINT = """把讨论整理成可直接交付给其他项目的 Markdown 开工文档。第一行用 # 写任务标题。
写明目标、最新用户裁定及其消息编号、范围与禁区、具体工作、逐项验收方式与证据、交付件、待确认分歧。
用户已明确修改的范围以新裁定为准，不要照抄旧文档中已被替代的待确认条件。仍未开放的权限保持禁止。
不得把 AI 建议当成用户授权，不能将讨论结果当成实测结果。仅输出文档正文，不用外层围栏。"""

LABELS = ("开工文档", "开工稿", "brief")
HEADING = re.compile(r"^#{1,3}[ \t]+([^\n]+)\n")
TITLE = re.compile(r"开工(?:文档|方案|稿|任务书)|工程(?:开工单|任务书)")
EXAMPLE = re.compile(r"示例|举例|模板|样例|格式演示|如何(?:写|生成)|为什么|怎么写|复核意见|目标复核|[？?]")
STREAM = re.compile(
    r"(?im)^(?: {0,3}(?:`{3,}|~{3,})[ \t]*(?:开工文档|开工稿|brief)[ \t]*\r?$|"
    r"(?: {0,3}(?:`{3,}|~{3,})[ \t]*(?:讨论文档|md|markdown)?[ \t]*\r?\n)?"
    r"#{1,3}[ \t]+[^\n]{0,150}开工(?:文档|方案|稿|任务书))"
)


def request_kind(text: str) -> str:
    line = re.sub(r"`[^`]*`|“[^”]*”|「[^」]*」|\s+", "", own_words(text))
    if re.search(
        r"开工(?:文档|方案|稿).{0,12}(?:讨论文档|讨论库)|(?:如何|怎么|为什么|为啥|示例|模板)[^。？?]{0,15}开工文档",
        line,
    ):
        return "skip"
    if re.search(
        r"只(?:需|要)?(?:讨论|解释|审查|复核|分析|看看)|(?:不要|不必|不用|无需|先不|暂不|别|禁止|取消|不需要).{0,14}开工(?:文档|稿|方案)|开工(?:文档|稿|方案).{0,8}(?:别写|先不|暂不|不用|不要)",
        line,
    ):
        return "skip"
    if (
        TITLE.search(line)
        and not EXAMPLE.search(line.rstrip("？?").split("？")[-1])
        and re.search(
            r"(?:给我|提供|写|生成|整理|出具|起草|提交|制作|形成|需要|做一[份个]|出一[份个])(?:一?[个份版下]|正式|新的|完整的?|可执行的?){0,4}开工(?:文档|稿|方案)|开工(?:文档|稿|方案).{0,8}(?:给我|发来|交给我)",
            line,
        )
    ):
        return "request"
    return ""


def titled(body: str) -> bool:
    heading = HEADING.match(body)
    return bool(heading and TITLE.search(heading[1]) and not EXAMPLE.search(heading[1]))


def complete_document(body: str) -> bool:
    return bool(HEADING.match(body) and body.partition("\n")[2].strip() and len(body) <= MAX_BODY)


def split_brief(text: str, requested: bool = False) -> tuple[str, str] | None:
    """返回外围发言和正文。普通 Markdown 及讨论文档须另有开工语义。"""
    if not requested and "开工" not in text and "工程任务书" not in text and "brief" not in text:
        return None
    return _extract(text, requested)


@lru_cache(maxsize=64)
def _extract(text: str, requested: bool) -> tuple[str, str] | None:
    body = text.strip()
    note = ""
    block = document_block(text, (*LABELS, "讨论文档", "markdown", "md", ""))
    if block:
        label, article, note = block
        marked = label in LABELS
        if not marked and not (titled(article.strip()) or (requested and HEADING.match(article.strip()))):
            return None
        body = article.strip()
        if re.search(r"(?:仅作示例|以下是示例|格式示例|模板如下|不要提交|不要保存)", note):
            return None
    elif not titled(body) and not (
        requested
        and body.startswith("# ")
        and complete_document(body)
        and re.search(r"目标|验收|交付|工作范围", body)
    ):
        # 普通前言后直接贴出的开工稿也可提取，但不能把代码或引用内的标题当正文。
        lead, separator, rest = body.partition("\n# ")
        if (
            not separator
            or "```" in body
            or "~~~" in body
            or not titled("# " + rest)
            or EXAMPLE.search(lead)
            or lead.startswith(">")
        ):
            return None
        note, body = lead.strip(), "# " + rest
    if not body or len(body) > MAX_BODY or EXAMPLE.search(body.splitlines()[0]):
        return None
    if body.startswith("#") and not body.partition("\n")[2].strip():
        return None
    return note, body


def brief_title(body: str, room: str) -> str:
    return title_from(body) if HEADING.match(body) else (room + " · 开工文档")[:100]


def references_pending(text: str, mid: int) -> bool:
    """只给明确提及本群待派发编号的发言加快捷入口。"""
    marker = rf"[#＃]\s*{mid}(?!\d)"
    if not re.search(marker, text) or rejects(text, mid):
        return False
    for sentence in re.split(r"[。！？；\n]", own_words(text).replace("**", "").replace("`", "")):
        if re.search(r"不要|暂不|先别|禁止|取消|无需派发|不应派发|尚不能|已派发", sentence):
            continue
        if re.search(
            rf"(?:待派发|派发|发放|交付执行|请[^。]*?打开).{{0,28}}{marker}|{marker}.{{0,36}}(?:派发|发放|交付执行)",
            sentence,
        ):
            return True
    return False


def needs_engineering(answer: str, ending: str = "") -> bool:
    """复核已卡在明确的工程行动时，允许由原发言成员补交一次。"""
    text = own_words(answer).replace("**", "")
    if re.search(
        r"等待用户(?:拍板|授权|选择|裁定)|尚未获(?:得)?授权|尚未确定范围|(?:不需要|无需|暂不|不能)(?:进行)?(?:工程交付|施工|开工|实施)",
        text,
    ):
        return False
    if re.search(
        r"(?:可直接|应当|需要|可以|下一步|请用户|请你).{0,16}(?:派发|交给|转交).{0,18}(?:施工|实施|工程|执行|开发|改代码)|(?:已具备|可以进入|应当进入|足以进入|转入)(?:工程实施|工程验证|施工|开发阶段)",
        text,
    ):
        return True
    if ending != "goal_blocked":
        return False
    return bool(
        re.search(
            r"工程(?:交付|实现|改动|修改|实施|任务|施工|验证)|改(?:动|写)?(?:生产)?代码|修改生产入口|提交.{0,10}(?:补丁|代码改动)|项目内.{0,12}(?:实现|修改|运行)",
            text,
        )
    )
