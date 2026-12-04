#Requires -Version 5.1
<#
.SYNOPSIS
Verify a built XeMFG installer, and optionally run install/upgrade/uninstall
assertions in a disposable Windows Sandbox or VM.

.DESCRIPTION
Default mode is artifact-only: it checks the adjacent SHA256SUMS, the installer
PE metadata, and (when -AppDir is given) the payload. It never installs.

Install mode requires -AllowHostInstall. It is meant for Windows Sandbox or a
disposable VM: it installs into the current user's %LOCALAPPDATA%, seeds user
data and a fake managed game, upgrades, uninstalls, and checks that both
survived. On a normal desktop it additionally requires
-IUnderstandThisInstallsOnThisMachine.

Not run by build.ps1 unless -RunSmokeTest is passed, and even then only in
artifact mode.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Setup,
    [string]$UpgradeSetup,
    [string]$UpgradeVersion,
    [string]$AppDir,
    [string]$Python,
    [string]$Version,
    [string]$LogDir,
    [switch]$AllowHostInstall,
    [switch]$IUnderstandThisInstallsOnThisMachine,
    [switch]$KeepInstalled
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $PSCommandPath
$RepoRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)

function Fail { param([string]$Message) Write-Host "FAIL: $Message" -ForegroundColor Red; exit 1 }
function Step { param([string]$Message) Write-Host "==> $Message" }
function Assert-True { param([bool]$Condition, [string]$Message) if (-not $Condition) { Fail $Message } }

function Resolve-SmokePython {
    if ($Python) { return $Python }
    if ($env:XEMFG_BUILD_PYTHON) { return $env:XEMFG_BUILD_PYTHON }
    $localConfig = Join-Path $ScriptDir 'local.build.psd1'
    if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
        $settings = Import-PowerShellDataFile -LiteralPath $localConfig
        if ($settings.ContainsKey('Python')) { return [string]$settings.Python }
    }
    $venv = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv -PathType Leaf) { return $venv }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    return $null
}

function Get-NumericVersion {
    param([string]$Value)
    $numbers = @()
    foreach ($part in (($Value -replace '-', '.').Split('.'))) {
        $match = [regex]::Match($part, '^\d+')
        if (-not $match.Success) { break }
        $numbers += [int]$match.Value
        if ($numbers.Count -eq 4) { break }
    }
    while ($numbers.Count -lt 4) { $numbers += 0 }
    return ($numbers[0..3] -join '.')
}

$Setup = (Resolve-Path -LiteralPath $Setup).Path
$setupName = Split-Path -Leaf $Setup
if (-not $Version) {
    $match = [regex]::Match($setupName, '^XeMFG-(?:fixture-)?([0-9A-Za-z.+-]+)-x64-Setup\.exe$')
    if (-not $match.Success) { Fail "cannot infer the version from $setupName; pass -Version" }
    $Version = $match.Groups[1].Value
}
$fixture = $setupName -like 'XeMFG-fixture-*'

Step "artifact checks for $setupName ($Version)"
$sumsPath = Join-Path (Split-Path -Parent $Setup) 'SHA256SUMS'
Assert-True (Test-Path -LiteralPath $sumsPath -PathType Leaf) 'SHA256SUMS is missing next to Setup.exe'
$sums = @(Get-Content -LiteralPath $sumsPath | Where-Object { $_.Trim() })
Assert-True ($sums.Count -eq 1) 'SHA256SUMS must contain exactly one entry'
$parts = $sums[0].Trim() -split '\s+', 2
Assert-True ($parts.Count -eq 2) 'SHA256SUMS entry is malformed'
Assert-True ($parts[1] -eq $setupName) "SHA256SUMS names $($parts[1]), expected $setupName"
$actual = (Get-FileHash -LiteralPath $Setup -Algorithm SHA256).Hash.ToLowerInvariant()
Assert-True ($actual -eq $parts[0].ToLowerInvariant()) 'installer SHA-256 does not match SHA256SUMS'
if ($fixture) {
    Assert-True (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $Setup) 'FIXTURE-NOT-RELEASE.txt')) 'fixture installer lacks the NOT-RELEASE marker'
}

