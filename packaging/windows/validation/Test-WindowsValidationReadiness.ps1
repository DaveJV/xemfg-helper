#Requires -Version 5.1
<#
.SYNOPSIS
Report, read-only, whether this Windows host can run XeMFG release validation.

.DESCRIPTION
The probe never enables an optional feature, installs WSL or Windows Sandbox,
starts a VM, reboots, or changes a machine setting. It only reads:

* the Windows edition, build, architecture and elevation state;
* optional-feature install states through CIM (and DISM when it is permitted);
* virtualization firmware/hypervisor evidence;
* Windows Sandbox and WSL availability;
* the candidate artifact and build toolchain paths.

InstallState values reported by Win32_OptionalFeature are:
  1 = Enabled, 2 = Disabled, 3 = Absent, 4 = Unknown.

DISM and the online optional-feature cmdlet require an elevated shell. A non-admin
run records "elevation required" instead of failing or attempting elevation.

By default the command always exits 0 after reporting. Pass -RequireArtifacts
and/or -RequireSandbox to make those capabilities fatal for automation.

.PARAMETER CandidateRoot
Assembled candidate checkout that contains packaging\windows and dist. Defaults
to the repository containing this script.

.PARAMETER Setup
Installer to inspect. Defaults to the newest XeMFG-*-x64-Setup.exe under
dist\release\windows, then dist\fixture\windows.

.PARAMETER UpgradeSetup
Optional second installer of the same AppId, used to plan upgrade validation.

.PARAMETER AppDir
Optional unpacked payload directory (XeMFG.exe, xemfg-cli.exe, _internal).

.PARAMETER Python
Interpreter used for payload verification. Resolved like smoke-test.ps1.

.PARAMETER Json
Emit one JSON object to stdout instead of the human summary. No file is written.

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\validation\Test-WindowsValidationReadiness.ps1

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\validation\Test-WindowsValidationReadiness.ps1 -Json -RequireArtifacts
#>
[CmdletBinding()]
param(
    [string]$CandidateRoot,
    [string]$Setup,
    [string]$UpgradeSetup,
    [string]$AppDir,
    [string]$Python,
    [switch]$Json,
    [switch]$RequireArtifacts,
    [switch]$RequireSandbox
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'
$ScriptDir = Split-Path -Parent $PSCommandPath
if (-not $CandidateRoot) {
    $CandidateRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $ScriptDir))
}
$CandidateRoot = [IO.Path]::GetFullPath($CandidateRoot)

$results = New-Object System.Collections.ArrayList
$warnings = New-Object System.Collections.ArrayList
$problems = New-Object System.Collections.ArrayList

function Add-Result {
    param(
        [ValidateSet('ok', 'warn', 'info', 'fail')]
        [string]$Level,
        [string]$Name,
        [string]$Value
    )
    $entry = [pscustomobject]@{ level = $Level; name = $Name; value = [string]$Value }
    [void]$results.Add($entry)
    if ($Level -eq 'warn') { [void]$warnings.Add("$Name`: $Value") }
    if ($Level -eq 'fail') { [void]$problems.Add("$Name`: $Value") }
    if (-not $Json) {
        $prefix = switch ($Level) { 'ok' { '[ok]  ' } 'warn' { '[warn]' } 'info' { '[info]' } 'fail' { '[fail]' } }
        Write-Host ("{0} {1}: {2}" -f $prefix, $Name, $Value)
    }
}

function Invoke-NativeCapture {
    param([string]$FilePath, [string[]]$ArgumentList)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $text = (& $FilePath @ArgumentList 2>&1 | Out-String)
        $code = $LASTEXITCODE
    }
    catch {
        $text = [string]$_.Exception.Message
        $code = -1
    }
    finally {
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{ Output = $text; ExitCode = $code }
}

function Get-FeatureStateName {
    param([int]$InstallState)
    switch ($InstallState) {
        1 { return 'Enabled' }
        2 { return 'Disabled' }
        3 { return 'Absent' }
        4 { return 'Unknown' }
        default { return "InstallState=$InstallState" }
    }
}

function Resolve-CandidatePython {
    param([string]$Explicit)
    if ($Explicit) { return $Explicit }
    if ($env:XEMFG_BUILD_PYTHON) { return $env:XEMFG_BUILD_PYTHON }
    $localConfig = Join-Path $CandidateRoot 'packaging\windows\local.build.psd1'
    if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
        try {
            $settings = Import-PowerShellDataFile -LiteralPath $localConfig
            if ($settings.ContainsKey('Python')) { return [string]$settings.Python }
        }
        catch { }
    }
    $venv = Join-Path $CandidateRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv -PathType Leaf) { return $venv }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    return $null
}

