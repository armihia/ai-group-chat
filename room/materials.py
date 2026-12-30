"""在本群用户资料中找出与当前话题相关的原文，保留字符位置和 PDF 页码。"""

from __future__ import annotations
import re
from .cli import Json
from .library_reader import PDF_PAGE, pdf_pages
from .validity import FILE_LABELS, numbered_references, references


PAGE_SPAN = r"\d{1,6}(?:(?:\s*页)?\s*[~～\-–—至到]\s*(?:第\s*)?\d{1,6})?"
PAGE_REQUEST = re.compile(
    rf"(?<![\d#＃])(?:第\s*)?({PAGE_SPAN}(?:\s*[、,，和与及]\s*(?:第\s*)?{PAGE_SPAN})*)\s*页"
    rf"|\b(?:pp?|pages?)\.?\s*({PAGE_SPAN})\b",
    re.I,
)
SKIP_FILE = re.compile(
    r"(?:忽略|排除|跳过|不用|(?:不要|别|不再|暂不|请勿|不必|禁止|不)(?:再|继续)?"
    r"(?:读|看|查阅|查|用|使用|参考|引用|考虑|加载|依据|带上|带|附上|包含|纳入))"
    r"\s*(?:之前的?|旧的?|我的|那份|这份|以下|文档)?\s*$"
)


def excluded_files(text: str) -> set[int]:
    """只处理明确排除的文件编号，不能把「不要只看」当成「不要看」。"""
    omitted: set[int] = set()
    previous = 0
    skip = False
    for match, label in numbered_references(text):
        before = text[previous : match.start()]
        previous = match.end()
        if label and label not in FILE_LABELS:
            skip = False
            continue
        skip = bool(SKIP_FILE.search(before) or (skip and re.fullmatch(r"[\s、,，和与及]+", before)))
        fid = int(match[2])
        if skip:
            omitted.add(fid)
        else:
            omitted.discard(fid)
    return omitted


def focused_only(text: str, pages: bool = False) -> bool:
    return bool(
        (
            pages
            or re.search(r"只(?:看|查|读|用|参考|依据|分析)|仅(?:限|看|用|参考|根据)|对比|比较|对照", text)
        )
        and not re.search(
            r"不要只|不只|不仅|其他(?:材料|资料|文档)|其它(?:材料|资料|文档)|也参考|另参考", text
        )
    )


def page_requests(
    text: str, focused: list[int] | None = None, notices: list[str] | None = None
) -> dict[int, list[tuple[int, int]]]:
    """页码跟随本句指明的资料号。单独引用一份文件时可以只写页码。"""
    requests: dict[int, list[tuple[int, int]]] = {}
    excluded = excluded_files(text)
    fallback = [fid for fid in focused or [] if fid not in excluded]
    selected: list[int] | None = None
    offset = 0
    for match in PAGE_REQUEST.finditer(text):
        segment = text[offset : match.start()]
        offset = match.end()
        if re.search(r"(?:共计?|共有|总计|合计|一共|全文有|[#＃])\s*$", segment):
            continue
        refs = list(numbered_references(segment + match[0]))
        if refs:
            selected = [
                int(m[2])
                for m, label in refs
                if (not label or label in FILE_LABELS)
                and int(m[2]) not in excluded
                and not SKIP_FILE.search(segment[: m.start()])
            ]
        elif selected is None:
            if len(fallback) != 1:
                if notices is not None:
                    notices.append("无法确定要读哪份资料，请写明编号和页码，例如「资料 #7 第 3 页」")
                selected = []
                continue
            selected = fallback
        for item in re.split(r"[、,，和与及]", match[1] or match[2]):
            numbers = re.findall(r"\d+", item)
            pair = (int(numbers[0]), int(numbers[-1]))
            for key in selected:
                spans = requests.setdefault(key, [])
                if pair not in spans:
                    spans.append(pair)
    return requests


def requested_passages(
    files: list[tuple[int, str, str]],
    requests: dict[int, list[tuple[int, int]]],
    budget: int,
    notices: list[str],
) -> list[Json]:
    """实际页缺字时不能改用别页，范围中的空页也要告知读者。"""
    blocks = []
    sources = {i: (name, body) for i, name, body in files}
    for fid, wanted in requests.items():
        if fid not in sources:
            notices.append(f"资料 #{fid} 在本次范围内没有可定位的文字")
            continue
        name, body = sources[fid]
        pages = pdf_pages(body)
        for first, last in wanted:
            label = f"第 {first} 页" if first == last else f"第 {first}–{last} 页"
            hits = [i for i in pages if first <= i <= last]
            if not hits:
                notices.append(f"资料 #{fid} 的{label}未找到可提取文字，请核对 PDF 实际页号")
                continue
            if len(hits) != last - first + 1:
                notices.append(f"资料 #{fid} 的{label}仅 {len(hits)} 页有可提取的文字")
            blocks.append((fid, name, body, label, pages[hits[0]][0], pages[hits[-1]][1]))
    results = []
    remaining = budget
    for index, (fid, name, body, label, start, stop) in enumerate(blocks):
        size = remaining // (len(blocks) - index)
        end = min(stop, start + size)
        if end <= start:
            continue
        p = passage(fid, name, body, start, end, "指定页码")
        p["location"] = label + (" · 节选" if end < stop else "")
        if end < stop:
            p["nextOffset"] = end
        results.append(p)
        remaining -= end - start
    return results


def terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9_][-a-z0-9_]{1,}|[\u4e00-\u9fff]{2,}", text.lower())
    return {
        part for w in words for part in ([w] if w.isascii() else [w[i : i + 2] for i in range(len(w) - 1)])
    }


COMMON = set(
    "我们 这些 这个 关于 可以 需要 一个 分析 研究 进行 如何 现在 哪些 讨论 继续 看看 什么 因此 你们 以及 自己 其中 是否 根据 提出 方案 参考 材料 以及 模型 the of for and a can to as is in on an by with from or it at be has that this".split()
)


def overview(body: str) -> str:
    """只摘取原文中的标题、摘要开头或导语，避免额外模型请求。"""
    intro = body[:12000]
    abstract = re.search(r"(?i)(?:\babstract\b|摘\s*要)[\s:：.·—-]*(.{12,})", intro, re.S)
    headings = re.findall(r"(?m)^#{1,3}\s+(.{2,90})$", intro)
    if abstract:
        source = abstract[1]
    elif headings:
        source = " / ".join(headings[:4])
    else:
        source = re.sub(r"【PDF 第 \d+ 页】|(?:\b\d+\s+){4,}", "", intro[:1200])
    return " ".join(source.split())[:90]


def keyword_hits(files: list[tuple[int, str, str]], question: str, dialogue: str) -> list[Json]:
    primary = terms(question[-2000:]) - COMMON
    background = terms(dialogue[-1200:]) - COMMON
    if not primary and not background:
        return []
    matches = []
    for fid, name, body in files:
        title = terms(name)
        bonus = 6 * len(primary & title) + len(background & title)
        best = 0
        offset = 0
        for start in range(0, len(body), 900):
            keys = terms(body[start : start + 1140])
            score = 5 * len(primary & keys) + len(background & keys)
            if score > best:
                best, offset = score, start
        if not (best or bonus):
            continue
        matches.append(
            (best + bonus, passage(fid, name, body, offset, min(offset + 1140, len(body)), "关键词"))
        )
    return [item for _, item in sorted(matches, key=lambda x: -x[0])]


def passage(fid: int, name: str, body: str, start: int, end: int, route: str) -> Json:
    text = body[start:end]
    location = f"字符 {start}–{max(start, end - 1)}"
    marker = body.rfind("【PDF 第 ", 0, start + len("【PDF 第 "))
    pages = list(PDF_PAGE.finditer(body, marker if marker >= 0 else start, end))
    if pages:
        first, last = pages[0][1], pages[-1][1]
        location = (f"第 {first} 页起" if first == last else f"第 {first}–{last} 页") + " · " + location
    return {
        "id": fid,
        "name": name,
        "location": location,
        "text": text,
        "start": start,
        "end": end,
        "via": route,
    }


def span(body: str, hit: Json, size: int = 1050) -> tuple[int, int]:
    """在命中句两边保留上下文，避免只返回模型索引里的短窗口。"""
    if not hit.get("spans"):
        return 0, min(size, len(body))
    start, end = hit["spans"][0]
    left = max(0, min((start + end - size) // 2, len(body) - size))
    return left, min(left + size, len(body))


def relevant(
    files: list[tuple[int, str, str]],
    question: str,
    dialogue: str,
    *,
    vectors: dict[tuple[str, int], Json] | None = None,
    revisions: dict[int, int] | None = None,
    limit: int = 5,
    intent: str | None = None,
    notices: list[str] | None = None,
    resolve_pages: bool = True,
) -> list[Json]:
    """明确编号、引文和题名优先。自然语言以多语相似度排序，关键词填补未索引的空缺。"""
    requested = question if intent is None else intent
    excluded = excluded_files(requested)
    named = references(requested)[1] - excluded
    if excluded:
        files = [f for f in files if f[0] not in excluded]
    if resolve_pages:
        problems: list[str] = []
        pages = page_requests(
            requested, [fid for fid, name, body in files if name.lower().endswith(".pdf")], problems
        )
        if problems and notices is not None:
            notices.extend(problems)
        if pages or problems:
            return requested_passages(files, pages, limit * 1140, notices if notices is not None else [])
        if named and focused_only(requested):
            files = [f for f in files if f[0] in named]
    ranked = []
    exact = [s for s in re.findall(r'[“《"]([^”》"\n]{2,100})[”》"]', question)]
    for fid, name, body in files:
        direct = fid in named
        phrase = next((s for s in exact if s in body or s in name), "")
        hit = (vectors or {}).get(("file", fid), {})
        if hit.get("revision") != (revisions or {}).get(fid, 1):
            hit = {}
        score = hit.get("score", 0)
        if direct or phrase or (name and name.casefold() in question.casefold()):
            if phrase and phrase in body:
                start = max(0, body.find(phrase) - 300)
            elif hit.get("spans") and score >= 0.25:
                start = span(body, hit)[0]
            else:
                hits = keyword_hits([(fid, name, body)], question, "")
                start = hits[0]["start"] if hits else 0
            ranked.append(
                (2 + int(direct), passage(fid, name, body, start, min(start + 1140, len(body)), "明确引用"))
            )
        elif score >= 0.25:
            ranked.append((score, passage(fid, name, body, *span(body, hit), "多语语义")))
    results = [h for _, h in sorted(ranked, key=lambda x: -x[0])[:limit]]
    if len(results) < limit:
        used = {h["id"] for h in results}
        results.extend(
            keyword_hits([f for f in files if f[0] not in used], question, dialogue)[: limit - len(results)]
        )
    return results
