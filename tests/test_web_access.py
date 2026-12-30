"""网页入口的身份边界与同一讨论室的操作验证。只使用临时数据。"""

from __future__ import annotations

import asyncio
import secrets
import json
import threading
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from room.app import make_app
from room import web_access
from room.web_access import COOKIE, MAX_ATTEMPTS, RETRY_SECONDS, WebAccess, origin_for

HOST = "heyi.example.test"
ORIGIN = f"https://{HOST}"
HEADERS = {"X-Heyi": "local", "X-Forwarded-Proto": "https", "Host": HOST, "Origin": ORIGIN}
PORT = 18764
PASSWORD = secrets.token_urlsafe(24)


def gateway(app):
    return TestClient(app, base_url=ORIGIN + f":{PORT}", headers=HEADERS, follow_redirects=False)


@pytest.fixture
def clients(tmp_path):
    app = make_app(tmp_path, probe=False, web_port=PORT)
    with TestClient(app, base_url="http://127.0.0.1:18763", headers={"X-Heyi": "local"}) as local:
        web = gateway(app)
        try:
            enable_web(local)
            yield local, web, app
        finally:
            web.close()


def enable_web(local):
    local.post("/api/web/access/password", json={"password": PASSWORD}).raise_for_status()
    local.post("/api/web/access", json={"origin": ORIGIN, "enabled": True}).raise_for_status()


def set_role(local, permission):
    local.post(
        "/api/web/access", json={"origin": ORIGIN, "enabled": True, "permission": permission}
    ).raise_for_status()


def login(local, web, permission="control", remember=False):
    set_role(local, permission)
    response = web.post(
        "/api/web/login", json={"password": PASSWORD, "name": "测试手机", "remember": remember}
    )
    assert response.is_success, response.text
    return response


def test_origin_must_be_a_dedicated_https_site():
    assert origin_for(" Team.Example.Test/ ") == "https://team.example.test"
    assert origin_for(ORIGIN + ":443") == ORIGIN
    assert origin_for(ORIGIN + ":8443") == ORIGIN + ":8443"
    for site in (
        "https://localhost",
        "http://x.test",
        "https://127.0.0.1:18763",
        "https://user@x.test",
        "https://x.test/path",
        "https://a.test?token=1",
        "https://a.test/#login",
        "https://x..test",
        "*.test",
    ):
        with pytest.raises(ValueError):
            origin_for(site)


def test_listener_protects_messages_files_stream_and_local_actions(clients):
    local, web, app = clients
    rid = local.get("/api/state").json()["room"]["id"]
    base = f"/api/rooms/{rid}"
    assert local.post(base + "/talk", json={"text": "私有原文", "target": "save"}).is_success
    assert web.get("/").status_code == 200 and 'type="password"' in web.get("/").text
    assert "私有原文" not in web.get("/").text
    manifest = web.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert manifest.json()["short_name"] == "AI群"
    assert web.get("/static/heyi-256.png").content.startswith(b"\x89PNG")
    for path in (
        "/api/state",
        "/api/events",
        base + "/export",
        base + "/attachments/1",
        base + "/library/1",
        "/static/app.js",
        "/static/boot.js",
        "/static/dist/room.js",
        "/static/dist/room.css",
        "/api/web/access",
    ):
        response = web.get(path)
        assert response.status_code == 401 and "私有原文" not in response.text
    assert web.get("/api/state", headers={"host": "127.0.0.1:18763"}).status_code == 403
    assert web.get("/", headers={"X-Forwarded-Proto": "http"}).status_code == 403
    assert (
        web.get(
            "/", headers={"Host": "other.example.test", "Origin": "https://other.example.test"}
        ).status_code
        == 403
    )
    assert local.get("/api/state", headers={"X-Forwarded-Proto": "https"}).status_code == 403
    assert local.get("/api/web/access", headers={"Host": HOST}).status_code == 403
    assert local.post("/api/web/login", json={"password": "00000000"}).status_code == 403
    assert web.post(base + "/talk", json={"text": "未登录"}).status_code == 401
    assert web.post("/api/web/login", json={"password": "a" * 1400}).status_code == 413
    assert (
        web.post(
            "/api/web/login", json={"password": "test"}, headers={"Origin": "https://foreign.test"}
        ).status_code
        == 403
    )
    assert web.post("/api/web/login", json={"password": "test"}, headers={"X-Heyi": ""}).status_code == 403
    assert len(local.get("/api/state").json()["messages"]) == 1


