"""Audit npm lockfiles once and retain security and update results."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from audit_report import SEVERITY_ORDER, exit_code, finish, new_report, write_json

EXCLUDED_DIRS = {".git", ".local", ".temp", "build", "dist", "node_modules", "target"}
PACKAGE_NAME = re.compile(
    r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*", re.IGNORECASE
)
VERSION = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def npm_command() -> str:
    return "npm.cmd" if sys.platform == "win32" else "npm"


def npm_projects(root: Path) -> list[Path]:
    return sorted(
        path.parent
        for path in root.rglob("package.json")
        if not any(part in EXCLUDED_DIRS for part in path.relative_to(root).parts)
        and (path.parent / "package-lock.json").exists()
    )


def run_json(cmd: list[str], cwd: Path) -> tuple[int, dict]:
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    try:
        data = json.loads(result.stdout)
    except (ValueError, TypeError) as error:
        raise ValueError(
            f"{cmd[1]}: missing or malformed JSON (exit {result.returncode}): {result.stderr.strip()}"
        ) from error
    if result.returncode not in (0, 1) or not isinstance(data, dict) or "error" in data:
        raise ValueError(f"{cmd[1]} failed (exit {result.returncode}): {data}")
    return result.returncode, data


def inventory(project: Path) -> list[dict]:
    """Read actual installed versions and locations from lockfile v2/v3."""
    manifest = json.loads((project / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((project / "package-lock.json").read_text(encoding="utf-8"))
    packages = lock.get("packages")
    if (
        lock.get("lockfileVersion") not in (2, 3)
        or not isinstance(packages, dict)
        or "" not in packages
    ):
        raise ValueError("A complete npm lockfile v2 or v3 is required")
    direct = {}
    for section in (
        "dependencies",
        "devDependencies",
        "optionalDependencies",
        "peerDependencies",
    ):
        direct.update(manifest.get(section, {}))
    for name, spec in direct.items():
        if not any(
            packages[""].get(section, {}).get(name) == spec
            for section in (
                "dependencies",
                "devDependencies",
                "optionalDependencies",
                "peerDependencies",
            )
        ):
            raise ValueError(f"Manifest and lockfile disagree for {name}")
    dependencies = []
    for location, package in sorted(packages.items()):
        if "node_modules/" not in location or package.get("link"):
            continue
        name = location.rsplit("node_modules/", 1)[1]
        version = package.get("version")
        if not isinstance(version, str) or not version:
            raise ValueError(f"Missing locked version for {location}")
        dependencies.append(
            {
                "package": name,
                "version": version,
                "location": location,
                "type": "direct"
                if name in direct and location == f"node_modules/{name}"
                else "transitive",
            }
        )
    for name in direct:
        if not any(
            d["package"] == name and d["type"] == "direct" for d in dependencies
        ):
            raise ValueError(f"Missing direct dependency in lockfile: {name}")
    return dependencies


def parse_audit(data: dict, dependencies: list[dict], returncode: int) -> list[dict]:
    vulnerabilities = data.get("vulnerabilities")
    counts = data.get("metadata", {}).get("vulnerabilities", {})
    if data.get("auditReportVersion") != 2 or not isinstance(vulnerabilities, dict):
        raise ValueError("Incomplete npm audit response")
    if not all(
        type(counts.get(s)) is int and counts[s] >= 0
        for s in (*SEVERITY_ORDER, "total")
    ):
        raise ValueError("Missing npm audit vulnerability totals")
    if (
        counts["total"] != len(vulnerabilities)
        or sum(counts[s] for s in SEVERITY_ORDER) != counts["total"]
    ):
        raise ValueError("Inconsistent npm audit totals")
    if returncode == 1 and not vulnerabilities:
        raise ValueError("npm audit failed without findings")
    findings = []
    for name, raw in sorted(vulnerabilities.items()):
        if (
            not isinstance(raw, dict)
            or raw.get("severity") not in SEVERITY_ORDER
            or type(raw.get("isDirect")) is not bool
        ):
            raise ValueError(f"Incomplete npm finding: {name}")
        if (
            not isinstance(raw.get("via"), list)
            or not raw["via"]
            or not isinstance(raw.get("nodes"), list)
            or not raw["nodes"]
        ):
            raise ValueError(f"Missing advisory or dependency locations: {name}")
        installed = [d for d in dependencies if d["location"] in raw["nodes"]]
        if len(installed) != len(set(raw["nodes"])):
            raise ValueError(f"Audit references unknown lockfile locations: {name}")
        advisories = []
        for via in raw["via"]:
            if isinstance(via, str):
                if via not in vulnerabilities:
                    raise ValueError(f"Missing linked vulnerability: {via}")
                continue
            if (
                not isinstance(via, dict)
                or not isinstance(via.get("title"), str)
                or not via["title"]
                or via.get("severity") not in SEVERITY_ORDER
            ):
                raise ValueError(f"Malformed advisory: {name}")
            url = via.get("url")
            if url is not None and not isinstance(url, str):
                raise ValueError(f"Malformed advisory URL: {name}")
            identifier = (
                url.rsplit("/", 1)[-1]
                if isinstance(url, str) and "GHSA-" in url
                else str(via.get("source", ""))
            )
            advisories.append({"title": via["title"], "id": identifier, "url": url})
        fix = raw.get("fixAvailable")
        remediation = None
        if fix is True:
            remediation = {
                "package": name,
                "target": None,
                "major": False,
                "strategy": "within-range",
            }
        elif isinstance(fix, dict):
            if (
                not PACKAGE_NAME.fullmatch(fix.get("name", ""))
                or not VERSION.fullmatch(fix.get("version", ""))
                or type(fix.get("isSemVerMajor")) is not bool
            ):
                raise ValueError(f"Incomplete remediation: {name}")
            remediation = {
                "package": fix["name"],
                "target": fix["version"],
                "major": fix["isSemVerMajor"],
                "strategy": "explicit",
            }
        elif fix is not False:
            raise ValueError(f"Missing remediation availability: {name}")
        findings.append(
            {
                "package": name,
                "versions": sorted({d["version"] for d in installed}),
                "type": "direct" if raw["isDirect"] else "transitive",
                "severity": raw["severity"],
                "advisories": advisories,
                "related": [via for via in raw["via"] if isinstance(via, str)],
                "remediation": remediation,
            }
        )
    return findings


def parse_outdated(data: dict, returncode: int) -> list[dict]:
    if returncode == 1 and not data:
        raise ValueError("npm outdated failed without suggestions")
    updates = []
    for name, raw in sorted(data.items()):
        if not isinstance(raw, dict) or not all(
            isinstance(raw.get(k), str) and raw[k]
            for k in ("current", "wanted", "latest")
        ):
            raise ValueError(f"Incomplete npm outdated response: {name}")
        updates.append(
            {"package": name, **{k: raw[k] for k in ("current", "wanted", "latest")}}
        )
    return updates


def audit(root: Path, report: dict, prepare_environment: bool = False) -> dict:
    for project in npm_projects(root):
        module = {
            "ecosystem": "npm",
            "path": project.relative_to(root).as_posix(),
            "dependencies": [],
            "findings": [],
            "updates": [],
        }
        report["modules"].append(module)
        if prepare_environment:
            try:
                # outdated reads the installed tree, even with --package-lock-only.
                subprocess.run(
                    [
                        npm_command(),
                        "ci",
                        "--ignore-scripts",
                        "--no-audit",
                        "--no-fund",
                    ],
                    cwd=project,
                    check=True,
                    capture_output=True,
                    text=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                report["errors"].append(f"npm {module['path']} ci: {error}")
        try:
            module["dependencies"] = inventory(project)
        except (OSError, ValueError, TypeError, AttributeError) as error:
            report["errors"].append(f"npm {module['path']} lockfile: {error}")
        # Each operation runs once even if another operation fails.
        for command, parse, field in (
            ("audit", parse_audit, "findings"),
            ("outdated", parse_outdated, "updates"),
        ):
            try:
                arguments = [npm_command(), command, "--json"]
                if command == "audit":
                    arguments.append("--package-lock-only")
                code, data = run_json(arguments, project)
                module[field] = (
                    parse(data, module["dependencies"], code)
                    if command == "audit"
                    else parse(data, code)
                )
            except (OSError, ValueError, TypeError, AttributeError, KeyError) as error:
                report["errors"].append(f"npm {module['path']} {command}: {error}")
        print(f"{module['path']}: {len(module['findings'])} vulnerable package(s)")
        for finding in module["findings"]:
            print(
                f"  {finding['severity']}: {finding['package']} ({finding['type']}); fix: {finding['remediation'] or 'manual review'}"
            )
        for update in module["updates"]:
            print(
                f"  {update['package']}: current {update['current']}, wanted {update['wanted']}, latest {update['latest']}"
            )
    for error in report["errors"]:
        print(error, file=sys.stderr)
    return finish(report)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audit-level", choices=list(SEVERITY_ORDER), default="moderate"
    )
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--reporting",
        action="store_true",
        help="Exit zero on findings; technical errors still fail.",
    )
    parser.add_argument(
        "--prepare-environment",
        action="store_true",
        help="Install the locked tree without scripts or an audit for complete outdated results.",
    )
    parser.add_argument("--commit")
    args = parser.parse_args()
    commit = (
        args.commit
        or subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo_root(), text=True
        ).strip()
    )
    report = audit(
        repo_root(), new_report(commit, args.audit_level), args.prepare_environment
    )
    if args.report:
        write_json(args.report, report)
    return exit_code(report, args.reporting)


if __name__ == "__main__":
    raise SystemExit(main())
