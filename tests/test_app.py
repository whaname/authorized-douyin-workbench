from __future__ import annotations

import time

from fastapi.testclient import TestClient

from reuse_workbench.app import create_app
from reuse_workbench.config import Settings


def wait_for_job(client: TestClient, job_id: str, timeout: float = 8.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/downloads/{job_id}").json()
        if job["status"] not in {"queued", "running"}:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {job}")


def test_end_to_end_select_and_download_minimum_core(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        login = client.post("/login", data={"timeout_seconds": 30}, follow_redirects=False)
        assert login.status_code == 303
        assert "message=" in login.headers["location"]

        refreshed = client.post(
            "/accounts/refresh",
            data={
                "account_url": "https://www.douyin.com/user/MS4wLjABAAAA-demo",
                "limit": 50,
                "authorized": "yes",
            },
            follow_redirects=False,
        )
        assert refreshed.status_code == 303
        account_path = refreshed.headers["location"].split("?", 1)[0]
        account_id = account_path.rsplit("/", 1)[-1]
        page = client.get(account_path)
        assert page.status_code == 200
        assert "第一条：如何验证授权素材下载" in page.text
        assert "图文作品不应进入视频清单" not in page.text
        assert "下载所选视频" in page.text

        created = client.post(
            "/downloads",
            data={
                "account_id": account_id,
                "aweme_ids": ["9000000000000000001", "9000000000000000002"],
                "authorized": "yes",
            },
            follow_redirects=False,
        )
        assert created.status_code == 303
        job_id = created.headers["location"].rsplit("/", 1)[-1].split("?", 1)[0]
        job = wait_for_job(client, job_id)
        assert job["status"] == "partial"
        assert job["completed"] == 1
        assert job["failed"] == 1
        by_id = {item["aweme_id"]: item for item in job["items"]}
        assert by_id["9000000000000000001"]["status"] == "downloaded"
        assert by_id["9000000000000000002"]["status"] == "failed"
        file_response = client.get(f"/files/{job_id}/9000000000000000001")
        assert file_response.status_code == 200
        assert file_response.content.startswith(b"fake-mp4-data-")

        rerun = client.post(
            "/downloads",
            data={
                "account_id": account_id,
                "aweme_ids": ["9000000000000000001"],
                "authorized": "yes",
            },
            follow_redirects=False,
        )
        job2_id = rerun.headers["location"].rsplit("/", 1)[-1].split("?", 1)[0]
        job2 = client.get(f"/api/downloads/{job2_id}").json()
        assert job2["status"] == "succeeded"
        assert job2["completed"] == 0
        assert job2["skipped"] == 1
        assert job2["items"][0]["file_path"].endswith(".mp4")


def test_authorization_and_selection_are_required(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as client:
        denied = client.post(
            "/accounts/refresh",
            data={"account_url": "https://www.douyin.com/user/abc", "limit": 50},
            follow_redirects=False,
        )
        assert denied.status_code == 303
        assert "error=" in denied.headers["location"]
        response = client.get("/api/status")
        assert response.json()["session"]["logged_in"] is False

