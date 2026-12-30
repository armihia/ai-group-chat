"""只读取已绑定目录的文档和源码，项目资料不自动入群或写回。"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from pathspec import GitIgnoreSpec

from . import brief
from .memory import sensitive

DOCS = {".md", ".markdown", ".rst", ".txt", ".mdx", ".tex", ".docx"}
MAX_TEXT_BYTES = 1_500_000
CODE = set(
    ".py .pyi .cs .js .jsx .ts .tsx .vue .svelte .html .css .java .kt .swift .rs .go .cpp .h .hpp .c .sql .lua .dart .rb .php .scala .gd".split()
)
SKIP = set(
    "ai群 合议 备份 日志 私密 node_modules __pycache__ vendor vendors packages target dist build out bin obj logs "
    "log cache tmp temp venv env site-packages coverage artifacts output outputs release releases third_party "
    "generated dumps credentials secrets private backups backup storage data mail uploads sessions conversations "
    "fixtures snapshots .git".split()
)
PRIVATE_NAME = re.compile(
    r"(^|[_.-])(secret[s]?|cred(ent(ial)?s?)?|passwd|password|tokens?|auth|api[-_]?key|cookies?|"
    r"session|config|settings|private|id_rsa|keystore|credentials)([_.-]|$)|"
    r"(密钥|口令|密码|凭证|私钥|账号|个人信息|聊天记录|登录态|\.min\.|\.bundle\.|\.generated\.)",
    re.I,
)
SECRET = re.compile(
    r"BEGIN [A-Z ]*PRIVATE KEY|(?:ghp_|github_pat_|xox[baprs]-|AKIA|AIza)[\w-]{12,}|"
    r"(?:access[_-]?key|authorization|client[_-]?secret|cookie|api[_-]?key|token|passwd|password)"
    r"['\"]?\s*[:=]\s*['\"]?[^\s]{5,}|://[^\s/]+:[^\s/]+@|<oai-mem-citation>",
    re.I,
)


def private(text: str) -> bool:
    return sensitive(text) or bool(SECRET.search(text))


@dataclass(frozen=True)
class Record:
    key: str
    kind: str
    name: str
    body: str
    updated: float
    origin: str = ""
    position: str = ""


def linked(path: Path) -> bool:
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def safe_text(path: Path) -> str:
    info = path.stat()
    if info.st_nlink > 1 or not stat.S_ISREG(info.st_mode) or not info.st_size:
        return ""
    with path.open("rb") as handle:
        if path.suffix.casefold() == ".docx":
            if handle.read(4) != b"PK\x03\x04":
                return ""
            # 直接读取 Word 压缩包中的正文，不把嵌入的图片算入项目文字预算。
            text = brief.extract(path.name, handle, for_library=True)["body"]
            if len(text.encode("utf8")) > MAX_TEXT_BYTES:
                raise ValueError("Word 正文超出项目索引的文字预算")
        else:
            raw = handle.read(MAX_TEXT_BYTES + 1)
            if len(raw) > MAX_TEXT_BYTES or b"\0" in raw:
                return ""
            text = raw.decode("utf-8-sig")
    if "PRIVATE KEY-----" in text or "这是多人讨论室。用中文自然地" in text:
        return ""
    if private(text):
        text = "\n".join("【已跳过敏感行】" if private(line) else line for line in text.splitlines())
    return text.strip("\ufeff") if text.strip() and not private(text) else ""


def files(root: Path) -> tuple[list[Record], bool]:
    """按目录层级优先收集说明、交接和修复记录。忽略规则逐层继承。"""
    root = root.resolve(strict=True)
    if not root.is_dir() or root in (Path.home(), Path(root.anchor)) or str(root).startswith("\\\\"):
        raise ValueError("请绑定具体的本地项目目录")
    found: list[tuple[Path, str, os.stat_result]] = []
    todo: list[tuple[Path, list[tuple[Path, GitIgnoreSpec]]]] = [(root, [])]
    limited = False
    while todo and len(found) < 4000:
        directory, rules = todo.pop()
        try:
            ignore = directory / ".gitignore"
            if ignore.is_file() and not linked(ignore) and ignore.stat().st_size < 256000:
                spec = GitIgnoreSpec.from_lines(ignore.read_text(encoding="utf-8-sig").splitlines())
                rules = [*rules, (directory, spec)]
            for item in sorted(directory.iterdir(), key=lambda p: p.name):
                name = item.name.casefold()
                if name.startswith((".", "~$")) or name in SKIP or linked(item) or private(name):
                    continue
                is_dir = item.is_dir()
                if any(
                    spec.match_file(item.relative_to(base).as_posix() + ("/" if is_dir else ""))
                    for base, spec in rules
                ):
                    continue
                if is_dir:
                    if len(item.relative_to(root).parts) <= 12 and not PRIVATE_NAME.search(name):
                        todo.append((item, rules))
                    continue
                ext = item.suffix.casefold()
                if ext not in DOCS | CODE or PRIVATE_NAME.search(name):
                    continue
                if (
                    ext == ".txt"
                    and directory != root
                    and not re.search(
                        r"说明|guide|readme|文档|docs?|记录|交接|方案|报告",
                        item.relative_to(root).as_posix(),
                        re.I,
                    )
                ):
                    continue
                info = item.stat()
                if (ext == ".docx" or info.st_size <= MAX_TEXT_BYTES) and info.st_nlink == 1:
                    found.append((item, "doc" if ext in DOCS else "code", info))
                else:
                    limited = True
        except (OSError, ValueError, UnicodeError):
            limited = True
    found.sort(key=lambda x: (x[1] != "doc", len(x[0].parts), -x[2].st_mtime))
    remaining = 24 * 1024 * 1024
    records: list[Record] = []
    for path, kind, info in found:
        if len(records) >= 1200 or (path.suffix.casefold() != ".docx" and remaining < info.st_size):
            limited = True
            continue
        try:
            if not path.resolve(strict=True).is_relative_to(root) or linked(path):
                continue
            body = safe_text(path)
        except (OSError, UnicodeError, ValueError):
            limited = True
            continue
        if body:
            amount = len(body.encode("utf8"))
            if amount > remaining:
                limited = True
                continue
            name = path.relative_to(root).as_posix()
            records.append(Record("file/" + name, kind, name, body, info.st_mtime))
            remaining -= amount
    return records, limited or bool(todo)
