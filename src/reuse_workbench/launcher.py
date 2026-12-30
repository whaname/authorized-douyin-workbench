from __future__ import annotations

import argparse
import socket
import threading
import time
import webbrowser

import uvicorn

from .app import create_app
from .config import Settings


def _available_port(start: int = 8765) -> int:
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("找不到可用的本机端口")


def _wait_until_ready(port: int, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def run(
    *,
    port: int | None = None,
    open_browser: bool = True,
    show_window: bool = True,
    smoke_seconds: float | None = None,
) -> int:
    settings = Settings.from_env()
    settings.ensure_dirs()
    selected_port = port or _available_port()
    application = create_app(settings, start_worker=True)
    config = uvicorn.Config(
        application,
        host="127.0.0.1",
        port=selected_port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="web-server", daemon=True)
    thread.start()
    if not _wait_until_ready(selected_port):
        server.should_exit = True
        thread.join(timeout=5)
        return 1
    url = f"http://127.0.0.1:{selected_port}/"
    if open_browser:
        webbrowser.open(url)

    if not show_window or smoke_seconds is not None:
        try:
            if smoke_seconds is not None:
                time.sleep(max(0.1, smoke_seconds))
            else:
                while thread.is_alive():
                    time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            thread.join(timeout=10)
        return 0

    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            thread.join(timeout=10)
        return 0

    root = tk.Tk()
    root.title("授权视频下载工作台")
    root.geometry("440x260")
    root.resizable(False, False)
    root.configure(bg="#f5f4ed")

    frame = ttk.Frame(root, padding=26)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="授权视频下载工作台", font=("Microsoft YaHei UI", 18, "bold")).pack(
        anchor="w"
    )
    ttk.Label(
        frame,
        text="软件已在本机运行。关闭此窗口会同时停止服务。",
        wraplength=380,
    ).pack(anchor="w", pady=(8, 18))
    ttk.Label(frame, text=url, foreground="#176b4d", font=("Consolas", 11, "bold")).pack(
        anchor="w", pady=(0, 20)
    )
    buttons = ttk.Frame(frame)
    buttons.pack(fill="x")
    ttk.Button(buttons, text="打开工作台", command=lambda: webbrowser.open(url)).pack(
        side="left", ipadx=16, ipady=7
    )

    def close() -> None:
        server.should_exit = True
        root.destroy()

    ttk.Button(buttons, text="退出软件", command=close).pack(side="right", ipadx=16, ipady=7)
    root.protocol("WM_DELETE_WINDOW", close)
    try:
        root.mainloop()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-window", action="store_true")
    parser.add_argument("--smoke-seconds", type=float)
    args, _ = parser.parse_known_args(argv)
    return run(
        port=args.port,
        open_browser=not args.no_browser,
        show_window=not args.no_window,
        smoke_seconds=args.smoke_seconds,
    )


if __name__ == "__main__":
    raise SystemExit(main())

