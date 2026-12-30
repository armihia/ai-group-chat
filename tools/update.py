"""从 Git 或官方源码包原地更新 AI群。只替换程序文件，不启动服务。"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

REPO = "armihia/ai-group-chat"
ROOT = Path(__file__).resolve().parents[1]
DESKTOP = Path("桌面版/AI群.exe")


def run(folder: Path, *args: str, **kwargs) -> str:
    process = subprocess.run(args, cwd=folder, check=True, **kwargs)
    return process.stdout.strip() if process.stdout else ""


def git(folder: Path, *args: str) -> str:
    return run(folder, "git", *args, stdout=subprocess.PIPE, encoding="utf8")


def stopped(root: Path) -> None:
    # 只识别这个安装目录的进程。其他安装和其他 Python 服务不受影响。
    import psutil

    for process in psutil.process_iter(["name", "exe", "cmdline"]):
        try:
            if process.info["exe"] and Path(process.info["exe"]) == root / DESKTOP:
                raise ValueError("请右键托盘图标退出 AI群，再更新。")
            if not (process.info["name"] or "").lower().startswith("python"):
                continue
            for part in (process.info["cmdline"] or [])[1:]:
                if Path(part).name == "start.py" and (Path(process.cwd()) / part).resolve() == root / "start.py":
                    raise ValueError("后台仍在运行。请等任务结束，在「使用说明」点「关闭本地服务」，再更新。")
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue


def target_file(root: Path, relative: Path) -> Path:
    if relative.is_absolute() or relative.drive or ".." in relative.parts or ":" in str(relative):
        raise ValueError("更新包中出现无效路径。")
    path = root / relative
    for component in (path, *path.parents):
        if component == root:
            break
        if component.is_symlink() or (component.exists() and (
            getattr(component.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )):
            raise ValueError(f"请先检查安装目录中的链接 {relative}")
    return path


def unpack(archive: Path, dest: Path, github: bool) -> None:
    with ZipFile(archive) as package:
        for entry in package.infolist():
            if entry.is_dir():
                continue
            name = entry.filename
            if github:
                if not name.startswith("ai-group-chat-main/"):
                    raise ValueError("下载的文件不是 AI群 主分支源码包。")
                name = name.split("/", 1)[1]
            path = Path(name)
            if not path.parts or path.parts[0] not in {
                "room", "static", "tools", "desktop", "tests", "README.md", "LICENSE", "NOTICE",
                "start.py", "requirements.txt", "requirements-dev.txt", "requirements-openviking.txt",
                "package.json", "启动讨论室.cmd", "更新AI群.cmd", ".gitignore", ".gitattributes",
            }:
                continue
            if path.parts[:2] in {("static", "vendor"), ("static", "dist"), ("desktop", "bin"), ("desktop", "obj")}:
                continue
            target = target_file(dest, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)


def fetch(root: Path, stage: Path) -> str:
    archive = stage.parent / "source.zip"
    revision = ""
    if (root / ".git").exists():
        if git(root, "branch", "--show-current") != "main" or git(root, "status", "--porcelain", "-uno"):
            raise ValueError("请先保存本地源码改动并切换到 main，更新程序不会覆盖你的修改。")
        if git(root, "remote", "get-url", "origin").removesuffix(".git") not in (
            f"https://github.com/{REPO}", f"git@github.com:{REPO}"
        ):
            raise ValueError("当前仓库使用其他来源，请按该仓库的说明更新。")
        git(root, "fetch", "--no-tags", "origin", "main")
        revision = git(root, "rev-parse", "FETCH_HEAD")
        git(root, "merge-base", "--is-ancestor", "HEAD", revision)
        git(root, "archive", "--format=zip", "--output", str(archive), revision)
    else:
        with urlopen(f"https://codeload.github.com/{REPO}/zip/refs/heads/main", timeout=60) as source:
            with archive.open("xb") as output:
                shutil.copyfileobj(source, output)
    unpack(archive, stage, not revision)
    return revision


def prepare(root: Path, stage: Path) -> None:
    print("正在检查 Python 依赖并构建网页…", flush=True)
    env = os.environ.copy()
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise ValueError("未找到 npm，请安装 Node.js 后再试。")
    modules = root / "node_modules"
    if (root / "package.json").read_bytes() == (stage / "package.json").read_bytes() and all(
        (modules / p / "package.json").is_file() for p in ("mermaid", "katex", "esbuild")
    ):
        env["NODE_PATH"] = str(modules)
        env["AI_GROUP_NODE_MODULES"] = str(modules)
    else:
        env.pop("AI_GROUP_NODE_MODULES", None)
        run(stage, npm, "install", "--ignore-scripts", "--no-package-lock", "--no-audit", "--no-fund", env=env)
    run(stage, npm, "run", "build", env=env)
    if (root / DESKTOP).exists():
        print("正在构建已安装的桌面版…", flush=True)
        run(stage, "dotnet", "publish", "desktop/Heyi.csproj", "-c", "Release", "-o", "桌面版", "--disable-build-servers")
        if not (stage / DESKTOP).is_file():
            raise ValueError("桌面版未生成，保留当前版本。")
    run(stage, sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt")
    run(stage, sys.executable, "-B", "-c", "from room.app import make_app")


def install(root: Path, stage: Path, revision: str) -> None:
    changes = []
    folders = ["static/dist", "static/vendor", "桌面版"] if revision else ["."]
    for folder in folders:
        for new in (stage / folder).rglob("*"):
            relative = new.relative_to(stage)
            if not new.is_file() or relative.parts[:2] in {("desktop", "bin"), ("desktop", "obj")}:
                continue
            if relative.parts[0] in {"node_modules", ".data", ".venv", ".probe", ".git"} or "__pycache__" in relative.parts:
                continue
            dest = target_file(root, relative)
            if dest.is_file() and dest.read_bytes() == new.read_bytes():
                continue
            changes.append((new, dest, dest.exists()))
    # 失败时仅撤回本次已替换的程序文件，不清空文件夹，不操作用户数据。
    backup = stage.parent / "previous.zip"
    with ZipFile(backup, "x", ZIP_DEFLATED) as saved:
        for _, dest, existed in changes:
            if existed:
                saved.write(dest, dest.relative_to(root))
    done = []
    try:
        for new, dest, existed in changes:
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(new, dest)
            done.append((dest, existed))
        if revision:
            git(root, "merge", "--ff-only", "--no-autostash", revision)
    except BaseException:
        with ZipFile(backup) as saved:
            for dest, existed in reversed(done):
                if existed:
                    saved.extract(dest.relative_to(root).as_posix(), root)
                else:
                    dest.unlink()
        raise
    if changes:
        os.replace(backup, root / ".probe/previous-program.zip")


def main() -> None:
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT
    if not all((root / name).is_file() for name in ("start.py", "room/app.py", "desktop/Heyi.csproj", "package.json")):
        raise ValueError("请选择原 AI群 安装目录。")
    if ROOT != root and (root / ".git").exists():
        raise ValueError("这是 Git 安装。请在原目录先运行 git pull --ff-only，再双击更新AI群.cmd。")
    stopped(root)
    private = target_file(root, Path(".probe"))
    private.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="upgrade-", dir=private) as temp:
        stage = Path(temp) / "new"
        stage.mkdir()
        print("正在准备新版 AI群…", flush=True)
        revision = fetch(root, stage)
        prepare(root, stage)
        stopped(root)
        install(root, stage, revision)
    print("已更新。请从原来的入口打开 AI群。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError) as exc:
        print(f"更新未完成。请按上方提示处理后重试。{exc}", file=sys.stderr)
        raise SystemExit(1) from None
