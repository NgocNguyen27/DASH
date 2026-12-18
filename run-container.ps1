<#
.SYNOPSIS
  Run LeDAR in a local Docker container, using the settings in ledar.env.

.EXAMPLE
  .\run-container.ps1             # run the existing image on http://localhost:8791
  .\run-container.ps1 -Build      # rebuild the image first (after code or data changes)
  .\run-container.ps1 -Stop       # stop and remove the container
#>
param(
    [int]$Port = 8791,
    [string]$EnvFile = "ledar.env",
    [string]$Image = "ledar:local",
    [string]$Name = "ledar",
    [switch]$Build,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "docker $($args -join ' ') failed (exit code $LASTEXITCODE)." }
}

& docker info --format "{{.ServerVersion}}" *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker is not running. Start Rancher Desktop (or Docker Desktop) and try again." }

$existing = & docker ps -a --filter "name=^$Name$" --format "{{.Names}}"
if ($existing) {
    Write-Host "Removing the old '$Name' container..."
    Invoke-Docker rm -f $Name | Out-Null
}
if ($Stop) { Write-Host "Stopped."; return }

if (-not (Test-Path $EnvFile)) { throw "Settings file '$EnvFile' not found. See README, 'Host with Docker'." }
$settings = Get-Content $EnvFile | Where-Object { $_ -match '^\s*[A-Z_]+=' }
if (-not ($settings -match '^LEDAR_ACCOUNTS=' -or $settings -match '^LEDAR_DEMO_USER=')) {
    Write-Warning "$EnvFile lists no accounts, so nobody will be able to sign in."
}

if ($Build -or -not (& docker image ls -q $Image)) {
    Write-Host "Building $Image..."
    Invoke-Docker build -t $Image .
}

$origin = "http://localhost:$Port"
$runArgs = @("run", "-d", "--name", $Name, "-p", "${Port}:7860", "--env-file", $EnvFile)
$configured = $settings | Where-Object { $_ -match '^LEDAR_PUBLIC_ORIGIN=' } | Select-Object -First 1
if ($configured) {
    $origin = ($configured -split '=', 2)[1].Trim()
    if ($origin -notmatch ":$Port$") { Write-Warning "LEDAR_PUBLIC_ORIGIN in $EnvFile is $origin, but -Port is $Port." }
} else {
    $runArgs += @("-e", "LEDAR_PUBLIC_ORIGIN=$origin")
}
Invoke-Docker @runArgs $Image | Out-Null

Write-Host "Starting..."
$deadline = (Get-Date).AddSeconds(30)
do {
    Start-Sleep -Milliseconds 500
    $logs = (& docker logs $Name 2>&1) -join "`n"
    $running = (& docker inspect -f "{{.State.Running}}" $Name) -eq "true"
} until ($logs -match "listening at" -or -not $running -or (Get-Date) -gt $deadline)

if ($logs -notmatch "listening at") {
    Write-Host $logs
    throw "LeDAR did not start. The container output is above."
}
$accounts = ($logs -split "`n" | Where-Object { $_ -match "^Accounts ready" }) -join ""
Write-Host ""
Write-Host "LeDAR is running at $origin" -ForegroundColor Green
if ($accounts) { Write-Host $accounts }
Write-Host "Logs: docker logs -f $Name    Stop: .\run-container.ps1 -Stop"
