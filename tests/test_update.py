"""旧版原地升级。所有文件都在临时目录中，联网和安装命令分别模拟。"""

import io
from pathlib import Path
from zipfile import ZipFile

import pytest

from room.store import Store
from tools import update


def test_zip_in_place_preserves_data_and_rollback(tmp_path, monkeypatch):
    old = tmp_path / "old"
    (old / ".probe").mkdir(parents=True)
    (old / "start.py").write_text("旧程序", "utf8")
    db = Store(old / ".data")
    rid = db.rooms()[0]["id"]
    db.append(rid, "user", "早先的讨论")
    db.db.close()
    for path in (".venv/keep", ".data/web-access.json", ".data/library/a.pdf", ".env"):
        f = old / path
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(b"original")
    source = io.BytesIO()
    with ZipFile(source, "w") as package:
        for name in ("start.py", "room/added.py", ".env", ".data/web-access.json", ".venv/keep", "static/dist/stale.js"):
            package.writestr("ai-group-chat-main/" + name, "新版")
    source.seek(0)
    monkeypatch.setattr(update, "urlopen", lambda *_a, **_kw: source)
    stage = tmp_path / "stage"
    stage.mkdir()
    assert not update.fetch(old, stage)
    assert not (stage / "static/dist/stale.js").exists()
    update.install(old, stage, "")
    assert (old / "start.py").read_text("utf8") == "新版"
    with ZipFile(old / ".probe/previous-program.zip") as saved:
        assert saved.read("start.py").decode() == "旧程序"
        assert not any(".data" in entry for entry in saved.namelist())
    reopened = Store(old / ".data")
    try:
        assert reopened.messages(rid)[0]["body"] == "早先的讨论"
        for path in (".venv/keep", ".data/web-access.json", ".data/library/a.pdf", ".env"):
            assert (old / path).read_bytes() == b"original"
    finally:
        reopened.db.close()


def test_git_update_rolls_back_build_files_on_conflict(tmp_path, monkeypatch):
    old = tmp_path / "git-install"
    stage = tmp_path / "stage"
    for folder, value in [(old, "原网页"), (stage, "新网页")]:
        (folder / "static/dist").mkdir(parents=True)
        (folder / "static/dist/room.js").write_text(value, "utf8")
    (stage / "static/dist/added.css").write_text("new", "utf8")

    def conflict(root, *args):
        assert args[:2] == ("merge", "--ff-only")
        raise ValueError("不能快进")

    monkeypatch.setattr(update, "git", conflict)
    with pytest.raises(ValueError, match="不能快进"):
        update.install(old, stage, "revision")
    assert (old / "static/dist/room.js").read_text("utf8") == "原网页"
    assert not (old / "static/dist/added.css").exists()


def test_escaped_paths_and_edited_checkout(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        update.target_file(tmp_path, Path("room/../../other.py"))
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(update, "git", lambda _, *a: "main" if a[0] == "branch" else " M room/app.py")
    with pytest.raises(ValueError, match="本地源码改动"):
        update.fetch(tmp_path, tmp_path / "stage")
