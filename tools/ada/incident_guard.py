"""Fail closed before legacy Galaxy acquisition during incident containment."""
import os
from pathlib import Path
import sys


def main():
    print("BLOCKED_UPSTREAM_SECURITY_INCIDENT: Galaxy acquisition is suspended. "
          "Use an independently approved offline dependency bundle. "
          "Restoration requires advisory review and an authorized policy change.", file=sys.stderr)
    return 1


def verify_image(proof, pin):
    from tools.ada import assurance, ci
    envelope = ci.envelope(proof)
    assurance.verify_approval(*envelope, pin)
    assurance.check(envelope[0]["lock"]["resolver"] == assurance.CI_RESOLVER, "not CI approval")
    return 0


def check_offline():
    # Legacy callers of main() always fail, including inside a verified job.
    if Path(__file__) == Path("/tmp/incident_guard.py"):
        return verify_image(Path("/tmp/ada-proof"), os.environ["ADA_POLICY_PIN"])
    if os.environ.get("ADA_CI_CHECK") == "1" and os.environ.get("ADA_CI_SEAL"):
        from tools.ada import assurance, ci
        ci.verify_generation(Path(os.environ["RUNNER_TEMP"]) / "ada", os.environ["ADA_POLICY_PIN"],
                             os.environ["ADA_CI_SEAL"], assurance.ROOT)
        return 0
    return main()


if __name__ == "__main__":
    sys.exit(check_offline())
