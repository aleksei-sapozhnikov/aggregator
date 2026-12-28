"""Prepare targeted npm updates from a previous audit and write a PR body."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from check_npm import npm_command, repo_root

PACKAGE = re.compile(
    r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*", re.IGNORECASE
)
VERSION = re.compile(r"([0-9]+)\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.+-]+)?")
SECTIONS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)
NPM_FLAGS = ("--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund")
DEPENDENCY_FILES = ("package.json", "package-lock.json")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def lock_versions(project: Path) -> dict[str, str]:
    lock = read_json(project / "package-lock.json")
    return {
        path: entry["version"]
        for path, entry in lock["packages"].items()
        if path.startswith("node_modules/") and "version" in entry
    }


def plan_updates(project: Path, findings: dict) -> tuple[dict, dict]:
    manifest = read_json(project / "package.json")
    direct = {name for section in SECTIONS for name in manifest.get(section, {})}
    updates = {}
    manual = {}
    for name, finding in findings.items():
        fix = finding["fixAvailable"]
        if fix is False:
            manual[name] = "npm reported no automatic remediation"
            continue
        package, target = (name, None) if fix is True else (fix["name"], fix["version"])
        if not PACKAGE.fullmatch(package) or (
            target is not None and not VERSION.fullmatch(target)
        ):
            raise ValueError(f"Unsafe npm update target for {name}")
        if target is not None and package not in direct:
            manual[name] = (
                f"npm proposed {package}@{target}, which is not a direct dependency"
            )
            continue
        previous = updates.get(package)
        if previous and target and previous != target:
            raise ValueError(
                f"Conflicting npm update targets for {package}: {previous}, {target}"
            )
        updates[package] = target or previous
    return updates, manual


def npm_update(project: Path, *arguments: str) -> None:
    subprocess.run([npm_command(), *arguments, *NPM_FLAGS], cwd=project, check=True)


def dependency_changes(before: dict, after: dict) -> list[tuple[str, str, str]]:
    return sorted(
        {
            (
                path.rsplit("node_modules/", 1)[-1],
                before.get(path, "—"),
                after.get(path, "—"),
            )
            for path in before.keys() | after.keys()
            if before.get(path) != after.get(path)
        }
    )


def escape(value: object) -> str:
    return re.sub(r"([\\`*_[\]<>|@~])", r"\\\1", " ".join(str(value).split()))


def describe(project: str, changes: list, findings: dict, manual: dict) -> list[str]:
    lines = ["", f"### {escape(project)}", ""]
    if changes:
        lines.extend(
            [
                "| Dependency | Previous | Proposed | Review |",
                "| --- | --- | --- | --- |",
            ]
        )
        for name, old, new in changes:
            old_version, new_version = VERSION.fullmatch(old), VERSION.fullmatch(new)
            major = old_version and new_version and old_version[1] != new_version[1]
            warning = "**Major version update**" if major else ""
            lines.append(
                f"| {escape(name)} | {escape(old)} | {escape(new)} | {warning} |"
            )
        lines.append("")

    for name, finding in sorted(findings.items()):
        note = f" — {escape(manual[name])}" if name in manual else ""
        lines.append(f"- **{escape(name)}** ({escape(finding['severity'])}){note}")
        entries = set()
        for advisory in finding["via"]:
            url = advisory.get("url", "")
            identifier = re.search(r"(?:GHSA-[\w-]+|CVE-\d+-\d+)", str(url))
            reference = (
                identifier[0] if identifier else str(advisory.get("source", "Advisory"))
            )
            if isinstance(url, str) and re.fullmatch(r"https://[^\s<>()]+", url):
                reference = f"[{escape(reference)}](<{url}>)"
            title = escape(advisory.get("title", ""))
            entries.add(f"  - {reference} {title}".rstrip())
        lines.extend(sorted(entries))
    return lines


def prepare(root: Path, report: dict) -> tuple[set[str], str]:
    lines = [
        "Proposed dependency updates for blocking npm audit findings.",
        "The dependency audit and PR checks must confirm remediation.",
    ]
    allowed = set()
    attempted = False
    for path, findings in sorted(report.items()):
        project = (root / path).resolve()
        if not project.is_relative_to(root):
            raise ValueError(f"npm project is outside the checkout: {path}")
        updates, manual = plan_updates(project, findings)
        changes = []
        if updates:
            allowed.update(
                (project / file).relative_to(root).as_posix()
                for file in DEPENDENCY_FILES
            )
            before = lock_versions(project)
            within_range = [name for name, target in updates.items() if target is None]
            if within_range:
                npm_update(project, "update", *sorted(within_range))
            for name, target in sorted(updates.items()):
                if target is not None and before.get(f"node_modules/{name}") != target:
                    npm_update(project, "install", f"{name}@{target}", "--save-exact")
            changes = dependency_changes(before, lock_versions(project))
            attempted = True
            changed_names = {name for name, _, _ in changes}
            for name, finding in findings.items():
                if name in manual:
                    continue
                fix = finding["fixAvailable"]
                target_name = name if fix is True else fix["name"]
                if target_name not in changed_names:
                    manual[name] = (
                        f"npm did not change a locked version of {target_name}"
                    )
        lines.extend(describe(path, changes, findings, manual))
    body = "\n".join(lines) + "\n"
    print(body)
    changed = set(
        subprocess.check_output(
            ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD"],
            cwd=root,
            text=True,
            encoding="utf-8",
        )
        .rstrip("\0")
        .split("\0")
    ) - {""}
    if changed - allowed:
        raise ValueError(
            f"Unexpected file changes: {', '.join(sorted(changed - allowed))}"
        )
    if attempted and not changed:
        raise ValueError(
            "npm produced no dependency file changes for the proposed updates"
        )
    return changed, body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--body", type=Path, required=True)
    args = parser.parse_args()
    root = repo_root()
    try:
        changed, body = prepare(root, read_json(args.report))
        if changed:
            subprocess.run(["git", "add", "--", *sorted(changed)], cwd=root, check=True)
            args.body.write_text(body, encoding="utf-8")
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as error:
        print(f"Dependency update preparation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
