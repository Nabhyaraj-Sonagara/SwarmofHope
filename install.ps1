# SwarmofHope installer for Windows (PowerShell). Not tested on Windows yet.
#
#   $env:GITHUB_TOKEN = (gh auth token)
#   irm -Headers @{Authorization="Bearer $env:GITHUB_TOKEN"} https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.ps1 | iex
#
# Set $env:SWARMOFHOPE_ROLE = "worker" to install the worker only.
$ErrorActionPreference = "Stop"
$Repo = "Nabhyaraj-Sonagara/SwarmofHope"
$Ref = if ($env:SWARMOFHOPE_REF) { $env:SWARMOFHOPE_REF } else { "main" }
$Dir = if ($env:SWARMOFHOPE_DIR) { $env:SWARMOFHOPE_DIR } else { Join-Path $env:LOCALAPPDATA "SwarmofHope" }
$Role = if ($env:SWARMOFHOPE_ROLE) { $env:SWARMOFHOPE_ROLE } else { "app" }
$Token = if ($env:GITHUB_TOKEN) { $env:GITHUB_TOKEN } else { $env:GH_TOKEN }
if (-not $Token) { throw "Set GITHUB_TOKEN first (the repository is private): `$env:GITHUB_TOKEN = (gh auth token)" }


New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$zip = Join-Path $env:TEMP "swarmofhope-src.zip"
Invoke-WebRequest -Headers @{ Authorization = "Bearer $Token"; Accept = "application/vnd.github+json" } `
  -Uri "https://api.github.com/repos/$Repo/zipball/$Ref" -OutFile $zip
$x = Join-Path $env:TEMP "swarmofhope-src"
Remove-Item -Recurse -Force $x -ErrorAction SilentlyContinue
Expand-Archive $zip -DestinationPath $x
$src = Join-Path $Dir "src"
Remove-Item -Recurse -Force $src -ErrorAction SilentlyContinue
Move-Item (Get-ChildItem $x | Select-Object -First 1).FullName $src

$venv = Join-Path $Dir "venv"
if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $venv } else { & python -m venv $venv }
$vpy = Join-Path $Dir "venv\Scripts\python.exe"
if ($Role -eq "worker") { & $vpy -m pip install -q $src } else { & $vpy -m pip install -q "$src[app]" }
& (Join-Path $Dir "venv\Scripts\swarmofhope.exe") selftest
Write-Host "SwarmofHope is installed. Start it with:  $(Join-Path $Dir 'venv\Scripts\swarmofhope.exe')"
