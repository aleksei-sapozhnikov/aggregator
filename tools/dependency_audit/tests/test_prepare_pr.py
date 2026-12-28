"""Exercise targeted update preparation and the generated PR description."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import prepare_pr


def finding(fix, *via):
    return {"severity": "high", "fixAvailable": fix, "via": list(via)}


class PreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "ui"
        self.project.mkdir()
        (self.project / "package.json").write_text(
            '{"dependencies":{"direct":"^1.0.0"}}', encoding="utf-8"
        )
        self.lock({"direct": "1.4.0", "transitive": "1.1.0"})

    def lock(self, versions):
        packages = {
            f"node_modules/{name}": {"version": version}
            for name, version in versions.items()
        }
        (self.project / "package-lock.json").write_text(
            json.dumps({"packages": packages}), encoding="utf-8"
        )

    def test_targets_only_reported_dependencies_without_running_an_audit(self):
        advisory = {
            "title": "Example vulnerability",
            "url": "https://github.com/advisories/GHSA-abcd-1234-efgh",
        }
        report = {
            "ui": {
                "direct": finding({"name": "direct", "version": "2.0.0"}, advisory),
                "transitive": finding(True),
                "manual": finding(False),
            }
        }

        def npm(command, *, cwd, check):
            self.assertEqual(cwd, self.project)
            self.assertTrue(check)
            if command[1] == "install":
                self.lock({"direct": "2.0.0", "transitive": "1.2.3"})

        with (
            patch.object(prepare_pr.subprocess, "run", side_effect=npm) as run,
            patch.object(
                prepare_pr.subprocess,
                "check_output",
                return_value="ui/package-lock.json\0",
            ),
        ):
            changed, body = prepare_pr.prepare(self.root, report)
        self.assertEqual(changed, {"ui/package-lock.json"})
        self.assertEqual(
            [call.args[0][1:] for call in run.call_args_list],
            [
                ["update", "transitive", *prepare_pr.NPM_FLAGS],
                ["install", "direct@2.0.0", "--save-exact", *prepare_pr.NPM_FLAGS],
            ],
        )
        self.assertIn("--no-audit", prepare_pr.NPM_FLAGS)
        self.assertIn("direct | 1.4.0 | 2.0.0 | **Major version update**", body)
        self.assertIn("transitive | 1.1.0 | 1.2.3", body)
        self.assertIn(advisory["url"], body)
        self.assertIn(advisory["title"], body)
        self.assertIn("npm reported no automatic remediation", body)

    def test_no_supported_remediation_never_runs_a_package_manager(self):
        with (
            patch.object(prepare_pr.subprocess, "run") as run,
            patch.object(prepare_pr.subprocess, "check_output", return_value=""),
        ):
            files, body = prepare_pr.prepare(
                self.root,
                {
                    "ui": {
                        "manual": finding(False),
                        "indirect": finding({"name": "indirect", "version": "2.0.0"}),
                    }
                },
            )
        run.assert_not_called()
        self.assertFalse(files)
        self.assertIn("not a direct dependency", body)

    def test_prepare_fails_if_npm_fails_or_produces_no_changes(self):
        report = {"ui": {"direct": finding(True)}}
        with (
            patch.object(prepare_pr.subprocess, "check_output", return_value=""),
            patch.object(
                prepare_pr,
                "npm_update",
                side_effect=subprocess.CalledProcessError(1, "npm"),
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            prepare_pr.prepare(self.root, report)
        with (
            patch.object(prepare_pr.subprocess, "check_output", return_value=""),
            patch.object(prepare_pr, "npm_update"),
            self.assertRaisesRegex(ValueError, "no dependency file changes"),
        ):
            prepare_pr.prepare(self.root, report)

    def test_unexpected_file_changes_stop_preparation(self):
        with (
            patch.object(prepare_pr, "npm_update"),
            patch.object(
                prepare_pr.subprocess,
                "check_output",
                return_value="ui/package-lock.json\0ui/src/app.ts\0",
            ),
            self.assertRaisesRegex(ValueError, "ui/src/app.ts"),
        ):
            prepare_pr.prepare(self.root, {"ui": {"direct": finding(True)}})

    def test_unsafe_package_specs_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsafe npm update target"):
            prepare_pr.plan_updates(self.project, {"--force": finding(True)})
