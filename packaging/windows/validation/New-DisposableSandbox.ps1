#Requires -Version 5.1
<#
.SYNOPSIS
Generate a Windows Sandbox .wsb that runs disposable installer lifecycle
validation against an assembled XeMFG candidate.

.DESCRIPTION
This is an additive release-validation helper. It does not build, install,
enable Windows Sandbox, reboot, or write inside the candidate checkout.

The candidate is mapped read-only. A uniquely named workspace under the host
temporary directory is mapped read-write for logs and a guest-side copy of
Invoke-ValidationLifecycle.ps1. The sandbox logon command runs that lifecycle
script as WDAGUtilityAccount; the guest profile is disposable by design.
Networking, clipboard, printer, audio input and video input are disabled.

The installer must live inside the candidate checkout so the read-only mapping
can reach it. Use Test-WindowsValidationReadiness.ps1 first to confirm the
feature is enabled; this script never enables it.

.PARAMETER Setup
Built installer inside the candidate checkout.

.PARAMETER UpgradeSetup
Optional second installer with the same AppId (same product line) to exercise
an in-place upgrade. Fixture and production installers use different AppIds and
must not be mixed.

.PARAMETER CandidateRoot
Assembled candidate checkout. Defaults to the repository containing this script.

.PARAMETER Workspace
Optional host directory for the generated .wsb and logs. Defaults to a unique
directory under the host temporary directory. The directory is created.

