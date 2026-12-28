"""Exercise npm audit status, reporting, and failure handling without a registry."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import check_npm


def response(findings):
    return {
        "auditReportVersion": 2,
        "vulnerabilities": findings,
        "metadata": {"vulnerabilities": {"total": len(findings)}},
    }


def finding(severity, fix, *via):
    return {"severity": severity, "fixAvailable": fix, "via": list(via)}


class AuditTests(unittest.TestCase):
    def test_threshold_selects_blocking_findings_and_keeps_linked_advisories(self):
        advisory = {"source": 123, "title": "Example advisory"}
        data = response(
            {
                "parent": finding("high", True, "child"),
                "child": finding("moderate", False, advisory),
            }
        )
        blocking = check_npm.blocking_findings(data, 1, "high")
        self.assertEqual(set(blocking), {"parent"})
        self.assertEqual(blocking["parent"]["via"], [advisory])
        self.assertEqual(
            set(check_npm.blocking_findings(data, 1, "moderate")), {"parent", "child"}
        )

    def test_incomplete_audit_is_a_technical_error(self):
        for data, code in (
            ({}, 0),
            (response({}), 1),
            (response({"pkg": finding("other", False)}), 0),
        ):
            with self.subTest(data=data, code=code), self.assertRaises(ValueError):
                check_npm.blocking_findings(data, code, "moderate")

    def test_npm_command_errors_are_not_parsed_as_clean(self):
        for code, stdout in (
            (0, ""),
            (0, "not JSON"),
            (0, "[]"),
            (1, '{"error":{}}'),
            (2, "{}"),
        ):
            with (
                self.subTest(code=code, stdout=stdout),
                patch.object(
                    check_npm.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(
                        [], code, stdout, "stderr"
                    ),
                ),
                self.assertRaises(ValueError),
            ):
                check_npm.run_json(["npm", "audit"], Path("."))

    def test_checks_continue_after_errors_and_audit_each_project_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            projects = [root / "first", root / "second"]
            with (
                patch.object(check_npm, "npm_projects", return_value=projects),
                patch.object(check_npm.subprocess, "run") as install,
                patch.object(
                    check_npm,
                    "run_json",
                    side_effect=[
                        ValueError("bad JSON"),
                        (0, {}),
                        (1, response({"pkg": finding("high", False)})),
                        (0, {}),
                    ],
                ) as run,
            ):
                status, report = check_npm.audit(
                    root, "moderate", prepare_environment=True
                )
        self.assertEqual(status, 2)
        self.assertEqual(set(report), {"second"})
        self.assertEqual(install.call_count, 2)
        self.assertIn("--no-audit", install.call_args.args[0])
        self.assertEqual(
            [call.args[0][1] for call in run.call_args_list], ["audit", "outdated"] * 2
        )

    def test_outdated_suggestions_are_informational(self):
        with (
            patch.object(check_npm, "npm_projects", return_value=[Path("ui")]),
            patch.object(
                check_npm,
                "run_json",
                side_effect=[
                    (0, response({})),
                    (1, {"pkg": {"wanted": "1.2.0", "latest": "2.0.0"}}),
                ],
            ),
        ):
            self.assertEqual(check_npm.audit(Path("."), "moderate"), (0, {}))
