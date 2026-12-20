"""Entry point of the standalone ``stackweight-agent`` executable.

The executable is the full ``stackweight`` command line, built with PyInstaller.
"""

from stackweight.cli.app import main

if __name__ == "__main__":
    main()
