"""二进制文件按块传输，沿用已有 SQLite 表和文件编号。"""

from __future__ import annotations

from collections.abc import AsyncIterable, Iterator
from contextlib import closing
import errno
from io import BytesIO
from pathlib import Path
import sqlite3
import tempfile
from typing import BinaryIO, Literal, cast

from starlette.concurrency import run_in_threadpool

CHUNK = 1024 * 1024
Source = bytes | BinaryIO
Table = Literal["library_files", "attachments"]


def stream_of(source: Source) -> BinaryIO:
    if isinstance(source, bytes):
        return BytesIO(source)
    source.seek(0)
    return source


async def receive(
    chunks: AsyncIterable[bytes], *, folder: Path | None = None, storage: int | None = None
) -> BinaryIO:
    # 阈值只决定何时从内存转为临时文件，不限制文件大小。返回后由调用者关闭。
    target = cast(
        BinaryIO,
        tempfile.SpooledTemporaryFile(max_size=CHUNK, mode="w+b", dir=str(folder) if folder else None),
    )
    try:
        async for block in chunks:
            if not block:
                continue
            if storage is not None and target.tell() + len(block) > storage:
                raise ValueError("文件超过本机 SQLite 单条记录的容量，无法入库")
            try:
                await run_in_threadpool(target.write, block)
            except OSError as exc:
                if exc.errno == errno.ENOSPC:
                    raise ValueError("临时存储空间不足，请腾出空间后重新添加文件") from exc
                raise
        target.seek(0)
        return target
    except BaseException:
        target.close()
        raise


def write_content(db: sqlite3.Connection, table: Table, row: int, source: BinaryIO) -> None:
    """在调用方的写入事务内填充 zeroblob，源文件变动时回滚。"""
    source.seek(0)
    with db.blobopen(table, "content", row) as destination:
        while destination.tell() < len(destination):
            block = source.read(min(CHUNK, len(destination) - destination.tell()))
            if not block:
                raise ValueError("文件在读取过程中发生变化，请重新添加")
            destination.write(block)
        if source.read(1):
            raise ValueError("文件在读取过程中发生变化，请重新添加")


def stored_chunks(path: Path, table: Table, row: int, size: int) -> Iterator[bytes]:
    # 不跨网络等待持有读事务，慢速下载期间仍可保存新发言。
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)) as db:
        for start in range(0, size, CHUNK):
            with db.blobopen(table, "content", row, readonly=True) as blob:
                if len(blob) != size:
                    raise ValueError("文件已更新，请重新下载")
                blob.seek(start)
                block = blob.read(CHUNK)
            yield block
