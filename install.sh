#!/usr/bin/env bash
# Swarm of Hope installer for macOS, Linux and Android (Termux).
#
#   curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | bash
#
# Options (environment variables):
#   SWARMOFHOPE_ROLE=worker   install the worker only (numpy, no tokenizers). Default on Termux.
#   SWARMOFHOPE_REF=main      the branch or tag to install.
#   SWARMOFHOPE_DIR=...       where to install (default ~/.swarmofhope).
#   SWARMOFHOPE_SRC=...       install from a local checkout instead of GitHub.
#
# The installer writes only inside SWARMOFHOPE_DIR and puts one launcher in ~/.local/bin
# (on Termux: $PREFIX/bin). It does not use sudo and does not change system settings.
set -euo pipefail

REPO="Nabhyaraj-Sonagara/SwarmofHope"
REF="${SWARMOFHOPE_REF:-main}"
DIR="${SWARMOFHOPE_DIR:-$HOME/.swarmofhope}"
TOKEN="${GITHUB_TOKEN:-${GH_TOKEN:-}}"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
die() { printf 'Swarm of Hope install: %s\n' "$*" >&2; exit 1; }

TERMUX=0
if [ -n "${PREFIX:-}" ] && [ -d "${PREFIX}/bin" ] && case "$PREFIX" in *com.termux*) true;; *) false;; esac; then
  TERMUX=1
fi
ROLE="${SWARMOFHOPE_ROLE:-}"
if [ -z "$ROLE" ]; then
  if [ "$TERMUX" = 1 ]; then ROLE=worker; else ROLE=app; fi
fi

# 1. Python 3.9 or later.
if [ "$TERMUX" = 1 ]; then
  command -v python >/dev/null 2>&1 || die "run: pkg install python python-numpy   then run this installer again"
  python -c "import numpy" 2>/dev/null || die "run: pkg install python-numpy   then run this installer again"
fi
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3.9 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || die "Python 3.9 or later is necessary. On a Mac: install it from https://www.python.org/downloads/ (or brew install python)."

# 2. Get the source.
say "Getting Swarm of Hope ($REF)..."
mkdir -p "$DIR"
SRC="$DIR/src"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [ -n "${SWARMOFHOPE_SRC:-}" ]; then
  rm -rf "$SRC" && cp -R "$SWARMOFHOPE_SRC" "$SRC"     # a local checkout (for testing)
else
  AUTH=()
  [ -n "$TOKEN" ] && AUTH=(-H "Authorization: Bearer $TOKEN")
  curl -fsSL ${AUTH[@]+"${AUTH[@]}"} "https://github.com/$REPO/archive/$REF.tar.gz" -o "$TMP/src.tgz" \
    || die "could not download the source from github.com/$REPO."
  mkdir -p "$TMP/x" && tar -xzf "$TMP/src.tgz" -C "$TMP/x"
  rm -rf "$SRC" && mv "$TMP/x"/* "$SRC"
fi

# 3. A private virtual environment.
say "Installing into $DIR/venv ..."
if [ "$TERMUX" = 1 ]; then
  "$PY" -m venv --system-site-packages "$DIR/venv"   # use numpy from pkg
else
  "$PY" -m venv "$DIR/venv"
fi
VPY="$DIR/venv/bin/python"
"$VPY" -m pip install -q --upgrade pip >/dev/null 2>&1 || true
if [ "$ROLE" = worker ]; then
  "$VPY" -m pip install -q "$SRC"
else
  # [desktop] adds pywebview for the app's own window. If it does not install, the app opens in a browser window.
  "$VPY" -m pip install -q "$SRC[desktop]" || "$VPY" -m pip install -q "$SRC[app]"
fi

# 4. The launcher.
if [ "$TERMUX" = 1 ]; then BIN="$PREFIX/bin"; else BIN="$HOME/.local/bin"; fi
mkdir -p "$BIN"
ln -sf "$DIR/venv/bin/swarmofhope" "$BIN/swarmofhope"

# 5. An entry in the app menu (Linux desktops). On a Mac, the .dmg gives an app for the Dock.
if [ "$ROLE" != worker ] && [ "$TERMUX" = 0 ] && [ "$(uname -s)" = Linux ]; then
  cp "$SRC/swarmofhope/web/icons/app-icon-512.png" "$DIR/icon.png"
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$APPS"
  cat > "$APPS/swarmofhope.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Swarm of Hope
Comment=Run one language model across the devices on your network
Exec="$DIR/venv/bin/swarmofhope"
Icon=$DIR/icon.png
Terminal=false
Categories=Utility;
StartupWMClass=SwarmofHope
EOF
fi

# 6. Check the install.
say "Checking the install..."
if [ "$ROLE" = worker ]; then
  "$BIN/swarmofhope" version >/dev/null
else
  "$BIN/swarmofhope" selftest || die "the self test failed"
fi

say "Swarm of Hope is installed."
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Add $BIN to your PATH, or run $BIN/swarmofhope";; esac
if [ "$ROLE" = worker ]; then
  echo "Lend this device to a swarm:   swarmofhope worker --join <app-address>:8470 --code <group-code>"
  echo "(The app shows this command under Add Device.)"
else
  echo "Start the app:                 swarmofhope   (it opens in its own window)"
  [ "$(uname -s)" = Linux ] && [ "$TERMUX" = 0 ] && echo "Or open Swarm of Hope from your app menu."
  echo "Get a model (about 1 GB):      swarmofhope download Qwen/Qwen2.5-0.5B-Instruct"
  echo "Lend another device:           run this installer there with SWARMOFHOPE_ROLE=worker"
fi
