# 只启动静态前端（5173）；页面会自动把 API 指向 127.0.0.1:8000
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
Write-Host "前端 http://127.0.0.1:5173/ ，请确保后端已在 8000 端口运行。"
python -m http.server 5173 --directory frontend
