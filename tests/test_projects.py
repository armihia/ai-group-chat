import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from room.app import make_app
from room.dialogue import Hub
from room.projects import Projects, Setup, agy_catalog, entry
from room.store import Store, Settings


class SampleProjects(Projects):
    def __init__(self, store):
        super().__init__(store)
        self.rows = {"codex": [], "agy": [], "errors": {}}
        self.created = []

    def existing(self, provider, path, title="", pid=""):
        row = entry(pid or provider + str(len(self.rows[provider]) + 1), title or path.name, str(path))
        self.rows[provider].append(row)
        return row

    async def catalog(self):
        return self.rows

    async def create_codex(self, path):
        self.created.append(("codex", path))
        return self.existing("codex", path)

    async def create_agy(self, path):
        self.created.append(("agy", path))
        return self.existing("agy", path)


@pytest.fixture
def registry(tmp_path):
    db = Store(tmp_path / "db")
    yield SampleProjects(db)
    db.db.close()


def test_read_native_uris(tmp_path):
    folder = tmp_path / "中文 项目"
    folder.mkdir()
    directory = tmp_path / "catalog"
    directory.mkdir()
    uri = folder.as_uri()
    if os.name == "nt":
        uri = uri.replace(folder.drive, folder.drive[0].lower() + "%3A")
    for i, value in enumerate((uri, "file://" + folder.as_posix())):
        row = {"name": "历史项目", "id": str(i), "projectResources": {"resources": [{"folderUri": value}]}}
        (directory / f"{i}.json").write_text(json.dumps(row), encoding="utf-8")
    (directory / "default-cli-project.json").write_text("{}", encoding="utf8")
    assert [Path(r["path"]) for r in agy_catalog(directory)] == [folder, folder]


@pytest.mark.asyncio
async def test_same_path_existing_distinct_ids(registry, tmp_path):
    root = tmp_path / "旧项目"
    root.mkdir()
    a = registry.existing("codex", root, "原 Codex 名")
    b = registry.existing("agy", root, "原 agy 名")
    form = Setup(codex={"path": str(root)}, agy={"path": '"' + str(root) + '"'})
    cfg = await registry.connect(form, Settings())
    assert cfg.native["codex"].id == a["id"] and cfg.native["agy"].id == b["id"]
    assert cfg.binding("claude") == cfg.binding("agy")
    assert not registry.created and registry.store.mirrors(cfg) == [root]
    assert not list(root.iterdir())


@pytest.mark.asyncio
async def test_missing_side_and_ambiguous(registry, tmp_path):
    root = tmp_path / "两边同一目录"
    root.mkdir()
    original = registry.existing("codex", root)
    form = Setup(codex={"path": str(root)}, agy={"path": str(root)}, claude={"path": str(root)})
    assert not (await registry.preview(form))["agy"]["id"] and not registry.created
    cfg = await registry.connect(form, Settings())
    assert registry.created == [("agy", root)] and cfg.native["claude"].id == cfg.native["agy"].id
    await registry.connect(form, Settings())
    assert len(registry.created) == 1
    registry.existing("codex", root, pid="alternative")
    with pytest.raises(ValueError, match="多个项目"):
        await registry.connect(form, Settings())
    form.codex.id = original["id"]
    assert (await registry.connect(form, Settings())).native["codex"].id == original["id"]
    form.codex.id = "missing-old-id"
    with pytest.raises(ValueError, match="变化"):
        await registry.connect(form, Settings())
    assert len(registry.created) == 1


@pytest.mark.asyncio
async def test_all_new_and_unavailable_catalog(registry, tmp_path):
    path = tmp_path / "新建" / "子项目"
    extra = tmp_path / "第三个成员"
    form = Setup(codex={"path": str(path)}, agy={"path": str(path)}, claude={"path": str(extra)})
    registry.rows["errors"]["codex"] = "未连接"
    with pytest.raises(ValueError, match="未创建"):
        await registry.connect(form, Settings())
    registry.rows["errors"].clear()
    assert not (await registry.preview(form))["codex"]["available"] and not path.exists()
    cfg = await registry.connect(form, Settings())
    assert path.is_dir() and extra.is_dir()
    assert registry.created == [("codex", path), ("agy", path), ("agy", extra)]
    assert cfg.claude_project != cfg.agy_project
    assert registry.store.mirrors(cfg) == [path, extra]


@pytest.mark.asyncio
async def test_actual_routing_to_registered_ids(registry, tmp_path, monkeypatch):
    calls = []
    checks = []

    class Member:
        def __init__(self, name, notify, write):
            self.name = name
            self.write = write
            self.project_id = ""

        async def run(self, cwd, prompt, model, effort):
            calls.append((self.name, self.project_id, cwd, self.write))
            return "已收到"

    monkeypatch.setattr("room.dialogue.check_agy_project", lambda pid, path: checks.append((pid, path)))
    hub = Hub(registry.store, Member)
    roots = [tmp_path / x for x in ("甲", "乙", "丙")]
    form = Setup(codex={"path": str(roots[0])}, agy={"path": str(roots[1])}, claude={"path": str(roots[2])})
    cfg = await registry.connect(form, Settings(claude={"model": "claude-test"}))
    rid = registry.store.create("连接测试", cfg)
    for name in ("codex", "agy", "claude"):
        hub.start(rid, "chat", name)
        await hub.jobs[rid].task
    assert calls == [
        ("codex", "codex1", roots[0], False),
        ("agy", "agy1", roots[1], False),
        ("claude", "agy2", roots[2], False),
    ]
    assert checks == [("agy1", roots[1]), ("agy2", roots[2])]
    mid = hub.add(rid, "user", "检查", "brief", title="测试")
    hub.start(rid, "execute", document=mid, project=cfg.codex_project)
    await hub.jobs[rid].task
    assert calls[-1] == ("codex", "codex1", roots[0], True)
    for path in roots:
        assert "已收到" in (path / "AI群" / "讨论" / (rid + ".md")).read_text(encoding="utf8")


def test_room_rebind_and_detach(tmp_path, monkeypatch):
    monkeypatch.setattr("room.app.Projects", SampleProjects)
    app = make_app(tmp_path / "data", False)
    with TestClient(app, base_url="http://127.0.0.1", headers={"X-Heyi": "local"}) as c:
        rid = c.get("/api/state").json()["room"]["id"]
        root = tmp_path / "已有"
        root.mkdir()
        app.state.projects.existing("agy", root)
        c.post(f"/api/rooms/{rid}/talk", json={"text": "旧记录", "target": "save"})
        setup = {"room": rid, "codex": {"path": str(root)}, "agy": {"path": str(root)}}
        assert c.post("/api/projects/preview", json=setup).is_success
        assert not list(root.iterdir())
        assert c.post("/api/projects/connect", json=setup).json() == {"id": rid}
        assert app.state.projects.created == [("codex", root)]
        assert "旧记录" in (root / "AI群" / "讨论" / (rid + ".md")).read_text(encoding="utf8")
        cfg = c.get("/api/state").json()["room"]["settings"]
        cfg["mode"] = "independent"
        assert c.post(f"/api/rooms/{rid}/settings", json={"settings": cfg}).is_success
        assert c.get("/api/state").json()["room"]["settings"]["native"] == {}
