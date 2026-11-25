"""The ticket agent: temporary copy, caps, patch, approval. Runs the sample repo's real tests."""
import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.loop import Limits
from core.model import FakeModel
from ticket_agent.__main__ import main
from ticket_agent.agent import SAMPLE_REPO, Workspace, snapshot, solve, summarise_tests
from ticket_agent.script import SCRIPT

QUIET = lambda line: None  # noqa: E731
ISSUE = "ISSUE-142: refunds are wrong outside 30-day months"


class TicketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ticket-test-"))
        self.repo = self.tmp / "repo"  # a throwaway copy, so these tests never edit sample_repo
        shutil.copytree(SAMPLE_REPO, self.repo, ignore=shutil.ignore_patterns("__pycache__"))
        self.workspace = Workspace(self.repo)

    def tearDown(self):
        self.workspace.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def solve(self, **kwargs):
        return solve(FakeModel(SCRIPT), ISSUE, self.workspace, kwargs.pop("limits", Limits()), say=QUIET, **kwargs)

    def test_the_sample_repo_starts_green_but_has_the_bug(self):
        passed, report = self.workspace.run_tests()
        self.assertEqual((passed, report), (True, "PASS: ran 3 tests"))

    def test_the_run_fixes_the_copy_and_leaves_the_repo_alone(self):
        before = snapshot(self.repo)
        result = self.solve()
        self.assertEqual((result.stop, result.turns, result.refused_calls), ("done", 6, 1))
        self.assertEqual(self.workspace.run_tests(), (True, "PASS: ran 6 tests"))
        self.assertEqual(sorted(self.workspace.changes()), ["billing/proration.py", "tests/test_proration.py"])
        self.assertEqual(snapshot(self.repo), before)

    def test_the_new_tests_fail_before_the_fix(self):
        self.solve(limits=Limits(max_turns=3))  # stop right after the agent adds its tests
        passed, report = self.workspace.run_tests()
        self.assertFalse(passed)
        self.assertIn("FAIL: test_last_day_of_january_refunds_nothing", report)
        self.assertIn("AssertionError: -103 != 0", report)

    def test_applying_after_approval_makes_the_real_repo_pass(self):
        self.solve()
        self.assertEqual(sorted(self.workspace.apply_to()), ["billing/proration.py", "tests/test_proration.py"])
        check = Workspace(self.repo)
        try:
            self.assertEqual(check.run_tests(), (True, "PASS: ran 6 tests"))
        finally:
            check.close()

    def test_apply_refuses_if_the_repo_moved_on(self):
        self.solve()
        target = self.repo / "billing" / "proration.py"
        target.write_text(target.read_text(encoding="utf-8") + "# edited by someone else\n", encoding="utf-8")
        before = snapshot(self.repo)
        with self.assertRaisesRegex(RuntimeError, "changed in the repo"):
            self.workspace.apply_to()
        self.assertEqual(snapshot(self.repo), before)  # nothing half-applied

    def test_writes_cannot_escape_the_working_copy(self):
        for path in ("../outside.py", "../../outside.py", str(self.tmp / "outside.py")):
            with self.assertRaisesRegex(ValueError, "outside the working copy"):
                self.workspace.write_file(path, "print('escaped')")
        self.assertFalse((self.tmp / "outside.py").exists())

    def test_taking_a_tool_away_is_enforced(self):
        result = self.solve(allowed=["list_files", "read_file", "run_tests"])
        self.assertEqual(result.refused_calls, 3)  # two writes and the shell call
        self.assertEqual(self.workspace.changes(), {})

    def test_the_patch_is_one_git_accepts(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        self.solve()
        patch = self.tmp / "change.patch"
        patch.write_text(self.workspace.patch(), encoding="utf-8", newline="\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        done = subprocess.run(["git", "apply", "--check", str(patch)], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_command_line_no_means_no_and_yes_applies(self):
        def run(answer):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = main(["--fake", "--repo", str(self.repo), "--out", str(self.tmp / "out"), "--approve", answer])
            return code, out.getvalue()

        before = snapshot(self.repo)
        code, text = run("no")
        self.assertEqual(code, 0)
        self.assertIn("Not applied. The repo is unchanged", text)
        self.assertEqual(snapshot(self.repo), before)
        self.assertIn("+import calendar", (self.tmp / "out" / "ISSUE-142.patch").read_text(encoding="utf-8"))
        self.assertIn("ready for review", (self.tmp / "out" / "ISSUE-142.summary.md").read_text(encoding="utf-8"))

        code, text = run("yes")
        self.assertEqual(code, 0)
        self.assertIn("Applied to the repo", text)
        self.assertIn("import calendar", (self.repo / "billing" / "proration.py").read_text(encoding="utf-8"))


class SummaryTests(unittest.TestCase):
    def test_test_output_is_boiled_down(self):
        raw = ("F.\n====\nFAIL: test_x (tests.test_a.T.test_x)\n----\nTraceback (most recent call last):\n"
               '  File "a.py", line 3, in test_x\nAssertionError: 1 != 2\n\n----\nRan 2 tests in 0.001s\n\nFAILED (failures=1)\n')
        self.assertEqual(summarise_tests(raw, False), "FAIL: ran 2 tests\nFAIL: test_x\n  AssertionError: 1 != 2")


if __name__ == "__main__":
    unittest.main()
