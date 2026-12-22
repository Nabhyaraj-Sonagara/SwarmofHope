#!/usr/bin/env bash
# Covalent installer for macOS, Linux and Android (Termux).
#
#   curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | bash
#
# Options (environment variables):
#   SWARMOFHOPE_ROLE=worker   install the worker only (numpy, no tokenizers). Default on Termux.
#   SWARMOFHOPE_REF=main      the branch or tag to install.
#   SWARMOFHOPE_DIR=...       where to install (default ~/.swarmofhope).
#   SWARMOFHOPE_SRC=...       install from a local checkout instead of GitHub.
#
# The installer writes only inside SWARMOFHOPE_DIR and puts the commands covalent and swarmofhope
# (the same program) in ~/.local/bin (on Termux: $PREFIX/bin). It does not use sudo and does not change system settings.
set -euo pipefail

REPO="Nabhyaraj-Sonagara/SwarmofHope"
REF="${SWARMOFHOPE_REF:-main}"
DIR="${SWARMOFHOPE_DIR:-$HOME/.swarmofhope}"
TOKEN="${GITHUB_TOKEN:-${GH_TOKEN:-}}"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
die() { printf 'Covalent install: %s\n' "$*" >&2; exit 1; }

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
# An Apple silicon Mac runs the model on its GPU with MLX, which needs a Python that runs as arm64.
# A Python that runs under Rosetta (an Intel Homebrew in /usr/local, or a Terminal opened with Rosetta)
# reports x86_64 and gets only numpy, so there the installer looks for an arm64 Python first.
APPLE=0
if [ "$(uname -s)" = Darwin ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ]; then
  APPLE=1
fi
py_ok() { "$@" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; }
py_arm64() { [ "$("$@" -c 'import platform; print(platform.machine())' 2>/dev/null)" = arm64 ]; }
PY=""
CANDIDATES=(python3.13 python3.12 python3.11 python3.10 python3.9 python3 python)
if [ "$APPLE" = 1 ]; then
  CANDIDATES=(/opt/homebrew/bin/python3 "${CANDIDATES[@]}")
fi
for c in "${CANDIDATES[@]}"; do
  command -v "$c" >/dev/null 2>&1 && py_ok "$c" || continue
  if [ "$APPLE" = 1 ] && ! py_arm64 "$c"; then
    [ -n "$PY" ] || PY="$(command -v "$c")"   # keep it in case no arm64 Python turns up
    continue
  fi
  PY="$(command -v "$c")"; break
done
[ -n "$PY" ] || die "Python 3.9 or later is necessary. On a Mac: install it from https://www.python.org/downloads/ (or brew install python)."
if [ "$APPLE" = 1 ] && ! py_arm64 "$PY"; then
  echo "Note: $PY runs under Rosetta (Intel), so this Mac will run the model on the CPU, not the GPU."
  echo "      For the GPU: install Python from https://www.python.org/downloads/ (or Homebrew in /opt/homebrew),"
  echo "      open Terminal without Rosetta, and run this installer again."
fi

# 2. Get the source.
say "Getting Covalent ($REF)..."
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
# [mlx] adds MLX on an Apple silicon Mac (the model runs on the GPU); on other devices it adds nothing.
# MLX has no build for macOS 12, so if it does not install, the device runs the model with numpy.
# [desktop] adds pywebview for the app's own window. If it does not install, the app opens in a browser window.
if [ "$ROLE" = worker ]; then EXTRAS=(""); else EXTRAS=(desktop app); fi
pip_install() {   # pip_install [mlx]: try each of EXTRAS, with the extra given here added
  local e x
  for e in "${EXTRAS[@]}"; do
    x="$e${e:+${1:+,}}${1:-}"
    "$VPY" -m pip install -q "$SRC${x:+[$x]}" && return 0
  done
  return 1
}
if [ "$APPLE" = 1 ]; then
  pip_install mlx 2>/dev/null || { echo "MLX did not install (it needs macOS 13 or later). Installing without it: the model runs on the CPU."
                       pip_install ""; } || die "pip could not install Covalent."
else
  pip_install "" || die "pip could not install Covalent."
fi

# 4. The commands: covalent, and swarmofhope (the older name).
if [ "$TERMUX" = 1 ]; then BIN="$PREFIX/bin"; else BIN="$HOME/.local/bin"; fi
mkdir -p "$BIN"
ln -sf "$DIR/venv/bin/swarmofhope" "$BIN/swarmofhope"
CMD=covalent
# Another program can have the name covalent. Replace only our own link.
if { [ -e "$BIN/covalent" ] || [ -L "$BIN/covalent" ]; } \
   && case "$(readlink "$BIN/covalent" 2>/dev/null)" in */venv/bin/covalent) false;; *) true;; esac; then
  echo "Note: $BIN/covalent is another program, so it stays. Use the command swarmofhope."
  CMD=swarmofhope
elif [ -x "$DIR/venv/bin/covalent" ]; then
  ln -sf "$DIR/venv/bin/covalent" "$BIN/covalent"
else
  CMD=swarmofhope   # an older version (SWARMOFHOPE_REF) has no covalent command
fi

# 5. An entry in the app menu (Linux desktops). On a Mac, the .dmg gives an app for the Dock.
if [ "$ROLE" != worker ] && [ "$TERMUX" = 0 ] && [ "$(uname -s)" = Linux ]; then
  cp "$SRC/swarmofhope/web/icons/app-icon-512.png" "$DIR/icon.png"
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$APPS"
  cat > "$APPS/swarmofhope.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Covalent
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
  "$BIN/$CMD" version >/dev/null
else
  "$BIN/$CMD" selftest || die "the self test failed"
fi

say "Covalent is installed."
if [ "$APPLE" = 1 ]; then
  "$VPY" -c 'from swarmofhope import mlx_engine as m
s = m.status()
print("This Mac runs the model on " + ("the GPU (MLX)." if s["engine"] == "mlx" else "the CPU (numpy): " + s["why_not_mlx"]))' || true
fi
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Add $BIN to your PATH, or run $BIN/$CMD";; esac
if [ "$ROLE" = worker ]; then
  echo "Lend this device to a swarm:   $CMD worker --join <app-address>:8470 --code <group-code>"
  echo "(The app shows this command under Add Device.)"
else
  echo "Start the app:                 $CMD   (it opens in its own window)"
  [ "$(uname -s)" = Linux ] && [ "$TERMUX" = 0 ] && echo "Or open Covalent from your app menu."
  echo "Get a model (about 1 GB):      $CMD download Qwen/Qwen2.5-0.5B-Instruct"
  echo "Lend another device:           run this installer there with SWARMOFHOPE_ROLE=worker"
fi
