from __future__ import annotations

import threading
from pathlib import Path

from .douyin_service import DownloadCancelled, DouyinError, DouyinService, LoginRequiredError
from .repository import Repository, utcnow


class DownloadWorker:
    def __init__(self, repo: Repository, douyin: DouyinService, poll_seconds: float = 0.5):
        self.repo = repo
        self.douyin = douyin
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.repo.recover_interrupted_jobs()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="download-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def notify(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.process_next()
            except Exception:
                # A worker loop must survive an individual database or adapter fault.
                worked = False
            if not worked:
                self._wake.wait(self.poll_seconds)
                self._wake.clear()

    def process_next(self) -> bool:
        if not self._run_lock.acquire(blocking=False):
            return False
        try:
            job = self.repo.claim_next_job()
            if not job:
                return False
            self._process_job(job)
            return True
        finally:
            self._run_lock.release()

    def _process_job(self, job: dict) -> None:
        job_id = job["id"]
        log_path = self.douyin.settings.logs_dir / f"download-{job_id}.log"
        pending = [item for item in job["items"] if item["status"] == "pending"]
        for item in pending:
            self.repo.update_item(job_id, item["aweme_id"], status="downloading")
        self.repo.update_job(job_id, message="开始逐条下载", error=None)

        global_error: str | None = None
        for index, item in enumerate(pending):
            if self.repo.cancel_requested(job_id):
                self._cancel_remaining(job_id, pending[index:])
                self._finalize(job_id, cancelled=True)
                return
            self.repo.update_job(
                job_id,
                message=f"正在下载第 {index + 1}/{len(pending)} 条：{item['title'][:32]}",
            )
            try:
                path = self.douyin.download_video(
                    job_id=job_id,
                    account_id=job["account_id"],
                    aweme_id=item["aweme_id"],
                    source_url=f"https://www.douyin.com/video/{item['aweme_id']}",
                    log_path=log_path,
                )
            except LoginRequiredError as exc:
                global_error = str(exc)
                self.repo.update_item(
                    job_id, item["aweme_id"], status="failed", error=global_error
                )
                for rest in pending[index + 1 :]:
                    self.repo.update_item(
                        job_id, rest["aweme_id"], status="failed", error=global_error
                    )
                break
            except DownloadCancelled:
                self.repo.update_item(
                    job_id, item["aweme_id"], status="cancelled", error="用户取消"
                )
                self._cancel_remaining(job_id, pending[index + 1 :])
                self._finalize(job_id, cancelled=True)
                return
            except DouyinError as exc:
                self.repo.update_item(
                    job_id, item["aweme_id"], status="failed", error=str(exc)
                )
            except Exception:
                self.repo.update_item(
                    job_id,
                    item["aweme_id"],
                    status="failed",
                    error="下载组件出现未预期错误；该条未完成",
                )
            else:
                self.repo.update_item(
                    job_id,
                    item["aweme_id"],
                    status="downloaded",
                    file_path=str(path),
                    size=path.stat().st_size,
                    error=None,
                )
            self._refresh_counts(job_id)
            if self.repo.cancel_requested(job_id):
                self._cancel_remaining(job_id, pending[index + 1 :])
                self._finalize(job_id, cancelled=True)
                return
            if index + 1 < len(pending):
                self._sleep_interruptible(self.douyin.settings.per_item_delay_seconds, job_id)
                if self.repo.cancel_requested(job_id):
                    self._cancel_remaining(job_id, pending[index + 1 :])
                    self._finalize(job_id, cancelled=True)
                    return
        self._refresh_counts(job_id)
        self._finalize(job_id, cancelled=False, global_error=global_error)

    def _cancel_remaining(self, job_id: str, items: list[dict]) -> None:
        for item in items:
            self.repo.update_item(job_id, item["aweme_id"], status="cancelled", error="用户取消")
        self._refresh_counts(job_id)

    def _refresh_counts(self, job_id: str) -> None:
        job = self.repo.get_job(job_id)
        if not job:
            return
        completed = sum(item["status"] == "downloaded" for item in job["items"])
        failed = sum(item["status"] == "failed" for item in job["items"])
        skipped = sum(item["status"] == "skipped" for item in job["items"])
        self.repo.update_job(job_id, completed=completed, failed=failed, skipped=skipped)

    def _finalize(self, job_id: str, *, cancelled: bool, global_error: str | None = None) -> None:
        job = self.repo.get_job(job_id)
        if not job:
            return
        completed = job["completed"]
        failed = job["failed"]
        skipped = job["skipped"]
        if cancelled:
            status = "cancelled"
            message = f"已取消；此前完成 {completed} 条，保留已下载文件"
        elif failed == 0:
            status = "succeeded"
            message = f"全部完成：下载 {completed} 条，已有文件跳过 {skipped} 条"
        elif completed + skipped > 0:
            status = "partial"
            message = f"部分完成：成功 {completed} 条，已有 {skipped} 条，失败 {failed} 条"
        else:
            status = "failed"
            message = f"未完成：{failed} 条失败"
        self.repo.update_job(
            job_id,
            status=status,
            message=message,
            error=global_error or (None if failed == 0 else "部分条目失败，展开列表查看原因"),
            finished_at=utcnow(),
        )

    def _sleep_interruptible(self, seconds: float, job_id: str) -> None:
        deadline = __import__("time").monotonic() + max(0.0, seconds)
        while __import__("time").monotonic() < deadline:
            if self.repo.cancel_requested(job_id):
                return
            self._stop.wait(min(0.2, max(0.0, deadline - __import__("time").monotonic())))

