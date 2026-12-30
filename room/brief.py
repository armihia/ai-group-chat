"""把用户指定的单份文件或网页读成可编辑草稿。"""

from __future__ import annotations

import asyncio
import codecs
import ipaddress
import re
import socket
import ssl
from functools import lru_cache
from typing import BinaryIO
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname
from zipfile import ZipFile

import aiohttp
import certifi
from bs4 import BeautifulSoup
from defusedxml import ElementTree
from yarl import URL

from .file_io import CHUNK, Source, receive, stream_of

MAX_BODY = 120000
TEXT = {".md", ".markdown", ".mdx", ".txt", ".csv", ".tex", ".rst"}
HTML = {".html", ".htm"}
FORMATS = TEXT | HTML | {".pdf", ".docx"}
FAKE_IP = ipaddress.ip_network("198.18.0.0/15")


def read_file(source: str) -> tuple[str, BinaryIO]:
    if source.lower().startswith("file:"):
        parts = urlsplit(source)
        if parts.netloc.lower() not in ("", "localhost"):
            raise ValueError("只接受本机文件地址")
        source = url2pathname(parts.path)
    path = Path(source).expanduser()
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")) or ":" in str(path)[len(path.drive) :]:
        raise ValueError("请粘贴本机文件的完整路径或 HTTP(S) 网址")
    if path.suffix.lower() not in FORMATS:
        raise ValueError("请选择 Markdown、TXT、DOCX、PDF、HTML、CSV、TeX 或 RST 文件")
    try:
        path = path.resolve(strict=True)
        if str(path).startswith(("\\\\", "//")) or path.suffix.lower() not in FORMATS or not path.is_file():
            raise ValueError("请选择本机上的普通文档文件")
        return path.name, path.open("rb")
    except OSError as exc:
        raise ValueError("无法读取该文件，请检查文件路径和读取权限") from exc


def public_socket(address: tuple) -> socket.socket:
    family, kind, proto, _, endpoint = address
    ip = ipaddress.ip_address(endpoint[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # 本机代理会把公网域名解析到 Fake-IP 段，仅允许域名解析走这个地址段。
    if (not ip.is_global or ip.is_multicast) and ip not in FAKE_IP:
        raise ValueError("网址不能指向本机或内网地址")
    return socket.socket(family, kind, proto)


def check_url(url: URL) -> None:
    if (
        url.scheme not in {"http", "https"}
        or not url.host
        or url.user is not None
        or url.password is not None
    ):
        raise ValueError("请使用不含登录信息的 HTTP(S) 网址")
    host = url.host.lower().rstrip(".")
    if host.endswith((".localhost", ".local", ".internal")) or host == "localhost":
        raise ValueError("网址不能指向本机或内网地址")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if not ip.is_global or ip.is_multicast:
        raise ValueError("请使用公网网址")


@lru_cache(maxsize=1)
def certificates() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    return context


async def fetch(source: str) -> tuple[str, BinaryIO, str, str | None]:
    url = URL(source)
    tls = await asyncio.to_thread(certificates)
    async with (
        asyncio.timeout(25),
        aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                resolver=aiohttp.ThreadedResolver(), socket_factory=public_socket, ssl=tls
            ),
            cookie_jar=aiohttp.DummyCookieJar(),
            headers={"Accept-Encoding": "identity"},
        ) as client,
    ):
        for _ in range(6):
            check_url(url)
            async with client.get(url, allow_redirects=False) as response:
                if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                    url = url.join(URL(response.headers["Location"]))
                    continue
                if response.status != 200:
                    raise ValueError(f"网址返回 HTTP {response.status}，请检查访问权限或改用文件直链")
                body = await receive(response.content.iter_chunked(65536))
                return (
                    url.name or url.host or "开工文档",
                    body,
                    response.content_type,
                    response.charset,
                )
    raise ValueError("网址跳转过多，请粘贴最终地址")


