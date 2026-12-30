"""两台设备访问同一个临时讨论室。测试证书只用于回环，浏览器不访问公网。"""

import asyncio
import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from room.app import make_app
from room.automatic import Flow
from room.dialogue import Hub
from room.store import Store, Settings
from test_decisions import CARD
from test_web_access import PASSWORD
from ui_helpers import open_settings

HOST = "heyi.example.test"


def certificate(folder):
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=2))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    (folder / "test.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "test.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )


@contextmanager
def two_ports(tmp_path):
    certificate(tmp_path)
    finish = threading.Event()

    class Speaker:
        def __init__(self, name, notify, write):
            self.notify = notify
            assert not write

        async def run(self, *args):
            self.notify("text", "正在核对测试证据")
            while not finish.is_set():
                await asyncio.sleep(0.03)
            return "核对结束，记录完整。"

    h = Hub(Store(tmp_path / "data"), Speaker)
    room = h.store.rooms()[0]["id"]
    h.store.update(room, "插图方案", Settings())
    r2 = h.store.create("验收方案")
    decision = h.add(
        r2, "codex", "需要决定验证顺序", "decision", title=CARD["question"], decision=CARD, state="pending"
    )
    r3 = h.store.create("讨论提纲")
    h.automation.flows[r3] = Flow(
        goal="检查讨论流程",
        target={"member": "codex", "project": "本机示例"},
        destination="Codex · 样例项目",
        phase="quota",
        reason="每周额度不足",
    )
    h.add(room, "user", "首份开工内容", "brief", title="本周工作安排")
    with socket.socket() as desk, socket.socket() as web:
        for listener in (desk, web):
            listener.bind(("127.0.0.1", 0))
            listener.listen()
        port = web.getsockname()[1]
        app = make_app(hub=h, probe=False, web_port=port)
        main = uvicorn.Server(
            uvicorn.Config(
                app, proxy_headers=False, ws="none", log_level="error", timeout_graceful_shutdown=2
            )
        )
        secure = uvicorn.Server(
            uvicorn.Config(
                app,
                proxy_headers=False,
                ws="none",
                lifespan="off",
                log_level="error",
                timeout_graceful_shutdown=2,
                ssl_certfile=str(tmp_path / "test.pem"),
                ssl_keyfile=str(tmp_path / "test.key"),
            )
        )

        async def serve():
            await asyncio.gather(main.serve(sockets=[desk]), secure.serve(sockets=[web]))

        thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if main.started and secure.started:
                    break
                time.sleep(0.03)
            assert main.started and secure.started
            yield (
                f"http://127.0.0.1:{desk.getsockname()[1]}",
                f"https://{HOST}:{port}",
                room,
                r2,
                decision,
                finish,
            )
        finally:
            finish.set()
            main.should_exit = secure.should_exit = True
            thread.join(6)


def snap(page, name, selector=None):
    root = os.environ.get("HEYI_WEB_TEST_IMAGES")
    if not root:
        return
    item = page.locator(selector) if selector else page
    item.screenshot(path=str(Path(root) / (name + ".png")), animations="disabled")


