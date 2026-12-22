#!/usr/bin/env bash
# Covalent (Swarm of Hope) uninstaller for macOS, Linux and Android (Termux).
#
#   curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/uninstall.sh | bash
#
# It stops the app and deletes it with everything it saved: the models, chats, rooms and settings.
# It asks nothing and cannot be undone. It does not use sudo.
# It uses SWARMOFHOPE_DIR and SWARMOFHOPE_HOME if they are set, as the installer and the app do.
# In a folder that you chose yourself, it deletes only the files that the app made.
set -uo pipefail

FAILED=0

gone() {   # gone <path>: delete it, if it is there, and say so
  [ -e "$1" ] || [ -L "$1" ] || return 0
  local size
  size="$(du -sh "$1" 2>/dev/null | cut -f1 | tr -d ' ')"
  if rm -rf "$1" 2>/dev/null; then
    echo "  deleted  $1${size:+  ($size)}"
  else
    echo "  COULD NOT DELETE  $1" >&2
    FAILED=1
  fi
}

running() {   # the process ids of the app and the workers of this user
  pgrep -u "$(id -u)" -f '^[^ ]*[Pp]ython[^ ]* ([^ ]*/)?(swarmofhope|covalent)( |$)|/(SwarmofHope|Covalent)\.app/Contents/MacOS/' 2>/dev/null
}

stop_app() {
  local pids i
  pids="$(running)"
  [ -n "$pids" ] || return 0
  echo "  stopping the app"
  kill $pids 2>/dev/null
  for i in 1 2 3 4 5 6 7 8 9 10; do
    [ -n "$(running)" ] || return 0
    sleep 0.5
  done
  pids="$(running)"
  [ -z "$pids" ] || kill -9 $pids 2>/dev/null
  sleep 0.5
}

main() {   # a function, so that a download that stops halfway runs nothing
  : "${HOME:?HOME is not set}"
  local os dir data bin app name f
  os="$(uname -s)"
  echo "Uninstalling Covalent..."
  stop_app

  # The commands. Only the installer's own links: they point into a venv.
  dir="${SWARMOFHOPE_DIR:-$HOME/.swarmofhope}"
  for bin in "$HOME/.local/bin" "${PREFIX:-/nonexistent}/bin"; do
    for name in covalent swarmofhope; do
      if [ -L "$bin/$name" ]; then
        case "$(readlink "$bin/$name")" in */venv/bin/"$name") gone "$bin/$name";; esac
      fi
    done
  done

  # The program.
  if [ -n "${SWARMOFHOPE_DIR:-}" ]; then
    for f in src venv icon.png; do gone "$dir/$f"; done
    rmdir "$dir" 2>/dev/null
  else
    gone "$dir"
  fi

  # The models, the cache, the chats and the settings.
  if [ "$os" = Darwin ]; then
    data="$HOME/Library/Application Support/SwarmofHope"
  else
    data="${XDG_DATA_HOME:-$HOME/.local/share}/swarmofhope"
  fi
  gone "$data"
  if [ -n "${SWARMOFHOPE_HOME:-}" ]; then
    for f in models cache window device-id device.pem group-code room.json app.json; do gone "$SWARMOFHOPE_HOME/$f"; done
    rmdir "$SWARMOFHOPE_HOME" 2>/dev/null
  fi

  if [ "$os" = Darwin ]; then
    # The Mac app. Another product can have the same name, so check the bundle id.
    for app in /Applications "$HOME/Applications"; do
      for name in SwarmofHope Covalent; do
        if grep -q "org.swarmofhope.app" "$app/$name.app/Contents/Info.plist" 2>/dev/null; then gone "$app/$name.app"; fi
      done
    done
    # What the window keeps (the chats). macOS names these folders after the app, or its bundle id.
    for name in "Swarm of Hope" Covalent SwarmofHope org.swarmofhope.app; do
      gone "$HOME/Library/WebKit/$name"
      gone "$HOME/Library/Caches/$name"
    done
    gone "$HOME/Library/HTTPStorages/org.swarmofhope.app"
    gone "$HOME/Library/Preferences/org.swarmofhope.app.plist"
    gone "$HOME/Library/Saved Application State/org.swarmofhope.app.savedState"
  else
    gone "${XDG_DATA_HOME:-$HOME/.local/share}/applications/swarmofhope.desktop"
  fi

  [ -z "${SWARMOFHOPE_MODELS:-}" ] || echo "Not deleted: $SWARMOFHOPE_MODELS (your own models folder, from SWARMOFHOPE_MODELS)."
  if [ "$FAILED" = 1 ]; then
    echo "Some files could not be deleted (see above)." >&2
    return 1
  fi
  echo "Covalent and its models are gone from this device."
}

main
