@echo off
chcp 65001 >nul
cd /d %~dp0backend
echo 啟動中，請稍候。完成後用 Edge 或 Chrome 開啟 http://127.0.0.1:8000
..\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
pause
