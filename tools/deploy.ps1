#requires -Version 5.1
<#
Deploy one character mod (see -Character) into the game's mods folder.

The mods folder lives outside this workspace, so the DSH file sandbox blocks writes to it:
run this through an approved (elevated) command, or run it yourself in a normal shell.

  powershell -ExecutionPolicy Bypass -File tools\deploy.ps1 -Character saria

Deploys, in this order:
  1. <角色>.dll + mod_manifest.json            (构建产物)
  2. <角色>.pck                                 (build_pck.py 的产物，且必须比 assets\ 新)
  3. images\ / spine\ / audio\                  (assets_sync.py --deploy，来自 resources\)

Each file is copied only when its content hash differs, and the action is printed.
`-NoAssets` / `-NoPck` 可以只装其中一部分。

BaseLib is NOT installed here: this machine already has it as a Steam Workshop mod
(v3.4.8, item 3737335127), and the game loads the newer of the two anyway.
#>
param(
    [string]$Character = $(if ($env:STS2_CHARACTER) { $env:STS2_CHARACTER } else { 'saria' }),
    [switch]$NoAssets,
    [switch]$NoPck
)

$ErrorActionPreference = 'Stop'


. (Join-Path $PSScriptRoot '_charpaths.ps1') -Character $Character
$GameDir = if ($env:STS2_GAME_DIR) { $env:STS2_GAME_DIR } else { 'D:\SteamLibrary\steamapps\common\Slay the Spire 2' }
$ModsDir = Join-Path $GameDir 'mods'

if (-not (Test-Path $ModsDir)) { throw "Game mods folder not found: $ModsDir" }

$built = Join-Path $ProjectDir "bin\Release\$Character.dll"
if (-not (Test-Path $built)) { throw "Build output missing: $built (run tools\build.ps1 first)" }

$dest = Join-Path $ModsDir $Character
New-Item -ItemType Directory -Force -Path $dest | Out-Null

$Manifest = Get-Content (Join-Path $ProjectDir 'mod_manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$HasPck = (-not ($Manifest.PSObject.Properties.Name -contains 'has_pck')) -or [bool]$Manifest.has_pck
$pck = Join-Path $ProjectDir "build\$Character.pck"
$py = if ($env:STS2_PYTHON) { $env:STS2_PYTHON } else { 'python' }

$copied = 0
$unchanged = 0

function Copy-IfChanged([string]$Source, [string]$Target, [string]$Label) {
    if (-not (Test-Path $Source)) { throw "缺少文件：$Source（$Label）" }
    $same = $false
    if (Test-Path $Target) {
        $same = (Get-FileHash $Source -Algorithm SHA256).Hash -eq (Get-FileHash $Target -Algorithm SHA256).Hash
    }
    if ($same) {
        Write-Host ("  未变  {0}" -f $Label)
        return $false
    }
    Copy-Item $Source $Target -Force
    Write-Host ("  更新  {0}" -f $Label)
    return $true
}

Write-Host "部署 $Character -> $dest"

if (Copy-IfChanged $built (Join-Path $dest "$Character.dll") "$Character.dll") { $copied++ } else { $unchanged++ }
if (Copy-IfChanged (Join-Path $ProjectDir 'mod_manifest.json') (Join-Path $dest 'mod_manifest.json') 'mod_manifest.json') { $copied++ } else { $unchanged++ }

if ($HasPck -and -not $NoPck) {
    if (-not (Test-Path $pck)) {
        throw "缺少 PCK：$pck（先跑 python tools\build_pck.py -c $Character）"
    }
    # PCK 不跟着 dotnet build 走：先确认它的输入没变，避免「代码更新了、文本没变」
    & $py (Join-Path $PSScriptRoot 'build_pck.py') -c $Character --check
    if ($LASTEXITCODE -ne 0) {
        throw "PCK 过期：先跑 python tools\build_pck.py -c $Character（或 tools\apply.ps1）再部署。"
    }
    if (Copy-IfChanged $pck (Join-Path $dest "$Character.pck") "$Character.pck") { $copied++ } else { $unchanged++ }
}
elseif (-not $HasPck) {
    Write-Host '  manifest 标记 has_pck=false：跳过 PCK'
}

if (-not $NoAssets) {
    if (-not (Test-Path $ResourcesDir)) {
        Write-Warning "没有 resources\ 目录（$ResourcesDir），跳过 images/spine/audio"
    }
    else {
        Write-Host '部署素材（images / spine / audio，按哈希增量）...'
        & $py (Join-Path $PSScriptRoot 'assets_sync.py') -c $Character --deploy
        if ($LASTEXITCODE -ne 0) { throw "assets_sync.py --deploy 失败（exit $LASTEXITCODE）" }
    }
}

Write-Host ("文件：更新 {0}、未变 {1}" -f $copied, $unchanged)

# Sanity check: BaseLib must be available at runtime (either Workshop or local).
$baseLibLocal = Test-Path (Join-Path $ModsDir 'BaseLib\BaseLib.dll')
$baseLibWorkshop = Test-Path 'D:\SteamLibrary\steamapps\workshop\content\2868840\3737335127\BaseLib\BaseLib.dll'
if (-not ($baseLibLocal -or $baseLibWorkshop)) {
    Write-Warning 'BaseLib was not found locally or in the Steam Workshop - the mod will fail its dependency check.'
}

Get-ChildItem $dest -File | Select-Object FullName, Length, LastWriteTime
