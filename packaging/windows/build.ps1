#Requires -Version 5.1
<#
.SYNOPSIS
Build the x64 Windows onedir payload and the per-user Inno Setup installer.

.DESCRIPTION
Reads the version from pyproject.toml, runs PyInstaller with xemfg.spec,
collects licence notices from the frozen payload, validates the PE resources,
and compiles XeMFG.iss with ISCC.

Safety contracts:
  * The build never installs anything, never runs Setup.exe and never uploads.
  * Output is written only below <repo>\dist.
  * A production build refuses to run until src/xemfg/gui/app.py exists.
  * -Fixture builds the packaging fixture under dist\fixture and marks it as
    not for release. It is the only supported way to test packaging today.
  * No machine-specific path is stored in this file. Pass -Python / -Iscc, set
    XEMFG_BUILD_PYTHON / XEMFG_ISCC, or keep an untracked local.build.psd1 next
    to this script.

.PARAMETER Python
Build interpreter (must be 64-bit CPython 3.11+ on Windows).

.PARAMETER Iscc
Path to ISCC.exe from Inno Setup 6.

.PARAMETER Version
Override the project version. Only allowed with -Fixture; a production build
must use pyproject.toml.

.PARAMETER Fixture
Build packaging/windows/fixture entry points instead of the real GUI.

.PARAMETER ValidateOnly
Run all static checks and exit without building.

.PARAMETER RequireTag
Require GITHUB_REF_NAME to be v<version>. CI tag builds do this automatically.

.PARAMETER Force
Replace an existing work or output directory below dist.

.PARAMETER RunSmokeTest
Run smoke-test.ps1 in artifact-only mode after the build (never installs).
#>
[CmdletBinding()]
param(
    [string]$Python,
    [string]$Iscc,
    [string]$Version,
    [switch]$Fixture,
    [switch]$ValidateOnly,
    [switch]$RequireTag,
    [switch]$Force,
    [switch]$RunSmokeTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$buildStarted = $false
$LASTEXITCODE = 0

$ScriptDir = Split-Path -Parent $PSCommandPath
$RepoRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)
$PyProject = Join-Path $RepoRoot 'pyproject.toml'
$SpecPath = Join-Path $ScriptDir 'xemfg.spec'
$IssPath = Join-Path $ScriptDir 'XeMFG.iss'
$ManifestPath = Join-Path $ScriptDir 'app.manifest'
$IconPath = Join-Path $ScriptDir 'xemfg.ico'
$RequirementsPath = Join-Path $ScriptDir 'requirements-build.txt'
$StaticLicences = Join-Path $ScriptDir 'licenses'
$RepoLicense = Join-Path $RepoRoot 'LICENSE'
$RepoManifest = Join-Path (Join-Path (Join-Path $RepoRoot 'src') 'xemfg') 'data\manifest.toml'
$DistRoot = Join-Path $RepoRoot 'dist'
$GuiEntry = Join-Path (Join-Path (Join-Path $RepoRoot 'src') 'xemfg') 'gui\app.py'
$FixtureGui = Join-Path (Join-Path $ScriptDir 'fixture') 'fixture_gui.py'

function Fail {
    param([string]$Message)
    Write-Host "error: $Message" -ForegroundColor Red
    exit 1
}

function Step {
    param([string]$Message)
    Write-Host "==> $Message"
}

function Read-Text {
    param([string]$Path)
    return [IO.File]::ReadAllText($Path)
}

function Assert-File {
    param([string]$Path, [string]$Label)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Label is missing: $Path"
    }
}

function Assert-Contains {
    param([string]$Path, [string]$Needle, [string]$Label)
    if (-not (Read-Text $Path).Contains($Needle)) {
        throw "$Label does not contain '$Needle'"
    }
}

function Assert-NotContains {
    param([string]$Path, [string]$Needle, [string]$Label)
    if ((Read-Text $Path).Contains($Needle)) {
        throw "$Label must not contain '$Needle'"
    }
}

function Assert-UnderDist {
    param([string]$Path)
    $full = [IO.Path]::GetFullPath($Path)
    $dist = [IO.Path]::GetFullPath($DistRoot)
    $prefix = $dist.TrimEnd('\') + '\'
    if (-not $full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "refusing to write outside the repository dist directory: $full"
    }
}

function Resolve-BuildPython {
    $candidates = @()
    if ($Python) { $candidates += $Python }
    if ($env:XEMFG_BUILD_PYTHON) { $candidates += $env:XEMFG_BUILD_PYTHON }
    $localConfig = Join-Path $ScriptDir 'local.build.psd1'
    if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
        $settings = Import-PowerShellDataFile -LiteralPath $localConfig
        if ($settings.ContainsKey('Python')) { $candidates += [string]$settings.Python }
    }
    $candidates += (Join-Path $RepoRoot '.venv\Scripts\python.exe')
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    throw 'no build interpreter found: pass -Python or set XEMFG_BUILD_PYTHON'
}

