"""Run real child Python processes using synthetic audit reports only."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import audit_report
import check_deps
from test_audit_report import SHA, report


class DependencyRunnerTests(unittest.TestCase):
    def test_child_output_and_continuation_on_technical_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            checks = []
            for index, status in enumerate(("error", "clean", "findings")):
                value = report(None if status == "clean" else "high")
                if status == "error":
                    value["errors"] = ["synthetic error"]
                    audit_report.finish(value)
                fixture = directory / f"{index}.json"
                audit_report.write_json(fixture, value)
                script = directory / f"check{index}.py"
                script.write_text(
                    "import shutil, sys\nfrom pathlib import Path\n"
                    f"print('output {index}')\nprint('error {index}', file=sys.stderr)\n"
                    f"shutil.copyfile({str(fixture)!r}, sys.argv[sys.argv.index('--report') + 1])\n"
                    f"raise SystemExit({2 if status == 'error' else 0})\n",
                    encoding="utf-8",
                )
                checks.append(("npm", str(script)))
            code = (
                "import sys\nfrom pathlib import Path\n"
                f"sys.path.insert(0, {str(Path(check_deps.__file__).parent)!r})\n"
                "from check_deps import collect_reports\nfrom audit_report import exit_code\n"
                f"checks = tuple((name, Path(path)) for name, path in {checks!r})\n"
                f"raise SystemExit(exit_code(collect_reports(checks, {SHA!r}, 'moderate'), True))\n"
            )
            result = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        self.assertEqual(result.returncode, 2)
        for index in range(3):
            self.assertIn(f"output {index}", result.stdout)
            self.assertIn(f"error {index}", result.stderr)
        self.assertIn("npm: clean", result.stdout)
        self.assertIn("npm: findings", result.stdout)

    def test_start_error_does_not_stop_next_check(self):
        with patch.object(
            check_deps.subprocess,
            "run",
            side_effect=[OSError("cannot start"), subprocess.CompletedProcess([], 0)],
        ) as run:
            # A missing report from the second child is also a technical error.
            value = check_deps.collect_reports(
                (("npm", Path("broken")), ("npm", Path("next"))), SHA, "moderate"
            )
        self.assertEqual(run.call_count, 2)
        self.assertEqual(value["status"], "error")
        self.assertIn("cannot start", value["errors"][0])

    def test_cli_preserves_local_failure_and_explicit_reporting_mode(self):
        for reporting in (False, True):
            arguments = ["check_deps", *(["--reporting"] if reporting else [])]
            with (
                patch.object(sys, "argv", arguments),
                patch.object(check_deps, "collect_reports", return_value=report()),
                patch.object(check_deps.subprocess, "check_output", return_value=SHA),
            ):
                self.assertEqual(check_deps.main(), 0 if reporting else 1)

    def test_cli_serializes_status_without_writing_ci_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "report.json"
            ci_output = Path(temporary) / "outputs"
            with (
                patch.dict(os.environ, {"GITHUB_OUTPUT": str(ci_output)}, clear=True),
                patch.object(
                    sys,
                    "argv",
                    [
                        "check_deps",
                        "--reporting",
                        "--report",
                        str(destination),
                    ],
                ),
                patch.object(check_deps, "collect_reports", return_value=report()),
                patch.object(check_deps.subprocess, "check_output", return_value=SHA),
            ):
                self.assertEqual(check_deps.main(), 0)
            value = json.loads(destination.read_text(encoding="utf-8"))
            self.assertEqual(value["status"], "findings")
            self.assertTrue(value["actionable"])
            self.assertFalse(ci_output.exists())


if __name__ == "__main__":
    unittest.main()
