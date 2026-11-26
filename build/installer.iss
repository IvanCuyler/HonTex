; HonTex Windows 1-Click Per-User Installer (Inno Setup 6)
; Zero admin privileges required. Bundles embedded Python 3.12 + HonTex app.
; User data (config, API keys, projects, TinyTeX) lives safely in %LOCALAPPDATA%\HonTex.

#ifndef AppVersion
  #define AppVersion "1.0.1"
#endif

[Setup]
AppId={{8D4F6A2E-1B3C-4E91-9A7C-5F2B8E10D4A9}
AppName=HonTex
AppVersion={#AppVersion}
AppPublisher=Ivan Cuyler
AppPublisherURL=https://github.com/IvanCuyler/HonTex
DefaultDirName={localappdata}\Programs\HonTex
DefaultGroupName=HonTex
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=HonTex-Setup-v{#AppVersion}-Windows
SetupIconFile=..\app\assets\hontex.ico
UninstallDisplayIcon={app}\app\assets\hontex.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__,*.pyc"
Source: "staging\native\*"; DestDir: "{app}\bin"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\HonTex.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "staging\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "staging\.installed"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\HonTex"; Filename: "{app}\bin\HonTex.exe"; WorkingDir: "{app}"; IconFilename: "{app}\bin\HonTex.exe"; Comment: "HonTex — Zero-Limit Local LaTeX Studio"
Name: "{autodesktop}\HonTex"; Filename: "{app}\bin\HonTex.exe"; WorkingDir: "{app}"; IconFilename: "{app}\bin\HonTex.exe"; Comment: "HonTex — Zero-Limit Local LaTeX Studio"; Tasks: desktopicon

[Run]
Filename: "{app}\bin\HonTex.exe"; WorkingDir: "{app}"; Description: "Launch HonTex"; Flags: nowait postinstall skipifsilent
