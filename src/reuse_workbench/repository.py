from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .db import Database


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Repository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def account_id(url: str) -> str:
        return "acct_" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]

    def list_accounts(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.db.fetch_all("SELECT * FROM accounts ORDER BY fetched_at DESC")]

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        row = self.db.fetch_one("SELECT * FROM accounts WHERE id=?", (account_id,))
        return dict(row) if row else None

    def replace_catalog(
        self,
        *,
        account_id: str,
        url: str,
        display_name: str,
        source_dir: Path,
        items: list[dict[str, Any]],
    ) -> None:
        now = utcnow()
        with self.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO accounts(id, url, display_name, fetched_at, item_count, source_dir)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET url=excluded.url, display_name=excluded.display_name,
                       fetched_at=excluded.fetched_at, item_count=excluded.item_count,
                       source_dir=excluded.source_dir""",
                (account_id, url, display_name, now, len(items), str(source_dir.resolve())),
            )
            connection.execute("DELETE FROM catalog_items WHERE account_id=?", (account_id,))
            for item in items:
                connection.execute(
                    """INSERT INTO catalog_items(
                           account_id, aweme_id, title, author, published_at, duration_ms, media_type,
                           source_url, cover_path, digg_count, comment_count, share_count, metadata_json
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        account_id,
                        item["aweme_id"],
                        item["title"],
                        item.get("author", ""),
                        item.get("published_at"),
                        int(item.get("duration_ms") or 0),
                        item.get("media_type", "video"),
                        item["source_url"],
                        item.get("cover_path"),
                        int(item.get("digg_count") or 0),
                        int(item.get("comment_count") or 0),
                        int(item.get("share_count") or 0),
                        json.dumps(item.get("metadata") or {}, ensure_ascii=False),
                    ),
                )
            connection.commit()

    def list_items(self, account_id: str) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            """SELECT account_id, aweme_id, title, author, published_at, duration_ms,
                      media_type, source_url, cover_path, digg_count, comment_count, share_count
               FROM catalog_items WHERE account_id=?
               ORDER BY COALESCE(published_at,'') DESC, aweme_id DESC""",
            (account_id,),
        )
        return [dict(row) for row in rows]

    def get_item(self, account_id: str, aweme_id: str) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT * FROM catalog_items WHERE account_id=? AND aweme_id=?",
            (account_id, aweme_id),
        )
        if not row:
            return None
        result = dict(row)
        result["metadata"] = json.loads(result.pop("metadata_json") or "{}")
        return result

    def create_download_job(
        self,
        *,
        account_id: str,
        selected: list[dict[str, Any]],
        existing: dict[str, dict[str, Any]],
    ) -> str:
        job_id = new_id("dl")
        now = utcnow()
        pending = [item for item in selected if item["aweme_id"] not in existing]
        with self.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO download_jobs(
                       id, account_id, status, total, skipped, message, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id,
                    account_id,
                    "queued" if pending else "succeeded",
                    len(selected),
                    len(selected) - len(pending),
                    "排队中" if pending else "所选视频已全部存在",
                    now,
                ),
            )
            for item in selected:
                found = existing.get(item["aweme_id"])
                connection.execute(
                    """INSERT INTO download_items(job_id, aweme_id, title, status, file_path, bytes)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        job_id,
                        item["aweme_id"],
                        item["title"],
                        "skipped" if found else "pending",
                        found["file_path"] if found else None,
                        found["bytes"] if found else 0,
                    ),
                )
            if not pending:
                connection.execute("UPDATE download_jobs SET finished_at=? WHERE id=?", (now, job_id))
            connection.commit()
        return job_id

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.db.fetch_one("SELECT * FROM download_jobs WHERE id=?", (job_id,))
        if not row:
            return None
        job = dict(row)
        job["cancel_requested"] = bool(job["cancel_requested"])
        job["items"] = [
            dict(item)
            for item in self.db.fetch_all(
                "SELECT * FROM download_items WHERE job_id=? ORDER BY rowid", (job_id,)
            )
        ]
        return job

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT * FROM download_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [self.get_job(row["id"]) for row in rows]

    def claim_next_job(self) -> dict[str, Any] | None:
        with self.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT id FROM download_jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
            if not row:
                connection.commit()
                return None
            connection.execute(
                "UPDATE download_jobs SET status='running', message='准备下载', started_at=? WHERE id=?",
                (utcnow(), row["id"]),
            )
            connection.commit()
            job_id = row["id"]
        return self.get_job(job_id)

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "completed", "failed", "skipped", "message", "error", "finished_at"}
        assignments = []
        values = []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(key)
            assignments.append(f"{key}=?")
            values.append(value)
        if not assignments:
            return
        values.append(job_id)
        self.db.execute(f"UPDATE download_jobs SET {', '.join(assignments)} WHERE id=?", tuple(values))

    def update_item(
        self,
        job_id: str,
        aweme_id: str,
        *,
        status: str,
        file_path: str | None = None,
        size: int = 0,
        error: str | None = None,
    ) -> None:
        self.db.execute(
            """UPDATE download_items SET status=?, file_path=COALESCE(?, file_path),
               bytes=CASE WHEN ?>0 THEN ? ELSE bytes END, error=? WHERE job_id=? AND aweme_id=?""",
            (status, file_path, size, size, error, job_id, aweme_id),
        )

    def request_cancel(self, job_id: str) -> bool:
        return bool(
            self.db.execute(
                "UPDATE download_jobs SET cancel_requested=1 WHERE id=? AND status IN ('queued','running')",
                (job_id,),
            )
        )

    def cancel_requested(self, job_id: str) -> bool:
        row = self.db.fetch_one("SELECT cancel_requested FROM download_jobs WHERE id=?", (job_id,))
        return bool(row and row["cancel_requested"])

    def recover_interrupted_jobs(self) -> None:
        with self.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE download_jobs SET status='queued', message='上次运行被中断，等待继续' WHERE status='running'"
            )
            connection.execute(
                "UPDATE download_items SET status='pending', error='上次运行被中断，将重新检查' WHERE status='downloading'"
            )
            connection.commit()

    def reset_after_interruption(self, job_id: str) -> None:
        self.db.execute(
            "UPDATE download_jobs SET status='queued', message='正在重新连接' WHERE id=? AND status='running'",
            (job_id,),
        )
        self.db.execute(
            "UPDATE download_items SET status='pending' WHERE job_id=? AND status='downloading'",
            (job_id,),
        )

