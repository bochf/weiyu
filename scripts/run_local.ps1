# 本地启动（Windows PowerShell）。需要 Python 3.12（py -3.12）。
# 用法：.\scripts\run_local.ps1     默认 8080 端口；$env:PORT="9000" 可改端口
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Test-Path .venv)) {
    py -3.12 -m venv .venv
    .\.venv\Scripts\python -m pip install -q --upgrade pip
    .\.venv\Scripts\python -m pip install -q -e ".[dev]"
}
if (-not $env:PORT) { $env:PORT = "8080" }
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
       Where-Object { $_.IPAddress -like "192.168.*" -or $_.IPAddress -like "10.*" } |
       Select-Object -First 1).IPAddress
Write-Host "本机打开：      http://127.0.0.1:$($env:PORT)"
if ($ip) { Write-Host "手机（同一 Wi-Fi）：http://$($ip):$($env:PORT)" }
Write-Host "手机和电脑连同一个 Wi-Fi 即可访问；Windows 防火墙若拦截，请允许 Python 访问专用网络。"
.\.venv\Scripts\python -m weiyu.server
