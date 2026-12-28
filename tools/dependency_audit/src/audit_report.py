"""Versioned report contract shared by audit, remediation, and result jobs."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

SEVERITY_ORDER = {"info": 0, "low": 1, "moderate": 2, "high": 3, "critical": 4}


def new_report(commit: str, level: str = "moderate") -> dict:
    return {
        "schema_version": 1,
        "commit": commit,
        "audit_level": level,
        "status": "clean",
        "modules": [],
        "errors": [],
    }


def findings(report: dict) -> list[dict]:
    return [finding for module in report["modules"] for finding in module["findings"]]


def blocking(report: dict, finding: dict) -> bool:
    return SEVERITY_ORDER[finding["severity"]] >= SEVERITY_ORDER[report["audit_level"]]


def actionable(report: dict) -> bool:
    return any(blocking(report, f) and f["remediation"] for f in findings(report))


def finish(report: dict) -> dict:
    report["status"] = (
        "error"
        if report["errors"]
        else "findings"
        if any(blocking(report, f) for f in findings(report))
        else "clean"
    )
    return report


def validate(report: dict) -> dict:
    """Reject absent/incompatible/incomplete reports at job boundaries."""
    if not isinstance(report, dict) or report.get("schema_version") != 1:
        raise ValueError("Unsupported or missing audit report")
    if not re.fullmatch(r"[0-9a-f]{40}", report.get("commit", "")):
        raise ValueError("Missing audited commit SHA")
    if report.get("audit_level") not in SEVERITY_ORDER:
        raise ValueError("Invalid severity threshold")
    if not isinstance(report.get("modules"), list) or not isinstance(
        report.get("errors"), list
    ):
        raise ValueError("Incomplete audit report")
    for module in report["modules"]:
        if not isinstance(module, dict) or not all(
            key in module
            for key in ("ecosystem", "path", "dependencies", "findings", "updates")
        ):
            raise ValueError("Incomplete module report")
        for key in ("dependencies", "findings", "updates"):
            if not isinstance(module[key], list):
                raise ValueError(f"Invalid module {key}")
        if not isinstance(module["ecosystem"], str) or not isinstance(
            module["path"], str
        ):
            raise ValueError("Invalid module identity")
        for dependency in module["dependencies"]:
            if (
                not isinstance(dependency, dict)
                or not all(
                    isinstance(dependency.get(key), str) and dependency[key]
                    for key in ("package", "version", "location")
                )
                or dependency.get("type") not in ("direct", "transitive")
            ):
                raise ValueError("Incomplete dependency inventory")
        for finding in module["findings"]:
            if (
                not isinstance(finding, dict)
                or finding.get("severity") not in SEVERITY_ORDER
                or not all(
                    key in finding
                    for key in (
                        "package",
                        "versions",
                        "type",
                        "advisories",
                        "remediation",
                    )
                )
            ):
                raise ValueError("Incomplete finding")
            if (
                finding["type"] not in ("direct", "transitive")
                or not isinstance(finding["versions"], list)
                or not finding["versions"]
                or not isinstance(finding["advisories"], list)
            ):
                raise ValueError("Invalid finding details")
            for advisory in finding["advisories"]:
                if not isinstance(advisory, dict) or not all(
                    key in advisory for key in ("title", "id", "url")
                ):
                    raise ValueError("Incomplete advisory")
            fix = finding["remediation"]
            if fix is not None and (
                not isinstance(fix, dict)
                or not all(
                    key in fix for key in ("package", "target", "major", "strategy")
                )
            ):
                raise ValueError("Incomplete remediation")
        for update in module["updates"]:
            if not isinstance(update, dict) or not all(
                isinstance(update.get(key), str) and update[key]
                for key in ("package", "current", "wanted", "latest")
            ):
                raise ValueError("Incomplete update suggestion")
    expected = finish({**report})["status"]
    if report.get("status") != expected:
        raise ValueError("Inconsistent audit status")
    return report


def read_report(path: Path) -> dict:
    return validate(json.loads(path.read_text(encoding="utf-8")))


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def outputs(values: dict) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            for key, value in values.items():
                stream.write(
                    f"{key}={str(value).lower() if isinstance(value, bool) else value}\n"
                )


def exit_code(report: dict, reporting: bool) -> int:
    return (
        2
        if report["status"] == "error"
        else int(report["status"] == "findings" and not reporting)
    )
