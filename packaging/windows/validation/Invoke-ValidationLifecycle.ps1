#Requires -Version 5.1
<#
.SYNOPSIS
Run installer install/upgrade/uninstall validation with disposable sentinels.

.DESCRIPTION
This additive wrapper composes the existing packaging\windows\smoke-test.ps1
lifecycle instead of replacing it. Before the lifecycle it seeds uniquely named
canaries under the current profile and a dummy game tree:

  %LOCALAPPDATA%\xemfg\release-validation\<run>\...
  Documents\xemfg-validation-<run>\canary.txt
  %APPDATA%\xemfg-validation-<run>.txt
  %TEMP%\xemfg-validation-games-<run>\SentinelGame\...
  %TEMP%\xemfg-validation-games-<run>\UnmanagedGame\...

Every canary is hashed before and after install, optional upgrade and uninstall.
The script also checks that no machine-wide uninstall key appeared, that the
per-user registration and shortcuts were removed, and that the installed
payload directory is gone.

Run it in Windows Sandbox or a disposable VM. The WDAGUtilityAccount profile is
disposable by design; on any other account both -AllowHostInstall and
-IUnderstandThisInstallsOnThisMachine are required. -PlanOnly seeds and hashes
temporary canaries only: it never runs the installer and never touches the real
profile.

The existing smoke test remains the source of truth for artifact checks,
installer logs, shortcuts, HKCU registration and its own sentinels. This wrapper
adds profile/game canaries, machine-wide registry checks, richer post-uninstall
checks, and a JSON/Markdown summary.

.PARAMETER CandidateRoot
Assembled candidate checkout containing packaging\windows\smoke-test.ps1.

.PARAMETER Setup
Installer to validate.

.PARAMETER UpgradeSetup
Optional newer installer of the same AppId for an in-place upgrade.

.PARAMETER UpgradeVersion
Optional version override passed through to smoke-test.ps1.

.PARAMETER LogDir
Directory for smoke-test logs and the summary. Defaults to a unique temp dir.

.PARAMETER Python
Optional build interpreter passed through to smoke-test.ps1.

