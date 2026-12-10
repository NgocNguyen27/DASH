# Starts Draft Room. Extra arguments go to app.py, for example: .\run.ps1 --port 8766
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "Creating .venv..."
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv }
    else { python -m venv .venv }
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv. Install Python 3.11 or later." }
}

& $python -c "import sys; sys.exit(sys.version_info < (3, 11))"
if ($LASTEXITCODE -ne 0) { throw "Draft Room needs Python 3.11 or later. Delete .venv and rerun with a newer Python." }

$requirements = Join-Path $PSScriptRoot "requirements.txt"
$stamp = Join-Path $PSScriptRoot ".venv\requirements.installed"
if (-not (Test-Path $stamp) -or (Get-Item $requirements).LastWriteTime -gt (Get-Item $stamp).LastWriteTime) {
    Write-Host "Installing requirements..."
    & $python -m pip install --disable-pip-version-check -r $requirements
    if ($LASTEXITCODE -ne 0) { throw "pip install failed." }
    New-Item -ItemType File -Force $stamp | Out-Null
}

& $python app.py @args
exit $LASTEXITCODE
