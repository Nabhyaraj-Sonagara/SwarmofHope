# Covalent installer for Windows (PowerShell). Not tested on Windows yet.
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
Invoke-WebRequest -Uri "https://github.com/$Repo/archive/$Ref.zip" -OutFile $zip
$x = Join-Path $env:TEMP "swarmofhope-src"
Remove-Item -Recurse -Force $x -ErrorAction SilentlyContinue
Expand-Archive $zip -DestinationPath $x
$src = Join-Path $Dir "src"
Remove-Item -Recurse -Force $src -ErrorAction SilentlyContinue
Move-Item (Get-ChildItem $x | Select-Object -First 1).FullName $src

$venv = Join-Path $Dir "venv"
if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $venv } else { & python -m venv $venv }
$vpy = Join-Path $Dir "venv\Scripts\python.exe"
if ($Role -eq "worker") {
  & $vpy -m pip install -q $src
} else {
  # [desktop] adds pywebview for the app's own window. If it does not install, the app opens in the browser.
  & $vpy -m pip install -q "$src[desktop]"
  if ($LASTEXITCODE -ne 0) { & $vpy -m pip install -q "$src[app]" }
}
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
& (Join-Path $Dir "venv\Scripts\swarmofhope.exe") selftest
if ($LASTEXITCODE -ne 0) { throw "the self test failed" }

if ($Role -ne "worker") {
  # A Start menu entry. swarmofhope-desktop.exe opens the app with no console window.
  $icon = Join-Path $Dir "icon.ico"
  Copy-Item (Join-Path $src "swarmofhope\web\icons\icon.ico") $icon -Force
  $programs = [Environment]::GetFolderPath("Programs")
  Remove-Item (Join-Path $programs "SwarmofHope.lnk") -ErrorAction SilentlyContinue  # the name before 0.3.0
  Remove-Item (Join-Path $programs "Swarm of Hope.lnk") -ErrorAction SilentlyContinue  # the name before Covalent
  $lnk = Join-Path $programs "Covalent.lnk"
  $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
  $sc.TargetPath = Join-Path $Dir "venv\Scripts\swarmofhope-desktop.exe"
  $sc.WorkingDirectory = $Dir
  $sc.IconLocation = $icon
  $sc.Description = "Run one language model across the devices on your network"
  $sc.Save()
  Write-Host "Covalent is installed. Open it from the Start menu, or run:  $(Join-Path $Dir 'venv\Scripts\swarmofhope.exe')"
} else {
  Write-Host "Covalent is installed. Start the worker with:  $(Join-Path $Dir 'venv\Scripts\swarmofhope.exe') worker"
}
