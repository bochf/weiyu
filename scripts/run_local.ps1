# 本地启动（Windows PowerShell）。需要 uv；uv 会管理 Python 3.12 和项目环境。
# 用法：.\scripts\run_local.ps1     默认 8080 端口；$env:PORT="9000" 可改端口
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "找不到 uv。请先安装 uv：https://docs.astral.sh/uv/getting-started/installation/"
}
$python = Join-Path (Get-Location) ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    uv venv --python 3.12 .venv
    if ($LASTEXITCODE -ne 0) { throw "uv 创建 Python 3.12 虚拟环境失败。" }
}
uv pip install --python $python -e ".[dev]"
if ($LASTEXITCODE -ne 0) { throw "uv 安装项目依赖失败。" }
if (-not $env:PORT) { $env:PORT = "8080" }
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
       Where-Object { $_.IPAddress -like "192.168.*" -or $_.IPAddress -like "10.*" } |
       Select-Object -First 1).IPAddress
Write-Host "本机打开：      http://127.0.0.1:$($env:PORT)"
if ($ip) { Write-Host "手机（同一 Wi-Fi）：http://$($ip):$($env:PORT)" }
Write-Host "手机和电脑连同一个 Wi-Fi 即可访问；Windows 防火墙若拦截，请允许 Python 访问专用网络。"
# 本地默认开启“模拟登录”，不用微信账号也能试登录和训练记录（记录存在 .data\weiyu.db）。
# 模拟登录在 Cloud Run 上无论怎么设置都不会生效。
if (-not $env:WEIYU_SECRET) { $env:WEIYU_SECRET = "local-dev-only-secret" }
if (-not $env:WEIYU_DEV_LOGIN) { $env:WEIYU_DEV_LOGIN = "1" }
Write-Host "本地模拟登录已开启：点右上角“登录”，输入任意昵称即可。"
& $python -m weiyu.server
