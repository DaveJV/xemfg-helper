#Requires -Version 5.1
<#
.SYNOPSIS
Generate a Windows Sandbox .wsb file that smoke-tests a built installer.

.DESCRIPTION
The repository is mapped read-only into the sandbox, and dist\windows is mapped
read-write for logs. The sandbox logon command runs smoke-test.ps1 with
-AllowHostInstall inside the disposable guest, never on the host.

The .wsb is written below dist\windows and is therefore not tracked. It contains
the absolute host path at generation time only; no such path lives in the
repository.

Windows Sandbox must be enabled (Windows 11 Pro/Enterprise or Windows 10 Pro).
The script only writes the file unless -Launch is passed.
#>
[CmdletBinding()]
param(
    [string]$Setup,
    [string]$LogDir,
    [switch]$Launch
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $PSCommandPath
$RepoRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $ScriptDir))
$OutRoot = Join-Path (Join-Path $RepoRoot 'dist') 'windows'
$SandboxDesktop = 'C:\Users\WDAGUtilityAccount\Desktop'

function Fail { param([string]$Message) Write-Host "error: $Message" -ForegroundColor Red; exit 1 }

if (-not $Setup) {
    $candidates = @(
        (Join-Path $OutRoot '..\release\windows'),
        (Join-Path $OutRoot '..\fixture\windows')
    ) | ForEach-Object { [IO.Path]::GetFullPath($_) } | Where-Object { Test-Path -LiteralPath $_ }
    $found = @()
    foreach ($candidate in $candidates) {
        $found += Get-ChildItem -LiteralPath $candidate -Filter 'XeMFG-*-x64-Setup.exe' -File -ErrorAction SilentlyContinue
    }
    if (-not $found) { Fail 'no built installer found under dist\release\windows or dist\fixture\windows; pass -Setup' }
    $Setup = ($found | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
}
$Setup = (Resolve-Path -LiteralPath $Setup).Path
$rootPrefix = $RepoRoot.TrimEnd('\') + '\'
if (-not $Setup.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    Fail 'the installer must be inside the repository for the sandbox mapping'
}
$relative = $Setup.Substring($rootPrefix.Length)

$sandboxSetup = Join-Path (Join-Path $SandboxDesktop 'repo') $relative
$sandboxScript = Join-Path (Join-Path $SandboxDesktop 'repo') 'packaging\windows\smoke-test.ps1'
if (-not $LogDir) { $LogDir = Join-Path (Join-Path $SandboxDesktop 'out') 'smoke-logs' }

function Escape-Xml { param([string]$Value) return [Security.SecurityElement]::Escape($Value) }

$wsb = @"
<Configuration>
  <Networking>Disable</Networking>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>$(Escape-Xml $RepoRoot)</HostFolder>
      <SandboxFolder>$(Escape-Xml (Join-Path $SandboxDesktop 'repo'))</SandboxFolder>
      <ReadOnly>true</ReadOnly>
    </MappedFolder>
    <MappedFolder>
      <HostFolder>$(Escape-Xml $OutRoot)</HostFolder>
      <SandboxFolder>$(Escape-Xml (Join-Path $SandboxDesktop 'out'))</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(Escape-Xml $sandboxScript)" -Setup "$(Escape-Xml $sandboxSetup)" -LogDir "$(Escape-Xml $LogDir)" -AllowHostInstall -IUnderstandThisInstallsOnThisMachine</Command>
  </LogonCommand>
  <MemoryInMB>4096</MemoryInMB>
</Configuration>
"@

New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null
$target = Join-Path $OutRoot 'XeMFG-smoke.wsb'
[IO.File]::WriteAllText($target, $wsb, (New-Object Text.UTF8Encoding($false)))
Write-Host "wrote $target"
Write-Host "installer: $Setup"

if ($Launch) {
    $sandbox = Get-Command WindowsSandbox.exe -ErrorAction SilentlyContinue
    if (-not $sandbox) { Fail 'Windows Sandbox is not available on this machine' }
    Start-Process -FilePath $sandbox.Source -ArgumentList @($target)
}
else {
    Write-Host 'Open the file to start Windows Sandbox, or rerun with -Launch.'
}
