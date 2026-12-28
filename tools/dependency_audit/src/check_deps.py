"""Run dependency checks and report all results before returning a status."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

CHECKS = (("npm", "check_npm.py"),)


def run_checks(checks: tuple[tuple[str, Path], ...]) -> int:
    """Run every check, preserving its output even when another check fails."""
    results: list[tuple[str, str]] = []
    for name, script in checks:
        print(f"=== Dependency check: {name} ===", flush=True)
        try:
            result = subprocess.run([sys.executable, "-u", str(script)], check=False)
        except OSError as error:
            print(f"{name}: could not start check: {error}", flush=True)
            results.append((name, "ERROR"))
            continue
        status = (
            "PASSED" if result.returncode == 0 else f"FAILED (exit {result.returncode})"
        )
        results.append((name, status))

    print("=== Dependency audit summary ===", flush=True)
    for name, status in results:
        print(f"{name}: {status}", flush=True)
    return 1 if any(status != "PASSED" for _, status in results) else 0


def main() -> int:
    """Run the explicitly registered dependency checks."""
    directory = Path(__file__).resolve().parent
    return run_checks(tuple((name, directory / script) for name, script in CHECKS))


if __name__ == "__main__":
    raise SystemExit(main())
