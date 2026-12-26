"""Evaluate an audit policy and write portable JSON and Markdown results."""

from __future__ import annotations

import argparse
from pathlib import Path

from audit_report import actionable, blocking, findings, read_report, write_json
from remediation import markdown


def evaluate(
    mode: str,
    report: dict,
    audit_status: str,
    preparation_status: str,
    outcome: str,
    url: str,
) -> tuple[bool, str]:
    if mode not in ("check", "maintenance"):
        raise ValueError(f"Unknown result policy mode: {mode}")
    if audit_status != "success" or report["status"] == "error":
        return False, "Technical audit execution error."
    if mode == "check":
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
        preparation_status == "success"
        and outcome in ("created", "updated", "reused")
        and url.startswith("https://")
    )
    return (
        prepared,
        "Necessary updates prepared for review."
        if prepared
        else "Actionable updates were not prepared or published.",
    )


def remediation_text(finding: dict) -> str:
    fix = finding["remediation"]
    text = (
        f"{fix['package']} → {fix['target'] or 'resolve within declared ranges'} (unverified)"
        if fix
        else "Unresolved: no available fix"
    )
    if fix and fix.get("major"):
        text += "; major update requires review"
    return text


def warnings(report: dict) -> list[str]:
    return [
        f"{module['path']}: {finding['package']} ({finding['severity']}): {remediation_text(finding)}"
        for module in report["modules"]
        for finding in module["findings"]
    ] + list(report["errors"])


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
            remediation = remediation_text(finding)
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
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--mode", choices=("check", "maintenance"), required=True)
    statuses = ("success", "failure", "skipped", "cancelled")
    parser.add_argument("--audit-status", choices=statuses, required=True)
    parser.add_argument("--preparation-status", choices=statuses, default="skipped")
    parser.add_argument("--preparation-outcome", default="")
    parser.add_argument("--pr-url", default="")
    parser.add_argument("--preparation-detail", default="")
    args = parser.parse_args()
    try:
        report = read_report(args.report)
        success, message = evaluate(
            args.mode,
            report,
            args.audit_status,
            args.preparation_status,
            args.preparation_outcome,
            args.pr_url,
        )
        content = summary(
            report,
            message,
            args.preparation_outcome,
            args.pr_url,
        )
        messages = warnings(report)
        if args.preparation_detail:
            content += f"\nPreparation details: {markdown(args.preparation_detail)}\n"
            if not success:
                messages.append(args.preparation_detail)
        if not success:
            messages.append(message)
    except (OSError, ValueError, KeyError, TypeError) as error:
        success = False
        message = f"Technical error: missing or invalid audit report: {error}"
        content = f"## Dependency audit result\n\n{markdown(message)}\n"
        messages = [message]
    write_json(
        args.result,
        {
            "success": success,
            "message": message,
            "warnings": messages,
            "summary": content,
        },
    )
    print("Audit result: success" if success else "Audit result: failure")
    return int(not success)


if __name__ == "__main__":
    raise SystemExit(main())