$smokePython = Resolve-SmokePython
if ($smokePython -and (Test-Path -LiteralPath (Join-Path $ScriptDir 'verify-payload.py'))) {
    $verifyArgs = @(
        (Join-Path $ScriptDir 'verify-payload.py'),
        '--setup', $Setup,
        '--version', $Version,
        '--numeric-version', (Get-NumericVersion $Version),
        '--mode', $(if ($fixture) { 'fixture' } else { 'production' })
    )
    if ($AppDir) { $verifyArgs += @('--app-dir', (Resolve-Path -LiteralPath $AppDir).Path) }
    & $smokePython @verifyArgs
    if ($LASTEXITCODE -ne 0) { Fail 'verify-payload.py rejected the artifact' }
    if ($AppDir) {
        $gui = Join-Path (Resolve-Path -LiteralPath $AppDir).Path 'XeMFG.exe'
        $process = Start-Process -FilePath $gui -ArgumentList @('--self-test') -WindowStyle Hidden -Wait -PassThru
        $selfTest = $process.ExitCode
        Assert-True ($selfTest -eq 0) "XeMFG.exe --self-test exited $selfTest"
    }
}
else {
    Write-Host 'note: skipped payload verification (no Python or verify-payload.py found)'
}

if (-not $AllowHostInstall) {
    Step 'artifact checks passed'
    Write-Host 'Install/upgrade/uninstall assertions were not run.'
    Write-Host 'Use Windows Sandbox:'
    Write-Host "  powershell -File packaging\windows\sandbox\New-SmokeSandbox.ps1"
    Write-Host 'or rerun with -AllowHostInstall -IUnderstandThisInstallsOnThisMachine on a disposable VM.'
    exit 0
}

# ------------------------------------------------ install mode (sandbox/VM)
Assert-True ($IUnderstandThisInstallsOnThisMachine -or $env:USERNAME -eq 'WDAGUtilityAccount') `
    'refusing to install on this machine; run in Windows Sandbox or pass -IUnderstandThisInstallsOnThisMachine'
if (-not $fixture -and -not (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $Setup) 'UNSIGNED-BUILD.txt'))) {
    Write-Warning 'This installer is not code-signed unless you signed it separately; SmartScreen may warn.'
}

$appIdBare = if ($fixture) { '5E0B0E52-8D8A-4F0E-9C1A-7A6B0F0C2D11' } else { '7F2D9C4A-3B6E-4E21-9C5D-2A8B1F0D7E63' }
$installDir = Join-Path $env:LOCALAPPDATA 'Programs\XeMFG'
$uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{$appIdBare}_is1"
$startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\XeMFG\XeMFG.lnk'
$desktopShortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'XeMFG.lnk'
$dataDir = Join-Path $env:LOCALAPPDATA 'xemfg'
$fakeGame = Join-Path $env:TEMP ('xemfg-smoke-game-' + [guid]::NewGuid().ToString('N'))
$seedConfig = Join-Path $dataDir 'config\sentinel.txt'
$seedState = Join-Path $fakeGame '.xemfg\state.json'
$logDir = if ($LogDir) { $LogDir } else { Join-Path $env:TEMP ('xemfg-smoke-' + [guid]::NewGuid().ToString('N')) }
New-Item -ItemType Directory -Force -Path $logDir, (Split-Path -Parent $seedConfig), (Split-Path -Parent $seedState) | Out-Null
[IO.File]::WriteAllText($seedConfig, "keep-me-config`n")
[IO.File]::WriteAllText($seedState, "{`"sentinel`": true}`n")
$configHash = (Get-FileHash -LiteralPath $seedConfig).Hash
$stateHash = (Get-FileHash -LiteralPath $seedState).Hash

function Invoke-Setup {
    param([string]$Path, [string]$LogName)
    $log = Join-Path $logDir $LogName
    $process = Start-Process -FilePath $Path -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/CURRENTUSER', '/NORESTART', "/LOG=$log"
    ) -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { Fail "setup exited $($process.ExitCode); see $log" }
    Assert-True (Test-Path -LiteralPath $log) 'setup did not write a log'
    $text = Get-Content -LiteralPath $log -Raw
    Assert-True ($text -match 'Setup version|SetupVersion') 'setup log lacks setup information'
    Assert-True ($text -notmatch '/ALLUSERS') 'setup log shows a machine-wide install'
    return $log
}

