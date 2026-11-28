[Setup]
AppName=ShellSense
AppVersion=1.2.0
DefaultDirName={localappdata}\Programs\ShellSense
DefaultGroupName=ShellSense
UninstallDisplayIcon={app}\ShellSense.exe
PrivilegesRequired=lowest
Compression=lzma2/ultra64
SolidCompression=yes
OutputDir=dist
OutputBaseFilename=ShellSense_Setup_v1.2.0

[Files]
Source: "dist\ShellSense.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "shellsense_v3.pkl"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\ShellSense"; Filename: "{app}\ShellSense.exe"
Name: "{userdesktop}\ShellSense"; Filename: "{app}\ShellSense.exe"; Tasks: desktopicon
Name: "{userstartup}\ShellSense"; Filename: "{app}\ShellSense.exe"; Tasks: startup

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop icon"; GroupDescription: "Additional icons:"
Name: "startup"; Description: "Start ShellSense on Windows &startup"; GroupDescription: "Additional tasks:"; Flags: unchecked

[Run]
Filename: "{app}\ShellSense.exe"; Description: "Launch ShellSense"; Flags: nowait postinstall skipifsilent
