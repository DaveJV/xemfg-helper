; XeMFG Helper - Inno Setup 6 script
;
; Per-user install by design:
;   * PrivilegesRequired=lowest: no UAC prompt at install or uninstall.
;   * files go to %LOCALAPPDATA%\Programs\XeMFG, shortcuts to the per-user
;     Start menu, and the uninstall entry to HKCU.
;   * the installer never touches %LOCALAPPDATA%\xemfg or any game folder.
;
; build.ps1 supplies AppVersion, VersionInfoVersion, SourceDir, OutputDir and
; OutputBaseFilename with /D defines. FixtureMode changes only the identity and
; output name, and is never a release build.

#ifndef AppVersion
  #error AppVersion must be supplied by build.ps1 (/DAppVersion=...)
#endif
#ifndef VersionInfoVersion
  #error VersionInfoVersion must be supplied by build.ps1 (/DVersionInfoVersion=...)
#endif
#ifndef SourceDir
  #error SourceDir must be supplied by build.ps1 (/DSourceDir=...)
#endif
#ifndef OutputDir
  #error OutputDir must be supplied by build.ps1 (/DOutputDir=...)
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "XeMFG-" + AppVersion + "-x64-Setup"
#endif

; Fixed identity. Changing AppIdValue breaks in-place upgrades; treat it as
; permanent once the first public build exists (documented in README.md).
#ifdef FixtureMode
  #define AppIdValue "{5E0B0E52-8D8A-4F0E-9C1A-7A6B0F0C2D11}"
#else
  #define AppIdValue "{7F2D9C4A-3B6E-4E21-9C5D-2A8B1F0D7E63}"
#endif

