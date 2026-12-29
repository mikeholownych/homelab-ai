#!/usr/bin/env python3
"""Legacy acquisition entry point, blocked during the Galaxy incident."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.ada.incident_guard import main as incident_guard


def main():
    return incident_guard()


if __name__ == "__main__":
    raise SystemExit(main())
