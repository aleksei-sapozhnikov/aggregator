"""Exercise the required-check trigger and preparation policy."""

import contextlib
import io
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
    def test_pr_and_manual_policy(self):
        for event in ("pull_request", "workflow_dispatch"):
            for severity, expected in (
                (None, True),
                ("low", True),
                ("moderate", False),
                ("critical", False),
            ):
                with self.subTest(event=event, severity=severity):
                    success, _ = audit_result.evaluate(
                        event, report(severity), "success", "skipped", "", ""
                    )
                    self.assertEqual(success, expected)

    def test_schedule_clean_optional_and_unfixable_findings_succeed(self):
        for value in (report(None), report("low"), report("high", fix=False)):
            self.assertTrue(
                audit_result.evaluate("schedule", value, "success", "skipped", "", "")[
                    0
                ]
            )

    def test_schedule_successful_preparation_outcomes(self):
        for outcome in ("created", "updated", "reused"):
            self.assertTrue(
                audit_result.evaluate(
                    "schedule", report(), "success", "success", outcome, URL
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
                        "schedule", report(), "success", job, outcome, url
                    )[0]
                )

    def test_technical_failure_always_fails(self):
        for event in ("schedule", "pull_request", "workflow_dispatch"):
            self.assertFalse(
                audit_result.evaluate(
                    event, report(None), "failure", "skipped", "", ""
                )[0]
            )
            value = report()
            value["errors"] = ["registry unavailable"]
            audit_report.finish(value)
            self.assertFalse(
                audit_result.evaluate(
                    event, value, "success", "success", "created", URL
                )[0]
            )

    def test_summary_warns_for_unresolved_and_lists_pr_url(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            content = audit_result.summary(
                report(fix=False), "Completed", "reused", URL
            )
        self.assertIn("::warning::", stream.getvalue())
        self.assertIn("Unresolved: no available fix", content)
        self.assertIn(URL, content)
        self.assertIn("GHSA-example", content)

    def test_missing_report_fails_and_writes_summary(self):
        with tempfile.TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            with (
                patch.object(
                    sys,
                    "argv",
                    ["audit_result", "--report", str(Path(temporary) / "missing")],
                ),
                patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
            ):
                self.assertEqual(audit_result.main(), 1)
            self.assertIn("Technical error", summary.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
