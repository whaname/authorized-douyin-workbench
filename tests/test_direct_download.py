from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from reuse_workbench.direct_download import (
    DirectDownloadError,
    download_from_metadata,
    video_candidates,
)


def test_candidates_prefer_h264_mp4_highest_bitrate_without_constructing_urls():
    metadata = {
        "video": {
            "bit_rate": [
                {
                    "bit_rate": 900,
                    "format": "mp4",
                    "is_h265": 0,
                    "gear_name": "normal_1080",
                    "play_addr": {"data_size": 30, "url_list": ["https://cdn.example/h264-low"]},
                },
                {
                    "bit_rate": 5000,
                    "format": "dash",
                    "is_h265": 0,
                    "gear_name": "normal_1080",
                    "play_addr": {"url_list": ["https://cdn.example/dash"]},
                },
                {
                    "bit_rate": 2500,
                    "format": "mp4",
                    "is_h265": 0,
                    "gear_name": "normal_1080",
                    "play_addr": {"data_size": 80, "url_list": ["https://cdn.example/h264-high"]},
                },
                {
                    "bit_rate": 4000,
                    "format": "mp4",
                    "is_h265": 1,
                    "gear_name": "normal_1080",
                    "play_addr": {"url_list": ["https://cdn.example/hevc"]},
                },
            ]
        }
    }
    candidates = video_candidates(metadata)
    assert candidates[0].url == "https://cdn.example/h264-high"
    assert candidates[0].codec == "h264"
    assert candidates[0].declared_size == 80
    assert {item.url for item in candidates} == {
        "https://cdn.example/h264-high",
        "https://cdn.example/h264-low",
        "https://cdn.example/hevc",
    }


class _MediaHandler(BaseHTTPRequestHandler):
    payload = b"\x00\x00\x00\x18ftypmp42" + b"x" * 2048

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *_):
        return


def test_download_streams_page_returned_url_atomically(tmp_path: Path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MediaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/video.mp4"
        metadata = {
            "video": {
                "bit_rate": [
                    {
                        "bit_rate": 1000,
                        "format": "mp4",
                        "is_h265": 0,
                        "gear_name": "normal_1080",
                        "play_addr": {"data_size": len(_MediaHandler.payload), "url_list": [url]},
                    }
                ]
            }
        }
        output = download_from_metadata(metadata, tmp_path / "output.mp4")
        assert output.read_bytes() == _MediaHandler.payload
        assert not (tmp_path / "output.mp4.part").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_download_rejects_non_video_response_and_removes_partial(tmp_path: Path):
    metadata = {
        "video": {
            "bit_rate": [
                {
                    "bit_rate": 1000,
                    "format": "mp4",
                    "is_h265": 0,
                    "play_addr": {"url_list": ["http://127.0.0.1:1/unreachable"]},
                }
            ]
        }
    }
    with pytest.raises(DirectDownloadError):
        download_from_metadata(metadata, tmp_path / "output.mp4", timeout_seconds=1)
    assert list(tmp_path.iterdir()) == []

