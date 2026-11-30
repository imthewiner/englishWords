# 启动词源图谱：API + 前端（同一进程），并打开浏览器
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$portOpen = Test-NetConnection -ComputerName 127.0.0.1 -Port 8000 -InformationLevel Quiet -WarningAction SilentlyContinue

if (-not $portOpen) {
    Write-Host "启动服务 http://127.0.0.1:8000 ..."
    Start-Process -FilePath "python" -WorkingDirectory $root `
        -ArgumentList "-m", "uvicorn", "backend.app:app", "--port", "8000", "--host", "127.0.0.1"
    Start-Sleep -Seconds 3
} else {
    Write-Host "8000 端口已有服务在运行，直接打开页面。"
}

Start-Process "http://127.0.0.1:8000/"
