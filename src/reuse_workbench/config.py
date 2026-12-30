from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    home: Path
    project_root: Path
    db_path: Path
    downloads_dir: Path
    previews_dir: Path
    logs_dir: Path
    douyin_state_dir: Path
    douyin_cli: Path
    playwright_browsers_dir: Path
    token: str | None = None
    per_item_delay_seconds: float = 1.5
    listing_backend: str = "browser"
    browser_headless: bool = False
    login_backend: str = "browser"

    @classmethod
    def from_env(cls, home: str | os.PathLike[str] | None = None) -> "Settings":
        frozen = bool(getattr(sys, "frozen", False))
        bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        project_root = bundle_root if frozen else Path(__file__).resolve().parents[2]
        default_home = (
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            / "AuthorizedDouyinWorkbench"
            if frozen
            else project_root / ".workbench-data"
        )
        raw_home = home or os.environ.get("CONTENT_WORKBENCH_HOME") or default_home
        data = Path(raw_home).expanduser().resolve()
        suffix = ".exe" if sys.platform == "win32" else ""
        scripts = project_root / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")
        configured_cli = os.environ.get("CONTENT_WORKBENCH_DOUYIN_CLI")
        if frozen:
            cli = bundle_root / "bin" / f"douyin-dl{suffix}"
        elif configured_cli:
            cli = Path(configured_cli).expanduser()
        else:
            cli = scripts / f"douyin-dl{suffix}"
            if not cli.exists():
                found = shutil.which("douyin-dl")
                cli = Path(found) if found else cli
        return cls(
            home=data,
            project_root=project_root,
            db_path=data / "workbench.db",
            downloads_dir=data / "downloads",
            previews_dir=data / "previews",
            logs_dir=data / "logs",
            douyin_state_dir=data / "douyin-state",
            douyin_cli=cli,
            playwright_browsers_dir=(
                bundle_root / "playwright-browsers"
                if frozen
                else project_root / ".tools" / "ms-playwright"
            ),
            token=os.environ.get("CONTENT_WORKBENCH_TOKEN") or None,
            per_item_delay_seconds=float(os.environ.get("CONTENT_WORKBENCH_DOWNLOAD_DELAY", "1.5")),
            listing_backend=os.environ.get("CONTENT_WORKBENCH_LISTING_BACKEND", "browser"),
            browser_headless=os.environ.get("CONTENT_WORKBENCH_BROWSER_HEADLESS", "0") == "1",
            login_backend=os.environ.get("CONTENT_WORKBENCH_LOGIN_BACKEND", "browser"),
        )

    def ensure_dirs(self) -> None:
        for directory in (
            self.home,
            self.downloads_dir,
            self.previews_dir,
            self.logs_dir,
            self.douyin_state_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

