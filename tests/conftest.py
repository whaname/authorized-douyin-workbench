from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from reuse_workbench.config import Settings


FAKE_CLI = r'''
import json
import os
import sys
import time
from pathlib import Path

import yaml


def emit(value):
    print(json.dumps(value, ensure_ascii=False))


args = sys.argv[1:]
if args[:2] == ["agent", "login"]:
    state = Path(os.environ["DOUYIN_DL_HOME"])
    state.mkdir(parents=True, exist_ok=True)
    (state / "cookies.json").write_text(
        json.dumps({"sessionid": "fake-session-for-tests", "ttwid": "fake-device"}), encoding="utf-8"
    )
    emit({"schema": 1, "ok": True, "verb": "login", "data": {"login_status": "logged_in"}})
    raise SystemExit(0)
if "-c" not in args:
    emit({"ok": False, "error": {"message": "missing config"}})
    raise SystemExit(2)
config_path = Path(args[args.index("-c") + 1])
config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
root = Path(config["path"])
root.mkdir(parents=True, exist_ok=True)

if config["video"] is False:
    author = root / "sec_uid" / "video"
    author.mkdir(parents=True, exist_ok=True)
    items = [
        {
            "aweme_id": "9000000000000000001",
            "desc": "第一条：如何验证授权素材下载",
            "create_time": 1798588800,
            "aweme_type": 0,
            "author": {"nickname": "测试创作者"},
            "video": {"duration": 65000},
            "statistics": {"digg_count": 12, "comment_count": 3, "share_count": 1},
        },
        {
            "aweme_id": "9000000000000000002",
            "desc": "第二条：选择下载",
            "create_time": 1798502400,
            "aweme_type": 0,
            "author": {"nickname": "测试创作者"},
            "video": {"duration": 42000},
            "statistics": {"digg_count": 8, "comment_count": 1, "share_count": 0},
        },
        {
            "aweme_id": "9000000000000000003",
            "desc": "图文作品不应进入视频清单",
            "create_time": 1798416000,
            "aweme_type": 68,
            "images": [{"url_list": ["https://example.invalid/image.jpg"]}],
            "author": {"nickname": "测试创作者"},
            "statistics": {},
        },
    ]
    for item in items:
        stem = f"2026-12-30_{item['aweme_id']}"
        (author / f"{stem}_data.json").write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
        (author / f"{stem}_cover.jpg").write_bytes(b"fake-jpeg-cover")
    raise SystemExit(0)

link = config["link"][0]
aweme_id = link.rsplit("/", 1)[-1]
if aweme_id == "9000000000000000002":
    # A real provider can exit zero while one item produced no usable file.
    print("simulated per-item failure")
    raise SystemExit(0)
time.sleep(0.05)
target = root / "sec_uid" / "video" / f"2026-12-30_test_{aweme_id}.mp4"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_bytes(b"fake-mp4-data-" + b"x" * 1024)
raise SystemExit(0)
'''


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    project_root = Path(__file__).resolve().parents[1]
    fake_script = tmp_path / "fake_douyin.py"
    fake_script.write_text(FAKE_CLI, encoding="utf-8")
    return Settings(
        home=tmp_path / "data",
        project_root=project_root,
        db_path=tmp_path / "data" / "workbench.db",
        downloads_dir=tmp_path / "data" / "downloads",
        previews_dir=tmp_path / "data" / "previews",
        logs_dir=tmp_path / "data" / "logs",
        douyin_state_dir=tmp_path / "data" / "douyin-state",
        douyin_cli=fake_script,
        playwright_browsers_dir=project_root / ".tools" / "ms-playwright",
        per_item_delay_seconds=0.01,
        listing_backend="cli",
        browser_headless=True,
        login_backend="cli",
    )

