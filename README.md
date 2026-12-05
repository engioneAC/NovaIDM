# NovaIDM

NovaIDM 是面向 Windows 的本地下载管理器。默认桌面界面使用 pywebview 承载 Edge WebView2，在 Windows 11 上启用原生 Mica 背景和圆角，并通过 pystray 提供系统托盘。界面由 React、TypeScript、Tailwind CSS 和 shadcn/ui 构建。FastAPI 在本机向桌面界面和浏览器扩展提供 HTTP API 和 WebSocket 事件。可通过 `--legacy-qt` 启动 PyQt5 界面。

## 功能

- **多线程与断点续传**：HTTP/HTTPS 下载支持 1–32 个线程。服务器支持 Range 请求时，下载器保存各分片的进度，暂停后可从断点恢复。空闲线程通过工作窃取接手尚未完成的区间。
- **流媒体**：支持 HLS（M3U8）和 DASH。FFmpeg 可处理 HLS，并将 DASH 的独立视频与音频轨道封装成一个文件。配置 FFmpeg 路径或将其加入 `PATH`。
- **任务组织**：支持通配符批量导入、从文本提取链接、按后缀抓取网页资源、下载队列、计划任务、全局与单任务限速，以及按分类选择保存目录。任务详情可查看分片和实时速度，并为已完成的文件计算 MD5 和 SHA256。
- **批量选择和删除**：在任务列表中拖拽框选，按住 Ctrl 或 Cmd 可追加选择。也可勾选单行，或用表头复选框、Ctrl+A（Cmd+A）选中当前列表中可见的任务。批量工具栏可继续、暂停或删除任务。删除前需要确认，可选择同时删除本地文件。
- **浏览器下载确认**：扩展接管下载后，可打开独立、可拖动的确认窗口。确认启动后，窗口可缩为可拖动的进度卡片，也可按保存的偏好直接转入后台。卡片支持最小化、暂停、继续和打开已完成的文件。
- **浏览器扩展**：Chrome 和 Edge 的 Manifest V3 扩展支持下载接管、媒体嗅探、批量发送和站点链接抓取。网页视频浮条可自由拖动，并按站点记忆位置。

## 安装与运行

需要 Python 3.10 或更新版本、支持项目 Vite 版本的 Node.js 和 npm，以及 Edge WebView2 Runtime。前端编译结果位于 `web/dist`。

在项目根目录运行以下 PowerShell 命令。

```powershell
python -m pip install -r requirements.txt
Push-Location web
npm ci
npm run build
Pop-Location
```

双击 `启动NovaIDM.bat`，或运行下列命令启动桌面版。

```powershell
.\启动NovaIDM.bat
python run.py
```

启动 PyQt5 备用界面。

```powershell
python run.py --legacy-qt
```

应用启动后，可用浏览器访问本地 Web 控制台，默认地址为 `http://127.0.0.1:17890/`。

## 安装 Chrome / Edge 扩展

1. 打开 `chrome://extensions` 或 `edge://extensions`，开启开发者模式。
2. 选择「加载已解压的扩展程序」，打开项目中的 `extension` 目录。
3. 在桌面端的「设置 → 浏览器扩展」查看桥接端口和令牌。在扩展的「设置」页填入并测试连接。
4. 在扩展设置中启用下载接管或视频浮条。桌面端可在「设置 → 文件类型拦截」调整接管规则和是否显示下载确认窗口。

## 打包与测试

构建前端后，从项目根目录运行 Windows 打包脚本。

```powershell
python -m pip install pyinstaller
.\build_exe.bat
```

在项目根目录运行下载引擎、桥接、桌面弹窗和扩展测试。

```powershell
python -u tests/test_core.py
node tests/test_floating_drag.js
node tests/test_douyin_extension.js
```
