# KnightHand setup (Windows): install deps, create desktop shortcut.
# Run from the knighthand folder:  powershell -ExecutionPolicy Bypass -File .\setup.ps1
$ErrorActionPreference = "Stop"
$app = $PSScriptRoot
Push-Location $app
npm install
Pop-Location
$desktop = [Environment]::GetFolderPath("Desktop")
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path $desktop "KnightHand.lnk"))
$lnk.TargetPath = Join-Path $app "node_modules\electron\dist\electron.exe"
$lnk.Arguments = '"' + $app + '"'
$lnk.WorkingDirectory = $app
$lnk.IconLocation = Join-Path $app "assets\icon.ico"
$lnk.Save()
Write-Host "KnightHand installed. Start it with launch.bat or the desktop shortcut."
Write-Host "Trader folder defaults to ..\polymarket-trader (override: KNIGHTHAND_TRADER_DIR)."
