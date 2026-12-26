"""Targeted remediation and descriptions without package registry operations."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import remediation
from test_audit_report import module, report, write_project


class PlanningTests(unittest.TestCase):
    def test_multiple_modules_combined_and_optional_updates_omitted(self):
        value = report()
        value["modules"] += [
            module("services/second"),
            module("services/optional", "low"),
        ]
        planned = remediation.plan(value)
        self.assertEqual(
            [m["path"] for m, _ in planned], ["services/ui", "services/second"]
        )
        self.assertEqual(planned[0][1], [{"package": "sample", "target": "1.0.1"}])

    def test_transitive_remediation_updates_the_explicit_parent(self):
        value = report()
        value["modules"][0]["findings"][0]["type"] = "transitive"
        value["modules"][0]["findings"][0]["remediation"]["package"] = "parent"
        self.assertEqual(remediation.plan(value)[0][1][0]["package"], "parent")

    def test_no_fix_does_not_invent_a_target(self):
        self.assertEqual(remediation.plan(report(fix=False)), [])

    def test_unknown_ecosystem_and_conflicting_targets_fail(self):
        value = report()
        value["modules"][0]["ecosystem"] = "future"
        with self.assertRaises(ValueError):
            remediation.plan(value)
        value = report()
        other = copy.deepcopy(value["modules"][0]["findings"][0])
        other["remediation"]["target"] = "3.0.0"
        value["modules"][0]["findings"].append(other)
        with self.assertRaises(ValueError):
            remediation.plan(value)

    def test_path_and_package_validation(self):
        with self.assertRaises(ValueError):
            remediation.module_directory(Path.cwd(), {"path": "../outside"})
        value = report()
        value["modules"][0]["findings"][0]["remediation"]["package"] = "--force"
        # npm accepts hyphens inside names, but an argument must never be an option.
        with self.assertRaises(ValueError):
            remediation.plan(value)

    def test_npm_uses_target_and_disables_scripts_and_audits(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_project(directory)
            environment = {
                "PATH": "package-manager-path",
                "PACKAGE_REGISTRY": "example",
            }
            with patch.object(remediation.subprocess, "run") as run:
                remediation.apply_npm(
                    directory,
                    [{"package": "sample", "target": "1.0.1"}],
                    environment,
                )
            arguments = run.call_args.args[0]
            self.assertIn("sample@1.0.1", arguments)
            self.assertIn("--ignore-scripts", arguments)
            self.assertIn("--no-audit", arguments)
            self.assertNotIn("--force", arguments)
            self.assertEqual(run.call_args.kwargs["env"], environment)

    def test_boolean_fix_resolves_with_a_targeted_update(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_project(directory)
            with patch.object(remediation.subprocess, "run") as run:
                remediation.apply_npm(
                    directory, [{"package": "sample", "target": None}]
                )
            self.assertEqual(run.call_args.args[0][1:3], ["update", "sample"])


class DescriptionTests(unittest.TestCase):
    def test_description_uses_actual_lockfile_versions_and_deduplicates_advisory(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_project(directory, "1.0.0")
            before = remediation.inventory(directory)
            write_project(directory, "2.3.4")
            after = remediation.inventory(directory)
        value = report()
        value["modules"] += [
            module("services/second"),
            module("services/unfixed", fix=False),
        ]
        entries = remediation.dependency_changes(before, after)
        body = remediation.description(
            value, [(value["modules"][0], entries), (value["modules"][1], entries)]
        )
        self.assertIn("| sample | 1.0.0 | 2.3.4 | major | direct | high |", body)
        self.assertNotIn(
            "| 1.0.1 |", body
        )  # Suggested target is not the actual update.
        self.assertEqual(body.count("Sample advisory"), 1)
        self.assertIn("GHSA-example", body)
        self.assertIn("services/second", body)
        self.assertIn(
            "Major or nonstandard version change requires compatibility review", body
        )
        self.assertIn("Unresolved: npm / services/unfixed", body)
        self.assertIn("## Result", body)

    def test_transitive_additions_and_removals(self):
        before = [
            {
                "package": "old",
                "version": "1.0.0",
                "location": "node_modules/old",
                "type": "transitive",
            }
        ]
        after = [
            {
                "package": "new",
                "version": "2.0.0",
                "location": "node_modules/new",
                "type": "transitive",
            }
        ]
        changes = remediation.dependency_changes(before, after)
        self.assertEqual({change["update"] for change in changes}, {"added", "removed"})
        self.assertEqual({change["type"] for change in changes}, {"transitive"})

    def test_preserves_manual_text_and_rejects_modified_generated_text(self):
        value = report()
        body = remediation.description(value, [])
        existing = "Human introduction\n" + body + "\nHuman review notes\n"
        proposed = remediation.description(report("moderate"), [])
        replaced = remediation.replace_description(existing, proposed)
        self.assertTrue(replaced.startswith("Human introduction"))
        self.assertTrue(replaced.endswith("Human review notes\n"))
        with self.assertRaises(ValueError):
            remediation.replace_description(
                existing.replace("Application source", "Edited application source"),
                proposed,
            )
        with self.assertRaises(ValueError):
            remediation.replace_description("Handwritten PR", proposed)

    def test_semantic_update_types(self):
        for previous, proposed, expected in (
            ("1.0.0", "1.0.1", "patch"),
            ("1.0.0", "1.1.0", "minor"),
            ("1.0.0", "2.0.0", "major"),
        ):
            self.assertEqual(remediation.update_type(previous, proposed), expected)

    def test_browser_line_endings_preserve_manual_text(self):
        body = remediation.description(report(), [])
        existing = ("Human context\n" + body + "\nHuman review notes\n").replace(
            "\n", "\r\n"
        )
        result = remediation.replace_description(existing, body)
        self.assertTrue(result.startswith("Human context\r\n"))
        self.assertTrue(result.endswith("Human review notes\r\n"))


if __name__ == "__main__":
    unittest.main()