def test_password_login_reuse_and_throttling(clients):
    local, web, app = clients
    auth = app.state.web_access
    assert PASSWORD not in local.get("/api/web/access").text
    assert "/api/web/pair" not in web.get("/static/web-login.js").text
    assert local.post("/api/web/access/code", json={"permission": "control"}).status_code == 404
    assert local.post("/api/web/access/cancel", json={}).status_code == 404
    assert web.post("/api/web/pair", json={"code": "00000000"}).status_code == 401
    for _ in range(MAX_ATTEMPTS):
        assert web.post("/api/web/login", json={"password": "错误密码"}).status_code == 401
    locked = web.post("/api/web/login", json={"password": PASSWORD})
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0
    assert not auth.devices
    auth.failed[:] = [v - RETRY_SECONDS - 1 for v in auth.failed]
    ok = web.post("/api/web/login", json={"password": PASSWORD})
    assert ok.is_success and ok.json()["permission"] == "control" and len(auth.devices) == 1
    fields = ok.headers["set-cookie"].lower()
    assert all(v in fields for v in ("httponly", "secure", "path=/", "samesite=strict"))
    assert "domain=" not in fields and "max-age=" not in fields
    assert COOKIE in web.cookies
    assert not any(k in ok.json() for k in ("token", "password", "passwordHash", "trusted"))
    assert web.post("/api/web/logout", json={}).is_success
    assert web.post("/api/web/login", json={"password": PASSWORD}).is_success


def test_password_change_is_local_only_persistent_and_revokes_old_logins(clients, tmp_path):
    local, web, app = clients
    password_url = "/api/web/access/password"
    new = "新的测试密码（含 空格）"
    previous = login(local, web, remember=sys.platform == "win32").json()
    device = app.state.web_access.devices[0]
    assert web.post(password_url, json={"password": new}).status_code == 403
    assert local.post(password_url, json={"password": "        "}).status_code == 400
    invalid = local.post(password_url, json={"password": new, "permission": "control"})
    assert invalid.status_code == 422 and new not in invalid.text
    assert web.get("/api/web/session").json() == previous
    updated = local.post(password_url, json={"password": new})
    assert updated.is_success and updated.json()["passwordSet"] and not updated.json()["devices"]
    assert not app.state.web_access.valid(device)
    assert web.get("/api/state").status_code == 401
    assert web.post("/api/web/login", json={"password": PASSWORD}).status_code == 401
    assert web.post("/api/web/login", json={"password": new}).is_success
    stored = (tmp_path / "web-access.json").read_text("utf8")
    assert new not in stored and PASSWORD not in stored
    digest = json.loads(stored)["passwordHash"]
    assert digest.startswith("$argon2id$")
    for result in (updated, local.get("/api/web/access"), web.get("/"), web.get("/api/state")):
        assert digest not in result.text and new not in result.text
    restored = WebAccess(tmp_path, PORT)
    assert not restored.devices
    assert asyncio.run(restored.login(new, "重新登录", False)) is not None
    set_role(local, "view")
    assert web.get("/api/state").status_code == 401
    assert web.post("/api/web/login", json={"password": new}).json()["permission"] == "view"
    assert WebAccess(tmp_path, PORT).details()["permission"] == "view"


@pytest.mark.asyncio
async def test_migrate_without_a_shared_default_and_roll_back_failed_save(tmp_path, monkeypatch):
    file = tmp_path / "web-access.json"
    file.write_text(json.dumps({"origin": ORIGIN, "enabled": True, "trusted": ""}), encoding="utf8")
    access = WebAccess(tmp_path, PORT)
    assert access.enabled and not access.details()["passwordSet"]
    assert await access.login(PASSWORD, "浏览器", False) is None
    await access.change_password(PASSWORD, initial=True)
    restored = WebAccess(tmp_path, PORT)
    assert restored.details()["initialPassword"] and restored.origin == ORIGIN
    with pytest.raises(ValueError, match="未覆盖"):
        await restored.change_password("不可覆盖的测试口令", initial=True)
    old = await restored.login(PASSWORD, "浏览器", False)
    assert old is not None
    before = file.read_bytes()

    def fail(*args):
        raise OSError("模拟保存失败")

    monkeypatch.setattr(web_access, "publish", fail)
    with pytest.raises(OSError, match="模拟保存失败"):
        await restored.change_password("另一段测试口令-42")
    assert restored.valid(old) and before == file.read_bytes()
    assert await restored.login(PASSWORD, "原密码仍可用", False)


