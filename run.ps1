# Lance theShorter en logiciel de bureau (fenêtre native, tout en local).
# Option -Browser : ouvre l'interface dans le navigateur au lieu de la fenêtre.
param([switch]$Browser)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) {
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
if ($Browser) {
    Start-Process "http://127.0.0.1:8765"
    .\.venv\Scripts\python.exe -m app.main
} else {
    .\.venv\Scripts\python.exe -m app.desktop
}
