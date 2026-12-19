"""Test orchestration without running dependency audits or accessing registries."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RUNNER = Path(__file__).resolve().parents[1] / "src" / "check_deps.py"
SPEC = importlib.util.spec_from_file_location("check_deps", RUNNER)
assert SPEC is not None and SPEC.loader is not None
check_deps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_deps)


class DependencyRunnerTests(unittest.TestCase):
    """Verify continuation, output preservation, and the final exit status."""

    def run_scripts(
        self, exit_codes: tuple[int, ...]
    ) -> subprocess.CompletedProcess[str]:
        """Execute the runner against temporary scripts instead of real audits."""
        with tempfile.TemporaryDirectory() as temporary:
            checks = []
            for index, exit_code in enumerate(exit_codes):
                script = Path(temporary) / f"check_{index}.py"
                script.write_text(
                    f"import sys\nprint('output {index}')\n"
                    f"print('error {index}', file=sys.stderr)\n"
                    f"raise SystemExit({exit_code})\n",
                    encoding="utf-8",
                )
                checks.append((f"check-{index}", str(script)))
            code = (
                "import runpy\nfrom pathlib import Path\n"
                f"runner = runpy.run_path({str(RUNNER)!r})\n"
                f"checks = tuple((name, Path(path)) for name, path in {checks!r})\n"
                "raise SystemExit(runner['run_checks'](checks))\n"
            )
            return subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )

    def test_failure_preserves_output_and_runs_later_checks(self) -> None:
        result = self.run_scripts((2, 0, 1))
        self.assertEqual(result.returncode, 1)
        for index in range(3):
            self.assertIn(f"output {index}", result.stdout)
            self.assertIn(f"error {index}", result.stderr)
        summary = result.stdout.split("=== Dependency audit summary ===")[1]
        self.assertIn("check-0: FAILED (exit 2)", summary)
        self.assertIn("check-1: PASSED", summary)
        self.assertIn("check-2: FAILED (exit 1)", summary)

    def test_all_checks_pass(self) -> None:
        result = self.run_scripts((0, 0))
        self.assertEqual(result.returncode, 0)
        self.assertIn("check-0: PASSED", result.stdout)
        self.assertIn("check-1: PASSED", result.stdout)

    def test_start_error_does_not_stop_later_checks(self) -> None:
        output = io.StringIO()
        with patch.object(check_deps.subprocess, "run") as run:
            run.side_effect = [
                OSError("cannot start"),
                subprocess.CompletedProcess([], 0),
            ]
            with contextlib.redirect_stdout(output):
                result = check_deps.run_checks(
                    (("broken", Path("broken.py")), ("next", Path("next.py")))
                )
        self.assertEqual(result, 1)
        self.assertEqual(run.call_count, 2)
        self.assertIn("broken: ERROR", output.getvalue())
        self.assertIn("next: PASSED", output.getvalue())


if __name__ == "__main__":
    unittest.main()
