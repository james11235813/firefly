# Creates a "SonicFire" shortcut (with the app icon) on the desktop that starts the app without a console window.
#   powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\pythonw.exe"
$icon = Join-Path $root "sonicfire\ui\assets\sonicfire.ico"
if (-not (Test-Path $python)) { Write-Error "Run run.bat once first so the .venv environment exists."; exit 1 }
$link = Join-Path ([Environment]::GetFolderPath("Desktop")) "SonicFire.lnk"
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($link)
$s.TargetPath = $python
$s.Arguments = "-m sonicfire"
$s.WorkingDirectory = $root
$s.IconLocation = "$icon,0"
$s.Description = "SonicFire Test Bench"
$s.Save()
Write-Host "Created $link"
