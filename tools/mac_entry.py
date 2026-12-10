"""PyInstaller entry for the Mac app (SwarmofHope.app)."""
import sys

from swarmofhope.desktop import main

if __name__ == "__main__":
    sys.exit(main())
