"""Audit contract tests with npm responses supplied entirely by fixtures."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import audit_report
import check_deps
import check_npm

SHA = "a" * 40


def module(path="services/ui", severity="high", fix=True):
    return {
        "ecosystem": "npm",
        "path": path,
        "dependencies": [
            {
                "package": "sample",
                "version": "1.0.0",
                "location": "node_modules/sample",
                "type": "direct",
            }
        ],
        "findings": [
            {
                "package": "sample",
                "versions": ["1.0.0"],
                "type": "direct",
                "severity": severity,
                "advisories": [
                    {
                        "title": "Sample advisory",
                        "id": "GHSA-example",
                        "url": "https://github.com/advisories/GHSA-example",
                    }
                ],
                "remediation": {
                    "package": "sample",
                    "target": "1.0.1",
                    "major": False,
                    "strategy": "explicit",
                }
                if fix
                else None,
            }
        ],
        "updates": [],
    }


def report(severity="high", fix=True):
    value = audit_report.new_report(SHA)
    if severity:
        value["modules"] = [module(severity=severity, fix=fix)]
    return audit_report.finish(value)


def raw_audit(severity=None, fix=True):
    vulnerabilities = {}
    counts = {key: 0 for key in (*audit_report.SEVERITY_ORDER, "total")}
    if severity:
        vulnerabilities["sample"] = {
            "severity": severity,
            "isDirect": True,
            "nodes": ["node_modules/sample"],
            "via": [
                {
                    "source": 123,
                    "title": "Sample advisory",
                    "severity": severity,
                    "url": "https://github.com/advisories/GHSA-example",
                }
            ],
            "fixAvailable": fix,
        }
        counts[severity] = counts["total"] = 1
    return {
        "auditReportVersion": 2,
        "vulnerabilities": vulnerabilities,
        "metadata": {"vulnerabilities": counts},
    }


def write_project(directory, version="1.0.0"):
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"dependencies": {"sample": version}}
    (directory / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (directory / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {"": manifest, "node_modules/sample": {"version": version}},
            }
        ),
        encoding="utf-8",
    )


class ReportTests(unittest.TestCase):
    def test_round_trip_and_classification(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            for severity, expected in (
                (None, "clean"),
                ("low", "clean"),
                ("moderate", "findings"),
                ("critical", "findings"),
            ):
                with self.subTest(severity=severity):
                    value = report(severity)
                    audit_report.write_json(path, value)
                    self.assertEqual(audit_report.read_report(path), value)
                    self.assertEqual(value["status"], expected)
                    self.assertEqual(audit_report.exit_code(value, True), 0)
                    self.assertEqual(
                        audit_report.exit_code(value, False),
                        int(expected == "findings"),
                    )

    def test_errors_fail_both_modes(self):
        value = report()
        value["errors"].append("registry unavailable")
        audit_report.finish(value)
        self.assertEqual(value["status"], "error")
        for reporting in (True, False):
            self.assertEqual(audit_report.exit_code(value, reporting), 2)

    def test_incomplete_and_inconsistent_reports_are_rejected(self):
        values = [
            {},
            {**report(), "commit": ""},
            {**report(), "status": "clean"},
            {**report(), "actionable": False},
        ]
        missing = report()
        del missing["modules"][0]["findings"][0]["remediation"]
        values.append(missing)
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                audit_report.validate(value)

    def test_invalid_report_field_types_are_rejected(self):
        for key in ("modules", "errors"):
            value = {**report(), key: None}
            with self.subTest(key=key), self.assertRaises(TypeError):
                audit_report.validate(value)
        for key in ("dependencies", "findings", "updates", "ecosystem", "path"):
            value = report()
            value["modules"][0][key] = None
            with self.subTest(key=key), self.assertRaises(TypeError):
                audit_report.validate(value)


class NpmTests(unittest.TestCase):
    def test_clean_and_findings_with_advisory_and_remediation(self):
        dependencies = module()["dependencies"]
        self.assertEqual(check_npm.parse_audit(raw_audit(), dependencies, 0), [])
        value = check_npm.parse_audit(
            raw_audit(
                "moderate",
                {"name": "sample", "version": "2.0.0", "isSemVerMajor": True},
            ),
            dependencies,
            1,
        )[0]
        self.assertEqual(value["versions"], ["1.0.0"])
        self.assertEqual(value["advisories"][0]["id"], "GHSA-example")
        self.assertEqual(value["remediation"]["target"], "2.0.0")
        self.assertTrue(value["remediation"]["major"])

    def test_transitive_and_linked_findings(self):
        dependencies = module()["dependencies"]
        data = raw_audit("low", False)
        data["vulnerabilities"]["sample"]["isDirect"] = False
        value = check_npm.parse_audit(data, dependencies, 1)[0]
        self.assertEqual(value["type"], "transitive")
        self.assertIsNone(value["remediation"])
        data["vulnerabilities"]["sample"]["via"] = ["absent"]
        with self.assertRaises(ValueError):
            check_npm.parse_audit(data, dependencies, 1)

    def test_partial_audit_responses_never_pass(self):
        cases = [
            {},
            {"vulnerabilities": {}},
            raw_audit(),
            raw_audit("high"),
            raw_audit("high"),
            raw_audit("high"),
        ]
        cases[2]["metadata"]["vulnerabilities"]["total"] = 1
        del cases[3]["vulnerabilities"]["sample"]["fixAvailable"]
        cases[4]["vulnerabilities"]["sample"]["severity"] = "unknown"
        cases[5]["vulnerabilities"]["sample"]["nodes"] = ["node_modules/missing"]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                check_npm.parse_audit(value, module()["dependencies"], 0)
        with self.assertRaises(ValueError):
            check_npm.parse_audit(raw_audit(), [], 1)
        invalid = raw_audit("high")
        invalid["vulnerabilities"]["sample"]["via"][0]["title"] = {"invalid": "title"}
        with self.assertRaises(ValueError):
            check_npm.parse_audit(invalid, module()["dependencies"], 1)

    def test_missing_malformed_and_error_command_responses(self):
        for code, stdout in (
            (0, ""),
            (0, "not JSON"),
            (0, "[]"),
            (0, '{"error": {"code": "oops"}}'),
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

    def test_outdated_is_informational_but_incomplete_is_error(self):
        value = {"sample": {"current": "1.0.0", "wanted": "1.0.1", "latest": "2.0.0"}}
        self.assertEqual(check_npm.parse_outdated(value, 1)[0]["latest"], "2.0.0")
        self.assertEqual(check_npm.parse_outdated({}, 0), [])
        for data, code in (({}, 1), ({"sample": {}}, 1), ({"sample": None}, 0)):
            with self.assertRaises(ValueError):
                check_npm.parse_outdated(data, code)

    def test_audits_each_module_once_even_on_technical_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("first", "second"):
                write_project(root / name)
            with patch.object(
                check_npm,
                "run_json",
                side_effect=[
                    ValueError("bad JSON"),
                    (0, {}),
                    (1, raw_audit("high")),
                    (0, {}),
                ],
            ) as run:
                value = check_npm.audit(root, audit_report.new_report(SHA))
            self.assertEqual(run.call_count, 4)
            self.assertEqual(
                [call.args[0][1] for call in run.call_args_list],
                ["audit", "outdated", "audit", "outdated"],
            )
            self.assertEqual(value["status"], "error")
            self.assertEqual(len(value["modules"][1]["findings"]), 1)

    def test_inventory_requires_complete_consistent_lockfile(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_project(root)
            self.assertEqual(check_npm.inventory(root), module()["dependencies"])
            (root / "package.json").write_text(
                '{"dependencies":{"sample":"2.0.0"}}', encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                check_npm.inventory(root)

    def test_explicit_environment_preparation_does_not_duplicate_audits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_project(root / "ui")
            with (
                patch.object(check_npm.subprocess, "run") as install,
                patch.object(
                    check_npm, "run_json", side_effect=[(0, raw_audit()), (0, {})]
                ) as run,
            ):
                value = check_npm.audit(root, audit_report.new_report(SHA), True)
            self.assertEqual(value["status"], "clean")
            self.assertEqual(install.call_count, 1)
            self.assertEqual(
                install.call_args.args[0][1:],
                ["ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            )
            self.assertEqual(run.call_count, 2)


class CollectionTests(unittest.TestCase):
    def test_missing_reports_and_failed_checks_do_not_stop_other_checks(self):
        calls = []

        def run(arguments, **_kwargs):
            calls.append(arguments)
            path = Path(arguments[arguments.index("--report") + 1])
            if len(calls) == 1:
                return subprocess.CompletedProcess([], 0)
            audit_report.write_json(path, report())
            return subprocess.CompletedProcess([], 0)

        with patch.object(check_deps.subprocess, "run", side_effect=run):
            value = check_deps.collect_reports(
                (("npm", Path("one")), ("npm", Path("two"))), SHA, "moderate"
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(value["status"], "error")
        self.assertEqual(len(value["modules"]), 1)

    def test_findings_are_successful_execution(self):
        def run(arguments, **_kwargs):
            audit_report.write_json(
                Path(arguments[arguments.index("--report") + 1]), report()
            )
            return subprocess.CompletedProcess([], 0)

        with patch.object(check_deps.subprocess, "run", side_effect=run):
            value = check_deps.collect_reports((("npm", Path("one")),), SHA, "moderate")
        self.assertEqual(value["status"], "findings")
        self.assertEqual(audit_report.exit_code(value, True), 0)


if __name__ == "__main__":
    unittest.main()