@pytest.mark.asyncio
async def test_stale_verification_cannot_issue_session_after_password_change(tmp_path, monkeypatch):
    access = WebAccess(tmp_path, PORT)
    await access.change_password(PASSWORD)
    access.configure(ORIGIN, True)
    started = threading.Event()
    finish = threading.Event()
    verify = web_access.PasswordHasher.verify

    def delayed(self, digest, value):
        started.set()
        assert finish.wait(10)
        return verify(self, digest, value)

    monkeypatch.setattr(web_access.PasswordHasher, "verify", delayed)
    pending = asyncio.create_task(access.login(PASSWORD, "旧会话", False))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        await access.change_password("更新口令-仅测试")
    finally:
        finish.set()
    assert await pending is None and not access.devices


def test_authorized_device_uses_live_room_and_can_be_removed(clients):
    local, web, app = clients
    device = login(local, web).json()
    row = local.get("/api/state").json()
    rid = row["room"]["id"]
    base = f"/api/rooms/{rid}"
    assert row["webDevice"] is None
    assert web.get("/api/state").json()["webDevice"] == device
    assert web.get("/api/web/session").json() == device
    for method, path in [
        ("get", "/api/web/access"),
        ("get", "/api/web/access/qr"),
        ("post", "/api/web/access/password"),
        ("post", "/api/web/access"),
        ("post", "/api/shutdown"),
        ("post", "/api/browse"),
        ("post", "/api/projects"),
        ("post", base + "/skills/import"),
        ("post", base + "/skills/preview"),
    ]:
        assert web.request(method, path, json={} if method == "post" else None).status_code == 403
    assert web.post("/api/import", json={"source": str(Path.cwd() / "README.md")}).status_code == 400
    assert web.post(base + "/picture", json={"source": "D:/example.png"}).status_code == 400
    assert web.post(base + "/talk", json={"text": "手机发出的原话", "target": "save"}).is_success
    assert local.get("/api/state").json()["messages"][-1]["body"] == "手机发出的原话"
    assert local.post(base + "/talk", json={"text": "电脑发出的原话", "target": "save"}).is_success
    r = web.get("/api/state")
    assert r.json()["messages"][-1]["body"] == "电脑发出的原话"
    assert r.headers["content-encoding"] == "gzip"
    assert (
        web.post(
            base + "/talk",
            headers={"origin": "https://another.example.test"},
            json={"target": "save", "text": "无效"},
        ).status_code
        == 403
    )
    assert web.cookies[COOKIE] not in local.get("/api/web/access").text
    removed = local.post("/api/web/access/revoke/" + device["id"], json={})
    assert removed.json()["devices"] == []
    assert web.get("/api/state").status_code == 401
    assert not app.state.hub.jobs


def test_view_only_cannot_write_or_promote_itself(clients):
    local, web, app = clients
    set_role(local, "view")
    injected = web.post("/api/web/login", json={"password": PASSWORD, "permission": "control"})
    assert injected.status_code == 422 and PASSWORD not in injected.text
    device = web.post("/api/web/login", json={"password": PASSWORD}).json()
    assert device["permission"] == "view"
    rid = web.get("/api/state").json()["room"]["id"]
    base = f"/api/rooms/{rid}"
    file = local.post(base + "/library?name=f.txt", content=b"private draft").json()
    url = base + "/library/" + str(file["id"])
    assert web.get(url).status_code == 400 and web.get(url + "/preview").status_code == 400
    assert local.post(base + "/talk", json={"target": "save", "library": [file["id"]]}).is_success
    assert web.get(url).content == b"private draft"
    assert web.post(base + "/context/search", json={"query": "题目"}).is_success
    for p in (
        "/talk",
        "/execute",
        "/automation/start",
        "/library",
        "/settings",
        "/tasks/1/approvals/2",
        "/documents/1/quick",
    ):
        assert web.post(base + p, json={"text": "修改"}).status_code == 403
    assert web.post("/api/web/access", json={"origin": ORIGIN, "enabled": True}).status_code == 403
    assert not app.state.hub.jobs
    assert web.post("/api/web/logout", json={}).is_success
    assert web.get("/api/state").status_code == 401
    assert not local.get("/api/web/access").json()["devices"]


