@echo off
setlocal
chcp 65001 >nul
if not exist "%~dp0backend\start_local.py" goto incomplete
if not exist "%~dp0backend\hfa_gateway\server.py" goto incomplete
if not exist "%~dp0web\index.html" goto incomplete
if not exist "%~dp0web\app.js" goto incomplete
set "OPENAI_API_KEY="
set "DEEPSEEK_API_KEY="
set "HFA_PROVIDER="
set "HFA_OPENAI_MODEL="
set "HFA_DEEPSEEK_MODEL="
python -B -E -s -X utf8 "%~dp0backend\start_local.py"
if not errorlevel 1 exit /b 0
pause
exit /b 1

:incomplete
echo 深港医助未能启动：缺少配套文件。
echo.
echo 请先关闭此窗口，右键点击原来的 ZIP 压缩包，选择“全部解压”。
echo 打开解压后的文件夹，在能同时看到 backend 和 web 的位置双击“%~nx0”。
echo 请勿在压缩包内直接启动，也不要单独复制启动文件。
echo.
pause
exit /b 1
