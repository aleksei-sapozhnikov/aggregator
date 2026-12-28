"""Exercise the required-check trigger and preparation policy."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import audit_report
import audit_result
from test_audit_report import report

URL = "https://github.com/example/repo/pull/1"


class ResultTests(unittest.TestCase):
    def test_check_policy(self):
        for severity, expected in (
            (None, True),
            ("low", True),
            ("moderate", False),
            ("critical", False),
        ):
            with self.subTest(severity=severity):
                success, _ = audit_result.evaluate(
                    "check", report(severity), "success", "skipped", "", ""
                )
                self.assertEqual(success, expected)

    def test_schedule_clean_optional_and_unfixable_findings_succeed(self):
        for value in (report(None), report("low"), report("high", fix=False)):
            self.assertTrue(
                audit_result.evaluate(
                    "maintenance", value, "success", "skipped", "", ""
                )[0]
            )

    def test_schedule_successful_preparation_outcomes(self):
        for outcome in ("created", "updated", "reused"):
            self.assertTrue(
                audit_result.evaluate(
                    "maintenance", report(), "success", "success", outcome, URL
                )[0]
            )

    def test_schedule_failed_skipped_or_incomplete_preparation_fails(self):
        for job, outcome, url in (
            ("failure", "could-not-prepare", ""),
            ("skipped", "", ""),
            ("success", "", ""),
            ("success", "updated", ""),
            ("failure", "updated", URL),
        ):
            with self.subTest(job=job, outcome=outcome):
                self.assertFalse(
                    audit_result.evaluate(
                        "maintenance", report(), "success", job, outcome, url
                    )[0]
                )

    def test_technical_failure_always_fails(self):
        for mode in ("maintenance", "check"):
            self.assertFalse(
                audit_result.evaluate(mode, report(None), "failure", "skipped", "", "")[
                    0
                ]
            )
            value = report()
            value["errors"] = ["registry unavailable"]
            audit_report.finish(value)
            self.assertFalse(
                audit_result.evaluate(
                    mode, value, "success", "success", "created", URL
                )[0]
            )

    def test_summary_warns_for_unresolved_and_lists_pr_url(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            content = audit_result.summary(
                report(fix=False), "Completed", "reused", URL
            )
        self.assertEqual(stream.getvalue(), "")
        self.assertIn(
            "Unresolved: no available fix", audit_result.warnings(report(fix=False))[0]
        )
        self.assertIn("Unresolved: no available fix", content)
        self.assertIn(URL, content)
        self.assertIn("GHSA-example", content)

    def test_missing_report_fails_and_writes_portable_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = Path(temporary) / "result.json"
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "audit_result",
                        "--report",
                        str(Path(temporary) / "missing"),
                        "--result",
                        str(result),
                        "--mode",
                        "check",
                        "--audit-status",
                        "success",
                    ],
                ),
                patch.dict(os.environ, {}, clear=True),
            ):
                self.assertEqual(audit_result.main(), 1)
            value = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(value["success"])
            self.assertIn("Technical error", value["summary"])
            self.assertTrue(value["warnings"])

    def test_cli_uses_explicit_inputs_and_ignores_ci_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, result = root / "report.json", root / "result.json"
            audit_report.write_json(source, report(None))
            environment = {
                "GITHUB_EVENT_NAME": "schedule",
                "AUDIT_JOB": "failure",
                "GITHUB_OUTPUT": str(root / "outputs"),
                "GITHUB_STEP_SUMMARY": str(root / "summary"),
            }
            with (
                patch.dict(os.environ, environment, clear=True),
                patch.object(
                    sys,
                    "argv",
                    [
                        "audit_result",
                        "--report",
                        str(source),
                        "--result",
                        str(result),
                        "--mode",
                        "check",
                        "--audit-status",
                        "success",
                    ],
                ),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(audit_result.main(), 0)
            value = json.loads(result.read_text(encoding="utf-8"))
            self.assertTrue(value["success"])
            self.assertEqual(value["warnings"], [])
            self.assertNotIn("::warning::", output.getvalue())
            self.assertFalse((root / "outputs").exists())
            self.assertFalse((root / "summary").exists())

    def test_cli_maintenance_result_and_warning_text_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, result = (
                Path(temporary) / "report.json",
                Path(temporary) / "result.json",
            )
            audit_report.write_json(source, report())
            detail = "Preparation failed: 25%\nRetry manually"
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(
                    sys,
                    "argv",
                    [
                        "audit_result",
                        "--report",
                        str(source),
                        "--result",
                        str(result),
                        "--mode",
                        "maintenance",
                        "--audit-status",
                        "success",
                        "--preparation-status",
                        "failure",
                        "--preparation-detail",
                        detail,
                    ],
                ),
            ):
                self.assertEqual(audit_result.main(), 1)
            self.assertIn(
                detail, json.loads(result.read_text(encoding="utf-8"))["warnings"]
            )


if __name__ == "__main__":
    unittest.main()
