<#
.SYNOPSIS
  Creates a self-contained development PostgreSQL cluster in .dev\pgdata (port 5433),
  configured to load the project-local pgvector build, and creates the databases
  "ats" and "ats_test". Does not touch the system PostgreSQL service.
#>
param(
  [string]$PgRoot = "C:\Program Files\PostgreSQL\18",
  [int]$Port = 5433,
  [string]$Password = "ats-dev-password"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dev = Join-Path $root ".dev"
$data = Join-Path $dev "pgdata"
$pgv = (Join-Path $dev "pgvector") -replace "\\", "/"
$bin = Join-Path $PgRoot "bin"

if (-not (Test-Path (Join-Path $dev "pgvector\lib\vector.dll"))) { throw "Run .\scripts\setup-pgvector.ps1 first" }

if (-not (Test-Path (Join-Path $data "PG_VERSION"))) {
  $pw = Join-Path $dev "pwfile.tmp"
  [System.IO.File]::WriteAllText($pw, $Password)
  & "$bin\initdb.exe" -D $data -U ats "--pwfile=$pw" --auth-host=scram-sha-256 --auth-local=scram-sha-256 -E UTF8 --locale=C
  $initdbExit = $LASTEXITCODE
  Remove-Item $pw -ErrorAction SilentlyContinue
  if ($initdbExit -ne 0) { throw "initdb failed" }
  Add-Content -Encoding ascii (Join-Path $data "postgresql.conf") @"

# --- ATS development settings ---
port = $Port
listen_addresses = '127.0.0.1'
extension_control_path = '$pgv/share;`$system'
dynamic_library_path = '`$libdir;$pgv/lib'
shared_buffers = 256MB
maintenance_work_mem = 256MB
"@
}

& "$bin\pg_ctl.exe" -D $data -l (Join-Path $dev "postgres.log") status | Out-Null
if ($LASTEXITCODE -ne 0) {
  & "$bin\pg_ctl.exe" -D $data -l (Join-Path $dev "postgres.log") -w start
  if ($LASTEXITCODE -ne 0) { throw "PostgreSQL failed to start; see .dev\postgres.log" }
}

$env:PGPASSWORD = $Password
foreach ($db in "ats", "ats_test") {
  $exists = & "$bin\psql.exe" -h 127.0.0.1 -p $Port -U ats -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'"
  if ($exists -ne "1") { & "$bin\createdb.exe" -h 127.0.0.1 -p $Port -U ats $db }
  & "$bin\psql.exe" -h 127.0.0.1 -p $Port -U ats -d $db -c "CREATE EXTENSION IF NOT EXISTS vector; SELECT extversion FROM pg_extension WHERE extname = 'vector';"
}
Write-Host ""
Write-Host "Database ready on 127.0.0.1:$Port (user ats)." -ForegroundColor Green
Write-Host "DATABASE_URL=postgresql+psycopg://ats:$Password@127.0.0.1:$Port/ats"
