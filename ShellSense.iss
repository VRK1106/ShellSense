[Setup]
AppName=ShellSense
AppVersion=1.5.1
DefaultDirName={localappdata}\Programs\ShellSense
DefaultGroupName=ShellSense
SetupIconFile=assets\shellsense.ico
UninstallDisplayIcon={app}\ShellSense.exe
PrivilegesRequired=lowest
Compression=lzma2/fast
SolidCompression=yes
OutputDir=dist
OutputBaseFilename=ShellSense_Setup_v1.5.1

[Files]
Source: "dist\ShellSense\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ShellSense"; Filename: "{app}\ShellSense.exe"
Name: "{userdesktop}\ShellSense"; Filename: "{app}\ShellSense.exe"; Tasks: desktopicon
Name: "{userstartup}\ShellSense"; Filename: "{app}\ShellSense.exe"; Tasks: startup

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop icon"; GroupDescription: "Additional icons:"
Name: "startup"; Description: "Start ShellSense on Windows &startup"; GroupDescription: "Additional tasks:"; Flags: unchecked

[Run]
Filename: "{app}\ShellSense.exe"; Description: "Launch ShellSense"; Flags: nowait postinstall skipifsilent
