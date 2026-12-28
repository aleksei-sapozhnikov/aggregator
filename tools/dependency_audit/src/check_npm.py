"""Check npm package security advisories and show update suggestions."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

SEVERITY_ORDER = {
    "info": 0,
    "low": 1,
    "moderate": 2,
    "high": 3,
    "critical": 4,
}
EXCLUDED_DIRS = {
    ".git",
    ".local",
    ".temp",
    "build",
    "dist",
    "node_modules",
    "target",
}


def repo_root() -> Path:
    """Return repository root directory."""
    return Path(__file__).resolve().parent.parent.parent.parent


def npm_command() -> str:
    """Return npm executable name for the current platform."""
    return "npm.cmd" if sys.platform == "win32" else "npm"


def npm_projects(root: Path) -> list[Path]:
    """Return npm project directories that have both package and lock files."""
    projects: list[Path] = []
    for package_json in root.rglob("package.json"):
        rel = package_json.relative_to(root)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        project_dir = package_json.parent
        if (project_dir / "package-lock.json").exists():
            projects.append(project_dir)
    return sorted(projects)


def run_json(cmd: list[str], cwd: Path) -> tuple[int, dict[str, Any]]:
    """Run a command that emits JSON and return parsed output."""
    result = subprocess.run(
        cmd,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        data = json.loads(result.stdout)
    except ValueError as error:
        raise ValueError(
            f"invalid JSON (exit {result.returncode}): {result.stderr.strip()}"
        ) from error
    if result.returncode not in (0, 1) or not isinstance(data, dict) or "error" in data:
        raise ValueError(f"unexpected response (exit {result.returncode}): {data}")
    return result.returncode, data


def vulnerability_level(vulnerability: dict[str, Any]) -> int:
    """Return numeric severity for an npm audit vulnerability."""
    severity = str(vulnerability.get("severity", "info")).lower()
    return SEVERITY_ORDER.get(severity, 0)


def fix_hint(fix_available: object) -> str:
    """Return a compact fix hint from npm audit fixAvailable data."""
    if fix_available is True:
        return "npm audit fix"
    if isinstance(fix_available, dict):
        name = fix_available.get("name")
        version = fix_available.get("version")
        major = " (major)" if fix_available.get("isSemVerMajor") else ""
        if name and version:
            return f"update {name} to {version}{major}"
    return "manual review"


def blocking_findings(
    data: dict[str, Any], code: int, audit_level: str
) -> dict[str, dict[str, Any]]:
    """Select blocking findings and retain their linked advisories."""
    vulnerabilities = data.get("vulnerabilities")
    if (
        data.get("auditReportVersion") != 2
        or not isinstance(vulnerabilities, dict)
        or data.get("metadata", {}).get("vulnerabilities", {}).get("total")
        != len(vulnerabilities)
        or (code == 1 and not vulnerabilities)
    ):
        raise ValueError("incomplete npm audit response")

    blocking = {}
    for name, raw in vulnerabilities.items():
        if (
            raw["severity"] not in SEVERITY_ORDER
            or not isinstance(raw["fixAvailable"], (bool, dict))
            or not isinstance(raw["via"], list)
        ):
            raise ValueError(f"incomplete npm finding: {name}")
        if vulnerability_level(raw) >= SEVERITY_ORDER[audit_level]:
            blocking[name] = {
                "severity": raw["severity"],
                "fixAvailable": raw["fixAvailable"],
                "via": advisories(name, vulnerabilities),
            }
    return blocking


def advisories(name: str, vulnerabilities: dict[str, Any]) -> list[dict]:
    pending = [name]
    seen = set()
    result = []
    while pending:
        dependency = pending.pop()
        if dependency in seen:
            continue
        seen.add(dependency)
        for via in vulnerabilities[dependency]["via"]:
            if isinstance(via, str):
                pending.append(via)
            elif isinstance(via, dict):
                result.append(via)
            else:
                raise TypeError(f"invalid npm advisory: {dependency}")
    return result


def emit_audit(rel: Path, vulnerabilities: dict[str, Any]) -> None:
    """Print npm audit findings."""
    if not vulnerabilities:
        print(f"{rel}: audit OK")
        return

    print(f"{rel}: audit found {len(vulnerabilities)} vulnerable package(s)")
    for name, raw in sorted(vulnerabilities.items()):
        severity = str(raw.get("severity", "info")).lower()
        direct = "direct" if raw.get("isDirect") else "transitive"
        hint = fix_hint(raw.get("fixAvailable"))
        print(f"  {severity}: {name} ({direct}); fix: {hint}")


def emit_outdated(rel: Path, data: dict[str, Any]) -> None:
    """Print direct dependency update suggestions from npm outdated output."""
    if not data:
        print(f"{rel}: dependencies current")
        return

    print(f"{rel}: update suggestions")
    for name, raw in sorted(data.items()):
        if not isinstance(raw, dict):
            continue
        current = raw.get("current", "?")
        wanted = raw.get("wanted", "?")
        latest = raw.get("latest", "?")
        dependent = raw.get("dependent", "")
        print(
            f"  {name}: current {current}, wanted {wanted}, latest {latest} ({dependent})"
        )


def audit(
    root: Path, level: str, prepare_environment: bool = False
) -> tuple[int, dict]:
    projects = npm_projects(root)
    if not projects:
        print("No npm projects with package-lock.json found.")

    npm = npm_command()
    blocking = {}
    errors = False
    for project_dir in projects:
        rel = project_dir.relative_to(root)
        if prepare_environment:
            try:
                subprocess.run(
                    [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                    cwd=project_dir,
                    check=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                print(f"{rel}: npm ci failed: {error}", file=sys.stderr)
                errors = True
        try:
            code, data = run_json(
                [npm, "audit", "--json", "--package-lock-only"], cwd=project_dir
            )
            findings = blocking_findings(data, code, level)
            emit_audit(rel, data["vulnerabilities"])
            if findings:
                blocking[rel.as_posix()] = findings
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"{rel}: npm audit failed: {error}", file=sys.stderr)
            errors = True
        try:
            code, data = run_json([npm, "outdated", "--json"], cwd=project_dir)
            if (code == 1 and not data) or any(
                not isinstance(row, dict) for row in data.values()
            ):
                raise ValueError("incomplete npm outdated response")
            emit_outdated(rel, data)
        except (OSError, ValueError) as error:
            print(f"{rel}: npm outdated failed: {error}", file=sys.stderr)
            errors = True
    return (2 if errors else int(bool(blocking))), blocking


def main() -> int:
    """Run npm dependency audit across repository npm projects."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audit-level",
        choices=sorted(SEVERITY_ORDER, key=SEVERITY_ORDER.get),
        default="moderate",
        help="Minimum audit severity that fails the command.",
    )
    parser.add_argument(
        "--prepare-environment",
        action="store_true",
        help="Install the locked tree for npm outdated.",
    )
    parser.add_argument(
        "--report", type=Path, help="Write blocking findings for update preparation."
    )
    args = parser.parse_args()
    code, blocking = audit(repo_root(), args.audit_level, args.prepare_environment)
    if args.report and code != 2:
        args.report.write_text(json.dumps(blocking), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