.PARAMETER PlanOnly
Seed and verify canaries in a temporary profile, print the planned smoke-test
command, clean up and exit. No installer is executed.

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\validation\Invoke-ValidationLifecycle.ps1 `
  -CandidateRoot . -Setup dist\release\windows\XeMFG-0.3.2-x64-Setup.exe -PlanOnly

.EXAMPLE
# Inside Windows Sandbox as WDAGUtilityAccount, or on a disposable VM with both switches:
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\validation\Invoke-ValidationLifecycle.ps1 `
  -CandidateRoot C:\candidate -Setup C:\candidate\dist\release\windows\XeMFG-0.3.2-x64-Setup.exe `
  -AllowHostInstall -IUnderstandThisInstallsOnThisMachine
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$CandidateRoot,
    [Parameter(Mandatory = $true)]
    [string]$Setup,
    [string]$UpgradeSetup,
    [string]$UpgradeVersion,
    [string]$LogDir,
    [string]$Python,
    [switch]$AllowHostInstall,
    [switch]$IUnderstandThisInstallsOnThisMachine,
    [switch]$PlanOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$runId = [guid]::NewGuid().ToString('N')
$transcript = New-Object System.Collections.ArrayList
$status = 1
$summary = $null

function Step {
    param([string]$Message)
    Write-Host "==> $Message"
    [void]$transcript.Add("==> $Message")
}
function Pass {
    param([string]$Message)
    Write-Host "ok: $Message"
    [void]$transcript.Add("ok: $Message")
}
function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw "FAIL: $Message" }
}

function Write-TextFile {
    param([string]$Path, [string]$Text)
    $parent = Split-Path -Parent $Path
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding($false)))
}

function Set-ReadOnlyCanary {
    param([string]$Path)
    $item = Get-Item -LiteralPath $Path -Force
    $item.IsReadOnly = $true
}

function Clear-ReadOnlyTree {
    param([string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) { return }
    Get-ChildItem -LiteralPath $Root -Recurse -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
        try { $_.IsReadOnly = $false } catch { }
    }
}

function Remove-Tree {
    param([string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) { return }
    Clear-ReadOnlyTree -Root $Root
    Remove-Item -LiteralPath $Root -Recurse -Force -ErrorAction SilentlyContinue
}

function Get-TreeMap {
    param([string]$Root)
    $map = @{}
    if (-not (Test-Path -LiteralPath $Root)) { return $map }
    $item = Get-Item -LiteralPath $Root -Force
    if (-not $item.PSIsContainer) {
        $map['.'] = [pscustomobject]@{ Length = $item.Length; Sha256 = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash }
        return $map
    }
    foreach ($file in (Get-ChildItem -LiteralPath $Root -Recurse -File -Force | Sort-Object FullName)) {
        $relative = $file.FullName.Substring($Root.Length).TrimStart('\')
        $map[$relative] = [pscustomobject]@{ Length = $file.Length; Sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash }
    }
    return $map
}

function Assert-SameTree {
    param([string]$Label, [hashtable]$Before, [hashtable]$After)
    $changed = New-Object System.Collections.ArrayList
    foreach ($key in ($Before.Keys | Sort-Object)) {
        if (-not $After.ContainsKey($key)) { [void]$changed.Add("removed: $key"); continue }
        if ($Before[$key].Length -ne $After[$key].Length -or $Before[$key].Sha256 -ne $After[$key].Sha256) {
            [void]$changed.Add("changed: $key")
        }
    }
    foreach ($key in ($After.Keys | Sort-Object)) {
        if (-not $Before.ContainsKey($key)) { [void]$changed.Add("added: $key") }
    }
    Assert-True ($changed.Count -eq 0) ("{0} was modified: {1}" -f $Label, ($changed -join ', '))
    Pass "$Label is unchanged ($($Before.Count) file(s))"
}

# --------------------------------------------------------------- environment and guard
$CandidateRoot = (Resolve-Path -LiteralPath $CandidateRoot).Path
$smoke = Join-Path $CandidateRoot 'packaging\windows\smoke-test.ps1'
if (-not (Test-Path -LiteralPath $smoke -PathType Leaf)) {
    Write-Host "FAIL: candidate smoke-test.ps1 is missing: $smoke" -ForegroundColor Red
    exit 1
}
$Setup = (Resolve-Path -LiteralPath $Setup).Path
if (-not (Test-Path -LiteralPath $Setup -PathType Leaf)) {
    Write-Host "FAIL: installer is missing: $Setup" -ForegroundColor Red
    exit 1
}
if ($UpgradeSetup) { $UpgradeSetup = (Resolve-Path -LiteralPath $UpgradeSetup).Path }

$isSandbox = $env:USERNAME -eq 'WDAGUtilityAccount'
if (-not $PlanOnly -and -not $isSandbox) {
    if (-not ($AllowHostInstall -and $IUnderstandThisInstallsOnThisMachine)) {
        Write-Host 'FAIL: refusing to install on this machine.' -ForegroundColor Red
        Write-Host 'Run in Windows Sandbox (WDAGUtilityAccount) or pass both -AllowHostInstall and -IUnderstandThisInstallsOnThisMachine on a disposable VM.'
        exit 1
    }
    Write-Warning 'Host install explicitly acknowledged. This must be a disposable VM; settings and files may change.'
}

if (-not $LogDir) {
    $LogDir = Join-Path ([IO.Path]::GetTempPath()) ('xemfg-lifecycle-' + $runId)
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogDir = [IO.Path]::GetFullPath($LogDir)

if ($PlanOnly) {
    $profileRoot = Join-Path ([IO.Path]::GetTempPath()) ('xemfg-validation-plan-' + $runId)
    $localAppData = Join-Path $profileRoot 'LocalAppData'
    $appData = Join-Path $profileRoot 'AppData'
    $userProfile = Join-Path $profileRoot 'UserProfile'
}
else {
    $localAppData = $env:LOCALAPPDATA
    $appData = $env:APPDATA
    $userProfile = $env:USERPROFILE
}

$validationRoot = Join-Path (Join-Path $localAppData 'xemfg') ('release-validation\' + $runId)
$gameRoot = Join-Path ([IO.Path]::GetTempPath()) ('xemfg-validation-games-' + $runId)
if ($PlanOnly) {
    $documentsRoot = Join-Path $userProfile 'Documents'
}
else {
    $documentsRoot = [Environment]::GetFolderPath('MyDocuments')
    if (-not $documentsRoot) { $documentsRoot = Join-Path $userProfile 'Documents' }
}
$documentRoot = Join-Path $documentsRoot ('xemfg-validation-' + $runId)
$appDataCanary = Join-Path $appData ('xemfg-validation-' + $runId + '.txt')

try {
    Step "seed disposable canaries ($runId)"
    New-Item -ItemType Directory -Force -Path $validationRoot, $gameRoot, $documentRoot | Out-Null
    Write-TextFile (Join-Path $validationRoot 'config\do-not-touch.txt') "config sentinel $runId`n"
    Write-TextFile (Join-Path $validationRoot 'data\settings.json') ("{`"run`":`"$runId`",`"sentinel`":true}`n")
    Write-TextFile (Join-Path $validationRoot 'cache\sentinel.bin') ('cache-' + $runId)
    Write-TextFile (Join-Path $gameRoot 'SentinelGame\SentinelGame.exe') ('MZ' + ('dummy-game-' + $runId))
    Write-TextFile (Join-Path $gameRoot 'SentinelGame\steam_appid.txt') "0`n"
    Write-TextFile (Join-Path $gameRoot 'SentinelGame\.xemfg\state.json') ("{`"sentinel`":true,`"run`":`"$runId`"}`n")
    Write-TextFile (Join-Path $gameRoot 'SentinelGame\.xemfg\backups\original.dll') ('dummy-dll-' + $runId)
    $locked = Join-Path $gameRoot 'SentinelGame\.xemfg\locked.sentinel'
    Write-TextFile $locked ('read-only-' + $runId)
    Set-ReadOnlyCanary -Path $locked
    Write-TextFile (Join-Path $gameRoot 'UnmanagedGame\UnmanagedGame.exe') ('MZ' + ('unmanaged-' + $runId))
    Write-TextFile (Join-Path $documentRoot 'canary.txt') "documents canary $runId`n"
    Write-TextFile $appDataCanary "appdata canary $runId`n"

    $beforeValidation = Get-TreeMap -Root $validationRoot
    $beforeGame = Get-TreeMap -Root $gameRoot
    $beforeDocuments = Get-TreeMap -Root $documentRoot
    $beforeAppData = Get-TreeMap -Root $appDataCanary
    Pass ("canaries hashed: profile {0}, game {1}, documents {2}, appdata {3}" -f $beforeValidation.Count, $beforeGame.Count, $beforeDocuments.Count, $beforeAppData.Count)

    $smokeArgs = @(
        '-Setup', $Setup,
        '-LogDir', $LogDir,
        '-AllowHostInstall',
        '-IUnderstandThisInstallsOnThisMachine'
    )
    if ($UpgradeSetup) { $smokeArgs += @('-UpgradeSetup', $UpgradeSetup) }
    if ($UpgradeVersion) { $smokeArgs += @('-UpgradeVersion', $UpgradeVersion) }
    if ($Python) { $smokeArgs += @('-Python', $Python) }

    $powershell = (Get-Command powershell.exe -ErrorAction Stop).Source
    $quoted = $smokeArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
    $planned = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$smoke`" " + ($quoted -join ' ')

    if ($PlanOnly) {
        Step 'plan only: installer is not executed'
        Write-Host $planned
        [void]$transcript.Add($planned)
        Assert-SameTree -Label 'temporary profile canaries' -Before $beforeValidation -After (Get-TreeMap -Root $validationRoot)
        Assert-SameTree -Label 'temporary game canaries' -Before $beforeGame -After (Get-TreeMap -Root $gameRoot)
        Pass 'plan-only canary verification passed'
        $status = 0
        return
    }

    Step 'run existing smoke-test lifecycle'
    Write-Host $planned
    [void]$transcript.Add($planned)
    $smokeLog = Join-Path $LogDir 'smoke-test.log'
    $output = & $powershell -NoProfile -ExecutionPolicy Bypass -File $smoke @smokeArgs 2>&1
    $code = $LASTEXITCODE
    $output | ForEach-Object { Write-Host $_ }
    $output | Set-Content -LiteralPath $smokeLog -Encoding UTF8
    Assert-True ($code -eq 0) "smoke-test.ps1 exited $code; see $smokeLog"

    Step 'verify canaries survived install/upgrade/uninstall'
    Assert-SameTree -Label 'profile canaries' -Before $beforeValidation -After (Get-TreeMap -Root $validationRoot)
    Assert-SameTree -Label 'dummy game canaries' -Before $beforeGame -After (Get-TreeMap -Root $gameRoot)
    Assert-SameTree -Label 'Documents canary' -Before $beforeDocuments -After (Get-TreeMap -Root $documentRoot)
    Assert-SameTree -Label 'AppData canary' -Before $beforeAppData -After (Get-TreeMap -Root $appDataCanary)

    Step 'verify uninstall removed payload, shortcuts and per-user registration'
    $fixture = (Split-Path -Leaf $Setup) -like 'XeMFG-fixture-*'
    $appIdBare = if ($fixture) { '5E0B0E52-8D8A-4F0E-9C1A-7A6B0F0C2D11' } else { '7F2D9C4A-3B6E-4E21-9C5D-2A8B1F0D7E63' }
    $installDir = Join-Path $env:LOCALAPPDATA 'Programs\XeMFG'
    $startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\XeMFG\XeMFG.lnk'
    $desktopShortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'XeMFG.lnk'
    $hkcuKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{$appIdBare}_is1"
    $hklmKey = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{$appIdBare}_is1"
    $hklmWowKey = "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\{$appIdBare}_is1"

    Assert-True (-not (Test-Path -LiteralPath (Join-Path $installDir 'XeMFG.exe'))) "installed XeMFG.exe survived uninstall: $installDir"
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $installDir 'xemfg-cli.exe'))) 'installed xemfg-cli.exe survived uninstall'
    if (Test-Path -LiteralPath $installDir) {
        $leftovers = @(Get-ChildItem -LiteralPath $installDir -Recurse -File -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notlike 'unins*' })
        Assert-True ($leftovers.Count -eq 0) ("payload files survived uninstall: {0}" -f (($leftovers | ForEach-Object { $_.FullName }) -join ', '))
    }
    Assert-True (-not (Test-Path -LiteralPath $startMenu)) 'Start menu shortcut survived uninstall'
    Assert-True (-not (Test-Path -LiteralPath $desktopShortcut)) 'desktop shortcut exists although its task is unchecked by default'
    Assert-True (-not (Test-Path -LiteralPath $hkcuKey)) 'HKCU uninstall registration survived uninstall'
    Assert-True (-not (Test-Path -LiteralPath $hklmKey)) 'machine-wide uninstall registration exists (HKLM)'
    Assert-True (-not (Test-Path -LiteralPath $hklmWowKey)) 'machine-wide uninstall registration exists (HKLM WOW6432Node)'
    $remaining = @(Get-ChildItem -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue |
        Where-Object { (Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue).DisplayName -eq 'XeMFG Helper' })
    Assert-True ($remaining.Count -eq 0) 'an XeMFG Helper uninstall entry still exists in HKCU'
    Pass 'uninstall left no payload, shortcuts or registration behind'

    Step 'lifecycle validation passed'
    $status = 0
}
catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    [void]$transcript.Add($_.Exception.Message)
    $status = 1
}
finally {
    $summary = [pscustomobject]@{
        schema = 1
        runId = $runId
        completedAt = (Get-Date).ToUniversalTime().ToString('o')
        planOnly = [bool]$PlanOnly
        sandboxAccount = [bool]$isSandbox
        user = $env:USERNAME
        computer = $env:COMPUTERNAME
        candidateRoot = $CandidateRoot
        setup = $Setup
        upgradeSetup = $UpgradeSetup
        logDir = $LogDir
        status = if ($status -eq 0) { 'passed' } else { 'failed' }
        transcript = @($transcript)
    }
    try {
        $summary | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $LogDir 'summary.json') -Encoding UTF8
        $lines = @(
            '# XeMFG installer lifecycle validation',
            '',
            "- status: $($summary.status)",
            "- run: $runId",
            "- user: $($env:USERNAME) on $($env:COMPUTERNAME)",
            "- sandbox account: $isSandbox",
            "- plan only: $([bool]$PlanOnly)",
            "- setup: $Setup",
            "- upgrade: $UpgradeSetup",
            '',
            '## Transcript',
            ''
        ) + @($transcript | ForEach-Object { "- $_" })
        [IO.File]::WriteAllLines((Join-Path $LogDir 'summary.md'), $lines, (New-Object Text.UTF8Encoding($false)))
    }
    catch {
        Write-Warning "could not write lifecycle summary: $($_.Exception.Message)"
    }
    Remove-Tree -Root $validationRoot
    Remove-Tree -Root $gameRoot
    Remove-Tree -Root $documentRoot
    if (Test-Path -LiteralPath $appDataCanary) { Remove-Item -LiteralPath $appDataCanary -Force -ErrorAction SilentlyContinue }
    if ($PlanOnly) { Remove-Tree -Root $profileRoot }
}
exit $status
