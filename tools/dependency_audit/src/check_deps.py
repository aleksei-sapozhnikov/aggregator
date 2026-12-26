"""Run dependency checks and report all results before returning a status."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from audit_report import (
    SEVERITY_ORDER,
    actionable,
    exit_code,
    finish,
    new_report,
    outputs,
    read_report,
    write_json,
)

CHECKS = (("npm", "check_npm.py"),)


def main() -> int:
    """Run the explicitly registered dependency checks."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--reporting", action="store_true")
    parser.add_argument("--prepare-environment", action="store_true")
    parser.add_argument(
        "--audit-level", choices=list(SEVERITY_ORDER), default="moderate"
    )
    args = parser.parse_args()
    directory = Path(__file__).resolve().parent
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    report = collect_reports(
        tuple((name, directory / script) for name, script in CHECKS),
        commit,
        args.audit_level,
        args.prepare_environment,
    )
    if args.report:
        write_json(args.report, report)
    outputs(
        {"status": report["status"], "actionable": actionable(report), "commit": commit}
    )
    return exit_code(report, args.reporting)


def collect_reports(
    checks: tuple[tuple[str, Path], ...],
    commit: str,
    level: str,
    prepare_environment: bool = False,
) -> dict:
    """Each registered child runs once and must return the report contract."""
    report = new_report(commit, level)
    statuses = []
    with tempfile.TemporaryDirectory() as temporary:
        for index, (name, script) in enumerate(checks):
            print(f"=== Dependency check: {name} ===", flush=True)
            path = Path(temporary) / f"{index}.json"
            try:
                result = subprocess.run(
                    [
                        sys.executable,
                        "-u",
                        str(script),
                        "--report",
                        str(path),
                        "--reporting",
                        "--commit",
                        commit,
                        "--audit-level",
                        level,
                        *(["--prepare-environment"] if prepare_environment else []),
                    ],
                    check=False,
                )
                child = read_report(path)
                if child["commit"] != commit or child["audit_level"] != level:
                    raise ValueError(
                        "Check returned a mismatched baseline or threshold"
                    )
                if any(module["ecosystem"] != name for module in child["modules"]):
                    raise ValueError("Check returned a different ecosystem")
                report["modules"].extend(child["modules"])
                report["errors"].extend(child["errors"])
                if result.returncode != exit_code(child, True):
                    raise ValueError(f"Unexpected check exit {result.returncode}")
                statuses.append(f"{name}: {child['status']}")
            except (OSError, ValueError, TypeError, KeyError) as error:
                report["errors"].append(f"{name}: {error}")
                statuses.append(f"{name}: error")
    finish(report)
    print(f"=== Dependency audit summary ===\n{report['status']}", flush=True)
    for status in statuses:
        print(status, flush=True)
    for error in report["errors"]:
        print(error, file=sys.stderr)
    return report


if __name__ == "__main__":
    raise SystemExit(main())