function Resolve-Iscc {
    $candidates = @()
    if ($Iscc) { $candidates += $Iscc }
    if ($env:XEMFG_ISCC) { $candidates += $env:XEMFG_ISCC }
    $localConfig = Join-Path $ScriptDir 'local.build.psd1'
    if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
        $settings = Import-PowerShellDataFile -LiteralPath $localConfig
        if ($settings.ContainsKey('Iscc')) { $candidates += [string]$settings.Iscc }
    }
    if ($env:LOCALAPPDATA) {
        $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
        $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 7\ISCC.exe')
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')
    }
    if ($env:ProgramFiles) {
        $candidates += (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    $command = Get-Command ISCC -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    throw 'no Inno Setup compiler found: pass -Iscc or set XEMFG_ISCC'
}

function Assert-PinnedBuildTool {
    param([string]$Package, [string]$Actual)
    $escaped = [regex]::Escape($Package)
    $line = Get-Content -LiteralPath $RequirementsPath |
        Where-Object { $_ -match "^$escaped==" } |
        Select-Object -First 1
    if (-not $line) { throw "requirements-build.txt has no exact pin for $Package" }
    $expected = (($line -split '==', 2)[1] -replace '\\', '').Trim()
    if ($Actual.Trim() -ne $expected) {
        throw "$Package $Actual does not match the pinned build version $expected"
    }
}

try {
    # ---------------------------------------------------------------- inputs
    Assert-File $PyProject 'pyproject.toml'
    Assert-File $SpecPath 'PyInstaller spec'
    Assert-File $IssPath 'Inno Setup script'
    Assert-File $ManifestPath 'application manifest'
    Assert-File $IconPath 'icon'
    Assert-File $RequirementsPath 'build requirements'
    Assert-File $RepoLicense 'project LICENSE'
    Assert-File $RepoManifest 'bundled manifest.toml'

    $Python = Resolve-BuildPython
    $Iscc = Resolve-Iscc

    if ($Version) {
        if (-not $Fixture) {
            throw '-Version is only allowed with -Fixture; production builds use pyproject.toml'
        }
        $AppVersion = $Version
    }
    else {
        $AppVersion = (& $Python -c "import tomllib,sys; print(tomllib.load(open(sys.argv[1], 'rb'))['project']['version'])" $PyProject).Trim()
        if ($LASTEXITCODE -ne 0) { throw 'could not read the project version from pyproject.toml' }
    }
    if ($AppVersion -notmatch '^[0-9]+(\.[0-9]+)*([._+-]?[0-9A-Za-z][0-9A-Za-z._+-]*)?$') {
        throw "unexpected project version: $AppVersion"
    }
    $NumericVersion = (& $Python (Join-Path $ScriptDir 'version_utils.py') $AppVersion).Trim()
    if ($LASTEXITCODE -ne 0 -or $NumericVersion -notmatch '^\d+\.\d+\.\d+\.\d+$') {
        throw "could not derive the numeric version from $AppVersion"
    }

    if (($RequireTag -or $env:GITHUB_REF_TYPE -eq 'tag') -and (-not $Fixture)) {
        if ($env:GITHUB_REF_NAME -ne "v$AppVersion") {
            throw "release tag $($env:GITHUB_REF_NAME) does not match v$AppVersion"
        }
    }

    $infoJson = (& $Python -c "import json,platform,struct,sys; print(json.dumps({'version': platform.python_version(), 'bits': struct.calcsize('P')*8, 'platform': sys.platform, 'base_prefix': sys.base_prefix}))").Trim()
    if ($LASTEXITCODE -ne 0) { throw 'could not query the build interpreter' }
    $pyInfo = $infoJson | ConvertFrom-Json
    if ($pyInfo.platform -ne 'win32') { throw "the build interpreter is not Windows: $($pyInfo.platform)" }
    if ([int]$pyInfo.bits -ne 64) { throw "the build interpreter is not 64-bit: $($pyInfo.bits) bits" }
    if ([version]$pyInfo.version -lt [version]'3.11') { throw "Python 3.11 or newer is required: $($pyInfo.version)" }

    $pyInstallerVersion = (& $Python -m PyInstaller --version).Trim()
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller is not importable in the build interpreter' }
    Assert-PinnedBuildTool 'pyinstaller' $pyInstallerVersion
    $pillowVersion = (& $Python -c "import PIL; print(PIL.__version__)").Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Pillow is required by PyInstaller to embed the icon' }
    Assert-PinnedBuildTool 'pillow' $pillowVersion

    $savedPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $isccBanner = ($(& $Iscc '/?' 2>&1 | Out-String))
    $ErrorActionPreference = $savedPreference
    if ($isccBanner -notmatch 'Inno Setup [67]') {
        throw "ISCC does not look like Inno Setup 6/7: $Iscc"
    }
    $innoVersion = ([regex]::Match($isccBanner, 'Inno Setup ([67](\.\d+)+)')).Groups[1].Value
    if (-not $innoVersion) { $innoVersion = '6.x' }
    $innoLicense = Join-Path (Split-Path -Parent $Iscc) 'license.txt'
    Assert-File $innoLicense 'Inno Setup licence text'
    $pythonLicense = Join-Path ([string]$pyInfo.base_prefix) 'LICENSE.txt'
    Assert-File $pythonLicense 'CPython licence text'

    # ------------------------------------------------------- static checks
    $iss = Read-Text $IssPath
    foreach ($required in @(
            'PrivilegesRequired=lowest',
            'ArchitecturesAllowed=x64os',
            'DefaultDirName={localappdata}\Programs\XeMFG',
            'AppId={{#AppIdValue}',
            'UninstallDisplayIcon={app}\XeMFG.exe',
            'AppMutex=',
            'SetupMutex=',
            'CloseApplications=no',
            '{autoprograms}\XeMFG',
            'Tasks: desktopicon',
            'Flags: unchecked',
            'InfoBeforeFile={#SourceDir}\licenses\THIRD_PARTY_NOTICES.txt',
            'VersionInfoVersion={#VersionInfoVersion}',
            'VersionInfoProductVersion={#VersionInfoVersion}',
            'VersionInfoProductTextVersion={#AppVersion}'
        )) {
        Assert-Contains $IssPath $required 'XeMFG.iss'
    }
    foreach ($forbidden in @('PrivilegesRequired=admin', '[UninstallRun]', 'localappdata}\xemfg', 'Flags: checked')) {
        Assert-NotContains $IssPath $forbidden 'XeMFG.iss'
    }
    if ($iss -notmatch 'CurUninstallStepChanged') { throw 'XeMFG.iss lacks the uninstall information step' }

    $spec = Read-Text $SpecPath
    Assert-Contains $SpecPath 'console=False' 'xemfg.spec'
    Assert-Contains $SpecPath 'console=True' 'xemfg.spec'
    Assert-Contains $SpecPath 'raise SystemExit' 'xemfg.spec'
    Assert-Contains $SpecPath 'src' 'xemfg.spec'
    Assert-NotContains $SpecPath 'onefile' 'xemfg.spec'

    try {
        [xml]$manifestXml = Read-Text $ManifestPath
    }
    catch {
        throw "app.manifest is not valid XML: $($_.Exception.Message)"
    }
    Assert-Contains $ManifestPath 'level="asInvoker"' 'app.manifest'
    Assert-NotContains $ManifestPath 'requireAdministrator' 'app.manifest'
    Assert-Contains $ManifestPath 'longPathAware' 'app.manifest'
    Assert-Contains $ManifestPath 'PerMonitorV2' 'app.manifest'
    Assert-Contains $ManifestPath '8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a' 'app.manifest'

    $iconBytes = [IO.File]::ReadAllBytes($IconPath)
    if ($iconBytes.Length -lt 6 -or $iconBytes[0] -ne 0 -or $iconBytes[1] -ne 0 -or $iconBytes[2] -ne 1 -or $iconBytes[3] -ne 0) {
        throw 'xemfg.ico is not a valid ICO header'
    }
    $iconCount = [BitConverter]::ToUInt16($iconBytes, 4)
    if ($iconCount -lt 4) { throw "xemfg.ico has only $iconCount image(s)" }

    foreach ($licence in @(
            'LGPL-3.0.txt', 'GPL-3.0.txt', 'GPL-2.0.txt',
            'PyInstaller-BOOTLOADER-EXCEPTION.txt', 'Inno-Setup-LICENSE.txt',
            'Qt-SOURCE-OFFER.txt', 'VC-RUNTIME-NOTICE.txt', 'mappings.toml'
        )) {
        Assert-File (Join-Path $StaticLicences $licence) "static licence $licence"
    }
    Assert-Contains (Join-Path $StaticLicences 'Inno-Setup-LICENSE.txt') 'Permission is granted to anyone to use this software for any purpose' 'Inno licence text'
    Assert-Contains (Join-Path $StaticLicences 'Inno-Setup-LICENSE.txt') 'Jordan Russell' 'Inno licence text'
    # The compiler actually used must still carry the terms the project relies
    # on; a changed upstream licence should stop the build, not ship silently.
    Assert-Contains $innoLicense 'Permission is granted to anyone to use this software for any purpose' 'installed Inno Setup licence'
    Assert-Contains $innoLicense 'Jordan Russell' 'installed Inno Setup licence'

    if ($Fixture) {
        Assert-File $FixtureGui 'packaging fixture GUI entry'
        Assert-File (Join-Path (Join-Path $ScriptDir 'fixture') 'fixture_cli.py') 'packaging fixture CLI entry'
    }
    else {
        if (-not (Test-Path -LiteralPath $GuiEntry -PathType Leaf)) {
            throw "production packaging requires src/xemfg/gui/app.py. That GUI is a separate work package. Use -Fixture for packaging tests; a fixture build is never a release candidate."
        }
        Assert-Contains $GuiEntry 'def main(' 'GUI entry point'
    }

    # Every requirement must carry a hash, and no direct URL or path pin.
    $requirementLines = Get-Content -LiteralPath $RequirementsPath | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith('#') }
    $block = ''
    foreach ($line in $requirementLines) {
        $block += $line + "`n"
        if ($line -match '@\s|https?://|\.whl|\.tar\.gz') {
            throw "requirements-build.txt contains a non-index requirement: $line"
        }
    }
    foreach ($match in [regex]::Matches($block, '(?m)^([A-Za-z0-9_.-]+)==([^\s\\]+)')) {
        $name = $match.Groups[1].Value
        $segment = $block.Substring($match.Index)
        $next = [regex]::Match($segment.Substring($match.Length), '(?m)^[A-Za-z0-9_.-]+==')
        if ($next.Success) { $segment = $segment.Substring(0, $match.Length + $next.Index) }
        if ($segment -notmatch '--hash=sha256:') {
            throw "requirements-build.txt entry $name has no --hash=sha256 pin"
        }
    }

    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Warning 'This shell is elevated. The installer is per-user and requests no elevation; build artifacts are unaffected.'
    }

    $mode = if ($Fixture) { 'fixture' } else { 'production' }
    $baseName = if ($Fixture) { "XeMFG-fixture-$AppVersion-x64-Setup" } else { "XeMFG-$AppVersion-x64-Setup" }
    $finalRoot = if ($Fixture) { Join-Path $DistRoot 'fixture\windows' } else { Join-Path $DistRoot 'release\windows' }
    Assert-UnderDist $finalRoot

    Step "version $AppVersion (resource $NumericVersion), $mode, Python $($pyInfo.version), PyInstaller $pyInstallerVersion, Inno $innoVersion"
    Write-Host "    interpreter: $Python"
    Write-Host "    compiler:    $Iscc"

    if ($ValidateOnly) {
        Write-Host 'validate-only: all static checks passed; nothing was built.'
        exit 0
    }

    # ------------------------------------------------------------- staging
    $workRoot = Join-Path (Join-Path $DistRoot 'windows') ("build-" + $mode)
    $pyiDist = Join-Path $workRoot 'dist'
    $pyiWork = Join-Path $workRoot 'work'
    $installerOut = Join-Path $workRoot 'installer'
    $buildInfo = Join-Path $workRoot 'build-info.json'
    if (Test-Path -LiteralPath $workRoot) {
        if (-not $Force) { throw "build directory already exists: $workRoot (move it aside or pass -Force)" }
        Remove-Item -LiteralPath $workRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $pyiDist, $pyiWork, $installerOut | Out-Null

    Step 'run PyInstaller (onedir)'
    $buildStarted = $true
    $env:XEMFG_PACKAGING_FIXTURE = if ($Fixture) { '1' } else { '0' }
    $env:XEMFG_APP_VERSION = $AppVersion
    $env:XEMFG_NUMERIC_VERSION = $NumericVersion
    $env:XEMFG_BUILD_INFO = $buildInfo
    $pyiArgs = @('--noconfirm', '--clean', '--distpath', $pyiDist, '--workpath', $pyiWork, $SpecPath)
    & $Python -m PyInstaller @pyiArgs
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }

    $appDir = Join-Path $pyiDist 'XeMFG'
    Assert-File (Join-Path $appDir 'XeMFG.exe') 'built XeMFG.exe'
    Assert-File (Join-Path $appDir 'xemfg-cli.exe') 'built xemfg-cli.exe'
    if ($Fixture) {
        [IO.File]::WriteAllText(
            (Join-Path $appDir 'FIXTURE-NOT-RELEASE.txt'),
            "Packaging fixture built from packaging/windows/fixture. Not a release candidate.`n",
            (New-Object Text.UTF8Encoding($false))
        )
    }

    Step 'collect licence notices from the frozen payload'
    $sitePackages = (& $Python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])").Trim()
    & $Python (Join-Path $ScriptDir 'collect-notices.py') `
        --build-info $buildInfo `
        --site-packages $sitePackages `
        --static-licenses $StaticLicences `
        --out (Join-Path $appDir 'licenses') `
        --project-license $RepoLicense `
        --project-version $AppVersion `
        --python-license $pythonLicense `
        --inno-license $innoLicense `
        --app-dir $appDir `
        --mode $mode
    if ($LASTEXITCODE -ne 0) { throw "licence collection failed (exit $LASTEXITCODE)" }

    Step 'validate the payload'
    & $Python (Join-Path $ScriptDir 'verify-payload.py') `
        --app-dir $appDir `
        --repo-manifest $RepoManifest `
        --version $AppVersion `
        --numeric-version $NumericVersion `
        --mode $mode `
        --forbidden-path $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "payload validation failed (exit $LASTEXITCODE)" }

    if ($Fixture) {
        [IO.File]::WriteAllText(
            (Join-Path $installerOut 'FIXTURE-NOT-RELEASE.txt'),
            "This installer was built from the packaging fixture. It is not XeMFG Helper and must not be published.`n",
            (New-Object Text.UTF8Encoding($false))
        )
    }

    Step "compile $baseName.exe with Inno Setup"
    $isccArgs = @(
        '/Qp',
        "/DAppVersion=$AppVersion",
        "/DVersionInfoVersion=$NumericVersion",
        "/DSourceDir=$appDir",
        "/DOutputDir=$installerOut",
        "/DOutputBaseFilename=$baseName",
        $IssPath
    )
    if ($Fixture) { $isccArgs = @('/DFixtureMode=1') + $isccArgs }
    & $Iscc @isccArgs
    if ($LASTEXITCODE -ne 0) { throw "ISCC failed (exit $LASTEXITCODE)" }

    $setupPath = Join-Path $installerOut ($baseName + '.exe')
    Assert-File $setupPath 'compiled installer'

    Step 'validate Setup.exe'
    & $Python (Join-Path $ScriptDir 'verify-payload.py') `
        --setup $setupPath `
        --version $AppVersion `
        --numeric-version $NumericVersion `
        --mode $mode
    if ($LASTEXITCODE -ne 0) { throw "installer validation failed (exit $LASTEXITCODE)" }

    Step 'write checksums'
    $hash = (Get-FileHash -LiteralPath $setupPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $sums = Join-Path $installerOut 'SHA256SUMS'
    [IO.File]::WriteAllText($sums, "$hash  $($baseName).exe`n", (New-Object Text.UTF8Encoding($false)))

    Assert-UnderDist $finalRoot
    if (Test-Path -LiteralPath $finalRoot) {
        if (-not $Force) { throw "release output already exists: $finalRoot (move it aside or pass -Force)" }
        Remove-Item -LiteralPath $finalRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $finalRoot) | Out-Null
    Move-Item -LiteralPath $installerOut -Destination $finalRoot

    $finalSetup = Join-Path $finalRoot ($baseName + '.exe')
    $finalHash = (Get-FileHash -LiteralPath $finalSetup -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($finalHash -ne $hash) { throw 'checksum changed while publishing the artifact' }

    Step 'done'
    Write-Host "artifact: $finalSetup"
    Write-Host "sha256:   $finalHash"
    Write-Host "sums:     $(Join-Path $finalRoot 'SHA256SUMS')"
    if ($Fixture) {
        Write-Host 'FIXTURE BUILD: not a release candidate. Output is under dist\fixture.' -ForegroundColor Yellow
    }
    Write-Host 'Not published. This script performs no network upload.'

    if ($RunSmokeTest) {
        Step 'artifact-only smoke test'
        & (Get-Command powershell.exe).Source -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ScriptDir 'smoke-test.ps1') -Setup $finalSetup -AppDir $appDir -Python $Python
        if ($LASTEXITCODE -ne 0) { throw "smoke test failed (exit $LASTEXITCODE)" }
    }
}
catch {
    Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
    if ($buildStarted) {
        $leftovers = Get-ChildItem -Path (Join-Path $DistRoot 'windows') -Filter 'build-*' -ErrorAction SilentlyContinue
        if ($leftovers) {
            Write-Host "build directory left for inspection under $DistRoot\windows" -ForegroundColor Yellow
        }
    }
    exit 1
}