.PARAMETER Launch
Start WindowsSandbox.exe after writing the file. Refuses when the executable or
the optional feature is unavailable; it never enables the feature.

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\validation\New-DisposableSandbox.ps1 `
  -Setup dist\release\windows\XeMFG-0.3.2-x64-Setup.exe
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Setup,
    [string]$UpgradeSetup,
    [string]$CandidateRoot,
    [string]$Workspace,
    [switch]$Launch
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $PSCommandPath
if (-not $CandidateRoot) {
    $CandidateRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $ScriptDir))
}
$CandidateRoot = (Resolve-Path -LiteralPath $CandidateRoot).Path
$rootPrefix = $CandidateRoot.TrimEnd('\') + '\'

function Fail { param([string]$Message) Write-Host "error: $Message" -ForegroundColor Red; exit 1 }

function Resolve-CandidateFile {
    param([string]$Path, [string]$Label)
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    if (-not $resolved.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        Fail "$Label must be inside the candidate checkout so the read-only mapping can reach it: $resolved"
    }
    return $resolved
}

$smoke = Join-Path $CandidateRoot 'packaging\windows\smoke-test.ps1'
if (-not (Test-Path -LiteralPath $smoke -PathType Leaf)) {
    Fail "candidate packaging\windows\smoke-test.ps1 is missing under $CandidateRoot"
}
$lifecycleSource = Join-Path $ScriptDir 'Invoke-ValidationLifecycle.ps1'
if (-not (Test-Path -LiteralPath $lifecycleSource -PathType Leaf)) {
    Fail "Invoke-ValidationLifecycle.ps1 is missing beside this script"
}

$Setup = Resolve-CandidateFile -Path $Setup -Label 'Setup'
if ($UpgradeSetup) {
    $UpgradeSetup = Resolve-CandidateFile -Path $UpgradeSetup -Label 'UpgradeSetup'
    $setupIsFixture = [IO.Path]::GetFileName($Setup) -like 'XeMFG-fixture-*'
    $upgradeIsFixture = [IO.Path]::GetFileName($UpgradeSetup) -like 'XeMFG-fixture-*'
    if ($setupIsFixture -xor $upgradeIsFixture) {
        Fail 'fixture and production installers use different AppIds and cannot upgrade each other'
    }
}

if (-not $Workspace) {
    $Workspace = Join-Path ([IO.Path]::GetTempPath()) ('xemfg-sandbox-' + [guid]::NewGuid().ToString('N'))
}
$Workspace = [IO.Path]::GetFullPath($Workspace)
if ($Workspace.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    Fail 'the validation workspace must be outside the read-only candidate checkout'
}
New-Item -ItemType Directory -Force -Path $Workspace | Out-Null
$guestDir = Join-Path $Workspace 'guest'
$logDir = Join-Path $Workspace 'logs'
New-Item -ItemType Directory -Force -Path $guestDir, $logDir | Out-Null
$lifecycleGuest = Join-Path $guestDir 'Invoke-ValidationLifecycle.ps1'
Copy-Item -LiteralPath $lifecycleSource -Destination $lifecycleGuest -Force

$desktop = 'C:\Users\WDAGUtilityAccount\Desktop'
$candidateGuest = Join-Path $desktop 'candidate'
$workspaceGuest = Join-Path $desktop 'validation'
$setupGuest = Join-Path $candidateGuest $Setup.Substring($rootPrefix.Length)
$lifecycleGuestPath = Join-Path (Join-Path $workspaceGuest 'guest') 'Invoke-ValidationLifecycle.ps1'
$logGuest = Join-Path (Join-Path $workspaceGuest 'logs') 'lifecycle'

function Escape-Xml { param([string]$Value) return [Security.SecurityElement]::Escape($Value) }

$upgradeArg = ''
if ($UpgradeSetup) {
    $upgradeGuest = Join-Path $candidateGuest $UpgradeSetup.Substring($rootPrefix.Length)
    $upgradeArg = ' -UpgradeSetup "' + $upgradeGuest + '"'
}

$command = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + $lifecycleGuestPath + '"' +
    ' -CandidateRoot "' + $candidateGuest + '"' +
    ' -Setup "' + $setupGuest + '"' + $upgradeArg +
    ' -LogDir "' + $logGuest + '"' +
    ' -AllowHostInstall -IUnderstandThisInstallsOnThisMachine'

$wsb = @"
<Configuration>
  <Networking>Disable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <PrinterRedirection>Disable</PrinterRedirection>
  <AudioInput>Disable</AudioInput>
  <VideoInput>Disable</VideoInput>
  <ProtectedClient>Enable</ProtectedClient>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>$(Escape-Xml $CandidateRoot)</HostFolder>
      <SandboxFolder>$(Escape-Xml $candidateGuest)</SandboxFolder>
      <ReadOnly>true</ReadOnly>
    </MappedFolder>
    <MappedFolder>
      <HostFolder>$(Escape-Xml $Workspace)</HostFolder>
      <SandboxFolder>$(Escape-Xml $workspaceGuest)</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>$(Escape-Xml $command)</Command>
  </LogonCommand>
  <MemoryInMB>4096</MemoryInMB>
</Configuration>
"@

$target = Join-Path $Workspace 'XeMFG-validation.wsb'
[IO.File]::WriteAllText($target, $wsb, (New-Object Text.UTF8Encoding($false)))
Write-Host "wrote $target"
Write-Host "candidate: $CandidateRoot"
Write-Host "installer: $Setup"
if ($UpgradeSetup) { Write-Host "upgrade:   $UpgradeSetup" }
Write-Host "logs:      $logDir"
Write-Host 'The candidate mapping is read-only; the guest profile and workspace are disposable.'
Write-Host "Remove the workspace after collecting logs: $Workspace"

if (-not $Launch) {
    Write-Host 'Open the .wsb file to start Windows Sandbox, or rerun with -Launch.'
    exit 0
}

$sandbox = Get-Command WindowsSandbox.exe -ErrorAction SilentlyContinue
if (-not $sandbox) {
    $fallback = Join-Path $env:SystemRoot 'System32\WindowsSandbox.exe'
    if (Test-Path -LiteralPath $fallback -PathType Leaf) { $sandbox = Get-Item -LiteralPath $fallback }
}
if (-not $sandbox) {
    Fail 'Windows Sandbox is not installed. Enable it manually in Windows Features or Settings and reboot; this script does not enable it.'
}
$sandboxPath = if ($sandbox.PSObject.Properties.Name -contains 'Source' -and $sandbox.Source) { $sandbox.Source } else { $sandbox.FullName }
$feature = Get-CimInstance Win32_OptionalFeature -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -eq 'Containers-DisposableClientVM' } | Select-Object -First 1
if ($feature -and [int]$feature.InstallState -ne 1) {
    Fail 'Windows Sandbox is present but disabled. Enable it manually and reboot; this script does not enable it.'
}
Start-Process -FilePath $sandboxPath -ArgumentList @($target)
exit 0