def test_secure_web_login_stream_inbox_and_revoke(tmp_path):
    with two_ports(tmp_path) as (desktop, url, rid, r2, decision, finish), sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=True,
            args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1", "--no-proxy-server"],
        )
        errors = []
        pc = browser.new_page(viewport={"width": 1510, "height": 960})
        phone = browser.new_page(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            ignore_https_errors=True,
            extra_http_headers={"X-Forwarded-Proto": "https"},
        )
        for page in [pc, phone]:
            page.set_default_timeout(12000)
            page.on("pageerror", lambda e: errors.append(str(e)))
        pc.goto(desktop + "/#web-access")
        expect(pc.locator("#roomName")).to_have_text("插图方案")
        expect(pc.locator("#settingsSection")).to_have_value("webAccess")
        pc.locator("#newWebPassword").fill(PASSWORD)
        pc.locator("#confirmWebPassword").fill("另一段不匹配的测试口令")
        pc.locator("#saveWebPassword").click()
        expect(pc.locator("#webPasswordError")).to_contain_text("不一致")
        pc.locator("#confirmWebPassword").fill(PASSWORD)
        pc.locator("#saveWebPassword").click()
        expect(pc.locator("#editWebPassword")).to_be_visible()
        pc.locator("#publicOrigin").fill(url)
        pc.locator("[data-do=webEnable]").click()
        expect(pc.locator("#siteQr")).to_be_visible()
        assert pc.locator("#siteQr").evaluate("img=>img.naturalWidth>0")
        pc.locator("#zoomSiteQr").click()
        assert pc.locator("#siteQr").bounding_box()["width"] >= 260
        pc.locator("#zoomSiteQr").click()
        snap(pc, "web-settings", "#modal")
        phone.goto(url)
        expect(phone.locator("#login")).to_be_visible()
        snap(phone, "login")
        assert not phone.locator("#log").count()
        expect(phone.locator("input:not([type=checkbox])")).to_have_count(1)
        expect(phone.locator("#password")).to_have_attribute("type", "password")
        phone.locator("#password").fill("输错密码")
        phone.locator("#login").click()
        expect(phone.locator("#loginError")).to_contain_text("密码不正确")
        phone.locator("#password").fill(PASSWORD)
        phone.locator("#password").press("Enter")
        expect(phone.locator("#roomName")).to_have_text("插图方案")
        expect(pc.locator("#webDevices .signed-device")).to_have_count(1)
        pc.keyboard.press("Escape")
        phone.locator("#draft").fill("带到别的页面前的草稿")
        phone.locator("#draft").press("Enter")
        expect(phone.locator("#draft")).to_have_value("带到别的页面前的草稿\n")
        phone.locator("#listButton").click()
        expect(phone.locator("#inboxCount")).to_have_text("3")
        phone.locator("#inboxButton").click()
        expect(phone.locator(".inbox-row")).to_have_count(3)
        snap(phone, "inbox")
        assert phone.locator("#modal").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        phone.locator('[data-kind="decision"].inbox-row').click()
        expect(phone.locator("#roomName")).to_have_text("验收方案")
        expect(phone.locator("#modal .decision-card")).to_be_visible()
        ack = pc.request.post(
            desktop + f"/api/rooms/{r2}/decisions/{decision}",
            headers={"X-Heyi": "local"},
            data={"option": 1},
        )
        assert ack.ok, ack.text()
        expect(phone.locator("#modal")).not_to_be_visible()
        expect(phone.locator("#inboxCount")).to_have_text("2")
        phone.locator("#listButton").click()
        phone.locator("#inboxButton").click()
        phone.locator('[data-kind="paused"].inbox-row').click()
        expect(phone.locator(".resume-plan")).to_contain_text("每周额度不足")
        phone.keyboard.press("Escape")
        phone.locator("#listButton").click()
        phone.locator("#inboxButton").click()
        phone.locator('[data-kind="ready"].inbox-row').click()
        expect(phone.locator("#modal .markdown")).to_contain_text("首份开工内容")
        phone.keyboard.press("Escape")
        expect(phone.locator("#draft")).to_have_value("带到别的页面前的草稿\n")
        phone.locator("#draft").fill("@Codex 流式同步检查")
        phone.locator("#send").click()
        expect(pc.locator("#live")).to_contain_text("正在核对测试证据")
        expect(phone.locator("#live")).to_contain_text("正在核对测试证据")
        finish.set()
        for page in (phone, pc):
            expect(page.locator("#log")).to_contain_text("核对结束，记录完整。")
            assert page.locator("#layout").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        snap(phone, "mobile-chat")
        open_settings(pc, "webAccess")
        pc.once("dialog", lambda prompt: prompt.accept())
        pc.locator('[data-do="webRevoke"]').click()
        expect(phone.locator("#login")).to_be_visible()
        expect(phone.locator("#log")).to_have_count(0)
        expect(pc.locator("#webDevices .signed-device")).to_have_count(0)
        phone.locator("#password").fill(PASSWORD)
        phone.locator("#login").click()
        expect(phone.locator("#roomName")).to_be_visible()
        open_settings(phone, "webAccess")
        expect(phone.locator("#editWebPassword")).to_have_count(0)
        phone.keyboard.press("Escape")
        pc.locator("#editWebPassword").click()
        snap(pc, "change-password", "#modal")
        new_password = secrets.token_urlsafe(24)
        pc.locator("#newWebPassword").fill(new_password)
        pc.locator("#confirmWebPassword").fill(new_password)
        pc.locator("#saveWebPassword").click()
        expect(phone.locator("#login")).to_be_visible()
        expect(pc.locator("#webPasswordForm")).to_be_hidden()
        phone.locator("#password").fill(PASSWORD)
        phone.locator("#login").click()
        expect(phone.locator("#loginError")).to_contain_text("密码不正确")
        pc.locator("#webRole").select_option("view")
        expect(pc.locator("#webScope")).to_contain_text("不能发言")
        phone.locator("#password").fill(new_password)
        phone.locator("#login").click()
        expect(phone.locator("#viewOnly")).to_be_visible()
        expect(phone.locator("#draft")).to_be_hidden()
        expect(phone.locator("#log")).to_contain_text("核对结束，记录完整。")
        phone.locator("#viewOnly").click()
        phone.once("dialog", lambda prompt: prompt.accept())
        phone.locator("[data-do=webLogout]").click()
        expect(phone.locator("#login")).to_be_visible()
        assert not errors
        browser.close()


