from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import yaml

from .browser_catalog import (
    BrowserCatalogCollector,
    BrowserCatalogError,
    CollectionResult,
    interactive_login,
    is_gallery,
)
from .config import Settings
from .direct_download import DirectDownloadError, download_from_metadata
from .repository import Repository


class DouyinError(RuntimeError):
    pass


class LoginRequiredError(DouyinError):
    pass


class DownloadCancelled(DouyinError):
    pass


_URL_PATTERN = re.compile(r"https?://[^\s，。！？\"'<>]+", re.IGNORECASE)


def normalize_account_url(raw: str) -> str:
    text = raw.strip()
    match = _URL_PATTERN.search(text)
    candidate = match.group(0).rstrip(").,，。！？") if match else text
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() not in {
        "www.douyin.com",
        "douyin.com",
    }:
        raise ValueError("请粘贴抖音账号主页链接，例如 https://www.douyin.com/user/…")
    if not parsed.path.startswith("/user/") or len(parsed.path.split("/")) < 3:
        raise ValueError("这不是账号主页链接；请打开账号主页后复制链接，不要粘贴单条视频链接")
    path = parsed.path.rstrip("/")
    return urlunparse(("https", "www.douyin.com", path, "", "", ""))


def _subprocess_env(settings: Settings) -> dict[str, str]:
    env = os.environ.copy()
    env["DOUYIN_DL_HOME"] = str(settings.douyin_state_dir.resolve())
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(settings.playwright_browsers_dir.resolve())
    env["PYTHONUTF8"] = "1"
    # A product policy, not merely a default: one request stream and no proxy rotation.
    for key in ("DOUYIN_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env.pop(key, None)
        env.pop(key.lower(), None)
    env["DOUYIN_THREAD"] = "1"
    return env


class DouyinService:
    def __init__(self, settings: Settings, repo: Repository):
        self.settings = settings
        self.repo = repo
        self.collector = BrowserCatalogCollector(
            browser_dir=settings.playwright_browsers_dir,
            headless=settings.browser_headless,
            diagnostic_dir=settings.logs_dir,
        )

    def session_status(self) -> dict[str, Any]:
        path = self.settings.douyin_state_dir / "cookies.json"
        if not path.is_file():
            return {"logged_in": False, "message": "尚未登录抖音"}
        try:
            cookies = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {"logged_in": False, "message": "登录状态文件不可读取，请重新登录"}
        logged_in = isinstance(cookies, dict) and any(
            isinstance(cookies.get(key), str) and cookies[key]
            for key in ("sessionid", "sessionid_ss")
        )
        return {
            "logged_in": logged_in,
            "message": "已在本机保存登录会话" if logged_in else "登录会话不完整，请重新登录",
        }

    def login(self, timeout_seconds: int = 300) -> dict[str, Any]:
        if self.settings.login_backend == "browser":
            try:
                interactive_login(
                    browser_dir=self.settings.playwright_browsers_dir,
                    state_dir=self.settings.douyin_state_dir,
                    timeout_seconds=timeout_seconds,
                )
            except BrowserCatalogError as exc:
                raise DouyinError(str(exc)) from exc
            return {"ok": True, "message": "登录成功，会话只保存在本项目的数据目录"}
        self._ensure_cli()
        command = self._cli_command() + [
            "agent",
            "login",
            "--timeout",
            str(max(30, min(timeout_seconds, 900))),
        ]
        try:
            result = subprocess.run(
                command,
                cwd=str(self.settings.project_root),
                env=_subprocess_env(self.settings),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds + 30,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise DouyinError("登录等待超时，请重新点击登录") from exc
        except FileNotFoundError as exc:
            raise DouyinError("未找到固定版本的抖音下载组件") from exc
        payload = self._last_json(result.stdout)
        if result.returncode != 0 or not payload or not payload.get("ok"):
            detail = (payload or {}).get("error") or {}
            message = detail.get("message") if isinstance(detail, dict) else None
            raise DouyinError(message or "未检测到登录成功，请确认已在打开的浏览器中完成登录")
        return {"ok": True, "message": "登录成功，会话只保存在本项目的数据目录"}

    def import_cookie_file(self, path: str) -> dict[str, Any]:
        cookie_path = Path(path).expanduser().resolve()
        if not cookie_path.is_file():
            raise DouyinError("找不到 Cookie 文件")
        if self.settings.login_backend == "browser":
            try:
                raw = json.loads(cookie_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DouyinError("文件不是有效的 Cookie JSON") from exc
            if isinstance(raw, dict) and isinstance(raw.get("cookies"), dict):
                raw = raw["cookies"]
            if isinstance(raw, list):
                raw = {
                    str(cookie.get("name")): str(cookie.get("value") or "")
                    for cookie in raw
                    if isinstance(cookie, dict) and cookie.get("name")
                }
            if not isinstance(raw, dict):
                raise DouyinError("Cookie 文件必须是名称到值的对象")
            cookies = {
                str(key): str(value)
                for key, value in raw.items()
                if str(key) and isinstance(value, (str, int)) and str(value)
            }
            if not any(cookies.get(name) for name in ("sessionid", "sessionid_ss")):
                raise DouyinError("Cookie 中没有登录会话，无法导入")
            self.settings.douyin_state_dir.mkdir(parents=True, exist_ok=True)
            (self.settings.douyin_state_dir / "cookies.json").write_text(
                json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return {"ok": True, "message": "已导入本机登录会话"}
        self._ensure_cli()
        command = self._cli_command() + [
            "agent",
            "login",
            "--from-file",
            str(cookie_path),
        ]
        result = subprocess.run(
            command,
            cwd=str(self.settings.project_root),
            env=_subprocess_env(self.settings),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            shell=False,
        )
        payload = self._last_json(result.stdout)
        if result.returncode != 0 or not payload or not payload.get("ok"):
            raise DouyinError("导入失败：请确认文件是你自己导出的抖音 Cookie JSON")
        return {"ok": True, "message": "已导入本机登录会话"}

    def refresh_catalog(self, raw_url: str, limit: int) -> dict[str, Any]:
        status = self.session_status()
        if not status["logged_in"]:
            raise LoginRequiredError("请先点击“登录抖音”，完成后再读取账号作品")
        url = normalize_account_url(raw_url)
        if limit < 0 or limit > 5000:
            raise ValueError("读取数量必须在 0 到 5000 之间；0 表示全部")
        account_id = self.repo.account_id(url)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        source_dir = self.settings.previews_dir / account_id / stamp
        source_dir.mkdir(parents=True, exist_ok=False)
        if self.settings.listing_backend == "browser":
            return self._refresh_catalog_via_browser(
                url=url,
                limit=limit,
                account_id=account_id,
                source_dir=source_dir,
                stamp=stamp,
            )
        self._ensure_cli()
        return self._refresh_catalog_via_cli(
            url=url,
            limit=limit,
            account_id=account_id,
            source_dir=source_dir,
            stamp=stamp,
        )

    def _refresh_catalog_via_browser(
        self,
        *,
        url: str,
        limit: int,
        account_id: str,
        source_dir: Path,
        stamp: str,
    ) -> dict[str, Any]:
        status_log = self.settings.logs_dir / f"catalog-{account_id}-{stamp}.status.log"

        def status(message: str) -> None:
            with status_log.open("a", encoding="utf-8") as stream:
                stream.write(datetime.now(UTC).isoformat(timespec="seconds") + " " + message + "\n")

        try:
            result = self.collector.collect(
                account_url=url,
                cookies=self._cookies(),
                limit=limit,
                status=status,
            )
        except BrowserCatalogError as exc:
            raise DouyinError(str(exc)) from exc
        except Exception as exc:
            tail = status_log.read_text(encoding="utf-8", errors="replace")[-1200:] if status_log.exists() else ""
            if "验证" in tail:
                raise DouyinError("浏览器中要求人工安全验证，请重新读取并在弹出的窗口内亲自完成验证") from exc
            raise DouyinError("浏览器页面未能读取作品列表；请确认页面能正常打开后重试") from exc
        status(
            "页面路径=" + str(result.page_url)[:160]
            + "；页面文字=" + result.page_text_excerpt[:200].replace("\n", " / ")
        )
        self._save_collection(source_dir, result)
        items = self._parse_preview(source_dir)
        if not items:
            if any(marker in result.page_title.lower() for marker in ("验证", "captcha", "verify")):
                raise DouyinError("页面仍在要求安全验证；请重新读取并在弹出窗口内亲自完成")
            raise DouyinError("浏览器页面没有返回任何视频；请确认该主页在当前登录状态下能正常看到作品")
        display_name = next((item["author"] for item in items if item["author"]), "抖音账号")
        self.repo.replace_catalog(
            account_id=account_id,
            url=url,
            display_name=display_name,
            source_dir=source_dir,
            items=items,
        )
        return self.repo.get_account(account_id) or {}

    def _save_collection(self, source_dir: Path, result: CollectionResult) -> None:
        collected_dir = source_dir / "collected"
        collected_dir.mkdir(parents=True, exist_ok=True)
        for entry in result.videos:
            metadata = dict(entry.metadata)
            aweme_id = str(metadata.get("aweme_id") or metadata.get("id") or "").strip()
            if not aweme_id:
                continue
            metadata["aweme_id"] = aweme_id
            (collected_dir / f"{aweme_id}_data.json").write_text(
                json.dumps(metadata, ensure_ascii=False), encoding="utf-8"
            )
            if entry.cover_bytes:
                (collected_dir / f"{aweme_id}_cover{entry.cover_suffix}").write_bytes(
                    entry.cover_bytes
                )

    def _refresh_catalog_via_cli(
        self,
        *,
        url: str,
        limit: int,
        account_id: str,
        source_dir: Path,
        stamp: str,
    ) -> dict[str, Any]:
        log_path = self.settings.logs_dir / f"catalog-{account_id}-{stamp}.log"
        config_path = source_dir / "preview.config.yml"
        config = self._config(
            links=[url],
            output_dir=source_dir,
            database_path=source_dir / "preview.db",
            limit=limit,
            preview=True,
        )
        self._write_private_config(config_path, config)
        try:
            returncode, tail = self._run_config(
                config_path,
                log_path,
                timeout_seconds=15 * 60,
            )
        finally:
            config_path.unlink(missing_ok=True)
        if returncode != 0:
            raise self._friendly_cli_error(tail)
        items = self._parse_preview(source_dir)
        if not items:
            raise DouyinError(
                "没有读取到视频。请确认链接是完整的账号主页，账号有公开视频，并尝试重新登录；未读取到不等于账号没有作品"
            )
        display_name = next((item["author"] for item in items if item["author"]), "抖音账号")
        self.repo.replace_catalog(
            account_id=account_id,
            url=url,
            display_name=display_name,
            source_dir=source_dir,
            items=items,
        )
        return self.repo.get_account(account_id) or {}

    def download_video(
        self,
        *,
        job_id: str,
        account_id: str,
        aweme_id: str,
        source_url: str,
        log_path: Path,
    ) -> Path:
        status = self.session_status()
        if not status["logged_in"]:
            raise LoginRequiredError("登录会话已失效，请在网页中重新登录")
        account_dir = self.settings.downloads_dir / account_id
        account_dir.mkdir(parents=True, exist_ok=True)
        existing = self.find_downloaded(account_id, aweme_id)
        if existing:
            return existing
        direct_failure: str | None = None
        catalog_item = self.repo.get_item(account_id, aweme_id)
        if catalog_item and catalog_item.get("metadata"):
            try:
                return download_from_metadata(
                    catalog_item["metadata"],
                    account_dir / f"{aweme_id}.mp4",
                )
            except DirectDownloadError as exc:
                direct_failure = str(exc)
                with log_path.open("a", encoding="utf-8") as stream:
                    stream.write("页面直链下载未成功，尝试固定版本下载组件备用路径。\n")
        if not self.settings.douyin_cli.is_file():
            raise DouyinError(
                "这条视频未能保存。页面提供的临时地址可能已过期，请在账号页重新读取清单后再试。"
            )
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        config_path = self.settings.logs_dir / f"download-{job_id}-{aweme_id}-{stamp}.config.yml"
        database_path = self.settings.logs_dir / f"download-{job_id}.db"
        config = self._config(
            links=[source_url],
            output_dir=account_dir,
            database_path=database_path,
            limit=1,
            preview=False,
        )
        self._write_private_config(config_path, config)
        try:
            returncode, tail = self._run_config(
                config_path,
                log_path,
                timeout_seconds=20 * 60,
                cancel=lambda: self.repo.cancel_requested(job_id),
                append_log=True,
            )
        finally:
            config_path.unlink(missing_ok=True)
        found = self.find_downloaded(account_id, aweme_id)
        if found:
            return found
        if returncode == -1:
            raise DownloadCancelled("下载已取消")
        if returncode == -2:
            raise DouyinError("单条下载超过安全等待时间，已终止；未完成文件不会计为成功")
        error = self._friendly_cli_error(tail)
        if direct_failure:
            raise DouyinError(
                "这条视频未能保存。页面提供的临时地址可能已过期，请在账号页重新读取清单后再试。"
            ) from error
        raise error

    def find_downloaded(self, account_id: str, aweme_id: str) -> Path | None:
        root = self.settings.downloads_dir / account_id
        if not root.is_dir():
            return None
        matches = [
            path
            for path in root.rglob("*.mp4")
            if aweme_id in path.name and path.is_file() and path.stat().st_size > 0
        ]
        if not matches:
            return None
        return max(matches, key=lambda path: path.stat().st_size).resolve()

    def existing_files(self, account_id: str, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for item in items:
            path = self.find_downloaded(account_id, item["aweme_id"])
            if path:
                found[item["aweme_id"]] = {"file_path": str(path), "bytes": path.stat().st_size}
        return found

    def _config(
        self,
        *,
        links: list[str],
        output_dir: Path,
        database_path: Path,
        limit: int,
        preview: bool,
    ) -> dict[str, Any]:
        cookies = self._cookies()
        return {
            "link": links,
            "path": str(output_dir.resolve()),
            "video": not preview,
            "music": False,
            "cover": preview,
            "avatar": False,
            "json": True,
            "start_time": "",
            "end_time": "",
            "folderstyle": True,
            "filename_template": "{date}_{title}_{id}",
            "folder_template": "{date}_{title}_{id}",
            "author_dir": "sec_uid",
            "download_pinned": True,
            "author_url": False,
            "homepage_screenshot": False,
            "mode": ["post"],
            "media_types": ["video"],
            "number": {"post": limit, "like": 0, "allmix": 0, "mix": 0, "music": 0, "collect": 0},
            "redownload_missing_files": True,
            "increase": {"post": False, "like": False, "allmix": False, "mix": False, "music": False},
            "thread": 1,
            "retry_times": 1,
            "rate_limit": 1.0,
            "proxy": "",
            "database": True,
            "database_path": str(database_path.resolve()),
            "video_quality": "highest",
            "auto_cookie": False,
            "progress": {"quiet_logs": True},
            "transcript": {"enabled": False},
            "browser_fallback": {
                "enabled": False,
                "headless": False,
                "max_scrolls": 1,
                "idle_rounds": 1,
                "wait_timeout_seconds": 1,
            },
            "comments": {"enabled": False},
            "live": {"max_duration_seconds": 0},
            "notifications": {"enabled": False, "on_success": False, "on_failure": False, "providers": []},
            "cookies": cookies,
        }

    def _cookies(self) -> dict[str, str]:
        path = self.settings.douyin_state_dir / "cookies.json"
        if not path.is_file():
            raise LoginRequiredError("尚未登录抖音")
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LoginRequiredError("登录会话文件损坏，请重新登录") from exc
        if not isinstance(value, dict) or not value:
            raise LoginRequiredError("登录会话为空，请重新登录")
        return {str(key): str(item) for key, item in value.items() if isinstance(item, (str, int))}

    def _write_private_config(self, path: Path, value: dict[str, Any]) -> None:
        path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def _run_config(
        self,
        config_path: Path,
        log_path: Path,
        *,
        timeout_seconds: int,
        cancel: Any | None = None,
        append_log: bool = False,
    ) -> tuple[int, str]:
        command = self._cli_command() + ["-c", str(config_path)]
        log_path.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append_log else "w"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with log_path.open(mode, encoding="utf-8") as log:
            process = subprocess.Popen(
                command,
                cwd=str(self.settings.project_root),
                env=_subprocess_env(self.settings),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                creationflags=creationflags,
            )
            deadline = time.monotonic() + timeout_seconds
            while process.poll() is None:
                if cancel and cancel():
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    return -1, "已取消"
                if time.monotonic() > deadline:
                    process.kill()
                    return -2, "操作超过安全等待时间，已终止"
                time.sleep(0.4)
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-2500:]
        return int(process.returncode or 0), tail

    @staticmethod
    def _last_json(stdout: str) -> dict[str, Any] | None:
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and "ok" in value:
                return value
        return None

    @staticmethod
    def _friendly_cli_error(tail: str) -> DouyinError:
        lower = tail.lower()
        if "未返回作品详情" in tail:
            return DouyinError("下载组件未从详情接口取得作品；将优先使用账号页面已返回的视频地址")
        if any(word in lower for word in ("login", "cookie", "登录", "会话", "2154")):
            return LoginRequiredError("登录会话可能已失效，请重新登录后再试")
        if any(word in lower for word in ("403", "限流", "rate limit", "risk", "风控", "拒绝")):
            return DouyinError("平台拒绝了本次读取或下载。请停止频繁重试，稍后再试；本工具不会绕过平台校验")
        return DouyinError("抖音下载组件未完成任务；请查看任务详情或稍后重试")

    def _parse_preview(self, root: Path) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        for metadata_path in root.rglob("*_data.json"):
            try:
                data = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            aweme_id = str(data.get("aweme_id") or data.get("id") or "").strip()
            if not aweme_id:
                continue
            if self._is_gallery(data):
                continue
            cover_path = self._find_cover(metadata_path)
            author_data = data.get("author") if isinstance(data.get("author"), dict) else {}
            video_data = data.get("video") if isinstance(data.get("video"), dict) else {}
            stats = data.get("statistics") if isinstance(data.get("statistics"), dict) else {}
            create_time = data.get("create_time")
            published_at = None
            if isinstance(create_time, (int, float)) and create_time > 0:
                published_at = datetime.fromtimestamp(create_time, UTC).isoformat(timespec="seconds")
            title = str(data.get("desc") or data.get("title") or f"抖音作品 {aweme_id}").strip()
            by_id[aweme_id] = {
                "aweme_id": aweme_id,
                "title": title[:500],
                "author": str(author_data.get("nickname") or ""),
                "published_at": published_at,
                "duration_ms": int(video_data.get("duration") or data.get("duration") or 0),
                "media_type": "video",
                "source_url": f"https://www.douyin.com/video/{aweme_id}",
                "cover_path": str(cover_path.resolve()) if cover_path else None,
                "digg_count": int(stats.get("digg_count") or 0),
                "comment_count": int(stats.get("comment_count") or 0),
                "share_count": int(stats.get("share_count") or 0),
                "metadata": data,
            }
        return sorted(by_id.values(), key=lambda item: item.get("published_at") or "", reverse=True)

    @staticmethod
    def _is_gallery(data: dict[str, Any]) -> bool:
        return is_gallery(data)

    @staticmethod
    def _find_cover(metadata_path: Path) -> Path | None:
        stem = metadata_path.name.removesuffix("_data.json")
        for suffix in (".jpg", ".jpeg", ".webp", ".png"):
            candidate = metadata_path.with_name(stem + "_cover" + suffix)
            if candidate.is_file() and candidate.stat().st_size > 0:
                return candidate
        return None

    def _ensure_cli(self) -> None:
        if not self.settings.douyin_cli.is_file():
            raise DouyinError("未找到抖音下载组件；请在项目目录运行安装引导")

    def _cli_command(self) -> list[str]:
        if self.settings.douyin_cli.suffix.lower() == ".py":
            return [sys.executable, str(self.settings.douyin_cli)]
        return [str(self.settings.douyin_cli)]

