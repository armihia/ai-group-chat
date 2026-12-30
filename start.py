import argparse
import asyncio
import socket
import threading
import urllib.request
import webbrowser
from contextlib import ExitStack, suppress

import uvicorn

from room.app import make_app
from room.web_access import DEFAULT_PORT


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18763)
    parser.add_argument("--web-port", type=int, help="穿透专用的回环端口，0 表示不监听")
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args()
    address = ("127.0.0.1", options.port)
    url = f"http://127.0.0.1:{options.port}/"
    web_port = options.web_port
    if web_port is None:
        web_port = DEFAULT_PORT if options.port == 18763 else 0
    if not 0 <= web_port <= 65535 or web_port and web_port == options.port:
        parser.error("网页端口须与桌面端口不同，或设为 0")
    with ExitStack() as handles:
        sock = handles.enter_context(socket.socket())
        try:
            sock.bind(address)
        except OSError:
            with suppress(OSError):
                with urllib.request.urlopen(url, timeout=2) as page:
                    if b"heyi-local" in page.read(2048):
                        print("讨论室已经在运行", url)
                        if not options.no_browser:
                            webbrowser.open(url)
                        return
            raise SystemExit("端口已占用，请用 python start.py --port 其他端口 启动")
        sock.listen()
        sockets = [sock]
        if web_port:
            web = handles.enter_context(socket.socket())
            try:
                web.bind(("127.0.0.1", web_port))
                web.listen()
                sockets.append(web)
            except OSError:
                print(f"网页端口 {web_port} 不可用，仅启动本机入口。", flush=True)
                web_port = 0
        print(f"AI群  {url}\n关闭本窗口将停止本地服务。", flush=True)
        app = make_app(web_port=web_port)
        config = uvicorn.Config(
            app,
            log_level="warning",
            access_log=False,
            ws="none",
            proxy_headers=False,
            timeout_graceful_shutdown=2,
        )
        if not options.no_browser:
            threading.Timer(0.8, webbrowser.open, args=(url,)).start()
        server = uvicorn.Server(config)
        app.state.server = server
        with suppress(KeyboardInterrupt):
            asyncio.run(server.serve(sockets=sockets))


if __name__ == "__main__":
    main()
