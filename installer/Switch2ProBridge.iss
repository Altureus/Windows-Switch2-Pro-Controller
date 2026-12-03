; Inno Setup 6 script: builds dist\Switch2ProBridge-Setup-<version>.exe
;
;   1. build_exe.bat                               (makes dist\Switch2ProBridge.exe)
;   2. iscc installer\Switch2ProBridge.iss         (makes the installer)
;
; Pass the version on the command line to keep it in step with procon2\version.py:
;   iscc /DAppVersion=1.1.0 installer\Switch2ProBridge.iss

#define AppName "Switch 2 Pro Controller Bridge"
#define AppShort "Switch 2 Pro Bridge"
#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif
#define AppPublisher "Altureus"
#define AppURL "https://github.com/Altureus/Windows-Switch2-Pro-Controller"
#define AppExe "Switch2ProBridge.exe"
#define ViGEmSetup "ViGEmBus_1.22.0_x64_x86_arm64.exe"

[Setup]
; Keep this AppId for every release: it is how an update finds the old install.
AppId={{6F1C9B52-3C8E-4E0A-9D55-2B7A4F1E8C31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={autopf}\{#AppShort}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=Switch2ProBridge-Setup-{#AppVersion}
SetupIconFile=..\Switch2ProController.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Installs for the current user without admin rights; the wizard offers "all users".
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; The app holds this mutex while it runs, so setup asks to close it first.
AppMutex=Switch2ProBridge.SingleInstance
VersionInfoVersion={#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "vigembus"; Description: "Install the ViGEmBus driver (required; asks for administrator rights)"; GroupDescription: "Virtual controller driver:"; Check: not ViGEmInstalled

[Files]
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\drivers\*"; DestDir: "{app}\drivers"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppShort}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppShort}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\drivers\{#ViGEmSetup}"; StatusMsg: "Installing the ViGEmBus driver..."; Tasks: vigembus; Flags: shellexec waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppShort}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The "Start with Windows" shortcut the app creates from its Settings page.
Type: files; Name: "{userstartup}\Switch 2 Pro Bridge.lnk"

[Code]
function ViGEmInstalled: Boolean;
begin
  Result := RegKeyExists(HKEY_LOCAL_MACHINE, 'SYSTEM\CurrentControlSet\Services\ViGEmBus');
end;
