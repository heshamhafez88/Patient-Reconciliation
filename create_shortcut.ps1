$ErrorActionPreference = "Stop"
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath("Desktop")
if (-not $desktop) {
    $desktop = Join-Path $env:USERPROFILE "Desktop"
}
$shortcutPath = Join-Path $desktop "نظام متابعة مرضى التعهدات.lnk"
$pythonw = "C:\Users\acc4\AppData\Local\Programs\Python\Python312\pythonw.exe"
$launcher = Join-Path $appDir "desktop_launcher.py"
$iconPath = Join-Path $appDir "app_icon.ico"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
if (Test-Path $pythonw) {
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = "`"$launcher`""
} else {
    $shortcut.TargetPath = "$env:WINDIR\System32\wscript.exe"
    $shortcut.Arguments = "`"$(Join-Path $appDir 'launch.vbs')`""
}
$shortcut.WorkingDirectory = $appDir
$shortcut.WindowStyle = 1
if (Test-Path $iconPath) {
    $shortcut.IconLocation = "$iconPath,0"
}
$shortcut.Description = "نظام متابعة مرضى التعهدات - تطبيق سطح مكتب محلي أوفلاين"
$shortcut.Save()
Write-Host "Shortcut created at: $shortcutPath -> $($shortcut.TargetPath) $($shortcut.Arguments)"
