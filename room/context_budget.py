"""按发言职责分配可变上下文。用户原话、现行目标和固定记忆独立保留。"""

from dataclasses import dataclass
from difflib import unified_diff
import re


@dataclass(frozen=True)
class Budget:
    role: str
    recent: int
    history: int
    project: int
    work: int
    report: int


def budget_for(role: str, detailed: bool = True) -> Budget:
    if re.search("复核|审核|评审|终审|核验|验收|审查", role):
        b = Budget("复核", 6600, 3800, 3400, 3600, 7600)
    elif re.search("建议|质疑|反例|旁听|顾问|评论", role):
        b = Budget("建议", 4800, 1900, 2200, 2000, 3600)
    elif re.search("主提|主设|主持|架构|提出|修订|整理", role):
        b = Budget("主提", 9200, 3200, 4200, 3300, 6200)
    else:
        b = Budget("讨论", 7000, 2600, 3200, 2600, 5000)
    if detailed:
        return b
    return Budget(
        b.role, b.recent * 2 // 3, b.history * 2 // 3, b.project * 2 // 3, b.work * 2 // 3, b.report * 2 // 3
    )


IMPORTANT = re.compile(
    r"未完成|未解决|未通过|未验证|未运行|未执行|尚未|受阻|失败|不通过|冲突|风险|限制|疑问|反例|阻断|"
    r"退修|打回|待确认|待验证|下一步|验收|变更|修订|差异|证据|结论|预算|禁止|不得|必须|error|failed",
    re.I,
)


def digest(text: str, limit: int) -> str:
    """用首尾和中间的风险、验收原句做可追溯节选，不生成新的事实。"""
    if len(text) <= limit:
        return text
    if limit < 60:
        return text[:limit]
    head, tail = limit * 4 // 10, limit // 4
    gap = "\n…\n"
    rest = limit - head - tail - len(gap) * 2
    middle = text[head:-tail]
    evidence = []
    for line in middle.splitlines():
        hit = IMPORTANT.search(line)
        if not hit or rest < 40:
            continue
        left = max(0, hit.start() - min(50, rest // 3))
        piece = line[left : left + min(240, rest)].strip()
        if piece and piece not in evidence:
            evidence.append(piece)
            rest -= len(piece) + len(gap)
        if rest < 40:
            break
    return gap.join([text[: head if evidence else limit - tail - len(gap)], *evidence, text[-tail:]])


def brief_changes(messages: list, current: int) -> tuple[int, str] | None:
    """只比较同一轮派发前的两个稿件，不能把上一次工程的内容当作本稿的改动。"""
    new = None
    for m in reversed(messages):
        if m["kind"] in ("task", "report"):
            break
        if m["kind"] != "brief":
            continue
        if m["id"] == current:
            new = m
        elif new:
            changes = unified_diff(m["body"].splitlines(), new["body"].splitlines(), n=0, lineterm="")
            text = "\n".join(
                line
                for line in changes
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
            )
            if text:
                return m["id"], digest(text, 850)
            break
    return None
