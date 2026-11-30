# 只启动后端 API（8000）
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
python -m uvicorn backend.app:app --port 8000 --host 127.0.0.1
