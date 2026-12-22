# Covalent (Swarm of Hope) uninstaller for Windows (PowerShell).
#
#   irm https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/uninstall.ps1 | iex
#
# It stops the app and deletes it with everything it saved: the models, chats, rooms and settings.
# It asks nothing and cannot be undone. In a folder that you chose yourself (SWARMOFHOPE_DIR,
# SWARMOFHOPE_HOME), it deletes only the files that the app made.
& {
  $ErrorActionPreference = "Stop"
  $default = Join-Path $env:LOCALAPPDATA "SwarmofHope"   # the installer and the app both use it
  $dir = if ($env:SWARMOFHOPE_DIR) { $env:SWARMOFHOPE_DIR } else { $default }
  $data = if ($env:SWARMOFHOPE_HOME) { $env:SWARMOFHOPE_HOME } else { $default }
  $failed = $false
  Write-Host "Uninstalling Covalent..."

  # The app, the workers and the window (Edge WebView2 keeps its files in "window").
  $venv = (Join-Path $dir "venv") + "\"
  $window = Join-Path $data "window"
  Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -and ($_.CommandLine.Contains($venv) -or $_.CommandLine.Contains($window))
  } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

  $paths = @($default)
  if ($env:SWARMOFHOPE_DIR) { $paths += "src", "venv", "icon.ico" | ForEach-Object { Join-Path $dir $_ } }
  if ($env:SWARMOFHOPE_HOME) {
    $paths += "models", "cache", "window", "device-id", "device.pem", "group-code", "room.json", "app.json" |
      ForEach-Object { Join-Path $data $_ }
  }
  $programs = [Environment]::GetFolderPath("Programs")
  if ($programs) { $paths += "Swarm of Hope.lnk", "SwarmofHope.lnk", "Covalent.lnk" | ForEach-Object { Join-Path $programs $_ } }

  foreach ($p in $paths) {
    for ($i = 0; $i -lt 6 -and (Test-Path -LiteralPath $p); $i++) {   # Windows frees the files a moment after the app stops
      if ($i) { Start-Sleep -Milliseconds 500 }
      Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue
      if (-not (Test-Path -LiteralPath $p)) { Write-Host "  deleted  $p" }
    }
    if (Test-Path -LiteralPath $p) { Write-Host "  COULD NOT DELETE  $p"; $failed = $true }
  }
  if ($env:SWARMOFHOPE_MODELS) { Write-Host "Not deleted: $env:SWARMOFHOPE_MODELS (your own models folder, from SWARMOFHOPE_MODELS)." }
  if ($failed) { Write-Error "Some files could not be deleted (see above)." }
  Write-Host "Covalent and its models are gone from this device."
}
