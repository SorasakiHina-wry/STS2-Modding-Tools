#requires -Version 5.1
<#
一次性把某个角色 mod 的改动装进游戏：编译 -> （按需关闭游戏）-> 覆盖部署 -> （可选）启动。

  # 改完 C# 后，最小用法（不启动游戏）
  powershell -ExecutionPolicy Bypass -File tools\apply.ps1 -Character saria

  # 部署完顺手开游戏
  powershell -ExecutionPolicy Bypass -File tools\apply.ps1 -Character saria -Launch

  # 游戏开着但不想让它被关掉（会部署失败，仅用于确认编译能过）
  powershell -ExecutionPolicy Bypass -File tools\apply.ps1 -Character saria -NoKill

说明：
* 游戏运行时会锁住 <角色>.dll，所以默认会自动关掉游戏再覆盖；-Launch 再拉起来。
* 只改数值时不需要重启游戏之外的任何工具。
#>
param(
    [string]$Character = $(if ($env:STS2_CHARACTER) { $env:STS2_CHARACTER } else { 'saria' }),
    [switch]$Launch,
    [switch]$NoKill
)


$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_charpaths.ps1') -Character $Character
$GameDir = if ($env:STS2_GAME_DIR) { $env:STS2_GAME_DIR } else { 'D:\SteamLibrary\steamapps\common\Slay the Spire 2' }
$Dll = Join-Path $GameDir "mods\$Character\$Character.dll"

Write-Host '==> 1/4 编译' -ForegroundColor Cyan
& (Join-Path $PSScriptRoot 'build.ps1') -Character $Character

# PCK 只装 spine 与本地化；它不跟着 dotnet build 走，必须单独重建，否则会出现「代码更新了、文本没变」
$Manifest = Get-Content (Join-Path $ProjectDir 'mod_manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$HasPck = (-not ($Manifest.PSObject.Properties.Name -contains 'has_pck')) -or [bool]$Manifest.has_pck
if ($HasPck) {
    Write-Host '==> 2/4 重建 PCK（按内容哈希判断）' -ForegroundColor Cyan
    $py = if ($env:STS2_PYTHON) { $env:STS2_PYTHON } else { 'python' }
    & $py (Join-Path $PSScriptRoot 'build_pck.py') -c $Character
    if ($LASTEXITCODE -ne 0) { throw 'build_pck.py 失败' }
}
else {
    Write-Host '==> 2/4 跳过 PCK（manifest 标记 has_pck=false）' -ForegroundColor Cyan
}

$running = Get-Process -Name SlayTheSpire2 -ErrorAction SilentlyContinue
if ($running) {
    if ($NoKill) {
        Write-Warning "游戏正在运行，$Character.dll 被占用；部署会失败（-NoKill 生效）"
    }
    else {
        Write-Host '==> 3/4 关闭游戏（覆盖 DLL 需要）' -ForegroundColor Cyan
        $running | Stop-Process -Force
        Start-Sleep -Seconds 4
    }
}

Write-Host '==> 4/4 部署' -ForegroundColor Cyan
& (Join-Path $PSScriptRoot 'deploy.ps1') -Character $Character

$item = Get-Item $Dll
Write-Host ("完成：{0} 字节，{1:yyyy-MM-dd HH:mm:ss}" -f $item.Length, $item.LastWriteTime) -ForegroundColor Green

if ($Launch) {
    Write-Host '==> 启动游戏' -ForegroundColor Cyan
    $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine      = 'cmd.exe /c start "" "steam://rungameid/2868840"'
        CurrentDirectory = 'C:\Windows'
    }
    if ($result.ReturnValue -ne 0) { throw "启动失败（Win32_Process.Create 返回 $($result.ReturnValue)）" }
    Start-Sleep -Seconds 35
    Get-Process -Name SlayTheSpire2 -ErrorAction SilentlyContinue | Select-Object Name, Id
}
