#requires -Version 5.1
<#
用一次性令牌把某个仓库推到远端，成功后把令牌置 null。

  # 框架仓库（工作区根）
  powershell -ExecutionPolicy Bypass -File tools\push.ps1

  # 角色仓库
  powershell -ExecutionPolicy Bypass -File tools\push.ps1 -Character saria
  powershell -ExecutionPolicy Bypass -File tools\push.ps1 -Path D:\STS2\talulah

  # 只看会推什么，不推、不动令牌
  powershell -ExecutionPolicy Bypass -File tools\push.ps1 -Character saria -DryRun

约定（详见 docs/agent-workflow.md §12）：
* 只有用户明确说「推送」时才跑；平时只做本地提交。
* 令牌只从 .local/repo.json 读，**不进命令行、不进 remote URL、不进日志**：
  用一次性的 GIT_ASKPASS 从环境变量喂给 git，跑完删掉这个临时脚本。
* 推成功后把 .local/repo.json 的 token 置 null，并提醒用户撤销；
  「没有待推送提交」时**不**动令牌（免得白消耗一次）。
* 代理从 .dsh/proxy.json 读，只在本次子进程生效。
#>
param(
    [string]$Character = '',
    [string]$Path = '',
    [string]$Remote = 'origin',
    [string]$Branch = 'main',
    [string]$TokenFile = '',
    [switch]$DryRun,
    [switch]$KeepToken
)

# 原生命令（git）写 stderr 时，PowerShell 5.1 在 Stop 模式下会把它当终止错误，
# 所以这里用 Continue，退出码一律自己检查。
$ErrorActionPreference = 'Continue'

$Workspace = Split-Path -Parent $PSScriptRoot
$RepoDir = if ($Path) { $Path }
           elseif ($Character) { Join-Path $Workspace $Character }
           else { $Workspace }
$RepoDir = (Resolve-Path $RepoDir -ErrorAction Stop).Path

if (-not $TokenFile) { $TokenFile = Join-Path $Workspace '.local\repo.json' }
$TokenFile = [System.IO.Path]::GetFullPath($TokenFile)
$ProxyFile = Join-Path $Workspace '.dsh\proxy.json'

$Label = if ($RepoDir -eq $Workspace) { 'framework' } else { Split-Path $RepoDir -Leaf }