def text_content(raw: Source, charset: str | None) -> str:
    stream = stream_of(raw)
    utf16 = stream.read(2) in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)

    def blocks():
        stream.seek(0)
        while block := stream.read(CHUNK):
            if not utf16 and b"\0" in block:
                raise ValueError("文件含有二进制内容，请选择可读取的文档或纯文本")
            yield block

    for encoding in ("utf-16",) if utf16 else ("utf-8-sig", charset, "gb18030"):
        if encoding:
            try:
                return "".join(codecs.iterdecode(blocks(), encoding))
            except (UnicodeError, LookupError):
                continue
    raise ValueError("无法识别文档编码，请将正文另存为 UTF-8 文本再导入")


def word_text(raw: Source) -> str:
    with ZipFile(stream_of(raw)) as archive:
        xml = archive.getinfo("word/document.xml")
        if xml.file_size > 16 * 1024 * 1024:
            raise ValueError("Word 正文过大，请拆分后导入")
        root = ElementTree.fromstring(archive.read(xml))
    paragraphs = []
    for para in root.findall(".//{*}p"):
        parts = []
        for node in para.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "t":
                parts.append(node.text or "")
            elif tag in ("br", "tab"):
                parts.append("\n" if tag == "br" else "\t")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def extract(
    name: str, raw: Source, mime: str = "", charset: str | None = None, *, for_library: bool = False
) -> dict[str, str]:
    stream = stream_of(raw)
    signature = stream.read(5)
    stream.seek(0)
    suffix = Path(name).suffix.lower()
    title = Path(name).stem if suffix in FORMATS else name
    try:
        if signature.startswith(b"%PDF-") or mime == "application/pdf" or suffix == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(stream)
            if reader.is_encrypted:
                raise ValueError("请先将 PDF 解密后再导入")
            if for_library:
                pages = []
                for index, pdf_page in enumerate(reader.pages, 1):
                    text = re.sub(r"[\x00-\x08\x0e-\x1f]", "", pdf_page.extract_text()).strip()
                    if text:
                        pages.append(f"【PDF 第 {index} 页】\n{text}")
                body = "\n\n".join(pages)
            else:
                body = "\n\n".join(page.extract_text() for page in reader.pages)
        elif suffix == ".docx" or signature.startswith(b"PK\x03\x04"):
            body = word_text(stream)
        elif suffix in HTML or mime in {"text/html", "application/xhtml+xml"}:
            page = BeautifulSoup(stream, "html.parser", from_encoding=charset)
            if page.title:
                title = page.title.get_text(" ", strip=True) or title
            for tag in page.select("script,style,noscript,template,iframe,svg,nav,footer,[hidden]"):
                tag.decompose()
            main = page.find("article") or page.find("main") or page.body or page
            body = main.get_text("\n", strip=True)
        elif (
            suffix in TEXT or mime.startswith("text/") or mime in ("application/json", "application/markdown")
        ):
            body = text_content(stream, charset)
        else:
            raise ValueError("这个链接没有返回可读取的文档，请检查文件格式或改用直接下载地址")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("文档解析失败，请检查文件格式、加密状态和文件是否完整") from exc
    body = body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        raise ValueError("没有提取到文字。扫描件需要先识别文字，动态网页可改用文件直链")
    if not for_library and len(body) > MAX_BODY:
        raise ValueError("正文超过 12 万字符，请拆分后导入，或拖到群聊输入框存入文档库")
    return {"title": re.sub(r"\s+", " ", title).strip()[:100] or "开工文档", "body": body}


async def import_brief(source: str) -> dict[str, str]:
    if len(source) > 1 and source[0] == source[-1] and source[0] in ("'", '"'):
        source = source[1:-1].strip()
    if source.lower().startswith(("http://", "https://")):
        try:
            name, raw, mime, charset = await fetch(source)
        except aiohttp.ClientSSLError as exc:
            raise ValueError("这个网址没有通过 HTTPS 证书校验，请核对域名或改用本地文件") from exc
        except (asyncio.TimeoutError, aiohttp.ClientError, OSError) as exc:
            raise ValueError("无法读取该网址，请检查网络、证书或改用可公开访问的文件直链") from exc
    else:
        name, raw = await asyncio.to_thread(read_file, source)
        mime, charset = "", None
    with stream_of(raw) as stream:
        return await asyncio.to_thread(extract, name, stream, mime, charset)
