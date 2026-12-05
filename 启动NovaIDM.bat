@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 NovaIDM (AI 本地高速下载管理器)...
start "" pythonw "%~dp0run.py"
if errorlevel 1 (
    python "%~dp0run.py"
    pause
)
