from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, urlparse


class BrowserCatalogError(RuntimeError):
    pass


def interactive_login(
    *,
    browser_dir: Path,
    state_dir: Path,
    timeout_seconds: int = 300,
) -> Path:
    previous = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browser_dir.resolve())
    try:
        cookies = asyncio.run(
            _interactive_login_async(browser_dir=browser_dir, timeout_seconds=timeout_seconds)
        )
    finally:
        if previous is None:
            os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
        else:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = previous
    state_dir.mkdir(parents=True, exist_ok=True)
    destination = state_dir / "cookies.json"
    temporary = state_dir / ".cookies.tmp"
    temporary.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, destination)
    return destination


async def _interactive_login_async(*, browser_dir: Path, timeout_seconds: int) -> dict[str, str]:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise BrowserCatalogError("缺少浏览器登录组件，请重新安装软件") from exc
    deadline = time.monotonic() + max(30, min(timeout_seconds, 900))
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=False)
        try:
            context = await browser.new_context(locale="zh-CN", viewport={"width": 1280, "height": 900})
            page = await context.new_page()
            try:
                await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=90_000)
            except Exception:
                if page.is_closed():
                    raise BrowserCatalogError("登录窗口在完成前被关闭")
            while time.monotonic() < deadline:
                if page.is_closed():
                    raise BrowserCatalogError("登录窗口在完成前被关闭，请重新点击登录")
                raw_cookies = await context.cookies("https://www.douyin.com/")
                mapping = {
                    str(cookie.get("name")): str(cookie.get("value") or "")
                    for cookie in raw_cookies
                    if cookie.get("name") and cookie.get("value")
                }
                if any(mapping.get(name) for name in ("sessionid", "sessionid_ss")):
                    # Let post-login redirects and device cookies settle.
                    await asyncio.sleep(3)
                    raw_cookies = await context.cookies("https://www.douyin.com/")
                    return {
                        str(cookie.get("name")): str(cookie.get("value") or "")
                        for cookie in raw_cookies
                        if cookie.get("name") and cookie.get("value")
                    }
                await asyncio.sleep(2)
            raise BrowserCatalogError("等待登录超时，请重新点击登录并在窗口内完成")
        finally:
            await browser.close()


@dataclass(slots=True)
class CollectedVideo:
    metadata: dict[str, Any]
    cover_bytes: bytes | None = None
    cover_suffix: str = ".jpg"


@dataclass(slots=True)
class CollectionResult:
    videos: list[CollectedVideo]
    page_title: str
    response_pages: int
    raw_items_seen: int
    page_url: str = ""
    page_text_excerpt: str = ""
    screenshot_path: str = ""


def is_gallery(data: dict[str, Any]) -> bool:
    if data.get("images"):
        return True
    return int(data.get("aweme_type") or 0) in {2, 68, 150}


def _cover_url(item: dict[str, Any]) -> str | None:
    video = item.get("video") if isinstance(item.get("video"), dict) else {}
    for key in ("cover", "origin_cover", "dynamic_cover"):
        value = video.get(key) if isinstance(video.get(key), dict) else {}
        for url in value.get("url_list") or []:
            if isinstance(url, str) and url.startswith(("https://", "http://")):
                return url
    return None


