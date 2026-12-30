from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import Settings
from .db import Database
from .douyin_service import DouyinError, DouyinService, LoginRequiredError, normalize_account_url
from .repository import Repository
from .worker import DownloadWorker


def _redirect(url: str, *, error: str | None = None, message: str | None = None) -> RedirectResponse:
    separator = "&" if "?" in url else "?"
    if error:
        url += f"{separator}error={quote(error)}"
    elif message:
        url += f"{separator}message={quote(message)}"
    return RedirectResponse(url=url, status_code=303)


def create_app(settings: Settings | None = None, *, start_worker: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.ensure_dirs()
    repo = Repository(Database(settings.db_path))
    douyin = DouyinService(settings, repo)
    worker = DownloadWorker(repo, douyin)
    templates = Jinja2Templates(
        directory=str(Path(__file__).resolve().parent / "templates")
    )
    status_labels = {
        "queued": "排队中",
        "running": "下载中",
        "succeeded": "已完成",
        "partial": "部分完成",
        "failed": "失败",
        "cancelled": "已取消",
    }
    item_status_labels = {
        "pending": "等待中",
        "downloading": "下载中",
        "downloaded": "已下载",
        "skipped": "已有文件",
        "failed": "失败",
        "cancelled": "已取消",
    }
    templates.env.filters["status_label"] = lambda value: status_labels.get(value, value)
    templates.env.filters["item_status_label"] = lambda value: item_status_labels.get(value, value)

    def duration_filter(value: int | None) -> str:
        seconds = max(0, round((value or 0) / 1000))
        return f"{seconds // 60}:{seconds % 60:02d}"

    def filesize_filter(value: int | None) -> str:
        size = float(value or 0)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} GB"

    templates.env.filters["duration"] = duration_filter
    templates.env.filters["filesize"] = filesize_filter

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            worker.stop()

    app = FastAPI(
        title="授权内容再利用工作台 · 最小核心",
        version="0.1.0-core",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.repo = repo
    app.state.douyin = douyin
    app.state.worker = worker
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
        name="static",
    )

    @app.middleware("http")
    async def local_token_guard(request: Request, call_next):
        if settings.token:
            supplied = (
                request.headers.get("x-workbench-token")
                or request.query_params.get("token")
                or request.cookies.get("workbench_token")
            )
            if supplied != settings.token:
                return JSONResponse({"detail": "需要工作台访问令牌"}, status_code=401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if settings.token and request.query_params.get("token") == settings.token:
            response.set_cookie(
                "workbench_token",
                settings.token,
                httponly=True,
                samesite="strict",
                secure=False,
            )
        return response

    def context(request: Request, **extra):
        return {
            "request": request,
            "message": request.query_params.get("message", ""),
            "error": request.query_params.get("error", ""),
            "logged_in": douyin.session_status()["logged_in"],
            **extra,
        }

    @app.get("/")
    def home(request: Request):
        accounts = repo.list_accounts()
        jobs = repo.list_jobs(limit=12)
        return templates.TemplateResponse(
            request,
            "index.html",
            context(request, accounts=accounts, jobs=jobs, session=douyin.session_status()),
        )

    @app.post("/login")
    def login(request: Request, timeout_seconds: Annotated[int, Form()] = 300):
        try:
            result = douyin.login(timeout_seconds)
        except DouyinError as exc:
            return _redirect("/", error=str(exc))
        return _redirect("/", message=result["message"])

    @app.post("/login/import")
    def import_login(cookie_file: Annotated[str, Form()]):
        try:
            result = douyin.import_cookie_file(cookie_file)
        except (DouyinError, OSError) as exc:
            return _redirect("/", error=str(exc))
        return _redirect("/", message=result["message"])

    @app.post("/accounts/refresh")
    def refresh_account(
        account_url: Annotated[str, Form()],
        limit: Annotated[int, Form()] = 50,
        authorized: Annotated[str | None, Form()] = None,
    ):
        if authorized != "yes":
            return _redirect("/", error="请先确认你拥有该账号或已获授权处理其内容")
        try:
            account = douyin.refresh_catalog(account_url, limit)
        except (ValueError, DouyinError) as exc:
            return _redirect("/", error=str(exc))
        return _redirect(
            f"/accounts/{account['id']}",
            message=f"已读取 {account['item_count']} 条视频；请勾选后下载",
        )

    @app.get("/accounts/{account_id}")
    def account_page(request: Request, account_id: str):
        account = repo.get_account(account_id)
        if not account:
            raise HTTPException(404, "账号不存在")
        items = repo.list_items(account_id)
        existing = douyin.existing_files(account_id, items)
        return templates.TemplateResponse(
            request,
            "account.html",
            context(request, account=account, items=items, existing=existing),
        )

    @app.post("/downloads")
    def create_download(
        account_id: Annotated[str, Form()],
        aweme_ids: Annotated[list[str], Form()],
        authorized: Annotated[str | None, Form()] = None,
    ):
        if authorized != "yes":
            return _redirect(f"/accounts/{account_id}", error="下载前必须确认素材使用授权")
        all_items = {item["aweme_id"]: item for item in repo.list_items(account_id)}
        selected = [all_items.get(aweme_id) for aweme_id in aweme_ids]
        if not selected or any(item is None for item in selected):
            return _redirect(f"/accounts/{account_id}", error="请至少选择一条有效视频")
        resolved = [item for item in selected if item is not None]
        existing = douyin.existing_files(account_id, resolved)
        job_id = repo.create_download_job(
            account_id=account_id, selected=resolved, existing=existing
        )
        worker.notify()
        return _redirect(f"/downloads/{job_id}", message="任务已创建")

    @app.get("/downloads/{job_id}")
    def job_page(request: Request, job_id: str):
        job = repo.get_job(job_id)
        if not job:
            raise HTTPException(404, "下载任务不存在")
        account = repo.get_account(job["account_id"])
        return templates.TemplateResponse(
            request,
            "job.html",
            context(request, job=job, account=account),
        )

    @app.post("/downloads/{job_id}/cancel")
    def cancel_job(job_id: str):
        if not repo.get_job(job_id):
            raise HTTPException(404, "下载任务不存在")
        repo.request_cancel(job_id)
        worker.notify()
        return _redirect(f"/downloads/{job_id}", message="已请求取消；当前文件写完后停止")

    @app.get("/files/{job_id}/{aweme_id}")
    def downloaded_file(job_id: str, aweme_id: str):
        job = repo.get_job(job_id)
        if not job:
            raise HTTPException(404, "下载任务不存在")
        item = next((entry for entry in job["items"] if entry["aweme_id"] == aweme_id), None)
        if not item or item["status"] not in {"downloaded", "skipped"} or not item["file_path"]:
            raise HTTPException(404, "文件尚未下载完成")
        path = Path(item["file_path"]).resolve()
        root = (settings.downloads_dir / job["account_id"]).resolve()
        if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() != ".mp4":
            raise HTTPException(404, "文件不存在或不在受管目录")
        return FileResponse(path, media_type="video/mp4", filename=path.name)

    @app.get("/covers/{account_id}/{aweme_id}")
    def cover(account_id: str, aweme_id: str):
        item = next(
            (entry for entry in repo.list_items(account_id) if entry["aweme_id"] == aweme_id),
            None,
        )
        if not item or not item["cover_path"]:
            raise HTTPException(404, "没有封面")
        path = Path(item["cover_path"]).resolve()
        root = settings.previews_dir.resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, "封面不存在")
        return FileResponse(path)

    @app.get("/api/status")
    def api_status():
        return {
            "version": "0.1.0-core",
            "session": douyin.session_status(),
            "accounts": len(repo.list_accounts()),
        }

    @app.get("/api/accounts/{account_id}/items")
    def api_items(account_id: str, limit: int = Query(100, ge=1, le=1000)):
        account = repo.get_account(account_id)
        if not account:
            raise HTTPException(404, "账号不存在")
        existing = douyin.existing_files(account_id, repo.list_items(account_id))
        return {"account": account, "items": repo.list_items(account_id)[:limit], "existing": existing}

    @app.get("/api/downloads/{job_id}")
    def api_job(job_id: str):
        job = repo.get_job(job_id)
        if not job:
            raise HTTPException(404, "下载任务不存在")
        return job

    return app