function Assert-Installed {
    foreach ($name in @('XeMFG.exe', 'xemfg-cli.exe', '_internal\xemfg\data\manifest.toml', 'licenses\THIRD_PARTY_NOTICES.txt')) {
        Assert-True (Test-Path -LiteralPath (Join-Path $installDir $name)) "installed payload is missing $name"
    }
    Assert-True (Test-Path -LiteralPath $startMenu) 'Start menu shortcut is missing'
    Assert-True (-not (Test-Path -LiteralPath $desktopShortcut)) 'desktop shortcut exists although the task is unchecked by default'
    Assert-True (Test-Path -LiteralPath $uninstallKey) 'per-user uninstall registration is missing'
    $entry = Get-ItemProperty -LiteralPath $uninstallKey
    Assert-True ($entry.DisplayName -eq 'XeMFG Helper') 'uninstall DisplayName is wrong'
    Assert-True ($entry.DisplayVersion -eq $Version) 'uninstall DisplayVersion is wrong'
    Assert-True ($entry.Publisher -eq 'DaveJV') 'uninstall Publisher is wrong'
    Assert-True ($entry.DisplayIcon -like "$installDir\XeMFG.exe*") 'uninstall DisplayIcon is wrong'
    Assert-True (-not $entry.PSPath.Contains('HKEY_LOCAL_MACHINE')) 'uninstall key is not per-user'
}

try {
    Step 'install'
    Invoke-Setup -Path $Setup -LogName 'install.log' | Out-Null
    Assert-Installed

    Step 'seed data survives'
    Assert-True ((Get-FileHash -LiteralPath $seedConfig).Hash -eq $configHash) 'config sentinel changed during install'
    Assert-True ((Get-FileHash -LiteralPath $seedState).Hash -eq $stateHash) 'game state sentinel changed during install'

    if ($UpgradeSetup) {
        Step 'upgrade'
        $stale = Join-Path $installDir '_internal\stale-module.txt'
        [IO.File]::WriteAllText($stale, "stale`n")
        $UpgradeSetup = (Resolve-Path -LiteralPath $UpgradeSetup).Path
        if (-not $UpgradeVersion) {
            $upgradeName = Split-Path -Leaf $UpgradeSetup
            $match = [regex]::Match($upgradeName, '^XeMFG-(?:fixture-)?([0-9A-Za-z.+-]+)-x64-Setup\.exe$')
            if (-not $match.Success) { Fail "cannot infer the upgrade version from $upgradeName; pass -UpgradeVersion" }
            $UpgradeVersion = $match.Groups[1].Value
        }
        Invoke-Setup -Path $UpgradeSetup -LogName 'upgrade.log' | Out-Null
        Assert-True (-not (Test-Path -LiteralPath $stale)) 'stale file survived the upgrade'
        Assert-Installed
        $entry = Get-ItemProperty -LiteralPath $uninstallKey
        Assert-True ($entry.DisplayVersion -eq $UpgradeVersion) "upgrade left DisplayVersion $($entry.DisplayVersion), expected $UpgradeVersion"
        Assert-True ((Get-FileHash -LiteralPath $seedConfig).Hash -eq $configHash) 'config sentinel changed during upgrade'
        Assert-True ((Get-FileHash -LiteralPath $seedState).Hash -eq $stateHash) 'game state sentinel changed during upgrade'
    }

    Step 'uninstall'
    $uninstaller = Join-Path $installDir 'unins000.exe'
    Assert-True (Test-Path -LiteralPath $uninstaller) 'uninstaller is missing'
    $process = Start-Process -FilePath $uninstaller -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$(Join-Path $logDir 'uninstall.log')"
    ) -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { Fail "uninstaller exited $($process.ExitCode)" }
    Start-Sleep -Seconds 3
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $installDir 'XeMFG.exe'))) 'application files survived uninstall'
    Assert-True (-not (Test-Path -LiteralPath $startMenu)) 'Start menu shortcut survived uninstall'
    Assert-True (-not (Test-Path -LiteralPath $uninstallKey)) 'uninstall registration survived uninstall'
    Assert-True ((Get-FileHash -LiteralPath $seedConfig).Hash -eq $configHash) 'user config was deleted by uninstall'
    Assert-True ((Get-FileHash -LiteralPath $seedState).Hash -eq $stateHash) 'game state was deleted by uninstall'

    Step 'smoke test passed'
    Write-Host "logs: $logDir"
}
finally {
    if (-not $KeepInstalled -and (Test-Path -LiteralPath $uninstallKey)) {
        $uninstaller = Join-Path $installDir 'unins000.exe'
        if (Test-Path -LiteralPath $uninstaller) {
            Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -Wait
        }
    }
    Remove-Item -LiteralPath $fakeGame -Recurse -Force -ErrorAction SilentlyContinue
}