class BrowserCatalogCollector:
    """Observe the public post list rendered in a normal, user-visible browser.

    The collector does not forge request signatures, add stealth switches, rotate
    identities or solve challenges. If Douyin presents a verification page, the
    person using the workbench must handle it in the visible browser window.
    """

    def __init__(
        self,
        *,
        browser_dir: Path,
        headless: bool = False,
        manual_timeout_seconds: int = 180,
        diagnostic_dir: Path | None = None,
    ):
        self.browser_dir = browser_dir
        self.headless = headless
        self.manual_timeout_seconds = manual_timeout_seconds
        self.diagnostic_dir = diagnostic_dir

    def collect(
        self,
        *,
        account_url: str,
        cookies: dict[str, str],
        limit: int,
        status: Callable[[str], None] | None = None,
    ) -> CollectionResult:
        previous = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(self.browser_dir.resolve())
        try:
            return asyncio.run(
                self._collect_async(
                    account_url=account_url,
                    cookies=cookies,
                    limit=limit,
                    status=status or (lambda _: None),
                )
            )
        finally:
            if previous is None:
                os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
            else:
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = previous

    async def _collect_async(
        self,
        *,
        account_url: str,
        cookies: dict[str, str],
        limit: int,
        status: Callable[[str], None],
    ) -> CollectionResult:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise BrowserCatalogError("缺少浏览器读取组件，请重新运行安装引导") from exc

        parsed = urlparse(account_url)
        sec_uid = parsed.path.rstrip("/").split("/")[-1]
        target = f"https://www.douyin.com/user/{sec_uid}"
        raw_items: dict[str, dict[str, Any]] = {}
        raw_seen: set[str] = set()
        response_pages = 0
        pending_tasks: set[asyncio.Task[Any]] = set()
        page_title = ""
        api_paths_seen: list[str] = []

        status("正在打开账号页面；如出现安全验证，请在弹出的浏览器中手动完成")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=self.headless)
            try:
                context = await browser.new_context(
                    locale="zh-CN",
                    viewport={"width": 1440, "height": 1000},
                )
                cookie_payload = [
                    {"name": name, "value": value, "url": "https://www.douyin.com/"}
                    for name, value in cookies.items()
                    if name and value
                ]
                await context.add_cookies(cookie_payload)
                page = await context.new_page()

                async def consume_response(response: Any) -> None:
                    nonlocal response_pages
                    if "/aweme/v1/web/aweme/post" not in (response.url or ""):
                        return
                    if response.status != 200:
                        return
                    try:
                        payload = await response.json()
                    except Exception:
                        return
                    entries = payload.get("aweme_list") if isinstance(payload, dict) else None
                    if not isinstance(entries, list):
                        return
                    response_pages += 1
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        aweme_id = str(entry.get("aweme_id") or entry.get("id") or "").strip()
                        if not aweme_id:
                            continue
                        raw_seen.add(aweme_id)
                        raw_items.setdefault(aweme_id, entry)

                def on_response(response: Any) -> None:
                    path = urlsplit(response.url or "").path
                    if "/aweme/" in path and len(api_paths_seen) < 40:
                        marker = f"{path} [{response.status}]"
                        if marker not in api_paths_seen:
                            api_paths_seen.append(marker)
                    task = asyncio.create_task(consume_response(response))
                    pending_tasks.add(task)
                    task.add_done_callback(pending_tasks.discard)

                page.on("response", on_response)
                try:
                    await page.goto(target, wait_until="domcontentloaded", timeout=90_000)
                except Exception:
                    # A slow homepage can still have rendered usable responses.
                    if page.is_closed():
                        raise BrowserCatalogError("浏览器页面在读取完成前被关闭")

                deadline = time.monotonic() + max(90, self.manual_timeout_seconds)
                stable_rounds = 0
                previous_count = -1
                verification_seen = False
                while time.monotonic() < deadline:
                    if page.is_closed():
                        break
                    try:
                        page_title = await page.title()
                    except Exception:
                        page_title = ""
                    if not api_paths_seen:
                        status(f"页面已打开，等待网页自身发出作品请求；标题={page_title[:60] or '（空）'}")
                    challenge = any(
                        marker in page_title.lower()
                        for marker in ("验证码", "安全验证", "captcha", "verify")
                    )
                    if challenge:
                        verification_seen = True
                        status("页面需要人工验证，请在浏览器中完成；工具不会自动破解")
                    if pending_tasks:
                        await asyncio.gather(*tuple(pending_tasks), return_exceptions=True)
                    videos = [item for item in raw_items.values() if not is_gallery(item)]
                    if limit > 0 and len(videos) >= limit:
                        break
                    if len(raw_items) == previous_count:
                        stable_rounds += 1
                    else:
                        stable_rounds = 0
                        previous_count = len(raw_items)
                    if not challenge:
                        try:
                            await page.mouse.wheel(0, 3400)
                        except Exception:
                            pass
                    # When a verification page is visible, keep the window open and
                    # re-check for up to manual_timeout_seconds. With results already
                    # present, stop after a few genuinely idle scroll rounds.
                    if videos and not challenge and stable_rounds >= 4:
                        if limit <= 0 or len(videos) >= limit:
                            break
                        # For bounded requests, lack of growth also means the end.
                        break
                    await asyncio.sleep(1.2)
                    if not videos and not challenge and stable_rounds >= 25:
                        break

                if pending_tasks:
                    await asyncio.gather(*tuple(pending_tasks), return_exceptions=True)
                status(
                    f"读取结束：标题={page_title[:80] or '（空）'}，作品响应页={response_pages}，"
                    f"原始条目={len(raw_seen)}"
                )
                if api_paths_seen:
                    status("已观察到的作品相关路径：" + "；".join(api_paths_seen[:20]))
                page_url = str(getattr(page, "url", "") or "")
                try:
                    page_text_excerpt = (await page.locator("body").inner_text())[:600]
                except Exception:
                    page_text_excerpt = ""
                videos_meta = [item for item in raw_items.values() if not is_gallery(item)]
                if limit > 0:
                    videos_meta = videos_meta[:limit]
                screenshot_path = ""
                if not videos_meta and self.diagnostic_dir:
                    self.diagnostic_dir.mkdir(parents=True, exist_ok=True)
                    shot = self.diagnostic_dir / f"catalog-failure-{int(time.time())}.png"
                    try:
                        await page.screenshot(path=str(shot), full_page=False)
                        screenshot_path = str(shot.resolve())
                    except Exception:
                        pass
                videos: list[CollectedVideo] = []
                for index, item in enumerate(videos_meta, start=1):
                    cover_bytes = None
                    cover_suffix = ".jpg"
                    url = _cover_url(item)
                    if url:
                        try:
                            response = await context.request.get(url, timeout=12_000)
                            if response.ok:
                                body = await response.body()
                                content_type = (response.headers.get("content-type") or "").lower()
                                if 0 < len(body) <= 8 * 1024 * 1024:
                                    cover_bytes = body
                                    if "png" in content_type:
                                        cover_suffix = ".png"
                                    elif "webp" in content_type:
                                        cover_suffix = ".webp"
                        except Exception:
                            pass
                    videos.append(
                        CollectedVideo(
                            metadata=item,
                            cover_bytes=cover_bytes,
                            cover_suffix=cover_suffix,
                        )
                    )
                    if index % 10 == 0:
                        status(f"已整理 {index}/{len(videos_meta)} 条视频信息")
                return CollectionResult(
                    videos=videos,
                    page_title=page_title,
                    response_pages=response_pages,
                    raw_items_seen=len(raw_seen),
                    page_url=page_url,
                    page_text_excerpt=page_text_excerpt,
                    screenshot_path=screenshot_path,
                )
            finally:
                await browser.close()

