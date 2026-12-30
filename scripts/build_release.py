from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
APP_VERSION = "0.1.0"
APP_NAME = "DouyinWorkbench"


def run(command: list[str], *, timeout: int = 1800) -> None:
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=str(ROOT), check=False, timeout=timeout)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def make_icon(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((12, 12, 244, 244), radius=58, fill=(23, 107, 77, 255))
    draw.rounded_rectangle((66, 62, 190, 194), radius=28, outline=(255, 255, 255, 255), width=13)
    draw.polygon([(105, 93), (105, 163), (167, 128)], fill=(255, 255, 255, 255))
    image.save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def zip_directory(source: Path, archive: Path, root_name: str) -> None:
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                arcname = Path(root_name) / path.relative_to(source)
                output.write(path, str(arcname).replace("\\", "/"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-installer", action="store_true")
    parser.add_argument("--skip-zip", action="store_true")
    args = parser.parse_args()

    build_assets = ROOT / ".packaging"
    build_assets.mkdir(parents=True, exist_ok=True)
    icon = build_assets / "app.ico"
    make_icon(icon)

    pyinstaller = ROOT / ".venv" / "Scripts" / "pyinstaller.exe"
    if not pyinstaller.is_file():
        raise SystemExit("PyInstaller is missing; run uv sync first")
    run(
        [
            str(pyinstaller),
            "--noconfirm",
            "--clean",
            "--onedir",
            "--windowed",
            "--name",
            APP_NAME,
            "--icon",
            str(icon),
            "--paths",
            str(ROOT / "src"),
            "--collect-all",
            "playwright",
            "--hidden-import",
            "uvicorn.logging",
            "--hidden-import",
            "uvicorn.loops.auto",
            "--hidden-import",
            "uvicorn.protocols.http.auto",
            "--hidden-import",
            "uvicorn.protocols.websockets.auto",
            "--hidden-import",
            "uvicorn.lifespan.on",
            "--add-data",
            f"{ROOT / 'src' / 'reuse_workbench' / 'templates'};reuse_workbench/templates",
            "--add-data",
            f"{ROOT / 'src' / 'reuse_workbench' / 'static'};reuse_workbench/static",
            str(ROOT / "packaging" / "entrypoint.py"),
        ]
    )
    dist_root = ROOT / "dist" / APP_NAME
    internal = dist_root / "_internal"
    if not (dist_root / f"{APP_NAME}.exe").is_file():
        raise SystemExit("PyInstaller output is missing")

    browser_root = ROOT / ".tools" / "ms-playwright"
    chromium_dirs = sorted(browser_root.glob("chromium-*"))
    chromium_dirs = [path for path in chromium_dirs if path.is_dir() and (path / "INSTALLATION_COMPLETE").is_file()]
    if not chromium_dirs:
        raise SystemExit("Playwright Chromium is missing")
    browser_target = internal / "playwright-browsers"
    if browser_target.exists():
        shutil.rmtree(browser_target)
    for directory in chromium_dirs:
        shutil.copytree(directory, browser_target / directory.name)
    metadata_target = browser_target / "package"
    metadata_target.mkdir(parents=True, exist_ok=True)
    import playwright

    playwright_package = Path(playwright.__file__).resolve().parent
    shutil.copy2(playwright_package / "driver" / "package" / "browsers.json", metadata_target / "browsers.json")
    shutil.copy2(playwright_package / "driver" / "package" / "package.json", metadata_target / "package.json")

    licenses = dist_root / "licenses"
    licenses.mkdir(exist_ok=True)
    shutil.copy2(ROOT / "LICENSE", licenses / "LICENSE")
    shutil.copy2(ROOT / "THIRD_PARTY_NOTICES.md", licenses / "THIRD_PARTY_NOTICES.md")
    shutil.copy2(ROOT / "README.md", dist_root / "README.md")
    (dist_root / "BUILD_INFO.txt").write_text(
        f"version={APP_VERSION}\nbuilt_utc={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n",
        encoding="utf-8",
    )

    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    artifacts: list[Path] = []
    if not args.skip_zip:
        archive = release / f"AuthorizedDouyinWorkbench-{APP_VERSION}-win64-portable.zip"
        archive.unlink(missing_ok=True)
        print(f"Zipping {archive.name} ...", flush=True)
        zip_directory(dist_root, archive, "AuthorizedDouyinWorkbench")
        artifacts.append(archive)

    if not args.skip_installer:
        iscc = ROOT / ".tools" / "inno" / "ISCC.exe"
        if not iscc.is_file():
            raise SystemExit("Inno Setup compiler is missing at .tools/inno/ISCC.exe")
        run(
            [
                str(iscc),
                f"/DAppVersion={APP_VERSION}",
                f"/DSourceDir={dist_root}",
                f"/DOutputDir={release}",
                f"/DIconFile={icon}",
                str(ROOT / "packaging" / "installer.iss"),
            ]
        )
        artifacts.append(release / f"AuthorizedDouyinWorkbench-Setup-{APP_VERSION}.exe")

    checksums = release / "SHA256SUMS.txt"
    checksums.write_text(
        "\n".join(f"{sha256(path)}  {path.name}" for path in artifacts if path.is_file()) + "\n",
        encoding="utf-8",
    )
    artifacts.append(checksums)
    for path in artifacts:
        print(f"{path.name}\t{path.stat().st_size}\t{sha256(path) if path.is_file() else 'missing'}")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())

