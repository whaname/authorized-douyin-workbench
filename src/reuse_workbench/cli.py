from __future__ import annotations

import argparse
import json
import sys

import uvicorn

from .config import Settings
from .db import Database
from .douyin_service import DouyinError, DouyinService
from .repository import Repository


def _doctor(settings: Settings) -> int:
    settings.ensure_dirs()
    repo = Repository(Database(settings.db_path))
    service = DouyinService(settings, repo)
    session = service.session_status()
    report = {
        "data_dir": str(settings.home),
        "douyin_cli": str(settings.douyin_cli),
        "douyin_cli_present": settings.douyin_cli.is_file(),
        "browser_dir_present": settings.playwright_browsers_dir.is_dir(),
        "logged_in": session["logged_in"],
        "session_message": session["message"],
        "downloads_dir": str(settings.downloads_dir),
        "accounts": len(repo.list_accounts()),
        "jobs": len(repo.list_jobs()),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["douyin_cli_present"] and report["browser_dir_present"] else 1


def _login(settings: Settings, timeout: int) -> int:
    settings.ensure_dirs()
    repo = Repository(Database(settings.db_path))
    try:
        result = DouyinService(settings, repo).login(timeout)
    except DouyinError as exc:
        print(f"登录失败：{exc}", file=sys.stderr)
        return 1
    print(result["message"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="workbench", description="授权抖音视频下载工作台")
    parser.add_argument(
        "--home",
        default=None,
        help="数据目录；默认 .workbench-data，也可设置 CONTENT_WORKBENCH_HOME",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="启动本机网页")
    serve.add_argument("--host", default="127.0.0.1", help="默认只监听本机，不建议暴露公网")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-worker", action="store_true", help="仅用于前端开发调试")
    commands.add_parser("doctor", help="检查本地依赖和登录状态，不输出 Cookie")
    login = commands.add_parser("login", help="打开浏览器完成抖音登录")
    login.add_argument("--timeout", type=int, default=300)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env(args.home)
    if args.command == "doctor":
        raise SystemExit(_doctor(settings))
    if args.command == "login":
        raise SystemExit(_login(settings, args.timeout))
    if args.command == "serve":
        if args.no_worker:
            from .app import create_app

            application = create_app(settings, start_worker=False)
            uvicorn.run(application, host=args.host, port=args.port, log_level="info")
        else:
            from .app import create_app

            uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="info")
        return
    raise SystemExit(2)