def test_web_start_recovers_from_gateway_errors_and_never_shows_empty_room(tmp_path):
    """穿透端资源请求短暂失败时重试。持续失败时给出明确的重新加载入口。"""
    from collections import Counter
    from urllib.parse import urlsplit

    with two_ports(tmp_path) as (desktop, url, rid, _other, _decision, _finish), sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=True,
            args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1", "--no-proxy-server"],
        )
        try:
            page = browser.new_page(
                ignore_https_errors=True, extra_http_headers={"X-Forwarded-Proto": "https"}
            )
            page.set_default_timeout(12000)
            local = p.request.new_context(base_url=desktop, extra_http_headers={"X-Heyi": "local"})
            assert local.post("/api/web/access/password", data={"password": PASSWORD}).ok
            enabled = local.post("/api/web/access", data={"origin": url, "enabled": True})
            assert enabled.ok
            local.dispose()
            counts = Counter()
            paths = {"/static/dist/room.js", "/static/dist/room.css", "/api/state"}
            unavailable = True

            def fail_once(route):
                path = urlsplit(route.request.url).path
                counts[path] += 1
                if path in paths and (counts[path] == 1 or (unavailable and path == "/api/state")):
                    route.fulfill(status=502, body="Bad Gateway")
                else:
                    route.continue_()

            page.route("**/*", fail_once)
            page.goto(url)
            page.locator("#password").fill(PASSWORD)
            page.locator("#login").click()
            expect(page.locator("#startupStatus")).to_contain_text("无法打开讨论")
            expect(page.locator("#layout")).to_be_hidden()
            assert counts["/api/state"] == 3 and counts["/api/web/login"] == 1
            assert counts["/static/dist/room.js"] == 2 and counts["/static/dist/room.css"] == 2
            counts.clear()
            unavailable = False
            page.locator("#startupReload").click()
            expect(page.locator("#roomName")).to_have_text("插图方案")
            expect(page.locator("#startup")).to_be_hidden()
            expect(page.locator("#rooms [data-do=room]")).to_have_count(3)
            assert {counts[x] for x in paths} == {2}
            assert not counts["/api/web/login"] and not counts["/static/app.js"]
            assert not counts["/static/dialogs.js"] and not counts["/static/style.css"]
            assert page.evaluate("typeof window.katex.render") == "function"
            assert page.locator("#layout").evaluate("e=>getComputedStyle(e).display") == "grid"
        finally:
            browser.close()
