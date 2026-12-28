"""Stable required check policy and human-readable Actions reporting."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from audit_report import actionable, blocking, findings, read_report
from remediation import markdown


def evaluate(
    event: str,
    report: dict,
    audit_job: str,
    preparation_job: str,
    outcome: str,
    url: str,
) -> tuple[bool, str]:
    if audit_job != "success" or report["status"] == "error":
        return False, "Technical audit execution error."
    if event != "schedule":
        if report["status"] == "findings":
            return False, "Blocking vulnerabilities require dependency updates."
        return (
            True,
            "No blocking vulnerabilities; optional updates and lower-severity findings are informational.",
        )
    if not actionable(report):
        return (
            True,
            "No actionable blocking updates; review any unresolved findings below.",
        )
    prepared = (
        preparation_job == "success"
        and outcome in ("created", "updated", "reused")
        and url.startswith("https://github.com/")
    )
    return (
        prepared,
        "Necessary updates prepared for review."
        if prepared
        else "Actionable updates were not prepared or published.",
    )


def warning(message: str) -> None:
    escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::warning::{escaped}")


def summary(report: dict, message: str, outcome: str, url: str) -> str:
    lines = [
        "## Dependency audit result",
        "",
        message,
        "",
        f"Audited commit: `{report['commit']}`.",
        f"Blocking threshold: **{report['audit_level']}**. Audit status: **{report['status']}**.",
        "",
        f"Update preparation: **{markdown(outcome or 'skipped')}**.",
    ]
    if url:
        lines.extend(["", f"Dependency update PR: {url}"])
    lines.extend(
        [
            "",
            "| Ecosystem / module | Package | Versions | Severity | Classification | Remediation |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    updates = []
    for module in report["modules"]:
        for finding in module["findings"]:
            fix = finding["remediation"]
            remediation = (
                f"{fix['package']} → {fix['target'] or 'resolve within declared ranges'} (unverified)"
                if fix
                else "Unresolved: no available fix"
            )
            if fix and fix.get("major"):
                remediation += "; major update requires review"
            lines.append(
                "| "
                + " | ".join(
                    markdown(v)
                    for v in (
                        f"{module['ecosystem']} / {module['path']}",
                        finding["package"],
                        ", ".join(finding["versions"]),
                        finding["severity"],
                        "blocking" if blocking(report, finding) else "informational",
                        remediation,
                    )
                )
                + " |"
            )
            warning(
                f"{module['path']}: {finding['package']} ({finding['severity']}): {remediation}"
            )
        for update in module["updates"]:
            updates.append(
                f"- Optional update in {markdown(module['path'])}: {markdown(update['package'])} {markdown(update['current'])} → {markdown(update['latest'])}."
            )
        if not module["findings"] and not module["updates"]:
            updates.append(
                f"- {markdown(module['ecosystem'])} / {markdown(module['path'])}: no findings or update suggestions."
            )
    lines.extend(["", *updates])
    seen = set()
    for finding in findings(report):
        for advisory in finding["advisories"]:
            key = advisory["id"] or advisory["url"] or advisory["title"]
            if key not in seen:
                seen.add(key)
                lines.append(
                    f"\n- Advisory: {markdown(advisory['title'])} ({markdown(advisory['id'])}); {markdown(advisory['url'] or '')}"
                )
    for error in report["errors"]:
        warning(error)
        lines.append(f"\n- Technical error: {markdown(error)}")
    lines.extend(
        [
            "",
            "Vulnerabilities remain unverified until the update PR checks complete.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = read_report(args.report)
        success, message = evaluate(
            os.environ["GITHUB_EVENT_NAME"],
            report,
            os.environ.get("AUDIT_JOB", ""),
            os.environ.get("PREPARATION_JOB", ""),
            os.environ.get("PREPARATION_OUTCOME", ""),
            os.environ.get("PR_URL", ""),
        )
        content = summary(
            report,
            message,
            os.environ.get("PREPARATION_OUTCOME", ""),
            os.environ.get("PR_URL", ""),
        )
        if os.environ.get("PREPARATION_DETAIL"):
            detail = json.loads(os.environ["PREPARATION_DETAIL"])
            content += f"\nPreparation details: {markdown(detail)}\n"
            if not success:
                warning(str(detail))
    except (OSError, ValueError, KeyError, TypeError) as error:
        success = False
        content = f"## Dependency audit result\n\nTechnical error: missing or invalid audit report: {markdown(error)}\n"
        warning(content)
    print(content)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write(content)
    return int(not success)


if __name__ == "__main__":
    raise SystemExit(main())