function Resolve-CandidateIscc {
    $localConfig = Join-Path $CandidateRoot 'packaging\windows\local.build.psd1'
    if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
        try {
            $settings = Import-PowerShellDataFile -LiteralPath $localConfig
            if ($settings.ContainsKey('Iscc')) { return [string]$settings.Iscc }
        }
        catch { }
    }
    $command = Get-Command ISCC -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $candidate }
    }
    return $null
}

# --------------------------------------------------------------- operating system
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
if ($os) {
    Add-Result info 'Windows' ("{0} {1} build {2}" -f $os.Caption, $os.Version, $os.BuildNumber)
}
$edition = $null
try {
    $edition = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -Name EditionID -ErrorAction Stop).EditionID
}
catch { }
if ($edition) { Add-Result info 'EditionID' $edition }
Add-Result info 'Architecture' ("OS x64={0}; process x64={1}" -f [Environment]::Is64BitOperatingSystem, [Environment]::Is64BitProcess)
$build = 0
if ($os) { $build = [int]$os.BuildNumber }
if ($build -ge 17763) {
    Add-Result ok 'Minimum build' "build $build meets the installer's 10.0.17763 floor"
}
else {
    Add-Result fail 'Minimum build' "build $build is below the installer's 10.0.17763 floor"
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$elevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Add-Result info 'Elevation' ("administrator={0}; user={1}" -f $elevated, $identity.Name)
if (-not $elevated) {
    Add-Result info 'DISM detail' 'online feature detail needs an elevated shell; CIM states below are read without elevation'
}

# --------------------------------------------------------------- optional features
$featureNames = @(
    'Containers-DisposableClientVM',
    'Microsoft-Windows-Subsystem-Linux',
    'VirtualMachinePlatform',
    'HypervisorPlatform',
    'Microsoft-Hyper-V-All'
)
$featureStates = @{}
$cimFeatures = Get-CimInstance Win32_OptionalFeature -ErrorAction SilentlyContinue
if ($cimFeatures) {
    foreach ($name in $featureNames) {
        $feature = $cimFeatures | Where-Object { $_.Name -eq $name } | Select-Object -First 1
        if ($feature) {
            $stateName = Get-FeatureStateName -InstallState ([int]$feature.InstallState)
            $featureStates[$name] = $stateName
            Add-Result info ("Feature {0}" -f $name) ("{0} (InstallState={1})" -f $stateName, $feature.InstallState)
        }
        else {
            $featureStates[$name] = 'NotPresent'
            Add-Result info ("Feature {0}" -f $name) 'not present in Win32_OptionalFeature'
        }
    }
}
else {
    Add-Result warn 'Optional features' 'Win32_OptionalFeature returned no data'
}

if ($elevated) {
    $dism = Invoke-NativeCapture -FilePath (Join-Path $env:SystemRoot 'System32\Dism.exe') -ArgumentList @(
        '/Online', '/Get-FeatureInfo', '/FeatureName:Containers-DisposableClientVM'
    )
    if ($dism.ExitCode -eq 0) {
        $stateLine = ($dism.Output -split "`r?`n" | Where-Object { $_ -match '^\s*State\s*:' } | Select-Object -First 1)
        if ($stateLine) { Add-Result info 'DISM Windows Sandbox' $stateLine.Trim() }
    }
    else {
        Add-Result warn 'DISM Windows Sandbox' ("exit {0}: {1}" -f $dism.ExitCode, ($dism.Output.Trim() -split "`r?`n" | Select-Object -First 1))
    }
}
else {
    $dism = Invoke-NativeCapture -FilePath (Join-Path $env:SystemRoot 'System32\Dism.exe') -ArgumentList @(
        '/Online', '/Get-FeatureInfo', '/FeatureName:Containers-DisposableClientVM'
    )
    if ($dism.ExitCode -eq 740) {
        Add-Result info 'DISM Windows Sandbox' 'exit 740: elevation required; no change attempted'
    }
    elseif ($dism.ExitCode -eq 0) {
        Add-Result info 'DISM Windows Sandbox' 'permitted without elevation'
    }
    else {
        Add-Result info 'DISM Windows Sandbox' ("exit {0}: {1}" -f $dism.ExitCode, ($dism.Output.Trim() -split "`r?`n" | Select-Object -First 1))
    }
}

# --------------------------------------------------------------- virtualization evidence
$computer = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
if ($computer) {
    Add-Result info 'Hypervisor present' ([string]$computer.HypervisorPresent)
}
$processor = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
if ($processor) {
    Add-Result info 'Virtualization firmware' ([string]$processor.VirtualizationFirmwareEnabled)
}
$systeminfo = Invoke-NativeCapture -FilePath (Join-Path $env:SystemRoot 'System32\systeminfo.exe') -ArgumentList @()
$hypervLine = ($systeminfo.Output -split "`r?`n" | Where-Object { $_ -match 'Hyper-V Requirements|hypervisor' } | Select-Object -First 1)
if ($hypervLine) { Add-Result info 'Hyper-V requirements' $hypervLine.Trim() }

# --------------------------------------------------------------- Windows Sandbox
$sandboxExe = $null
$sandboxCommand = Get-Command WindowsSandbox.exe -ErrorAction SilentlyContinue
if ($sandboxCommand) { $sandboxExe = $sandboxCommand.Source }
elseif (Test-Path -LiteralPath (Join-Path $env:SystemRoot 'System32\WindowsSandbox.exe') -PathType Leaf) {
    $sandboxExe = Join-Path $env:SystemRoot 'System32\WindowsSandbox.exe'
}
$sandboxState = if ($featureStates.ContainsKey('Containers-DisposableClientVM')) { $featureStates['Containers-DisposableClientVM'] } else { 'Unknown' }
if ($sandboxExe) { Add-Result ok 'Windows Sandbox executable' $sandboxExe }
else { Add-Result warn 'Windows Sandbox executable' 'not found' }
Add-Result info 'Windows Sandbox feature' $sandboxState
$sandboxReady = ($sandboxState -eq 'Enabled') -and [bool]$sandboxExe
if ($sandboxReady) { Add-Result ok 'Windows Sandbox readiness' 'available; sandbox validation may be launched' }
else { Add-Result warn 'Windows Sandbox readiness' 'unavailable; enable Windows Sandbox manually and reboot before installer lifecycle validation' }

# --------------------------------------------------------------- WSL
$wslCommand = Get-Command wsl.exe -ErrorAction SilentlyContinue
if ($wslCommand) {
    $wslStatus = Invoke-NativeCapture -FilePath $wslCommand.Source -ArgumentList @('--status')
    $wslText = (($wslStatus.Output -replace "`0", '') -replace '(?ms)^\s*At .*$', '') -replace '(?m).*ValidationReadiness\.ps1.*$', ''
    $wslText = (($wslText -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -First 3) -join ' | '
    Add-Result info 'WSL' ("exit {0}: {1}" -f $wslStatus.ExitCode, $wslText)
}
else {
    Add-Result warn 'WSL' 'wsl.exe not found'
}
$wslState = if ($featureStates.ContainsKey('Microsoft-Windows-Subsystem-Linux')) { $featureStates['Microsoft-Windows-Subsystem-Linux'] } else { 'Unknown' }
Add-Result info 'WSL feature' $wslState

# --------------------------------------------------------------- toolchain and artifacts
$resolvedPython = Resolve-CandidatePython -Explicit $Python
if ($resolvedPython -and (Test-Path -LiteralPath $resolvedPython -PathType Leaf)) {
    $pythonVersion = Invoke-NativeCapture -FilePath $resolvedPython -ArgumentList @('-c', 'import sys; print(sys.version.split()[0])')
    if ($pythonVersion.ExitCode -eq 0) { Add-Result ok 'Python' ("{0} ({1})" -f $resolvedPython, $pythonVersion.Output.Trim()) }
    else { Add-Result warn 'Python' ("{0} did not run: {1}" -f $resolvedPython, $pythonVersion.Output.Trim()) }
    $pefile = Invoke-NativeCapture -FilePath $resolvedPython -ArgumentList @('-c', 'import pefile; print(pefile.__version__)')
    if ($pefile.ExitCode -eq 0) { Add-Result ok 'pefile' $pefile.Output.Trim() }
    else { Add-Result warn 'pefile' ('not importable by the candidate interpreter') }
}
else {
    Add-Result warn 'Python' 'no candidate interpreter found; payload verification and self-test will be skipped'
}

$iscc = Resolve-CandidateIscc
if ($iscc -and (Test-Path -LiteralPath $iscc -PathType Leaf)) { Add-Result ok 'Inno Setup compiler' $iscc }
else { Add-Result warn 'Inno Setup compiler' 'ISCC.exe not found (not needed for artifact-only validation)' }

$sevenZip = Get-Command 7z.exe -ErrorAction SilentlyContinue
if (-not $sevenZip) {
    $candidate7z = Join-Path $env:ProgramFiles '7-Zip\7z.exe'
    if (Test-Path -LiteralPath $candidate7z -PathType Leaf) { $sevenZip = Get-Item -LiteralPath $candidate7z }
}
if ($sevenZip) {
    $sevenZipPath = if ($sevenZip.PSObject.Properties.Name -contains 'Source' -and $sevenZip.Source) { $sevenZip.Source } else { $sevenZip.FullName }
    Add-Result ok '7-Zip' $sevenZipPath
}
else { Add-Result warn '7-Zip' '7z.exe not found; some payload checks may skip' }

$smoke = Join-Path $CandidateRoot 'packaging\windows\smoke-test.ps1'
$verify = Join-Path $CandidateRoot 'packaging\windows\verify-payload.py'
$build = Join-Path $CandidateRoot 'packaging\windows\build.ps1'
foreach ($artifact in @($smoke, $verify, $build)) {
    if (Test-Path -LiteralPath $artifact -PathType Leaf) { Add-Result ok 'Candidate file' $artifact }
    else { Add-Result warn 'Candidate file' ("missing: {0}" -f $artifact) }
}

if (-not $Setup) {
    $searchRoots = @(
        (Join-Path $CandidateRoot 'dist\release\windows'),
        (Join-Path $CandidateRoot 'dist\fixture\windows')
    )
    $found = @()
    foreach ($root in $searchRoots) {
        if (Test-Path -LiteralPath $root -PathType Container) {
            $found += Get-ChildItem -LiteralPath $root -Filter 'XeMFG-*-x64-Setup.exe' -File -ErrorAction SilentlyContinue
        }
    }
    if ($found.Count -gt 0) {
        $Setup = ($found | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
    }
}
if ($Setup -and (Test-Path -LiteralPath $Setup -PathType Leaf)) {
    $setupItem = Get-Item -LiteralPath $Setup
    $sha = (Get-FileHash -LiteralPath $Setup -Algorithm SHA256).Hash.ToLowerInvariant()
    Add-Result ok 'Installer' ("{0} ({1} bytes, sha256 {2})" -f $setupItem.FullName, $setupItem.Length, $sha)
    $sums = Join-Path $setupItem.DirectoryName 'SHA256SUMS'
    if (Test-Path -LiteralPath $sums -PathType Leaf) { Add-Result ok 'SHA256SUMS' $sums }
    else { Add-Result warn 'SHA256SUMS' ("missing beside {0}" -f $setupItem.Name) }
}
else {
    Add-Result warn 'Installer' 'no XeMFG-*-x64-Setup.exe found; build one or pass -Setup'
}
if ($UpgradeSetup) {
    if (Test-Path -LiteralPath $UpgradeSetup -PathType Leaf) { Add-Result ok 'Upgrade installer' (Resolve-Path -LiteralPath $UpgradeSetup).Path }
    else { Add-Result warn 'Upgrade installer' ("missing: {0}" -f $UpgradeSetup) }
}
if ($AppDir) {
    if (Test-Path -LiteralPath $AppDir -PathType Container) { Add-Result ok 'Payload directory' (Resolve-Path -LiteralPath $AppDir).Path }
    else { Add-Result warn 'Payload directory' ("missing: {0}" -f $AppDir) }
}

$sandboxScript = Join-Path $CandidateRoot 'packaging\windows\validation\New-DisposableSandbox.ps1'
$lifecycleScript = Join-Path $CandidateRoot 'packaging\windows\validation\Invoke-ValidationLifecycle.ps1'
foreach ($validationFile in @($sandboxScript, $lifecycleScript)) {
    if (Test-Path -LiteralPath $validationFile -PathType Leaf) { Add-Result ok 'Validation file' $validationFile }
    else { Add-Result info 'Validation file' ("not in candidate root: {0}" -f $validationFile) }
}

# --------------------------------------------------------------- automation gates
$artifactsOk = (Test-Path -LiteralPath $smoke -PathType Leaf) -and
               (Test-Path -LiteralPath $verify -PathType Leaf) -and
               [bool]$Setup
if ($RequireArtifacts -and -not $artifactsOk) {
    Add-Result fail 'Required artifacts' 'smoke-test.ps1, verify-payload.py and an installer are required'
}
if ($RequireSandbox -and -not $sandboxReady) {
    Add-Result fail 'Required sandbox' 'Windows Sandbox is not available; no feature was enabled by this probe'
}

if ($Json) {
    $document = [pscustomobject]@{
        schema = 1
        candidateRoot = $CandidateRoot
        capturedAt = (Get-Date).ToUniversalTime().ToString('o')
        results = @($results)
        warnings = @($warnings)
        problems = @($problems)
        sandboxReady = [bool]$sandboxReady
        artifactsReady = [bool]$artifactsOk
    }
    $document | ConvertTo-Json -Depth 6
}
else {
    Write-Host ''
    Write-Host ("warnings: {0}; problems: {1}" -f $warnings.Count, $problems.Count)
    if (-not $sandboxReady) {
        Write-Host 'Next step for installer lifecycle validation: enable Windows Sandbox manually (Windows Features or Settings), reboot, then rerun this probe.'
    }
    if (-not $artifactsOk) {
        Write-Host 'Next step for artifact validation: build or point -Setup at a candidate installer, then run packaging\windows\smoke-test.ps1 without -AllowHostInstall.'
    }
}

if ($problems.Count -gt 0) { exit 1 }
exit 0
