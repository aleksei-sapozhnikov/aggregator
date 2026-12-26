"""Plan targeted updates and describe actual manifest/lockfile changes."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

from audit_report import SEVERITY_ORDER, blocking
from check_npm import PACKAGE_NAME, VERSION, inventory, npm_command

SECTIONS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)
START = "<!-- dependency-audit:start -->"
END = "<!-- dependency-audit:end -->"


def module_directory(root: Path, module: dict) -> Path:
    directory = (root / module["path"]).resolve()
    if not directory.is_relative_to(root.resolve()) or ".git" in directory.parts:
        raise ValueError("Module path escapes the repository")
    return directory


def plan_npm(module: dict, report: dict) -> list[dict]:
    operations = {}
    for finding in module["findings"]:
        fix = finding["remediation"]
        if not blocking(report, finding) or not fix:
            continue
        name, target = fix["package"], fix["target"]
        if not PACKAGE_NAME.fullmatch(name) or (
            target is not None and not VERSION.fullmatch(target)
        ):
            raise ValueError("Unsafe remediation package or target")
        if name in operations and operations[name]["target"] != target:
            previous = operations[name]["target"]
            if previous is not None and target is not None:
                raise ValueError(
                    f"Conflicting explicit remediation targets for {name}: {previous}, {target}"
                )
            target = previous or target
        operations[name] = {"package": name, "target": target}
    return list(operations.values())


def apply_npm(directory: Path, operations: list[dict]) -> None:
    """Let npm resolve targeted versions without scripts or another audit."""
    manifest = json.loads((directory / "package.json").read_text(encoding="utf-8"))
    direct = {name for section in SECTIONS for name in manifest.get(section, {})}
    for operation in operations:
        name, target = operation["package"], operation["target"]
        before = [d for d in inventory(directory) if d["package"] == name]
        if target and before and all(d["version"] == target for d in before):
            continue
        if target:
            if name not in direct:
                raise ValueError(
                    f"Explicit target {name}@{target} is not a direct dependency; manual remediation required"
                )
            command = ["install", f"{name}@{target}", "--save-exact"]
        else:
            command = ["update", name]
        environment = {
            k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")
        }
        subprocess.run(
            [
                npm_command(),
                *command,
                "--package-lock-only",
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
            ],
            cwd=directory,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )


# Register the planner, applier, snapshotter, and permitted dependency files.
REMEDIATORS = {
    "npm": (plan_npm, apply_npm, inventory, ("package.json", "package-lock.json"))
}


def plan(report: dict) -> list[tuple[dict, list[dict]]]:
    combined = []
    for module in report["modules"]:
        if module["ecosystem"] not in REMEDIATORS:
            if any(
                blocking(report, f) and f["remediation"] for f in module["findings"]
            ):
                raise ValueError(
                    f"No remediation implementation for {module['ecosystem']}"
                )
            continue
        operations = REMEDIATORS[module["ecosystem"]][0](module, report)
        if operations:
            combined.append((module, operations))
    return combined


def update_type(previous: str, proposed: str) -> str:
    if previous == "—":
        return "added"
    if proposed == "—":
        return "removed"
    if not VERSION.fullmatch(previous) or not VERSION.fullmatch(proposed):
        return "review"
    old = previous.split("-", 1)[0].split("+", 1)[0].split(".")
    new = proposed.split("-", 1)[0].split("+", 1)[0].split(".")
    return "major" if old[0] != new[0] else "minor" if old[1] != new[1] else "patch"


def dependency_changes(before: list[dict], after: list[dict]) -> list[dict]:
    old = {d["location"]: d for d in before}
    new = {d["location"]: d for d in after}
    changes = []
    for location in sorted(old.keys() | new.keys()):
        previous = old.get(location, {}).get("version", "—")
        proposed = new.get(location, {}).get("version", "—")
        if previous != proposed:
            dependency = new.get(location, old.get(location))
            changes.append(
                {
                    "package": dependency["package"],
                    "type": dependency["type"],
                    "location": location,
                    "previous": previous,
                    "proposed": proposed,
                    "update": update_type(previous, proposed),
                }
            )
    return changes


def markdown(value: object) -> str:
    return (
        str(value)
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def description(report: dict, changes: list[tuple[dict, list[dict]]]) -> str:
    lines = [
        f"- Prepare targeted security dependency updates from `{report['commit']}`.",
        "- Confirm remediation with the PR's Dependency audit result and Code quality checks.",
    ]
    seen = set()
    majors = []
    unresolved = []
    for module, entries in changes:
        lines.extend(
            [
                "",
                f"### {markdown(module['ecosystem'])} / {markdown(module['path'])}",
                "",
                "| Package | Previous | Proposed | Update | Dependency | Severity |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for entry in entries:
            relevant = [
                f
                for f in module["findings"]
                if f["package"] == entry["package"]
                or (
                    f["remediation"] and f["remediation"]["package"] == entry["package"]
                )
            ]
            severity = max(
                (f["severity"] for f in relevant), key=SEVERITY_ORDER.get, default="—"
            )
            lines.append(
                "| "
                + " | ".join(
                    markdown(v)
                    for v in (
                        entry["package"],
                        entry["previous"],
                        entry["proposed"],
                        entry["update"],
                        entry["type"],
                        severity,
                    )
                )
                + " |"
            )
            if entry["update"] in ("major", "review"):
                majors.append(
                    f"{module['path']}: {entry['package']} {entry['previous']} → {entry['proposed']}"
                )
        for finding in module["findings"]:
            for advisory in finding["advisories"]:
                key = advisory["id"] or advisory["url"] or advisory["title"]
                if key in seen:
                    continue
                seen.add(key)
                url = advisory["url"]
                reference = (
                    f" ([advisory]({url}))"
                    if isinstance(url, str) and url.startswith("https://")
                    else ""
                )
                lines.extend(
                    [
                        "",
                        f"- {markdown(advisory['title'])} — {markdown(advisory['id'])}{reference}",
                    ]
                )
    for module in report["modules"]:
        for finding in module["findings"]:
            if not finding["remediation"]:
                unresolved.append(
                    f"{module['ecosystem']} / {module['path']}: {finding['package']} ({finding['severity']}); no available fix"
                )
            for advisory in finding["advisories"]:
                key = advisory["id"] or advisory["url"] or advisory["title"]
                if key not in seen:
                    seen.add(key)
                    url = advisory["url"]
                    reference = (
                        f" ([advisory]({url}))"
                        if isinstance(url, str) and url.startswith("https://")
                        else ""
                    )
                    lines.extend(
                        [
                            "",
                            f"- {markdown(advisory['title'])} — {markdown(advisory['id'])}{reference}",
                        ]
                    )
    lines.extend(["", "### Review notes", ""])
    lines.extend(
        f"- Major or nonstandard version change requires compatibility review: {markdown(note)}."
        for note in majors
    )
    lines.extend(f"- Unresolved: {markdown(note)}." for note in unresolved)
    lines.extend(
        [
            "- Application source was not changed. Review breaking changes manually.",
            "- All audited vulnerabilities remain unverified until PR checks complete.",
            "",
            "## Result",
            "",
            "One combined dependency update PR is ready for review. No vulnerability is claimed resolved by preparation.",
        ]
    )
    content = "\n".join(lines) + "\n"
    digest = hashlib.sha256(content.encode()).hexdigest()
    return f"{START}\n<!-- sha256:{digest} -->\n{content}{END}\n"


def replace_description(existing: str, proposed: str) -> str:
    """Preserve hand-written text outside the verified generated section."""
    if existing.count(START) != 1 or existing.count(END) != 1:
        raise ValueError("Existing PR has no unique automation description section")
    prefix, rest = existing.split(START)
    section, suffix = rest.split(END)
    # Browser edits may normalize all newlines while leaving generated text intact.
    normalized = section.replace("\r\n", "\n")
    header, content = normalized.lstrip("\n").split("\n", 1)
    digest = hashlib.sha256(content.encode()).hexdigest()
    if header != f"<!-- sha256:{digest} -->":
        raise ValueError(
            "Existing PR description contains manual edits inside the generated section"
        )
    return prefix + proposed.rstrip("\n") + suffix
