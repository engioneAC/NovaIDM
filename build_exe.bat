@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在使用 PyInstaller 打包 NovaIDM 为独立 Windows 桌面软件...
python -m PyInstaller --noconfirm --windowed --name "NovaIDM" ^
  --icon "assets\icon.ico" ^
  --add-data "assets;assets" ^
  --add-data "extension;extension" ^
  --add-data "web\dist;web\dist" ^
  --hidden-import "webview" ^
  --hidden-import "pystray" ^
  --hidden-import "uvicorn.logging" ^
  --hidden-import "uvicorn.loops" ^
  --hidden-import "uvicorn.loops.auto" ^
  --hidden-import "uvicorn.protocols" ^
  --hidden-import "uvicorn.protocols.http" ^
  --hidden-import "uvicorn.protocols.http.auto" ^
  --hidden-import "uvicorn.protocols.websockets" ^
  --hidden-import "uvicorn.protocols.websockets.auto" ^
  --hidden-import "uvicorn.lifespan" ^
  --hidden-import "uvicorn.lifespan.on" ^
  run.py

if errorlevel 1 (
    echo 打包失败，请检查上方错误日志。
    pause
    exit /b 1
)
echo.
echo 打包完成！可执行文件位于: %~dp0dist\NovaIDM\NovaIDM.exe
pause
