python -m venv .venv
.venv\Scripts\pip install -U pip
.venv\Scripts\pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path config.json)) { Copy-Item config.example.json config.json }
Write-Host "Installed. Paper (no keys needed): .\run.ps1"
