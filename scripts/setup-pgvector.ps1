<#
.SYNOPSIS
  Builds the pgvector extension from the official source (github.com/pgvector/pgvector)
  against the installed PostgreSQL 18, into the project folder (.dev\pgvector).
  No administrator rights are needed.

  Requirements: Visual Studio Build Tools (C++ workload) and PostgreSQL 18.
#>
param(
  [string]$PgRoot = "C:\Program Files\PostgreSQL\18",
  [string]$Version = "v0.8.1"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dev = Join-Path $root ".dev"
$src = Join-Path $dev "pgvector-src"
$out = Join-Path $dev "pgvector"

if (-not (Test-Path "$PgRoot\bin\pg_config.exe")) { throw "PostgreSQL not found at $PgRoot (use -PgRoot)" }
New-Item -ItemType Directory -Force $dev | Out-Null
if (-not (Test-Path (Join-Path $src "Makefile.win"))) {
  git clone --depth 1 --branch $Version https://github.com/pgvector/pgvector.git $src
}

# Locate vcvars64.bat: ask vswhere about every instance (including ones it marks incomplete),
# then fall back to the standard install folders.
$candidates = @()
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (Test-Path $vswhere) {
  $candidates += & $vswhere -all -products * -property installationPath
}
foreach ($base in "${env:ProgramFiles(x86)}\Microsoft Visual Studio", "$env:ProgramFiles\Microsoft Visual Studio") {
  if (Test-Path $base) {
    $candidates += Get-ChildItem $base -Directory -ErrorAction SilentlyContinue |
      ForEach-Object { Get-ChildItem $_.FullName -Directory -ErrorAction SilentlyContinue } |
      ForEach-Object { $_.FullName }
  }
}
$vcvars = $candidates | Where-Object { $_ } |
  ForEach-Object { Join-Path $_ "VC\Auxiliary\Build\vcvars64.bat" } |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $vcvars) { throw "Visual Studio C++ build tools not found (vcvars64.bat missing)" }
Write-Host "Using $vcvars"

Write-Host "Compiling pgvector $Version ..."
cmd /c "`"$vcvars`" >nul && set `"PGROOT=$PgRoot`" && cd /d `"$src`" && nmake /NOLOGO /F Makefile.win"
if ($LASTEXITCODE -ne 0) { throw "pgvector build failed" }

# Install into the project-local extension directory (no admin rights required).
$lib = Join-Path $out "lib"
$share = Join-Path $out "share"
$ext = Join-Path $share "extension"
New-Item -ItemType Directory -Force $lib, $ext | Out-Null
Copy-Item (Join-Path $src "vector.dll") $lib -Force
foreach ($dir in @($ext, $share)) {
  # module_pathname without $libdir so the library is found via dynamic_library_path
  (Get-Content (Join-Path $src "vector.control")) -replace "^module_pathname = .*$", "module_pathname = 'vector'" |
    Set-Content -Encoding ascii -Path (Join-Path $dir "vector.control")
  Copy-Item (Join-Path $src "sql\vector--*.sql") $dir -Force
}
Write-Host "pgvector installed to $out" -ForegroundColor Green
Write-Host "Next: .\scripts\db-init.ps1"
