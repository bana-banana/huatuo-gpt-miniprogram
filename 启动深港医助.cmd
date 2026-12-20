@echo off
setlocal
set "OPENAI_API_KEY="
set "DEEPSEEK_API_KEY="
set "HFA_PROVIDER="
set "HFA_OPENAI_MODEL="
set "HFA_DEEPSEEK_MODEL="
cd /d "%~dp0"
python -E -s -X utf8 backend\start_local.py
if errorlevel 1 pause
endlocal