def test_disable_or_address_change_closes_all_sessions(clients):
    local, web, app = clients
    auth = app.state.web_access
    login(local, web)
    auth.devices[0].expires = int(time.time()) - 1
    assert web.get("/api/web/session").status_code == 401
    login(local, web)
    active = auth.devices[0]
    assert auth.valid(active)
    local.post("/api/web/access", json={"origin": "https://other.example.test", "enabled": True})
    assert not auth.valid(active)
    assert web.get("/").status_code == 403
    local.post("/api/web/access", json={"origin": ORIGIN, "enabled": True})
    assert web.get("/api/state").status_code == 401
    login(local, web)
    local.post("/api/web/access", json={"origin": ORIGIN, "enabled": False})
    assert web.get("/api/state").status_code == 404
    assert not auth.devices


def test_writes_from_two_screens_do_not_overwrite_unrelated_settings(clients):
    local, web, app = clients
    login(local, web)
    original = web.get("/api/state").json()["room"]
    path = f"/api/rooms/{original['id']}/settings"
    first = local.post(
        path,
        json={
            "name": "电脑改过的标题",
            "changed": ["ask_on_dispute"],
            "settings": {**original["settings"], "ask_on_dispute": True},
        },
    )
    assert first.is_success
    # 模拟手机还没有收到上一次保存的刷新事件。
    second = web.post(
        path, json={"changed": ["style"], "settings": {**original["settings"], "style": "detailed"}}
    )
    assert second.is_success, second.text
    state = local.get("/api/state").json()["room"]
    assert state["name"] == "电脑改过的标题"
    assert state["settings"]["ask_on_dispute"] and state["settings"]["style"] == "detailed"
    assert (
        web.post(path, json={"changed": ["unknown"], "settings": original["settings"]}).status_code == 400
    )
    assert (
        web.post(
            path, json={"changed": ["mode"], "settings": {**original["settings"], "mode": "paired"}}
        ).status_code
        == 400
    )


@pytest.mark.skipif(sys.platform != "win32", reason="持久登录使用 Windows DPAPI")
def test_only_remembered_devices_survive_and_tokens_never_written_in_clear(clients, tmp_path):
    local, web, app = clients
    device = login(local, web, remember=True).json()
    token = web.cookies[COOKIE]
    assert token not in (tmp_path / "web-access.json").read_text("utf8")
    assert "测试手机" not in json.dumps(
        json.loads((tmp_path / "web-access.json").read_text("utf8")), ensure_ascii=False
    )
    other = gateway(app)
    try:
        login(local, other)
        assert len(local.get("/api/web/access").json()["devices"]) == 2
        restored = WebAccess(tmp_path, PORT)
        assert restored.details()["devices"] == [device] and restored.devices[0].token == token
        local.post("/api/web/access/revoke/" + device["id"], json={})
        assert not WebAccess(tmp_path, PORT).devices
        assert web.get("/api/state").status_code == 401 and other.get("/api/state").is_success
    finally:
        other.close()


def test_archive_setting_and_web_access(clients):
    from room import alerts
    from room.store import Settings

    local, web, app = clients
    db = app.state.hub.store
    rid = db.create("随手讨论", Settings(temporary=True))
    path = f"/api/rooms/{rid}/archive-room"
    assert local.get("/api/state").json()["notifications"]["archive_on_close"]
    assert local.post("/api/notifications", json={"archive_on_close": False}).is_success
    assert local.post("/api/notifications", json={"sound": False}).is_success
    assert not alerts.preferences(db.db).archive_on_close
    assert local.post("/api/desktop/exit", json={}).json()["archived"] == []
    assert not db.room(rid)["settings"]["archived"]
    login(local, web, "view")
    assert web.post(path, json={"enabled": True}).status_code == 403
    assert web.post("/api/desktop/exit", json={}).status_code == 403
    web.post("/api/web/logout", json={})
    login(local, web)
    assert web.post("/api/desktop/exit", json={}).status_code == 403
    assert web.post(path, json={"enabled": True}).is_success
    assert db.room(rid)["settings"]["archived"]
    assert web.post(f"/api/rooms/{rid}/talk", json={"target": "save", "text": "恢复到原群"}).is_success
    assert not db.room(rid)["settings"]["archived"]