function Fail([string]$Message) {
    Write-Host "[push] 失败：$Message" -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------- 1. 仓库与远端
$top = & git -C $RepoDir rev-parse --show-toplevel 2>$null
if ($LASTEXITCODE -ne 0) { Fail "$RepoDir 不是 git 仓库" }
if ((Resolve-Path $top).Path -ne $RepoDir) { Fail "路径不是仓库根：$top" }

& git -C $RepoDir remote get-url $Remote *> $null
if ($LASTEXITCODE -ne 0) { Fail "没有名为 $Remote 的远端" }
$remoteUrl = (& git -C $RepoDir remote get-url $Remote)
Write-Host "[push] 仓库 $Label"
Write-Host "[push] 远端 $($remoteUrl -replace '(//[^/@]+@)', '//***@')"

& git -C $RepoDir rev-parse --verify --quiet "refs/heads/$Branch" *> $null
if ($LASTEXITCODE -ne 0) { Fail "本地没有分支 $Branch" }

$dirty = (& git -C $RepoDir status --porcelain) | Where-Object { $_ }
if ($dirty) {
    Write-Warning "[push] 工作区有未提交改动（推送不会包含它们）：$($dirty.Count) 项"
}

# ---------------------------------------------------------------- 2. 令牌
if (-not (Test-Path $TokenFile)) { Fail "找不到令牌文件：$TokenFile（请用户放进 .local/repo.json）" }
try {
    $tokenJson = Get-Content $TokenFile -Raw -Encoding UTF8 | ConvertFrom-Json
} catch {
    Fail "令牌文件不是合法 JSON：$TokenFile"
}
$token = [string]$tokenJson.token
if ([string]::IsNullOrWhiteSpace($token) -or $token -eq 'null') {
    Fail "令牌为空（可能已被置 null）。请用户重新放入 .local/repo.json 后再推。"
}
$tokenName = [string]$tokenJson.token_name

# ---------------------------------------------------------------- 3. 代理
$savedProxy = @{}
if (Test-Path $ProxyFile) {
    try {
        $proxy = (Get-Content $ProxyFile -Raw -Encoding UTF8 | ConvertFrom-Json).env
        foreach ($key in 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY') {
            $value = $proxy.$key
            if ($value) {
                $savedProxy[$key] = [Environment]::GetEnvironmentVariable($key)
                [Environment]::SetEnvironmentVariable($key, $value)
            }
        }
    } catch {
        Write-Warning "[push] 代理配置读不出来，按直连处理：$ProxyFile"
    }
}

# ---------------------------------------------------------------- 4. 有没有要推的
& git -C $RepoDir fetch $Remote $Branch --quiet 2>&1 | Out-Null
$localHead = (& git -C $RepoDir rev-parse HEAD)
$remoteRef = "$Remote/$Branch"
$remoteHead = (& git -C $RepoDir rev-parse --verify --quiet "refs/remotes/$remoteRef")

if ($remoteHead -eq $localHead) {
    Write-Host "[push] 没有待推送的提交（$Branch == $remoteRef）" -ForegroundColor Green
    Write-Host "[push] 令牌未使用，保持原样（没有置 null）。"
    exit 0
}

$pending = (& git -C $RepoDir log --oneline "$remoteRef..$Branch" 2>$null)
$pendingCount = ($pending | Where-Object { $_ }).Count
Write-Host "[push] 待推送 $pendingCount 个提交："
if ($pendingCount -le 10) { $pending | ForEach-Object { Write-Host "         $_" } }
else { $pending | Select-Object -First 10 | ForEach-Object { Write-Host "         $_" }; Write-Host "         ...（共 $pendingCount 个）" }

if ($DryRun) {
    Write-Host "[push] --DryRun：到此为止（未推送、未改令牌）。" -ForegroundColor Yellow
    exit 0
}

# ---------------------------------------------------------------- 5. 一次性 askpass
$Askpass = Join-Path $Workspace '.tmp\push-askpass.cmd'
$askpassBody = @(
    '@echo off',
    'rem one-shot askpass: credentials come from env, token never hits disk or argv',
    'echo %1 | findstr /I "username" >nul',
    'if not errorlevel 1 (',
    '    echo %STS2_GIT_USER%',
    ') else (',
    '    echo %STS2_GIT_PASS%',
    ')'
) -join "`r`n"
New-Item -ItemType Directory -Force -Path (Split-Path $Askpass) | Out-Null
[System.IO.File]::WriteAllText($Askpass, $askpassBody + "`r`n", [System.Text.Encoding]::ASCII)

$savedAskpass = $env:GIT_ASKPASS
$env:STS2_GIT_USER = 'x-access-token'
$env:STS2_GIT_PASS = $token
$env:GIT_ASKPASS = $Askpass

try {
    # `-c credential.helper=` 只对这一次调用生效，避免凭据管理器在沙箱里起不来、也不写进 .git/config
    & git -C $RepoDir -c credential.helper= push --set-upstream $Remote $Branch 2>&1 |
        ForEach-Object { $_ -replace [regex]::Escape($token), '***' } |
        ForEach-Object { Write-Host "         $_" }
    $pushCode = $LASTEXITCODE
} finally {
    Remove-Item $Askpass -Force -ErrorAction SilentlyContinue
    $env:STS2_GIT_PASS = $null
    $env:STS2_GIT_USER = $null
    $env:GIT_ASKPASS = $savedAskpass
    foreach ($key in $savedProxy.Keys) {
        [Environment]::SetEnvironmentVariable($key, $savedProxy[$key])
    }
}

if ($pushCode -ne 0) {
    Write-Host "[push] 推送失败（exit $pushCode）；令牌**未**置 null，可以重试。" -ForegroundColor Red
    exit $pushCode
}

Write-Host "[push] 已推送 $pendingCount 个提交到 $remoteRef" -ForegroundColor Green

# ---------------------------------------------------------------- 6. 令牌置 null
if ($KeepToken) {
    Write-Host "[push] -KeepToken：令牌保留（一次推多个仓库时用；推完记得手动清理并撤销）" -ForegroundColor Yellow
} else {
    $nulled = [ordered]@{}
    foreach ($p in $tokenJson.PSObject.Properties) {
        $nulled[$p.Name] = if ($p.Name -eq 'token') { $null } else { $p.Value }
    }
    $json = ($nulled | ConvertTo-Json -Depth 5) + "`n"
    [System.IO.File]::WriteAllText($TokenFile, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "[push] 令牌已置 null：$TokenFile" -ForegroundColor Green
    Write-Host "[push] 提醒用户：这个令牌只该用一次，请到 GitHub 撤销/轮换。" -ForegroundColor Yellow
}

$after = & git -C $RepoDir rev-parse HEAD
$remoteAfter = & git -C $RepoDir rev-parse "refs/remotes/$remoteRef"
if ($after -eq $remoteAfter) {
    Write-Host "[push] 校验通过：本地 HEAD == $remoteRef" -ForegroundColor Green
} else {
    Write-Warning "[push] 推送后本地与 $remoteRef 不一致，请检查"
}
exit 0