[Setup]
AppId={{#AppIdValue}
AppName=XeMFG Helper
AppVersion={#AppVersion}
AppVerName=XeMFG Helper {#AppVersion}
AppPublisher=DaveJV
AppPublisherURL=https://github.com/DaveJV/xemfg-helper
AppSupportURL=https://github.com/DaveJV/xemfg-helper/issues
AppUpdatesURL=https://github.com/DaveJV/xemfg-helper/releases
DefaultDirName={localappdata}\Programs\XeMFG
DefaultGroupName=XeMFG
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
UninstallDisplayIcon={app}\XeMFG.exe
UninstallDisplayName=XeMFG Helper
AppMutex=Local\XeMFG-Helper.SingleInstance
SetupMutex=Local\XeMFG-Helper.Setup
CloseApplications=no
RestartApplications=no
ChangesAssociations=no
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseFilename}
SetupIconFile=xemfg.ico
InfoBeforeFile={#SourceDir}\licenses\THIRD_PARTY_NOTICES.txt
VersionInfoVersion={#VersionInfoVersion}
VersionInfoCompany=DaveJV
VersionInfoDescription=XeMFG Helper Setup
VersionInfoCopyright=Copyright (C) DaveJV
VersionInfoProductName=XeMFG Helper
; The binary product version must be numeric; the full PEP 440 label stays textual.
VersionInfoProductVersion={#VersionInfoVersion}
VersionInfoProductTextVersion={#AppVersion}

[Tasks]
; Optional and unchecked by default.
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\XeMFG.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\xemfg-cli.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Remove the previous payload before copying the new one so no stale module
; survives an in-place upgrade. Nothing outside {app} is touched.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\licenses"
Type: files; Name: "{app}\XeMFG.exe"
Type: files; Name: "{app}\xemfg-cli.exe"

[Icons]
Name: "{autoprograms}\XeMFG\XeMFG"; Filename: "{app}\XeMFG.exe"; AppUserModelID: "DaveJV.XeMFG.Helper"; Comment: "XeMFG Helper"
Name: "{autodesktop}\XeMFG"; Filename: "{app}\XeMFG.exe"; Tasks: desktopicon; AppUserModelID: "DaveJV.XeMFG.Helper"; Comment: "XeMFG Helper"

[Run]
Filename: "{app}\XeMFG.exe"; Description: "Launch XeMFG"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallDelete]
; Only the installed payload. User settings under %LOCALAPPDATA%\xemfg and any
; game folders stay untouched, by design.
Type: filesandordirs; Name: "{app}\_internal"
Type: dirifempty; Name: "{app}\licenses"
Type: dirifempty; Name: "{app}"

[Code]
function NextNumber(var Value: String): Integer;
var
  I: Integer;
  Digits: String;
begin
  Digits := '';
  I := 1;
  while (I <= Length(Value)) and (Value[I] >= '0') and (Value[I] <= '9') do
  begin
    Digits := Digits + Value[I];
    I := I + 1;
  end;
  if I <= Length(Value) then
  begin
    if Value[I] = '.' then
      Value := Copy(Value, I + 1, Length(Value))
    else
      Value := '';
  end
  else
    Value := '';
  Result := StrToIntDef(Digits, 0);
end;

function VersionCore(const Value: String; var Suffix: String): String;
var
  I: Integer;
  C: Char;
begin
  Result := '';
  Suffix := '';
  for I := 1 to Length(Value) do
  begin
    C := Value[I];
    if ((C >= '0') and (C <= '9')) or (C = '.') then
      Result := Result + C
    else
    begin
      Suffix := Lowercase(Copy(Value, I, Length(Value) - I + 1));
      Exit;
    end;
  end;
end;

function StartsWith(const Value, Prefix: String): Boolean;
begin
  Result := Copy(Value, 1, Length(Prefix)) = Prefix;
end;

function PreReleaseRank(const Suffix: String): Integer;
var
  S: String;
begin
  S := Suffix;
  while (Length(S) > 0) and ((S[1] = '-') or (S[1] = '.') or (S[1] = '_') or (S[1] = '+')) do
    S := Copy(S, 2, Length(S) - 1);
  if S = '' then
    Result := 4  // a final release is newer than any pre-release
  else if StartsWith(S, 'dev') then
    Result := 0
  else if StartsWith(S, 'alpha') or StartsWith(S, 'a') then
    Result := 1
  else if StartsWith(S, 'beta') or StartsWith(S, 'b') then
    Result := 2
  else if StartsWith(S, 'rc') or StartsWith(S, 'c') or StartsWith(S, 'pre') then
    Result := 3
  else if StartsWith(S, 'post') then
    Result := 5
  else
    Result := 4;  // local/unknown suffix does not make the build older
end;

function SuffixNumber(const Suffix: String): Integer;
var
  I: Integer;
  Digits: String;
begin
  Digits := '';
  for I := 1 to Length(Suffix) do
    if (Suffix[I] >= '0') and (Suffix[I] <= '9') then
      Digits := Digits + Suffix[I];
  Result := StrToIntDef(Digits, 0);
end;

function CompareVersions(A, B: String): Integer;
var
  I, NA, NB, RA, RB, SA, SB: Integer;
  CA, CB, TA, TB: String;
begin
  Result := 0;
  CA := VersionCore(A, TA);
  CB := VersionCore(B, TB);
  for I := 1 to 4 do
  begin
    NA := NextNumber(CA);
    NB := NextNumber(CB);
    if NA > NB then
    begin
      Result := 1;
      Exit;
    end;
    if NA < NB then
    begin
      Result := -1;
      Exit;
    end;
    if (CA = '') and (CB = '') then
      Break;
  end;
  // Equal numeric core: apply the PEP 440 ordering for a/b/rc/pre, dev,
  // post and the final release, so a beta cannot silently replace a final
  // build (or an older beta) with the same core numbers.
  RA := PreReleaseRank(TA);
  RB := PreReleaseRank(TB);
  if RA < RB then
  begin
    Result := -1;
    Exit;
  end;
  if RA > RB then
  begin
    Result := 1;
    Exit;
  end;
  if ((RA >= 0) and (RA <= 3)) or (RA = 5) then
  begin
    SA := SuffixNumber(TA);
    SB := SuffixNumber(TB);
    if SA < SB then
    begin
      Result := -1;
      Exit;
    end;
    if SA > SB then
    begin
      Result := 1;
      Exit;
    end;
    if Lowercase(TA) < Lowercase(TB) then
    begin
      Result := -1;
      Exit;
    end;
    if Lowercase(TA) > Lowercase(TB) then
    begin
      Result := 1;
      Exit;
    end;
  end;
end;

function HasDowngradeFlag(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if Lowercase(ParamStr(I)) = '/allowdowngrade' then
    begin
      Result := True;
      Exit;
    end;
end;

function InitializeSetup(): Boolean;
var
  Previous: String;
  Key: String;
begin
  Result := True;
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#AppIdValue}_is1';
  if not RegQueryStringValue(HKCU, Key, 'DisplayVersion', Previous) then
    Exit;
  if CompareVersions(Previous, '{#AppVersion}') <= 0 then
    Exit;

  if HasDowngradeFlag() then
    Exit;

  if WizardSilent then
  begin
    MsgBox('XeMFG Helper ' + '{#AppVersion}' + ' is older than the installed ' + Previous + '.' + #13#10 +
           'A silent downgrade is refused. Pass /ALLOWDOWNGRADE to override.',
           mbError, MB_OK);
    Result := False;
    Exit;
  end;

  if MsgBox('XeMFG Helper ' + '{#AppVersion}' + ' is older than the installed ' + Previous + '.' + #13#10 +
            'An older version may not understand newer settings. Install it anyway?',
            mbConfirmation, MB_YESNO) <> IDYES then
    Result := False;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
    MsgBox('XeMFG Helper has been removed.' + #13#10 + #13#10 +
           'Your XeMFG settings and any game files it managed were not changed. ' +
           'A game that still contains XeMFG files keeps its .xemfg state, so ' +
           'reinstalling XeMFG Helper will recognise it again.',
           mbInformation, MB_OK);
end;
