# NovaIDM

NovaIDM 是面向 Windows 的本地多线程下载管理器。默认桌面端使用 `pywebview` 承载 Edge WebView2，在 Windows 11 上启用原生 Mica 半透明云母与圆角效果，并通过 `pystray` 提供系统托盘；前端采用 React、TypeScript、Tailwind CSS 与 shadcn/ui 构建，后端由 FastAPI 提供本地 HTTP API 与 WebSocket 实时事件。源码运行模式下亦可通过 `--legacy-qt` 启动 PyQt5 备用界面。

## 核心功能

- **多线程与断点续传**：HTTP/HTTPS 下载支持 1–32 并发线程。服务器支持 Range 请求时自动分片并发下载并记录断点，暂停后可续传，空闲线程通过工作窃取接管未完成区间。
- **流媒体下载与合并**：支持 HLS（M3U8）与 DASH 音视频分离流。配合 FFmpeg（可在设置中指定路径或加入系统 `PATH`）自动完成 HLS 封装与 DASH 无损合并。
- **任务管理与队列**：支持通配符批量导入、文本链接提取、网页资源按后缀抓取、下载队列、定时计划任务、全局/单任务限速、自定义文件分类目录，以及完成后的 MD5 / SHA256 校验。
- **批量选择与删除确认**：任务列表支持拖拽框选（按住 `Ctrl` 追加选择）、行复选框、`Ctrl+A` 全选当前可见任务以及批量继续/暂停/删除；删除前弹出确认框，可按需开启「同时删除本地磁盘上的文件」。
- **独立下载确认窗与简略进度卡**：浏览器扩展接管下载后，弹出可自由拖动的独立下载确认窗（不打断主窗口状态）；点击「立即下载」后默认收缩为实时简略进度浮窗，支持暂停/继续、后台运行、打开主界面及完成后直达文件/目录。
- **浏览器扩展（Manifest V3）**：支持 Chrome 与 Edge 下载接管、音视频嗅探、批量发送与网页抓取；网页视频悬浮条可自由拖动并按站点记忆位置。

## 下载与运行（推荐）

普通用户无需安装 Python 或 Node.js，直接前往 [GitHub Releases](https://github.com/engioneAC/NovaIDM/releases) 下载最新的 Windows 便携版压缩包（仅需系统自带的 Edge WebView2 Runtime，Windows 11 默认内置）：

1. 解压压缩包至任意目录，双击运行 `NovaIDM.exe`。
2. 首次启动会自动在同级 `data\` 目录生成配置（`config.json`）、任务数据库（`novaidm.db`）与 WebView2 缓存，整目录可便携拷贝。
3. 配套浏览器扩展已随包附带在解压目录的 `extension\` 文件夹中，可直接加载到 Chrome / Edge。
4. 启动后也可在浏览器中访问本地 Web 控制台，默认地址为 `http://127.0.0.1:17890/`。

> **说明**：程序内置单实例启动保护与托盘常驻，重复启动不会弹出多个窗口；在系统托盘右键菜单可随时显示主界面、新建下载、全部暂停或退出程序。

## 安装 Chrome / Edge 扩展

1. 在浏览器打开 `chrome://extensions` 或 `edge://extensions`，开启右上角「开发者模式」。
2. 点击「加载已解压的扩展程序」，选择便携版解压目录中的 `extension` 或源码根目录下的 `extension`。
3. 在 NovaIDM 桌面端「设置 → 浏览器扩展」中查看桥接端口与认证令牌（或直接点击「打开扩展目录」），填入扩展设置页并点击测试连接。
4. 按需在扩展中启用下载接管或网页视频浮条，在桌面端「设置 → 文件类型拦截」调整接管后缀与确认弹窗行为。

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

运行自动化测试（下载引擎、本地桥接、独立弹窗与扩展嗅探/拖拽）：

```powershell
python -u tests/test_core.py
node tests/test_floating_drag.js
node tests/test_douyin_extension.js
```

## 开源协议

本项目源码基于 [MIT License](LICENSE) 开源。默认发布的 Windows 便携版基于 `pywebview` / Edge WebView2 构建，不包含 `PyQt5`；源码模式下若选择使用 `--legacy-qt` 备用界面，需自行安装并遵循 PyQt5 对应许可协议。
