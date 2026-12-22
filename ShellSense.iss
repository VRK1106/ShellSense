[Setup]
AppName=ShellSense
AppVersion=1.7.0
DefaultDirName={localappdata}\Programs\ShellSense
DefaultGroupName=ShellSense
SetupIconFile=assets\shellsense.ico
UninstallDisplayIcon={app}\ShellSense.exe
PrivilegesRequired=lowest
AppMutex=ShellSense_Application_Mutex
Compression=lzma2/max
SolidCompression=yes
OutputDir=dist
OutputBaseFilename=ShellSense_Setup_v1.7.0

[InstallDelete]
; Libraries an older version shipped and this one does not. User data never lives here.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\ShellSense\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Registry]
; The Settings screen can add this value; remove it on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "ShellSense"; Flags: uninsdeletevalue dontcreatekey

[Icons]
Name: "{group}\ShellSense"; Filename: "{app}\ShellSense.exe"
Name: "{userdesktop}\ShellSense"; Filename: "{app}\ShellSense.exe"; Tasks: desktopicon
Name: "{userstartup}\ShellSense"; Filename: "{app}\ShellSense.exe"; Parameters: "--background"; Tasks: startup

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop icon"; GroupDescription: "Additional icons:"
Name: "startup"; Description: "Start ShellSense on Windows &startup"; GroupDescription: "Additional tasks:"; Flags: unchecked

[Run]
Filename: "{app}\ShellSense.exe"; Description: "Launch ShellSense"; Flags: nowait postinstall skipifsilent
