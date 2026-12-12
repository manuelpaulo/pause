"""Offline tests for the pause hook. Each test builds a throwaway git repo."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "hooks"))
import pause_gate as pg  # noqa: E402

TRANSCRIPT = os.path.join(HERE, "fixtures", "transcript.jsonl")


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        git(self.dir, "init", "-q")
        os.makedirs(os.path.join(self.dir, "src"))
        for name, body in [("src/app.py", "def f():\n    return 1\n"),
                           ("README.md", "# demo\n")]:
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(body)
        git(self.dir, "add", ".")
        os.environ.pop("PAUSE_DISABLE", None)
        os.environ.pop("PAUSE_MAX_BLOCKS", None)
        os.environ.pop("PAUSE_EXTENSIONS", None)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def event(self, path, tool="Edit", session="s1"):
        return {"session_id": session, "cwd": self.dir, "tool_name": tool,
                "transcript_path": TRANSCRIPT,
                "tool_input": {"file_path": os.path.join(self.dir, path)}}

    def plan_path(self, session="s1"):
        return os.path.join(self.dir, ".pause", session, "plan.md")

    def write_plan(self, session="s1"):
        with open(self.plan_path(session), "w") as f:
            f.write("# Plan\n## Root cause\nf returns 1 instead of 2 in src/app.py\n")


class SourceSetTest(Repo):
    def test_tracked_code_file_counts(self):
        self.assertTrue(pg.is_source_edit("Edit", {"file_path": "src/app.py"}, self.dir))

    def test_new_file_does_not_count(self):
        self.assertFalse(pg.is_source_edit("Write", {"file_path": "repro.py"}, self.dir))

    def test_docs_do_not_count(self):
        self.assertFalse(pg.is_source_edit("Edit", {"file_path": "README.md"}, self.dir))

    def test_outside_repo_does_not_count(self):
        self.assertFalse(pg.is_source_edit("Edit", {"file_path": "/etc/hosts.py"}, self.dir))

    def test_own_state_files_do_not_count(self):
        os.makedirs(os.path.join(self.dir, ".pause", "s1"))
        p = os.path.join(self.dir, ".pause", "s1", "plan.py")
        open(p, "w").close()
        git(self.dir, "add", "-f", p)
        self.assertFalse(pg.is_source_edit("Write", {"file_path": p}, self.dir))

    def test_read_tool_ignored(self):
        self.assertFalse(pg.is_source_edit("Read", {"file_path": "src/app.py"}, self.dir))

    def test_custom_extensions(self):
        os.environ["PAUSE_EXTENSIONS"] = "md"
        self.assertTrue(pg.is_source_edit("Edit", {"file_path": "README.md"}, self.dir))
        self.assertFalse(pg.is_source_edit("Edit", {"file_path": "src/app.py"}, self.dir))

    def test_no_git_falls_back_to_existing_files(self):
        d = os.path.realpath(tempfile.mkdtemp())
        try:
            with open(os.path.join(d, "x.go"), "w") as f:
                f.write("package x\n")
            self.assertTrue(pg.is_source_edit("Edit", {"file_path": "x.go"}, d))
            self.assertFalse(pg.is_source_edit("Write", {"file_path": "y.go"}, d))
        finally:
            shutil.rmtree(d)


class FlowTest(Repo):
    def test_first_edit_paused_then_plan_unlocks(self):
        out = pg.decide(self.event("src/app.py"))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("pause-planner", reason)
        self.assertIn(os.path.join(".pause", "s1", "plan.md"), reason)
        ctx = os.path.join(self.dir, ".pause", "s1", "context.md")
        with open(ctx) as f:
            text = f.read()
        self.assertIn("Fix the off-by-one", text)       # the task
        self.assertIn("pytest", text)                   # the work so far
        self.write_plan()
        self.assertIsNone(pg.decide(self.event("src/app.py")))
        # once per session: later edits are never paused again
        os.remove(self.plan_path())
        self.assertIsNone(pg.decide(self.event("src/app.py")))

    def test_gives_up_after_max_blocks(self):
        self.assertIsNotNone(pg.decide(self.event("src/app.py")))
        second = pg.decide(self.event("src/app.py"))
        self.assertIn("still no plan", second["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIsNone(pg.decide(self.event("src/app.py")))

    def test_sessions_are_independent(self):
        self.assertIsNotNone(pg.decide(self.event("src/app.py", session="a")))
        self.assertIsNotNone(pg.decide(self.event("src/app.py", session="b")))

    def test_new_files_pass_and_do_not_use_up_the_pause(self):
        self.assertIsNone(pg.decide(self.event("repro_test.py", tool="Write")))
        self.assertIsNotNone(pg.decide(self.event("src/app.py")))

    def test_disable(self):
        os.environ["PAUSE_DISABLE"] = "1"
        self.assertIsNone(pg.decide(self.event("src/app.py")))

    def test_state_dir_is_gitignored(self):
        pg.decide(self.event("src/app.py"))
        out = subprocess.run(["git", "-C", self.dir, "status", "--porcelain"],
                             capture_output=True, text=True).stdout
        self.assertNotIn(".pause", out)

    def test_cli_fails_open_on_garbage(self):
        p = subprocess.run([sys.executable, os.path.join(HERE, "..", "hooks", "pause_gate.py")],
                           input="not json", capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout, "")

    def test_cli_outputs_json(self):
        p = subprocess.run([sys.executable, os.path.join(HERE, "..", "hooks", "pause_gate.py")],
                           input=json.dumps(self.event("src/app.py")), capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


class CondenseTest(unittest.TestCase):
    def test_keeps_task_and_recent_work(self):
        text = pg.condense(TRANSCRIPT)
        self.assertTrue(text.startswith("## Task"))
        self.assertIn("[tool Bash]", text)
        self.assertIn("1 failed", text)

    def test_respects_limit(self):
        text = pg.condense(TRANSCRIPT, limit=2500)
        self.assertLess(len(text), 4000)
        self.assertIn("Fix the off-by-one", text)

    def test_drops_system_reminders(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "t.jsonl")
            with open(p, "w") as f:
                f.write(json.dumps({"type": "user", "message": {"role": "user", "content":
                        "<system-reminder>\nemail: a@b.c\n</system-reminder>Fix the bug"}}) + "\n")
            text = pg.condense(p)
            self.assertIn("Fix the bug", text)
            self.assertNotIn("a@b.c", text)
        finally:
            shutil.rmtree(d)

    def test_missing_transcript(self):
        self.assertIn("not available", pg.condense("/nope.jsonl"))


if __name__ == "__main__":
    unittest.main()
