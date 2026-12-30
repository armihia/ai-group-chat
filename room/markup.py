"""在 Markdown 解析期间保留公式边界，图片由用户主动加载。"""

from __future__ import annotations

import asyncio
import html
import re
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from bs4 import BeautifulSoup
from markdown_it.rules_inline import StateInline
from mdit_py_plugins.dollarmath import dollarmath_plugin

from .brief import fetch
from .file_io import stream_of

if TYPE_CHECKING:
    from .store import Store

ENVIRONMENTS = re.compile(
    r"\\begin\{(equation\*?|align\*?|aligned|gather\*?|multline\*?|array|tabular|matrix|cases)\}"
)
GRAPHICS = re.compile(r"\\includegraphics(?:\[[^\]\n]*\])?\{([^{}\n]+)\}")


def tex(state: StateInline, silent: bool) -> bool:
    start = state.pos
    if state.src[start] != "\\":
        return False
    if image := GRAPHICS.match(state.src, start):
        if not silent:
            token = state.push("image", "img", 0)
            token.attrs = {"src": image[1], "alt": "插图"}
        state.pos = image.end()
        return True
    env = ENVIRONMENTS.match(state.src, start)
    opening = state.src[start : start + 2]
    if env:
        closing = r"\end{" + env[1] + "}"
    elif opening in (r"\(", r"\["):
        closing = r"\)" if opening == r"\(" else r"\]"
    else:
        return False
    end = state.src.find(closing, start + 2, state.posMax)
    if end < 0:
        return False
    if not silent:
        inline = opening == r"\("
        token = state.push("math_inline" if inline else "math_block", "math", 0)
        token.content = state.src[start : end + len(closing)] if env else state.src[start + 2 : end]
    state.pos = end + len(closing)
    return True


def figure(renderer, tokens, index, options, env):
    token = tokens[index]
    source = token.attrGet("src") or ""
    text = html.escape(token.content or token.attrGet("alt") or "图片")
    source = html.escape(source, quote=True)
    if re.fullmatch(r"data:image/(?:png|jpeg|gif|webp);base64,[\w+/=]+", source, re.I):
        return f'<img class="figure" alt="{text}" src="{source}">'
    return (
        f'<button class="figure-link" type="button" data-figure="{source}" title="{source}">'
        f"加载图片 · {text}</button>"
    )


MARKDOWN = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table").enable("strikethrough")
MARKDOWN.use(dollarmath_plugin, allow_labels=False, double_inline=True)
MARKDOWN.inline.ruler.before("escape", "tex_delimiters", tex)
MARKDOWN.add_render_rule("image", figure)


def link_changes(before: str, after: str) -> list[tuple[str, str]]:
    """仅当两份 Markdown 除链接目标外的渲染结果相同，才给出逐项地址对照。"""
    if "](" not in before or "](" not in after or max(len(before), len(after)) > 120000:
        return []
    pattern = re.compile(r'<a href="([^"]*)"')
    old, new = MARKDOWN.render(before), MARKDOWN.render(after)
    if pattern.sub('<a href=""', old) != pattern.sub('<a href=""', new):
        return []
    return [
        (unquote(html.unescape(a)), unquote(html.unescape(b)))
        for a, b in zip(pattern.findall(old), pattern.findall(new))
        if a != b
    ]


def selection_context(body: str, summary: str, selection: str) -> str:
    """允许选段跨 Markdown 标记，用相邻原文帮助解释代词或术语。"""
    for text in (body, summary):
        start = text.find(selection)
        if start >= 0:
            return text[max(0, start - 1400) : start + len(selection) + 1400]
    visible = BeautifulSoup(MARKDOWN.render(body), "html.parser").get_text()
    # 浏览器在段落、表格及换行处生成的空白与原文可能不同。
    flat = re.sub(r"\s+", "", visible)
    needle = re.sub(r"\s+", "", selection)
    start = flat.find(needle)
    if not needle or start < 0:
        raise ValueError("原消息中找不到这段文字，请重新选择")
    positions = [m.start() for m in re.finditer(r"\S", visible)]
    return visible[max(0, positions[start] - 1400) : positions[start + len(needle) - 1] + 1401]


def local_image(source: str, root: Path | None) -> BinaryIO:
    path = Path(unquote(source))
    if not path.is_absolute():
        if not root:
            raise ValueError("相对图片路径需要绑定项目，也可以使用本机完整路径")
        path = root / path
    if (
        str(path).startswith(("\\\\", "//"))
        or ":" in str(path)[len(path.drive) :]
        or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
    ):
        raise ValueError("请使用本机的 PNG、JPG、WebP 或 GIF 文件")
    path = path.resolve(strict=True)
    if str(path).startswith(("\\\\", "//")) or not path.is_file() or (root and not path.is_relative_to(root)):
        raise ValueError("图片不在当前项目内")
    return path.open("rb")


async def picture(store: Store, rid: str, source: str, mid: int) -> tuple[BinaryIO, str]:
    settings = store.room(rid)["settings"]
    if source.lower().startswith(("https://", "http://")):
        try:
            _, raw, _, _ = await fetch(source)
        except Exception as exc:
            raise ValueError("图片读取失败，请检查公网地址和访问权限") from exc
    else:
        if source.startswith("//") or (urlsplit(source).scheme and not Path(source).is_absolute()):
            raise ValueError("图片地址不可用")
        row = store.db.execute(
            "SELECT author, project FROM messages WHERE room=? AND id=?", (rid, mid)
        ).fetchone()
        project = row["project"] if row else ""
        if not project and settings["mode"] == "paired":
            if row and row["author"] == "claude":
                project = settings["claude_project"] or settings["agy_project"]
            else:
                project = settings["agy_project" if row and row["author"] == "agy" else "codex_project"]
        root = Path(store.project(project)["path"]) if project else None
        raw = await asyncio.to_thread(local_image, source, root)
    stream = stream_of(raw)
    try:
        head = stream.read(12)
        stream.seek(0)
        for prefix, kind in [(b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"), (b"GIF8", "gif")]:
            if head.startswith(prefix):
                return stream, "image/" + kind
        if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
            return stream, "image/webp"
        raise ValueError("只支持 PNG、JPG、WebP 和 GIF 图片")
    except BaseException:
        stream.close()
        raise
