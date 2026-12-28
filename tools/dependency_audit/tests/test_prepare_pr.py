"""Use temporary local Git remotes; mock every npm and GitHub operation."""

import copy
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
import check_npm
import prepare_pr
import remediation
from test_audit_report import module, write_project

REPOSITORY = "example/repo"
BOT = "dependency-app[bot]"
EMAIL = f"123+{BOT}@users.noreply.github.com"
URL = "https://github.com/example/repo/pull/1"


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "checkout"
        self.remote = Path(self.temporary.name) / "origin.git"
        subprocess.run(
            ["git", "init", "--bare", str(self.remote)], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "clone", str(self.remote), str(self.root)],
            check=True,
            capture_output=True,
        )
        self.git(
            "config", "core.hooksPath", str(Path(self.temporary.name) / "no-hooks")
        )
        self.git("config", "user.name", "Human")
        self.git("config", "user.email", "human@example.com")
        self.git("switch", "-c", "main")
        write_project(self.root / "services/ui")
        self.git("add", ".")
        self.git("commit", "-m", "Add dependency baseline")
        self.git("push", "origin", "main")
        self.baseline = self.git("rev-parse", "HEAD")
        self.pull = None
        self.posts = 0
        self.patches = 0
        original = prepare_pr.command

        def command(arguments, root):
            if arguments[:3] == ["gh", "api", f"users/{BOT}"]:
                return '{"id":123}'
            if arguments[0] == "gh":
                raise AssertionError("Unexpected live GitHub operation")
            return original(arguments, root)

        def api(_root, repository, endpoint, method="GET", payload=None):
            self.assertEqual(repository, REPOSITORY)
            if endpoint.startswith("pulls?"):
                return [copy.deepcopy(self.pull)] if self.pull else []
            if method == "POST":
                self.posts += 1
                self.assertIsNone(self.pull)
                self.pull = {
                    "number": 1,
                    "html_url": URL,
                    "state": "open",
                    "body": payload["body"],
                    "base": {"ref": "main"},
                    "head": {
                        "ref": prepare_pr.BRANCH,
                        "repo": {"full_name": REPOSITORY},
                    },
                }
            if method == "PATCH":
                self.patches += 1
                self.pull["body"] = payload["body"]
            self.pull["head"]["sha"] = self.remote_head()
            return copy.deepcopy(self.pull)

        def apply(directory, operations):
            for operation in operations:
                write_project(directory, operation["target"] or "1.0.1")

        for patcher in (
            patch.object(prepare_pr, "command", side_effect=command),
            patch.object(prepare_pr, "api", side_effect=api),
            patch.dict(
                remediation.REMEDIATORS,
                {
                    "npm": (
                        remediation.plan_npm,
                        apply,
                        check_npm.inventory,
                        ("package.json", "package-lock.json"),
                    )
                },
            ),
            patch.object(
                check_npm,
                "run_json",
                side_effect=AssertionError("Audit must not repeat"),
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def git(self, *arguments):
        return subprocess.check_output(
            ["git", *arguments], cwd=self.root, text=True, stderr=subprocess.PIPE
        ).strip()

    def remote_head(self):
        return subprocess.check_output(
            [
                "git",
                "--git-dir",
                str(self.remote),
                "rev-parse",
                f"refs/heads/{prepare_pr.BRANCH}",
            ],
            text=True,
        ).strip()

    def report(self, target="1.0.1"):
        value = audit_report.new_report(self.baseline)
        value["modules"] = [module()]
        value["modules"][0]["findings"][0]["remediation"]["target"] = target
        return audit_report.finish(value)

    def prepare(self, value=None):
        return prepare_pr.prepare(self.root, value or self.report(), REPOSITORY, BOT)

    def test_create_and_reuse_one_pr(self):
        result = self.prepare()
        self.assertEqual(result["outcome"], "created")
        self.assertEqual(result["url"], URL)
        first_head = self.remote_head()
        self.git("switch", "--detach", self.baseline)
        result = self.prepare()
        self.assertEqual(result["outcome"], "reused")
        self.assertEqual(self.remote_head(), first_head)
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.patches, 1)

    def test_multiple_modules_share_one_update_pr(self):
        write_project(self.root / "services/second")
        self.git("add", ".")
        self.git("commit", "-m", "Add second module")
        self.baseline = self.git("rev-parse", "HEAD")
        self.git("push", "origin", "HEAD:main")
        value = self.report()
        value["modules"].append(module("services/second"))
        result = self.prepare(value)
        self.assertEqual(result["outcome"], "created")
        self.assertEqual(self.posts, 1)
        self.assertIn("services/ui", self.pull["body"])
        self.assertIn("services/second", self.pull["body"])
        self.assertEqual(self.pull["body"].count("Sample advisory"), 1)
        for path in ("services/ui", "services/second"):
            self.assertEqual(
                check_npm.inventory(self.root / path)[0]["version"], "1.0.1"
            )

    def test_update_appends_history_and_preserves_manual_description(self):
        self.prepare()
        first_head = self.remote_head()
        self.pull["body"] = (
            "Human context\n" + self.pull["body"] + "\nHuman review notes\n"
        )
        self.git("switch", "--detach", self.baseline)
        (self.root / "README.md").write_text("Main advanced\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "Advance main")
        self.baseline = self.git("rev-parse", "HEAD")
        self.git("push", "origin", "HEAD:main")
        result = self.prepare(self.report("1.0.2"))
        self.assertEqual(result["outcome"], "updated")
        self.git("merge-base", "--is-ancestor", first_head, self.remote_head())
        self.assertIn("Human context", self.pull["body"])
        self.assertIn("Human review notes", self.pull["body"])
        self.assertIn("| 1.0.0 | 1.0.2 |", self.pull["body"])
        self.assertEqual(self.posts, 1)

    def test_human_branch_contributions_are_not_overwritten(self):
        self.prepare()
        self.git("config", "user.name", "Human")
        self.git("config", "user.email", "human@example.com")
        write_project(self.root / "services/ui", "1.0.9")
        self.git("add", ".")
        self.git("commit", "-m", "Human dependency adjustment")
        self.git("push", "origin", f"HEAD:{prepare_pr.BRANCH}")
        human_head = self.remote_head()
        self.pull["head"]["sha"] = human_head
        self.git("switch", "--detach", self.baseline)
        with self.assertRaisesRegex(ValueError, "human contributions"):
            self.prepare(self.report("1.0.2"))
        self.assertEqual(self.remote_head(), human_head)

    def test_manual_description_changes_block_unsafe_update(self):
        self.prepare()
        first_head = self.remote_head()
        self.pull["body"] = self.pull["body"].replace(
            "Application source", "Human edit"
        )
        self.git("switch", "--detach", self.baseline)
        with self.assertRaisesRegex(ValueError, "manual edits"):
            self.prepare()
        self.assertEqual(self.remote_head(), first_head)

    def test_stale_report_fails_before_publishing(self):
        value = self.report()
        value["commit"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "Stale audit"):
            prepare_pr.assert_fresh(self.root, value)
        self.assertEqual(self.posts, 0)

    def test_main_race_before_publication_fails(self):
        with (
            patch.object(
                prepare_pr,
                "assert_fresh",
                side_effect=[None, ValueError("Stale audit report")],
            ),
            self.assertRaisesRegex(ValueError, "Stale audit"),
        ):
            self.prepare()
        self.assertEqual(self.posts, 0)
        self.assertEqual(
            self.git("ls-remote", "origin", f"refs/heads/{prepare_pr.BRANCH}"), ""
        )

    def test_no_effective_update_does_not_create_empty_pr(self):
        with self.assertRaisesRegex(ValueError, "no dependency changes"):
            self.prepare(self.report("1.0.0"))
        self.assertEqual(self.posts, 0)

    def test_no_pr_for_existing_orphan_branch(self):
        self.git("push", "origin", f"HEAD:{prepare_pr.BRANCH}")
        with self.assertRaisesRegex(ValueError, "branch and open PR"):
            self.prepare()

    def test_unexpected_existing_pr_and_duplicates_are_rejected(self):
        self.prepare()
        wrong = copy.deepcopy(self.pull)
        wrong["base"]["ref"] = "dev"
        with self.assertRaises(ValueError):
            prepare_pr.existing_pr([wrong], REPOSITORY)
        with self.assertRaises(ValueError):
            prepare_pr.existing_pr([self.pull, self.pull], REPOSITORY)

    def test_cli_rejects_non_scheduled_events_and_exposes_failure(self):
        for event in ("pull_request", "workflow_dispatch"):
            outcome = Path(self.temporary.name) / "outcome.json"
            with (
                patch.dict(os.environ, {"GITHUB_EVENT_NAME": event}),
                patch.object(
                    sys,
                    "argv",
                    ["prepare_pr", "--report", "unused", "--outcome", str(outcome)],
                ),
            ):
                self.assertEqual(prepare_pr.main(), 1)
            self.assertEqual(
                json.loads(outcome.read_text())["outcome"], "could-not-prepare"
            )

    def test_cli_records_publication_failure_with_existing_pr_url(self):
        report_path = Path(self.temporary.name) / "report.json"
        outcome = Path(self.temporary.name) / "outcome.json"
        output = Path(self.temporary.name) / "outputs"
        audit_report.write_json(report_path, self.report())

        def failure(_root, _report, _repository, _bot, progress):
            progress["url"] = URL
            raise ValueError("Publishing failed\nRetry manually")

        environment = {
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REPOSITORY": REPOSITORY,
            "DEPENDENCY_BOT_LOGIN": BOT,
            "GITHUB_OUTPUT": str(output),
        }
        with (
            patch.dict(os.environ, environment),
            patch.object(
                sys,
                "argv",
                ["prepare_pr", "--report", str(report_path), "--outcome", str(outcome)],
            ),
            patch.object(prepare_pr, "git"),
            patch.object(prepare_pr, "prepare", side_effect=failure),
        ):
            self.assertEqual(prepare_pr.main(), 1)
        result = json.loads(outcome.read_text())
        self.assertEqual(result["outcome"], "could-not-prepare")
        self.assertEqual(result["url"], URL)
        self.assertIn("Publishing failed", result["message"])
        self.assertIn("\\nRetry manually", output.read_text())


if __name__ == "__main__":
    unittest.main()
