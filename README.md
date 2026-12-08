# NovaIDM

NovaIDM 是面向 Windows 的本地多线程下载管理器。采用 **低内存无头托盘守护进程 + 按需 WebView2 独立窗口** 架构：后台仅常驻轻量级 FastAPI 桥接、下载引擎与 `pystray` 系统托盘（不常驻 Chromium/WebView2 进程）；打开主界面或下载确认窗时才按需拉起 Windows 11 原生 Mica 云母窗口（`pywebview` Edge WebView2 + React / TypeScript / Tailwind CSS / shadcn/ui），关闭窗口即完整释放 WebView2 内存。源码运行模式下亦可通过 `--legacy-qt` 启动 PyQt5 备用界面。

## 核心功能

- **多线程与断点续传**：HTTP/HTTPS 下载支持 1–32 并发线程。服务器支持 Range 请求时自动分片并发下载并记录断点，暂停后可续传，空闲线程通过工作窃取接管未完成区间。
- **流媒体下载与合并**：支持 HLS（M3U8）与 DASH 音视频分离流。配合 FFmpeg（可在设置中指定路径或加入系统 `PATH`）自动完成 HLS 封装与 DASH 无损合并。
- **无感自动挂载（IDM 式体验）**：
  - **开机静默自启**：支持在「设置 → 常规与下载」开启开机自启（以 `--minimized` 静默常驻托盘，写入当前用户 `HKCU` 启动项，无需管理员权限）。
  - **浏览器离线自动唤醒 & 免填 Token**：集成 Chrome / Edge `Native Messaging`（宿主名 `com.novaidm.host`，固定扩展 ID `oljkedgpojklomcoikkhmpdpknnggacn`）。即使托盘已退出，浏览器触发下载拦截或点击视频浮条时也会自动在后台拉起 NovaIDM 并同步端口与认证令牌；若唤醒或交接失败，浏览器会自动恢复原下载，不会卡住任务。
- **任务管理与队列**：支持通配符批量导入、文本链接提取、网页资源按后缀抓取、下载队列、定时计划任务、全局/单任务限速、自定义文件分类目录，以及完成后的 MD5 / SHA256 校验。
- **批量选择与删除确认**：任务列表支持拖拽框选（按住 `Ctrl` 追加选择）、行复选框、`Ctrl+A` 全选当前可见任务以及批量继续/暂停/删除；删除前弹出确认框，可按需开启「同时删除本地磁盘上的文件」。
- **独立下载确认窗与简略进度卡**：浏览器扩展接管下载后，弹出可自由拖动的独立下载确认窗（不打断主窗口状态）；点击「立即下载」后默认收缩为实时简略进度浮窗，支持暂停/继续、后台运行、打开主界面及完成后直达文件/目录。
- **浏览器扩展（Manifest V3）**：支持 Chrome 与 Edge 下载接管、音视频嗅探、批量发送与网页抓取；网页视频悬浮条可自由拖动并按站点记忆位置。

## 直接运行 Windows 可执行程序（推荐）

已打包的独立桌面程序位于 `dist\NovaIDM\` 目录，开箱即用，无需安装 Python 或 Node.js（仅需系统自带的 Edge WebView2 Runtime，Windows 11 默认内置）：

1. 双击运行 `dist\NovaIDM\NovaIDM.exe`（如需后台静默启动可带参数 `NovaIDM.exe --minimized`）。
2. 首次启动会自动在同级 `dist\NovaIDM\data\` 目录生成配置（`config.json`）、任务数据库（`novaidm.db`）与 WebView2 缓存，并自动注册 Chrome / Edge Native Messaging 唤醒宿主（用户级注册表，免管理员权限）。
3. 配套浏览器扩展已随包复制在 `dist\NovaIDM\extension\` 目录，可直接加载到 Chrome / Edge。
4. 启动后也可在浏览器中访问本地 Web 控制台，默认地址为 `http://127.0.0.1:17890/`。

> **说明**：程序内置单实例保护；若后台守护进程已在运行，再次双击 `NovaIDM.exe` 会直接唤出/聚焦主窗口，不会打断正在进行的下载任务。

## 安装 Chrome / Edge 扩展

1. 在浏览器打开 `chrome://extensions` 或 `edge://extensions`，开启右上角「开发者模式」。
2. 点击「加载已解压的扩展程序」，选择 `dist\NovaIDM\extension`（便携版）或项目根目录下的 `extension`（源码版）。
3. 扩展已内置固定公钥，加载后的扩展 ID 固定为 `oljkedgpojklomcoikkhmpdpknnggacn`。只要 NovaIDM 启动过一次（或在「设置 → 浏览器扩展」点击「重新注册自动唤醒」），扩展即可自动唤醒桌面端并同步端口与 API Token，无需手动复制配置。
4. 按需在扩展中启用下载接管、自动唤醒或网页视频浮条，在桌面端「设置 → 文件类型拦截」调整接管后缀与确认弹窗行为。

## 从源码安装与运行

需要 Python 3.10+、Node.js（含 npm）以及 Edge WebView2 Runtime。在项目根目录运行：

```powershell
python -m pip install -r requirements.txt
Push-Location web
npm ci
npm run build
Pop-Location
```

启动桌面端（双击 `启动NovaIDM.bat` 或执行命令）：

```powershell
.\启动NovaIDM.bat
python run.py
python run.py --minimized
```

如需启动 PyQt5 备用界面（仅源码运行模式，需已安装 `PyQt5`）：

```powershell
python run.py --legacy-qt
```

## 重新打包 EXE 与运行测试

修改前端后请先在 `web` 目录执行 `npm run build`，再于项目根目录运行打包脚本：

```powershell
python -m pip install pyinstaller
.\build_exe.bat
```

打包完成后会输出：
- 主程序：`dist\NovaIDM\NovaIDM.exe`
- 配套扩展：`dist\NovaIDM\extension\`

运行自动化测试（下载引擎、本地桥接、无头守护进程、Native Messaging 协议与扩展嗅探/唤醒/拖拽）：

```powershell
python -B -u tests/test_core.py
node tests/test_floating_drag.js
node tests/test_douyin_extension.js
node tests/test_extension_wake.js
```
