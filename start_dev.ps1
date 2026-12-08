# AlphaGuard 本地前后端双端一键联调脚本 (Windows PowerShell)
# 同时启动 8000 端口 FastAPI 后端 与 5173 端口移动端 Web/App 前端

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " AlphaGuard 本地联调启动器 (FastAPI :8000 + Mobile :5173) " -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$ProjectRoot'; .\.venv\Scripts\uvicorn.exe api.main:app --host 0.0.0.0 --port 8000 --reload"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$ProjectRoot\mobile'; npm.cmd run dev"

Write-Host "`n[OK] 已在两个独立终端窗口启动后端与前端服务：" -ForegroundColor Green
Write-Host "  - FastAPI 接口文档: http://127.0.0.1:8000/docs"
Write-Host "  - 手机端界面预览:   http://127.0.0.1:5173"
Write-Host "提示：浏览器打开 http://127.0.0.1:5173 后按 F12 -> Ctrl+Shift+M 切换手机设备模式即可体验单手交互。" -ForegroundColor Yellow
