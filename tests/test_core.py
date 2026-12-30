from __future__ import annotations

import json
from pathlib import Path

import pytest

from reuse_workbench.config import Settings
from reuse_workbench.db import Database
from reuse_workbench.douyin_service import DouyinService, normalize_account_url
from reuse_workbench.repository import Repository
from reuse_workbench.worker import DownloadWorker


def services(settings: Settings):
    settings.ensure_dirs()
    repo = Repository(Database(settings.db_path))
    return repo, DouyinService(settings, repo)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://www.douyin.com/user/MS4wLjABAAAA-demo?from=share",
            "https://www.douyin.com/user/MS4wLjABAAAA-demo",
        ),
        (
            "复制打开抖音 https://www.douyin.com/user/MS4wLjABAAAA-demo/ 看看",
            "https://www.douyin.com/user/MS4wLjABAAAA-demo",
        ),
    ],
)
def test_normalize_account_url(raw: str, expected: str):
    assert normalize_account_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.douyin.com/video/123",
        "https://evil.example/user/abc",
        "javascript:alert(1)",
        "",
    ],
)
def test_rejects_non_account_urls(raw: str):
    with pytest.raises(ValueError):
        normalize_account_url(raw)


def test_actual_fake_cli_login_refresh_and_policy(settings: Settings):
    repo, service = services(settings)
    assert service.session_status()["logged_in"] is False
    assert service.login(30)["ok"] is True
    assert service.session_status()["logged_in"] is True
    account = service.refresh_catalog(
        "https://www.douyin.com/user/MS4wLjABAAAA-demo", 50
    )
    items = repo.list_items(account["id"])
    assert account["display_name"] == "测试创作者"
    assert [item["aweme_id"] for item in items] == [
        "9000000000000000001",
        "9000000000000000002",
    ]
    assert all(item["cover_path"] for item in items)
    assert repo.list_accounts()[0]["item_count"] == 2
    configs = list(settings.logs_dir.glob("*.config.yml"))
    assert configs == []


def test_download_policy_config_has_no_bypass_or_optional_collection(settings: Settings):
    repo, service = services(settings)
    service.login(30)
    config = service._config(
        links=["https://www.douyin.com/video/1"],
        output_dir=settings.downloads_dir,
        database_path=settings.logs_dir / "x.db",
        limit=1,
        preview=False,
    )
    assert config["thread"] == 1
    assert config["retry_times"] == 1
    assert config["rate_limit"] == 1.0
    assert config["proxy"] == ""
    assert config["mode"] == ["post"]
    assert config["media_types"] == ["video"]
    assert config["browser_fallback"]["enabled"] is False
    assert config["comments"]["enabled"] is False
    assert config["transcript"]["enabled"] is False
    assert config["notifications"]["enabled"] is False
    assert config["increase"]["post"] is False
    assert "fake-session-for-tests" not in json.dumps(
        {key: value for key, value in config.items() if key != "cookies"}
    )


def test_generated_config_is_accepted_by_pinned_upstream(settings: Settings):
    import yaml
    from config import ConfigLoader

    repo, service = services(settings)
    service.login(30)
    path = settings.home / "validation.config.yml"
    path.write_text(
        yaml.safe_dump(
            service._config(
                links=["https://www.douyin.com/video/1"],
                output_dir=settings.downloads_dir,
                database_path=settings.logs_dir / "validation.db",
                limit=1,
                preview=False,
            ),
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    loaded = ConfigLoader(str(path))
    assert loaded.validate() is True
    assert loaded.get("thread") == 1
    assert loaded.get("rate_limit") == 1.0
    assert loaded.get("media_types") == ["video"]
    assert loaded.get("browser_fallback")["enabled"] is False


def test_catalog_replaces_stale_items_atomically(settings: Settings):
    repo, _ = services(settings)
    account_id = repo.account_id("https://www.douyin.com/user/demo")
    base = {
        "aweme_id": "1",
        "title": "old",
        "source_url": "https://www.douyin.com/video/1",
    }
    repo.replace_catalog(
        account_id=account_id,
        url="https://www.douyin.com/user/demo",
        display_name="A",
        source_dir=settings.previews_dir / "one",
        items=[base],
    )
    repo.replace_catalog(
        account_id=account_id,
        url="https://www.douyin.com/user/demo",
        display_name="A2",
        source_dir=settings.previews_dir / "two",
        items=[{**base, "aweme_id": "2", "title": "new", "source_url": "https://www.douyin.com/video/2"}],
    )
    assert [item["aweme_id"] for item in repo.list_items(account_id)] == ["2"]
    assert repo.get_account(account_id)["display_name"] == "A2"


def test_cancelled_job_downloads_nothing_and_is_terminal(settings: Settings):
    repo, service = services(settings)
    service.login(30)
    account = service.refresh_catalog("https://www.douyin.com/user/MS4wLjABAAAA-demo", 50)
    selected = repo.list_items(account["id"])[:1]
    job_id = repo.create_download_job(account_id=account["id"], selected=selected, existing={})
    assert repo.request_cancel(job_id) is True
    worker = DownloadWorker(repo, service, poll_seconds=0.01)
    assert worker.process_next() is True
    job = repo.get_job(job_id)
    assert job["status"] == "cancelled"
    assert job["completed"] == 0
    assert job["items"][0]["status"] == "cancelled"
    assert list(settings.downloads_dir.rglob("*.mp4")) == []

