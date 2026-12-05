@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist "web\dist\index.html" (
    echo [错误] 未找到 web\dist\index.html，请先在 web 目录执行 npm run build。
    pause
    exit /b 1
)

echo 正在使用 PyInstaller 打包 NovaIDM 为独立 Windows 桌面软件...
python -m PyInstaller --noconfirm --clean --windowed --name "NovaIDM" ^
  --icon "assets\icon.ico" ^
  --add-data "assets;assets" ^
  --add-data "extension;extension" ^
  --add-data "web\dist;web\dist" ^
  --collect-all "webview" ^
  --collect-all "pythonnet" ^
  --collect-all "clr_loader" ^
  --hidden-import "pystray._win32" ^
  --hidden-import "uvicorn.logging" ^
  --hidden-import "uvicorn.loops" ^
  --hidden-import "uvicorn.loops.auto" ^
  --hidden-import "uvicorn.loops.asyncio" ^
  --hidden-import "uvicorn.protocols" ^
  --hidden-import "uvicorn.protocols.http" ^
  --hidden-import "uvicorn.protocols.http.auto" ^
  --hidden-import "uvicorn.protocols.http.h11_impl" ^
  --hidden-import "uvicorn.protocols.websockets" ^
  --hidden-import "uvicorn.protocols.websockets.auto" ^
  --hidden-import "uvicorn.protocols.websockets.websockets_impl" ^
  --hidden-import "uvicorn.lifespan" ^
  --hidden-import "uvicorn.lifespan.on" ^
  --exclude-module "PyQt5" ^
  --exclude-module "PyQt6" ^
  --exclude-module "PySide2" ^
  --exclude-module "PySide6" ^
  --exclude-module "tkinter" ^
  --exclude-module "numpy" ^
  --exclude-module "pandas" ^
  --exclude-module "scipy" ^
  --exclude-module "matplotlib" ^
  --exclude-module "torch" ^
  --exclude-module "torchvision" ^
  --exclude-module "torchaudio" ^
  --exclude-module "tensorflow" ^
  --exclude-module "onnxruntime" ^
  --exclude-module "pyarrow" ^
  --exclude-module "sympy" ^
  --exclude-module "sklearn" ^
  --exclude-module "cv2" ^
  --exclude-module "sqlalchemy" ^
  --exclude-module "openpyxl" ^
  --exclude-module "lxml" ^
  --exclude-module "fitz" ^
  --exclude-module "pymupdf" ^
  --exclude-module "IPython" ^
  --exclude-module "jupyter" ^
  --exclude-module "traitlets" ^
  --exclude-module "pytest" ^
  run.py

if errorlevel 1 (
    echo 打包失败，请检查上方错误日志。
    pause
    exit /b 1
)

if exist "dist\NovaIDM\extension" rmdir /s /q "dist\NovaIDM\extension"
xcopy /e /i /y /q "extension" "dist\NovaIDM\extension" >nul
if exist "build" rmdir /s /q "build"
if exist "NovaIDM.spec" del /f /q "NovaIDM.spec"

echo.
echo 打包完成！可执行文件位于: %~dp0dist\NovaIDM\NovaIDM.exe
echo 浏览器扩展目录位于: %~dp0dist\NovaIDM\extension
if "%~1"=="" pause
