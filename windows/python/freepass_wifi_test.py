# Entry point of the TEST build (PyInstaller builds this file; the shipped build never imports fpw.testhooks).
import os
import sys

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fpw import testhooks

if __name__ == "__main__":
    sys.exit(testhooks.main(sys.argv[1:]))
