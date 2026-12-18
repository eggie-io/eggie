#define AppName "Eggie"
#define AppVersion GetEnv("EGGIE_VERSION")

[Setup]
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Eggie
DefaultGroupName={#AppName}
OutputDir=..\..\dist
OutputBaseFilename=EggieSetup-{#AppVersion}
SetupIconFile=..\..\host\desktop\resources\icon.ico
UninstallDisplayIcon={app}\eggie-app.exe
; Per-user install: no admin for the install itself. The only UAC prompt in
; the whole experience is the scoped one for enabling WSL2.
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
#ifdef SIGN
; build.ps1 passes /DSIGN and the "eggie" sign tool (/Seggie=...) when it
; signs: ISCC then signs the setup and the uninstaller inside it.
SignTool=eggie
SignedUninstaller=yes
SignToolRetryCount=3
SignToolRetryDelay=10000
#endif

[Files]
Source: "..\..\dist\Eggie\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
; Microsoft's evergreen bootstrapper, fetched by build.ps1. A no-op on
; Windows 11 and any updated Windows 10 -- it detects an existing runtime and
; exits without reinstalling -- so shipping and running it unconditionally is
; cheaper than detecting the runtime ourselves.
Source: "MicrosoftEdgeWebView2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall

[Icons]
Name: "{group}\Eggie"; Filename: "{app}\eggie-app.exe"; Parameters: "setup"

[Run]
Filename: "{tmp}\MicrosoftEdgeWebView2Setup.exe"; Parameters: "/silent /install"; \
  StatusMsg: "Installing Microsoft Edge WebView2 runtime..."; Flags: waituntilterminated
Filename: "{app}\eggie-app.exe"; Parameters: "setup"; \
  Description: "Open Eggie"; Flags: postinstall nowait skipifsilent
; A silent run is the app's own Update button: reopen it when done. The entry
; above is skipifsilent, so it never covers this.
Filename: "{app}\eggie-app.exe"; Parameters: "setup"; Flags: nowait runasoriginaluser; Check: WizardSilent

[UninstallRun]
; Destroys the VM and every project inside it before files are removed.
; Console exe on purpose: the uninstaller must wait for it and read its exit code.
Filename: "{app}\eggie.exe"; Parameters: "uninstall --purge"; \
  Flags: runhidden; RunOnceId: "PurgeVm"

[Registry]
; eggie:// links: a kitchen's console in the browser opens the app on it.
Root: HKCU; Subkey: "Software\Classes\eggie"; ValueType: string; ValueName: ""; \
  ValueData: "URL:Eggie"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\eggie"; ValueType: string; ValueName: "URL Protocol"; \
  ValueData: ""
Root: HKCU; Subkey: "Software\Classes\eggie\DefaultIcon"; ValueType: string; ValueName: ""; \
  ValueData: "{app}\eggie-app.exe,0"
Root: HKCU; Subkey: "Software\Classes\eggie\shell\open\command"; ValueType: string; \
  ValueName: ""; ValueData: """{app}\eggie-app.exe"" setup --open ""%1"""
; {app} stays in Path after uninstall on purpose: surgically removing it
; risks corrupting PATH, and Windows ignores PATH entries that don't exist.
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; \
  ValueData: "{olddata};{app}"; Check: NeedsAddPath('{app}')

[Code]
function NeedsAddPath(Param: string): boolean;
var OrigPath: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
  begin Result := True; exit; end;
  Result := Pos(';' + ExpandConstant(Param) + ';', ';' + OrigPath + ';') = 0;
end;

function InitializeUninstall(): Boolean;
var ResultCode: Integer;
begin
  Result := MsgBox(
    'Uninstalling Eggie permanently deletes the VM and every ' +
    'project inside it. Project files live inside the VM, not on this ' +
    'PC, so nothing is recoverable afterward.' + #13#10#13#10 +
    'Continue with uninstall?',
    mbConfirmation, MB_YESNO + MB_DEFBUTTON2) = IDYES;
  if Result then
    // CloseApplications is Setup-only, so a running tray app would stay
    // locked and outlive the VM. The purge destroys the VM right after, so a
    // hard stop is fine. Done here, not in [UninstallRun], because Inno runs
    // those entries in reverse order and the kill must come first.
    // Matched by full path: another Eggie install may be running elsewhere.
    Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
         '-NoProfile -Command "Get-Process eggie-app -ErrorAction SilentlyContinue | ' +
         'Where-Object { $_.Path -eq ''' + ExpandConstant('{app}\eggie-app.exe') + ''' } | ' +
         'Stop-Process -Force"',
         '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;
