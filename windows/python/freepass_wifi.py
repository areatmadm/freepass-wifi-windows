# Entry point of the shipped program (PyInstaller builds this file). Development: python -I freepass_wifi.py status
import os
import sys

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I drops the script directory from sys.path

from fpw import cli

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))
