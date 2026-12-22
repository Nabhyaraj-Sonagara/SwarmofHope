"""uninstall.sh and uninstall.ps1 delete the app and all it saved, stop it, and touch nothing else.

    CI=true python -m tests.test_uninstall

The uninstaller also stops the running app and deletes the Mac app or the Start menu entry of the real
user, so this test runs only where CI is set.
"""
import os
import pathlib
import platform
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
SYSTEM = platform.system()


def put(path: pathlib.Path, text: str = "x") -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def run(env: dict) -> subprocess.CompletedProcess:
    if SYSTEM == "Windows":
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                            f"Get-Content -Raw '{ROOT / 'uninstall.ps1'}' | iex"], env=env, capture_output=True, text=True)
    else:  # from standard input, as with curl | bash
        r = subprocess.run(["bash"], stdin=open(ROOT / "uninstall.sh"), env=env, capture_output=True, text=True)
    print(r.stdout + r.stderr)
    return r


def main() -> None:
    if not os.environ.get("CI"):
        print("test_uninstall: skipped (it would uninstall the real app; set CI=true to run it)")
        return
    home = pathlib.Path(tempfile.mkdtemp(prefix="soh uninstall "))  # a space, as in "Application Support"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SWARMOFHOPE_", "XDG_"))}
    env.update(HOME=str(home), LOCALAPPDATA=str(home / "AppData" / "Local"))
    ours, others = [], [put(home / "SwarmOfHope" / "code.py"), put(home / "keep.txt")]

    if SYSTEM == "Windows":
        data = home / "AppData" / "Local" / "SwarmofHope"
        ours += [put(data / "venv" / "x"), put(data / "src" / "x")]
    else:
        lib = home / "Library"
        data = lib / "Application Support" / "SwarmofHope" if SYSTEM == "Darwin" else home / ".local/share/swarmofhope"
        for name in ("covalent", "swarmofhope"):
            exe = put(home / ".swarmofhope/venv/bin" / name)
            link = home / ".local/bin" / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(exe)
            ours += [exe, link]
        others.append(put(home / ".local/bin/other"))
        if SYSTEM == "Darwin":
            for name in ("Swarm of Hope", "Covalent"):
                ours += [put(lib / "WebKit" / name / "x"), put(lib / "Caches" / name / "x")]
            others.append(put(lib / "WebKit/python/x"))
            ours.append(put(home / "Applications/SwarmofHope.app/Contents/Info.plist", "org.swarmofhope.app"))
            others.append(put(home / "Applications/Covalent.app/Contents/Info.plist", "com.example.covalent"))
        else:
            ours.append(put(home / ".local/share/applications/swarmofhope.desktop"))
    ours += [put(data / "models/Qwen--Qwen2.5/model.safetensors"), put(data / "device-id")]

    r = run(env)
    assert r.returncode == 0, r.returncode
    left = [str(p) for p in ours if p.exists() or p.is_symlink()]
    assert not left, f"still there: {left}"
    assert all(p.exists() for p in others), "it deleted something that is not ours"
    assert run(env).returncode == 0, "a second run fails"
    print("ok: everything of the app is gone, the rest is there, a second run is fine")

    # Folders the user chose: only our files go.
    own = home / "own"
    mine = put(own / "thesis.txt")
    theirs = [put(own / n / "x") for n in ("src", "venv", "models")]
    big = put(home / "all-models" / "x")
    assert run({**env, "SWARMOFHOPE_DIR": str(own), "SWARMOFHOPE_HOME": str(own),
                "SWARMOFHOPE_MODELS": str(big.parent)}).returncode == 0
    assert mine.exists() and big.exists() and not any(p.exists() for p in theirs)
    print("ok: in a folder the user chose, only the app's files go")

    # The running app stops.
    if SYSTEM != "Windows":
        for name in ("covalent", "swarmofhope"):
            exe = put(home / "run/bin" / name, "import time; time.sleep(60)")
            link = pathlib.Path("/tmp", name)
            if not os.path.lexists(link):
                link.symlink_to(exe)
            p = subprocess.Popen([sys.executable, str(link), "app"])
            time.sleep(1)
            run(env)
            try:
                p.wait(10)
            finally:
                p.kill()
                link.unlink()
            assert p.returncode != 0
            print(f"ok: the running app stops ({name})")
        # A covalent command of another program stays.
        other = home / ".local/bin/covalent"
        other.symlink_to(put(home / "elsewhere/covalent"))
        assert run(env).returncode == 0 and other.is_symlink()
        print("ok: another program's covalent command stays")


if __name__ == "__main__":
    main()
