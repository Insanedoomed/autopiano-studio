; Auto Piano Studio - per-user Windows installer.
;
; Build the portable folder first, then run tools\build_installer.ps1. It reads
; version.py and passes MyAppVersion / MyAppVersionNumeric with /D, so the
; setup metadata can never drift from the app. A direct ISCC run must pass both
; defines itself; there are deliberately no hard-coded version fallbacks here.
; The app is installed under %LOCALAPPDATA%\Programs, so no administrator
; prompt is needed. Songs and settings stay in %LOCALAPPDATA%\AutoPianoStudio,
; exactly where the standalone .exe keeps them, so upgrading and uninstalling
; never touch the user's library.

#define MyAppName "Auto Piano Studio"
#define MyAppPublisher "InsaneDoomed"
#define MyAppURL "https://github.com/Insanedoomed/autopiano-studio"
#define MyAppExeName "AutoPianoStudio.exe"
#define MyAppId "{{B0F2A0A1-3C6D-4E2B-9A6A-1D2F7A9C4E10}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\Auto Piano Studio
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=AutoPianoStudio-Setup
SetupIconFile=..\assets\AutoPianoStudio.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
AppMutex=Local\AutoPianoStudio.SingleInstance
VersionInfoVersion={#MyAppVersionNumeric}
VersionInfoProductVersion={#MyAppVersionNumeric}
VersionInfoDescription={#MyAppName} installer

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: checkedonce

[Files]
; The onedir build starts faster than the one-file build and is friendlier to
; antivirus software. It contains the app, Qt, Python and the six demos.
Source: "..\dist\AutoPianoStudio-portable\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "Play and preview piano sheets"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "Play and preview piano sheets"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
