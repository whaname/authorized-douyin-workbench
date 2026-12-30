from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


class DirectDownloadError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class VideoCandidate:
    url: str
    bitrate: int
    codec: str
    definition: str
    declared_size: int


def _urls(value: Any) -> list[str]:
    if not isinstance(value, dict):
        return []
    return [
        url
        for url in value.get("url_list") or []
        if isinstance(url, str) and url.startswith(("https://", "http://"))
    ]


def video_candidates(metadata: dict[str, Any]) -> list[VideoCandidate]:
    """Return direct streams already present in the page's public post item.

    Prefer self-contained MP4 streams in H.264 so the saved file does not need
    separate audio/video muxing. No signature is generated here.
    """

    video = metadata.get("video") if isinstance(metadata.get("video"), dict) else {}
    ranked: list[tuple[tuple[int, int, int], VideoCandidate]] = []
    seen: set[str] = set()

    def add(url: str, bitrate: int, codec: str, definition: str, size: int) -> None:
        if url in seen:
            return
        seen.add(url)
        ranked.append(
            (
                (1 if codec == "h264" else 0, 1 if definition else 0, bitrate),
                VideoCandidate(url, bitrate, codec, definition, size),
            )
        )

    for entry in video.get("bit_rate") or []:
        if not isinstance(entry, dict) or str(entry.get("format") or "").lower() != "mp4":
            continue
        codec = "h265" if int(entry.get("is_h265") or 0) else "h264"
        bitrate = int(entry.get("bit_rate") or 0)
        definition = str(entry.get("gear_name") or entry.get("definition") or "")
        play = entry.get("play_addr") if isinstance(entry.get("play_addr"), dict) else {}
        size = int(play.get("data_size") or 0)
        for url in _urls(play):
            add(url, bitrate, codec, definition, size)

    # Some items omit bit_rate. These top-level addresses still came from the
    # page response and are safe fallbacks; they are not constructed URLs.
    for key, codec in (("play_addr_h264", "h264"), ("play_addr", "h264"), ("play_addr_265", "h265")):
        play = video.get(key) if isinstance(video.get(key), dict) else {}
        size = int(play.get("data_size") or 0)
        bitrate = 0
        definition = str(video.get("ratio") or "")
        for url in _urls(play):
            add(url, bitrate, codec, definition, size)

    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [candidate for _, candidate in ranked]


def _looks_like_mp4(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            header = stream.read(16)
    except OSError:
        return False
    return len(header) >= 12 and (b"ftyp" in header[:12] or header[:3] == b"ID3")


def download_from_metadata(
    metadata: dict[str, Any],
    destination: Path,
    *,
    timeout_seconds: float = 180.0,
    max_bytes: int = 4 * 1024 * 1024 * 1024,
) -> Path:
    candidates = video_candidates(metadata)
    if not candidates:
        raise DirectDownloadError("页面返回的作品项里没有可直接保存的 MP4 地址")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".part")
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/161.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
        "Accept": "video/mp4,video/*;q=0.9,*/*;q=0.1",
    }
    failures: list[str] = []
    timeout = httpx.Timeout(connect=20.0, read=60.0, write=30.0, pool=20.0)
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        for candidate in candidates[:8]:
            try:
                with client.stream("GET", candidate.url, headers=headers) as response:
                    if response.status_code not in {200, 206}:
                        failures.append(f"{candidate.definition or candidate.codec}: HTTP {response.status_code}")
                        continue
                    content_type = (response.headers.get("content-type") or "").lower()
                    if content_type and not any(
                        marker in content_type
                        for marker in ("video", "octet-stream", "binary", "mp4")
                    ):
                        failures.append(f"{candidate.definition or candidate.codec}: 非视频响应")
                        continue
                    total = 0
                    with temporary.open("wb") as output:
                        for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                            if not chunk:
                                continue
                            total += len(chunk)
                            if total > max_bytes:
                                raise DirectDownloadError("单条视频超过 4 GB 安全上限")
                            output.write(chunk)
                    if total < 1024 or not _looks_like_mp4(temporary):
                        failures.append(f"{candidate.definition or candidate.codec}: 文件格式不完整")
                        temporary.unlink(missing_ok=True)
                        continue
                    os.replace(temporary, destination)
                    return destination.resolve()
            except (httpx.HTTPError, OSError, DirectDownloadError) as exc:
                failures.append(f"{candidate.definition or candidate.codec}: {type(exc).__name__}")
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
    detail = "；".join(failures[:4]) or "没有可用地址"
    raise DirectDownloadError(f"页面视频地址下载失败（{detail}）")

