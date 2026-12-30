# 授权视频下载工作台 · 最小核心

当前版本只做一件事：**输入你有权处理的抖音账号主页 → 看到视频清单 → 勾选全部或部分 → 逐条下载并查看结果。**

没有转写、AI、Codex、剪辑或自动发布入口。先把核心下载链路验稳，再决定是否增加后续能力。

## 下载安装

前往 [GitHub Releases](https://github.com/whaname/authorized-douyin-workbench/releases/latest) 下载：

- **推荐：** `AuthorizedDouyinWorkbench-Setup-0.1.0.exe`，安装包约 283 MB。支持当前 Windows 用户免管理员安装，创建开始菜单快捷方式，并提供卸载器。
- **便携版：** `AuthorizedDouyinWorkbench-0.1.0-win64-portable.zip`，约 408 MB。解压后运行 `DouyinWorkbench.exe`。
- `SHA256SUMS.txt` 用于核对下载文件。安装包目前没有商业代码签名证书，Windows 可能提示“未知发布者”；在核对来源和 SHA-256 后再决定是否运行。

安装或解压后启动 `DouyinWorkbench.exe`，会先显示一个本机控制窗口并自动打开工作台网页。关闭控制窗口会同时停止后台服务。软件已内置 Python 运行时、依赖和登录用 Chromium，不需要安装 Python、Docker 或浏览器。

系统要求：Windows 10/11 x64，建议至少 2 GB 可用磁盘空间。用户数据默认保存在：

```text
%LOCALAPPDATA%\AuthorizedDouyinWorkbench
```

卸载程序不会自动删除登录数据、日志或下载视频，避免误删；不再使用时可以手动删除该数据目录。

### 从源码运行

项目目录执行：

```powershell
.\scripts\start.ps1
```

然后打开 <http://127.0.0.1:8765>。也可以双击 `scripts\start.cmd`。

在开发电脑上从源码安装：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1
.\scripts\start.ps1
```

安装只写入项目的 `.venv`、`.tools`、`.cache` 与数据目录，不修改系统 Python、PATH 或浏览器配置。

### 构建 Windows 发布包

发布构建在 Windows x64 上完成。安装 PyInstaller、Pillow 与 Inno Setup 6.7.4 后执行：

```powershell
.\.venv\Scripts\python.exe .\scripts\build_release.py
```

构建脚本会生成独立的 PyInstaller 目录版、便携 ZIP、中文安装程序和 `SHA256SUMS.txt`。`.workbench-data`、`.cookies.json`、`.tools`、`.venv`、`dist`、`release` 均不会提交或打入源码仓库。

## 验证路径

1. 点击“打开登录窗口”，在弹出的独立 Chromium 中**由你本人**完成抖音登录；工具不接触密码。
2. 粘贴完整账号主页链接，例如 `https://www.douyin.com/user/MS4…`，选择先读取 50 条或全部。读取时会打开一个正常浏览器窗口，由页面自己加载作品；请保持窗口打开，遇到人工安全验证时由你亲自完成。
3. 清单只列视频作品，显示封面、文案、发布时间、时长和公开互动数；图文作品被排除。此步骤只读取清单和封面，不下载视频本体。
4. 勾选单条、多条或全选，再次确认素材授权，然后在确认框中提交。
5. 任务页逐条显示等待、下载中、已下载、失败或已取消，并每两秒刷新。已存在本机的视频会跳过；失败条目可重新选择后只补缺失项。

下载文件保存在 `.workbench-data/downloads/<账号标识>/`。封面和清单缓存位于 `.workbench-data/previews/`，日志位于 `.workbench-data/logs/`。登录 Cookie 保存在 `.workbench-data/douyin-state/cookies.json`，不会写入数据库、任务结果或诊断输出；不要上传或分享该文件。

## 合规与平台限制

- 仅处理本人账号或已获得明确授权的账号内容。界面和接口均要求明确确认授权。
- 登录由用户在官方抖音页面内完成。工具不保存账号密码，不识别或绕过验证码，不提供代理池、身份池、设备伪装或风控规避。
- 作品清单位于正常可见浏览器页面中，通过页面自身加载的公开作品响应生成，不伪造签名。视频下载优先使用页面返回的 CDN 地址；备用下载配置固定为一个并发、每秒最多一个请求、单条只重试一次，并关闭代理、自动回补、评论、直播、转写和通知。
- 这些设置用于减少不必要的访问，**不能保证账号绝不被限流或封禁**。平台规则和接口会变化；遇到拒绝、风控或登录失效时程序会停止该条并如实报错，应停止重试、稍后再验证，不绕过限制。
- 抓取与再利用的授权、平台条款和著作权责任由使用者根据实际用途自行确认；本工具不提供法律意见。

## 开发与测试

```powershell
.\.venv\Scripts\workbench.exe doctor
.\.venv\Scripts\python.exe -m pytest -q
```

自动测试使用隔离的假上游进程，覆盖真实进程启动、账号链接校验、登录态、清单解析、图文过滤、勾选后逐条下载、部分失败、重复跳过、取消和上游配置校验。不会使用陌生人的账号或真实 Cookie。

核心实现：

- `browser_catalog.py`：在正常可见页面中观察作品清单；不加入隐身参数或验证码绕过。
- `direct_download.py`：使用页面已返回的 MP4 地址流式保存并检查文件头。
- `douyin_service.py`：协调页面读取、直接下载与固定版本 `douyin-dl 2.1.1` 备用路径。
- `worker.py`：SQLite 持久任务、取消、中断恢复、逐条结果。
- `repository.py` / `db.py`：账号、清单、任务和结果。
- `app.py` / `templates`：本机网页；只允许账号主页链接和本机文件访问。
- `api`: `/api/status`、`/api/accounts/{id}/items`、`/api/downloads/{job}` 供只读自动检查。

## 当前边界

- 只读取账号“作品”中的视频，不处理喜欢、合集、收藏、直播、评论、图文 OCR。
- 需要用户已能在自己的浏览器中正常访问账号；平台临时风控或接口改变时可能读取失败。
- 下载的是平台为当前登录会话提供的视频流；不做去水印、转码或画质增强。
- 自动测试使用隔离替身；真实账号验证记录见本轮交付说明，不把隔离测试冒充真实平台测试。

