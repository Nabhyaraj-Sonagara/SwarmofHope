# SwarmofHope installer for Windows (PowerShell). Not tested on Windows yet.
#
#   irm https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.ps1 | iex
#
# Set $env:SWARMOFHOPE_ROLE = "worker" to install the worker only.
$ErrorActionPreference = "Stop"
$Repo = "Nabhyaraj-Sonagara/SwarmofHope"
$Ref = if ($env:SWARMOFHOPE_REF) { $env:SWARMOFHOPE_REF } else { "main" }
$Dir = if ($env:SWARMOFHOPE_DIR) { $env:SWARMOFHOPE_DIR } else { Join-Path $env:LOCALAPPDATA "SwarmofHope" }
$Role = if ($env:SWARMOFHOPE_ROLE) { $env:SWARMOFHOPE_ROLE } else { "app" }
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$zip = Join-Path $env:TEMP "swarmofhope-src.zip"
Invoke-WebRequest -Uri "https://codeload.github.com/$Repo/zip/$Ref" -OutFile $zip  # public repository: no token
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
