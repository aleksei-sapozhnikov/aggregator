"""Verify that Publisher runtime notification paths work with the packaged layout."""

import os
import sys
import types
import unittest
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "src"))

from lambda_publisher import handler
from lambda_publisher.github import pull_requests
from lambda_publisher.github.github_client import GitHubError
from lambda_publisher.publication.snapshot_runner import Runner


class RuntimeNotificationsTests(unittest.TestCase):
    def test_open_pr_survives_milestone_and_project_warnings(self):
        client = MagicMock()
        client.repo = "aleksei-sapozhnikov/aggregator"
        project_client = MagicMock()
        row = {
            "branch": "service-layout",
            "title": "Service layout",
            "body": "body",
            "release": "v0.8.0",
        }
        pr = {
            "number": 351,
            "state": "open",
            "head": {
                "ref": row["branch"],
                "sha": "a" * 40,
                "repo": {"full_name": client.repo},
            },
            "base": {"ref": "main", "repo": {"full_name": client.repo}},
        }

        with (
            patch("sys.stdout", new_callable=StringIO) as output,
            patch.object(pull_requests, "find_exact", return_value=pr),
            patch.object(pull_requests, "ensure_only_queue_pr"),
            patch.object(
                pull_requests.milestones,
                "ensure_open",
                side_effect=RuntimeError("milestone unavailable"),
            ),
            patch.object(
                pull_requests.projects,
                "resolve",
                side_effect=RuntimeError("project unavailable"),
            ),
        ):
            opened, associations = pull_requests.open_pr(
                client,
                project_client,
                {},
                row,
                queue_branches={row["branch"]},
                scheduled_at=datetime(2026, 11, 10, 8, tzinfo=timezone.utc),
            )

            self.assertEqual(pr, opened)
            self.assertEqual({}, associations)
            self.assertEqual("", output.getvalue())
            optional = pull_requests.reconcile_associations_best_effort(
                client, project_client, {}, row, opened
            )
            pull_requests.milestones.ensure_open.assert_called_once_with(
                client, "v0.8.0", existing_pr=pr
            )

        self.assertEqual({}, optional)
        warnings = output.getvalue()
        self.assertIn("milestone reconciliation warning: RuntimeError", warnings)
        self.assertIn("Project reconciliation warning: RuntimeError", warnings)
        self.assertNotIn("milestone unavailable", warnings)
        self.assertNotIn("project unavailable", warnings)

    def test_runner_defers_rejected_merge_using_current_head(self):
        runner = Runner.__new__(Runner)
        runner.repo = MagicMock()
        runner.repo.repo = "aleksei-sapozhnikov/aggregator"
        runner.repo.identity.return_value = {"login": "publisher"}
        runner.project = MagicMock()
        runner.project.identity.return_value = {"login": "publisher"}
        runner.state = MagicMock()
        runner.config = {
            "expected_actor": "publisher",
            "minimum_actual_open_minutes": 60,
        }
        row = {"id": 49, "branch": "publisher-github", "version_boundary": False}
        runner.rows = {49: row}
        runner.queue_branches = {row["branch"]}
        pr = {
            "number": 395,
            "state": "open",
            "created_at": "2026-12-08T08:00:00Z",
            "head": {
                "ref": row["branch"],
                "sha": "b" * 40,
                "repo": {"full_name": runner.repo.repo},
            },
            "base": {"ref": "main", "repo": {"full_name": runner.repo.repo}},
        }
        runner.repo.pr.return_value = pr
        runner.repo.open_pulls.return_value = [pr]
        runner.repo.put.side_effect = GitHubError(409, "merge conflict")
        progress = {"prs": {"49": {"number": 395, "head_sha": "a" * 40}}}
        event = {"action": "merge_pr", "queue_id": 49}
        now = datetime(2026, 12, 8, 10, tzinfo=timezone.utc)

        with self.assertRaises(pull_requests.MergeNotReady):
            runner._execute(event, progress, now)

        runner.repo.put.assert_called_once_with(
            "/pulls/395/merge", {"merge_method": "squash", "sha": "b" * 40}
        )
        self.assertEqual("b" * 40, progress["prs"]["49"]["merge_attempt_sha"])

    def test_bootstrap_failure_sends_notification(self):
        sns = MagicMock()
        boto3 = types.ModuleType("boto3")
        boto3.client = MagicMock(return_value=sns)
        event = {"event_id": "publisher-002-open", "data_revision": "revision",
                 "schedule_sha256": "digest"}
        context = types.SimpleNamespace(aws_request_id="request-123")
        with (
            patch.dict(
                os.environ,
                {
                    "NOTIFICATIONS_ENABLED": "true",
                    "SNS_TOPIC_ARN": "arn:aws:sns:eu-central-1:123456789012:alerts",
                },
            ),
            patch.dict(sys.modules, {"boto3": boto3}),
            patch.object(
                handler, "build_runner",
                side_effect=RuntimeError("bootstrap error"),
            ),
            patch.object(handler, "alert", return_value=True) as send_alert,
        ):
            with self.assertRaisesRegex(
                RuntimeError, "publication invocation failed"
            ):
                handler.lambda_handler(event, context)

        send_alert.assert_called_once()
        self.assertIs(send_alert.call_args.args[0], sns)
        self.assertEqual("publisher-002-open", send_alert.call_args.kwargs["event"]["id"])


if __name__ == "__main__":
    unittest.main()
