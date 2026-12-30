"""网页凭密码登录，密码和权限只能在桌面端设置。按实际监听端口区分权限。"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import re
import secrets
import time
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import Receive, Scope, Send

from .cli import Json
from .store import publish

DEFAULT_PORT = 18764
COOKIE = "__Host-heyi"
PASSWORDS = PasswordHasher()
MAX_ATTEMPTS = 5
RETRY_SECONDS = 60
DAY = 86400
Permission = Literal["control", "view"]
LOCAL_ROUTES = {
    "/api/desktop/exit",
    "/api/shutdown",
    "/api/browse",
    "/api/notifications",
    "/api/projects",
    "/api/projects/connect",
    "/api/projects/preview",
}
VIEW_POST = re.compile(r"/api/rooms/[^/]+/context/search")
LOGIN_FILES = {
    "/",
    "/manifest.webmanifest",
    "/static/heyi-256.png",
    "/static/web-login.js",
    "/static/web-login.css",
    "/static/palette.css",
    "/static/logo.svg",
}


def origin_for(value: str) -> str:
    value = value.strip().lower()
    if not value:
        return ""
    if "://" not in value:
        value = "https://" + value
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        port = url.port
    except ValueError:
        raise ValueError("请填写有效的 HTTPS 网页地址") from None
    if (
        url.scheme != "https"
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?", url.netloc)
        or "." not in host
        or len(host) > 253
        or port == 0
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split("."))
        or host.rsplit(".", 1)[-1].isdigit()
    ):
        raise ValueError("请使用独立的 HTTPS 域名，地址中不带路径、参数或账号")
    return "https://" + host + (f":{port}" if port and port != 443 else "")


@dataclass
class Device:
    id: str
    name: str
    permission: Permission
    issued: int
    expires: int
    token: str = field(repr=False)

    def public(self) -> Json:
        return {
            "id": self.id,
            "name": self.name,
            "permission": self.permission,
            "issued": self.issued,
            "expires": self.expires,
        }


@dataclass(frozen=True)
class LoginPolicy:
    password_hash: str = field(default="", repr=False)
    permission: Permission = "control"
    initial: bool = False


class WebAccess:
    def __init__(self, directory: Path, port: int = 0):
        self.directory = directory
        self.port = port
        self.origin = ""
        self.enabled = False
        self.devices: list[Device] = []
        self.policy = LoginPolicy()
        self.failed: list[float] = []
        self.verifying = False
        self.warning = ""
        self.file = "web-access.json"
        path = directory / self.file
        if path.is_file():
            try:
                item = json.loads(path.read_text("utf8"))
                self.origin = origin_for(item["origin"])
                permission = item.get("permission", "control")
                digest = item.get("passwordHash", "")
                if permission not in ("view", "control") or not isinstance(digest, str):
                    raise ValueError("网页登录设置无效")
                self.policy = LoginPolicy(digest, permission, item.get("initialPassword") is True)
                self.enabled = item["enabled"] is True and bool(self.origin)
                # 未设置密码的旧配置保留网址，但不接受原有设备凭据。
                if self.enabled and digest and item.get("trusted"):
                    import win32crypt

                    raw = win32crypt.CryptUnprotectData(
                        base64.b64decode(item["trusted"]), None, None, None, 1
                    )[1]
                    self.devices = [
                        Device(**d)
                        for d in json.loads(raw)
                        if d["expires"] > time.time() and d["permission"] == self.policy.permission
                    ]
            except Exception:
                self.devices = []
                self.warning = "网页设置或设备信息无法恢复，请在本机检查网页访问设置。"

    def save(
        self, devices: list[Device], *, origin: str, enabled: bool, policy: LoginPolicy | None = None
    ) -> None:
        policy = policy or self.policy
        # 仅长期登录的设备写入磁盘。设备凭据由当前 Windows 用户的 DPAPI 保护。
        saved = [asdict(d) for d in devices if d.expires - d.issued > DAY and d.expires > time.time()]
        protected = ""
        if saved:
            try:
                import win32crypt

                raw = json.dumps(saved, ensure_ascii=False).encode("utf8")
                protected = base64.b64encode(
                    win32crypt.CryptProtectData(raw, "AI群网页设备", None, None, None, 1)
                ).decode("ascii")
            except Exception:
                raise ValueError("无法安全保存设备，请取消「记住这台设备」后重新登录") from None
        data = {
            "origin": origin,
            "enabled": enabled,
            "trusted": protected,
            "passwordHash": policy.password_hash,
            "permission": policy.permission,
            "initialPassword": policy.initial,
        }
        publish(self.directory, self.file, json.dumps(data, ensure_ascii=False))
        self.policy = policy
        self.devices = devices
        self.origin, self.enabled, self.warning = origin, enabled, ""

    def configure(self, origin: str, enabled: bool, permission: Permission | None = None) -> None:
        origin = origin_for(origin)
        if enabled and (not origin or not self.port):
            raise ValueError("请先确认独立域名和网页端口可用")
        if enabled and not self.policy.password_hash:
            raise ValueError("请先在本机设置网页密码")
        if (
            self.origin != origin
            or not enabled
            or not self.enabled
            or (permission is not None and permission != self.policy.permission)
        ):
            policy = replace(self.policy, permission=permission or self.policy.permission)
            self.save([], origin=origin, enabled=enabled, policy=policy)

    async def change_password(self, password: str, *, initial: bool = False) -> None:
        if not 8 <= len(password) <= 128 or not password.strip():
            raise ValueError("请输入 8 至 128 位非空白密码")
        digest = await asyncio.to_thread(PASSWORDS.hash, password)
        if initial and self.policy.password_hash:
            raise ValueError("已有网页密码，未覆盖")
        policy = LoginPolicy(digest, self.policy.permission, initial)
        # 密码和设备一起原子写入。失败时原密码和原登录状态仍然可用。
        self.save([], origin=self.origin, enabled=self.enabled, policy=policy)
        self.failed.clear()

    def details(self) -> Json:
        self.expire()
        return {
            "port": self.port,
            "enabled": self.enabled and bool(self.port),
            "origin": self.origin,
            "devices": [d.public() for d in self.devices],
            "warning": self.warning,
            "passwordSet": bool(self.policy.password_hash),
            "initialPassword": self.policy.initial,
            "permission": self.policy.permission,
        }

    def expire(self) -> None:
        now = time.time()
        self.devices[:] = [d for d in self.devices if d.expires > now]

    async def login(self, password: str, name: str, remember: bool) -> Device | None:
        policy = self.policy
        if not self.enabled or not self.port or not policy.password_hash:
            return None
        # 所有网页设备共用一个密码，不采信穿透请求自报的 IP 来区分尝试次数。
        tick = time.monotonic()
        self.failed[:] = [t for t in self.failed if t + RETRY_SECONDS > tick]
        if self.verifying or len(self.failed) >= MAX_ATTEMPTS:
            retry = 1 if self.verifying else math.ceil(self.failed[0] + RETRY_SECONDS - tick)
            raise HTTPException(429, f"请在 {retry} 秒后再试", headers={"Retry-After": str(retry)})
        self.verifying = True
        try:
            await asyncio.to_thread(PASSWORDS.verify, policy.password_hash, password)
        except (VerificationError, ValueError):
            if policy is self.policy:
                self.failed.append(time.monotonic())
            return None
        finally:
            self.verifying = False
        # 验证期间可能已经换密码、改权限或关闭网页，不能再签发旧设置下的会话。
        if policy is not self.policy or not self.enabled:
            return None
        self.failed.clear()
        self.expire()
        now = int(time.time())
        device = Device(
            secrets.token_hex(10),
            " ".join(name.split()) or "网页设备",
            policy.permission,
            now,
            now + (30 * DAY if remember else DAY // 2),
            secrets.token_urlsafe(32),
        )
        if remember:
            self.save([*self.devices, device], origin=self.origin, enabled=True)
        else:
            self.devices.append(device)
        return device

    def revoke(self, key: str) -> None:
        keep = [d for d in self.devices if d.id != key]
        if len(keep) != len(self.devices):
            self.save(keep, origin=self.origin, enabled=self.enabled)

    def current(self, request: Request) -> Device | None:
        token = request.cookies.get(COOKIE, "")
        if not token or not token.isascii():
            return None
        return next(
            (d for d in self.devices if d.expires > time.time() and secrets.compare_digest(d.token, token)),
            None,
        )

    def valid(self, device: Device) -> bool:
        return self.enabled and device.expires > time.time() and device in self.devices

    def is_web(self, scope: Scope) -> bool:
        server = scope.get("server")
        return bool(self.port and server and server[1] == self.port)

    def check(self, request: Request) -> Response | None:
        def denied(text: str, status: int = 403) -> JSONResponse:
            return JSONResponse({"detail": text}, status_code=status)

        headers = request.headers
        host = headers.get("host", "").lower()
        path = request.scope["path"]
        origin = headers.get("origin")
        remote = self.is_web(request.scope)
        request.state.remote = remote
        request.state.device = None
        if len(headers.getlist("host")) != 1 or len(headers.getlist("origin")) > 1:
            return denied("请求来源无效")
        if not remote:
            if (
                not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::\d{1,5})?", host)
                or (origin is not None and origin != f"http://{host}")
                or any(
                    key.startswith("x-forwarded-") or key in ("forwarded", "x-real-ip", "via")
                    for key in headers
                )
            ):
                return denied("只接受本地同源访问")
            if request.method != "GET" and headers.get("x-heyi") != "local":
                return denied("请从本地讨论室操作")
            if path in ("/api/web/login", "/api/web/session", "/api/web/logout"):
                return denied("请在已配置的网页地址使用")
            return None

        if not self.enabled or not self.origin:
            return denied("网页访问已关闭", 404)
        if (
            "https://" + host != self.origin
            or headers.getlist("x-forwarded-proto") != ["https"]
            or (origin is not None and origin != self.origin)
            or (headers.get("sec-fetch-site") == "cross-site" and path != "/")
        ):
            return denied("请使用已配置的 HTTPS 网页地址")
        if request.method not in ("GET", "POST"):
            return denied("请求方式无效", 405)
        if request.method == "POST":
            if origin != self.origin or headers.get("x-heyi") != "local":
                return denied("请从AI群网页操作")
            length = headers.get("content-length", "")
            upload = re.fullmatch(r"/api/rooms/[^/]+/library", path)
            limit = 1024 if path == "/api/web/login" else 2 << 20
            if not re.fullmatch("[0-9]{1,19}", length) or (not upload and int(length) > limit):
                return denied("请求过大或缺少长度", 413)
            if path == "/api/web/login":
                return None
        device = request.state.device = self.current(request)
        if not device:
            if request.method == "GET" and path in LOGIN_FILES:
                return None
            return denied("请先登录 AI群", 401)
        if (
            path.startswith("/api/web/access")
            or path in LOCAL_ROUTES
            or path.endswith(("/skills/import", "/skills/preview"))
        ):
            return denied("这项操作只能在电脑本机完成")
        if (
            device.permission == "view"
            and request.method != "GET"
            and path != "/api/web/logout"
            and not VIEW_POST.fullmatch(path)
        ):
            return denied("当前网页仅可查看，权限由电脑端设置")
        return None


class WebCompression(GZipMiddleware):
    """只压缩大块页面内容。实时流和登录响应保持独立。"""

    def __init__(self, app, access: WebAccess):
        super().__init__(app, minimum_size=1200, compresslevel=4)
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if self.access.is_web(scope) and (
            path == "/api/state" or path.startswith("/static/") or path.endswith("/timeline-html")
        ):
            await super().__call__(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class WebConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = Field(max_length=300)
    enabled: bool = Field(strict=True)
    permission: Permission | None = None


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=8, max_length=128)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=50)
    remember: bool = Field(default=False, strict=True)


@lru_cache(maxsize=4)
def address_qr(origin: str) -> str:
    # 二维码只包含网站地址，密码不会进入网址。
    try:
        from reportlab.graphics.barcode import createBarcodeDrawing

        svg = createBarcodeDrawing("QR", value=origin + "/", width=200, height=200).asString("svg")
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf8")).decode("ascii")
    except (ImportError, OSError, ValueError):
        return ""


def install(app: FastAPI, access: WebAccess, changed: Callable[[], None]) -> None:
    router = APIRouter(prefix="/api/web")
    app.state.web_access = access
    app.add_middleware(WebCompression, access=access)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI 的默认校验响应可能回显请求字段，密码表单只返回提示。
        if request.scope["path"] in ("/api/web/login", "/api/web/access/password"):
            return JSONResponse({"detail": "请检查密码和输入格式"}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @router.get("/access")
    async def details():
        return access.details()

    @router.post("/access")
    async def configure(form: WebConfig):
        access.configure(form.origin, form.enabled, form.permission)
        changed()
        return access.details()

    @router.post("/access/password")
    async def change_password(form: PasswordChange):
        await access.change_password(form.password.get_secret_value())
        changed()
        return access.details()

    @router.get("/access/qr")
    async def qr():
        return {"image": await asyncio.to_thread(address_qr, access.origin) if access.enabled else ""}

    @router.post("/access/revoke/{key}")
    async def revoke(key: str):
        access.revoke(key)
        changed()
        return access.details()

    @router.get("/session")
    async def session(request: Request):
        return request.state.device.public()

    @router.post("/login")
    async def login(form: Login):
        device = await access.login(form.password.get_secret_value(), form.name, form.remember)
        if not device:
            return JSONResponse({"detail": "密码不正确，请重试。"}, status_code=401)
        response = JSONResponse(device.public())
        response.set_cookie(
            COOKIE,
            device.token,
            secure=True,
            httponly=True,
            samesite="strict",
            max_age=30 * DAY if form.remember else None,
            path="/",
        )
        return response

    @router.post("/logout")
    async def logout(request: Request):
        access.revoke(request.state.device.id)
        changed()
        response = JSONResponse({})
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
        return response

    app.include_router(router)
