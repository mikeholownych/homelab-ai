"""Fail closed before legacy Galaxy acquisition during incident containment."""
import sys


def main():
    print("BLOCKED_UPSTREAM_SECURITY_INCIDENT: Galaxy acquisition is suspended. "
          "Use an independently approved offline dependency bundle. "
          "Restoration requires advisory review and an authorized policy change.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
