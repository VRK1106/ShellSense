param([switch]$Startup)

$WshShell = New-Object -ComObject WScript.Shell
$DesktopPath = [Environment]::GetFolderPath('Desktop')
$StartupPath = [Environment]::GetFolderPath('Startup')
$ProjectRoot = $PSScriptRoot

if (-not $ProjectRoot) {
    Write-Error "Error: Cannot determine project root because `$PSScriptRoot is empty. Please run this script directly from file."
    exit 1
}

$MainScript = Join-Path $ProjectRoot "src\main.py"

# Desktop Shortcut
$Shortcut = $WshShell.CreateShortcut("$DesktopPath\ShellSense.lnk")
$Shortcut.TargetPath = "pythonw.exe" 
$Shortcut.Arguments = "`"$MainScript`""
$Shortcut.WorkingDirectory = "$ProjectRoot"
$Shortcut.IconLocation = (Join-Path $ProjectRoot "assets\shellsense.ico")
$Shortcut.Description = "Launch ShellSense Command Generator"
$Shortcut.Save()

# Clean up legacy startup folder shortcut to prevent duplicate boot instances
$LegacyStartupLnk = Join-Path $StartupPath "ShellSense.lnk"
if (Test-Path $LegacyStartupLnk) {
    Remove-Item -Path $LegacyStartupLnk -Force
}

# Start-with-Windows is opt-in (the installer leaves it unchecked too): run with -Startup to enable it.
if ($Startup) {
    $RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    $PythonwCmd = (Get-Command pythonw.exe -ErrorAction SilentlyContinue)
    $PythonwPath = if ($PythonwCmd) { $PythonwCmd.Source } else { "pythonw.exe" }
    Set-ItemProperty -Path $RunKey -Name "ShellSense" -Value "`"$PythonwPath`" `"$MainScript`" --background"
}

Write-Host "✅ ShellSense shortcut updated on your Desktop!" -ForegroundColor Green
if ($Startup) { Write-Host "✅ ShellSense configured for Windows startup (Registry Run key)!" -ForegroundColor Green }
Write-Host "💡 Note: Open the desktop icon to show the bar. ShellSense also has an icon in your System Tray (bottom right)." -ForegroundColor Cyan
