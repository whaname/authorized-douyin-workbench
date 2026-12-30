# Third-party notices

This file is a practical inventory, not legal advice. Exact transitive versions and
hashes are recorded in `uv.lock`; package metadata under `.venv/Lib/site-packages`
contains the complete license texts distributed with the installed wheels.

| Component | Version | License | Use |
|---|---:|---|---|
| douyin-dl-cli (`jiji262/douyin-downloader`) | 2.1.1 | MIT | User-driven Douyin login state, account post listing and video downloads |
| Playwright for Python | 1.66.1 | Apache-2.0 | Opens a real browser for the user to sign in |
| FastAPI | 0.170.5 | MIT | Local HTTP API and workbench |
| Uvicorn | 0.58.0 | BSD-3-Clause | Local server |
| Jinja2 | 3.1.6 | BSD-3-Clause | Server-rendered local pages |
| Pydantic | 2.x | MIT | Dependency of the local server stack |
| PyYAML | 6.0.5 | MIT | Temporary downloader configuration |
| imageio-ffmpeg | 0.8.1 | BSD-2-Clause | Transitive dependency of the download component; not exposed as an editing feature |
| PyInstaller | 6.22.3 | GPL-2.0-or-later with bootloader exception | Builds the Windows desktop runtime; PyInstaller permits distributing generated applications under their own license |
| Inno Setup | 6.7.4 | Inno Setup License (commercial use permitted) | Builds the Windows installer and uninstaller only; it is not embedded as a runtime dependency |
| Pillow | 13.0.0 | MIT-CMU | Build-time icon generation |

The application does not bundle Douyin, Chromium, or any user content. Chromium
and its ancillary binaries are downloaded from Playwright's official distribution
channel into the project-local `.tools` directory. The user remains responsible
for having permission to access, download, retain and reuse each video.

The distributed `_internal/playwright/driver` and `playwright-browsers` directories
retain the license and notice files supplied by Playwright, Node.js and Chromium.

