<#
.SYNOPSIS
  Starts the development stack: local PostgreSQL (if stopped), the API with embedded
  background workers (http://127.0.0.1:8000) and the Vite dev server (http://localhost:5173).
#>
param([string]$PgRoot = "C:\Program Files\PostgreSQL\18")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$data = Join-Path $root ".dev\pgdata"

if (Test-Path (Join-Path $data "PG_VERSION")) {
  & "$PgRoot\bin\pg_ctl.exe" -D $data status | Out-Null
  if ($LASTEXITCODE -ne 0) { & "$PgRoot\bin\pg_ctl.exe" -D $data -l (Join-Path $root ".dev\postgres.log") -w start }
}
if (-not (Test-Path (Join-Path $root "backend\.env"))) { throw "Create backend\.env from backend\.env.example first" }

Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\frontend'; npm run dev"
Write-Host "API:      http://127.0.0.1:8000/api/docs"
Write-Host "Frontend: http://localhost:5173"
