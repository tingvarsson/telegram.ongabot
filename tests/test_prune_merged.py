import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import scripts.prune_merged as prune_merged

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
}


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=GIT_ENV
    ).stdout.strip()


def _start_time(pid):
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]


@unittest.skipUnless(Path("/proc/self/cwd").exists(), "needs /proc")
class PruneTest(unittest.TestCase):
    """Runs against a real repository with an origin; only GitHub's answer is faked."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo = root / "repo"
        _git(root, "init", "-q", "--bare", "-b", "master", "origin.git")
        _git(root, "clone", "-q", str(root / "origin.git"), "repo")
        _git(self.repo, "switch", "-q", "-C", "master")
        (self.repo / ".gitignore").write_text("*.db\n__pycache__/\nnotes/\n")
        _git(self.repo, "add", ".gitignore")
        _git(self.repo, "commit", "-q", "-m", "init")
        _git(self.repo, "push", "-q", "origin", "master")

        self.prs = {}
        patcher = patch.object(prune_merged, "merged_prs", lambda _main, branch: self.prs.get(branch, []))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _worktree(self, branch):
        path = self.repo / ".claude" / "worktrees" / branch
        _git(self.repo, "worktree", "add", "-q", "-b", branch, str(path), "master")
        self._commit(path, f"{branch}.txt")
        return path

    def _commit(self, checkout, name):
        (checkout / name).write_text(name)
        _git(checkout, "add", name)
        _git(checkout, "commit", "-q", "-m", name)

    def _squash_merge(self, branch, push=True):
        """Land `branch` the way GitHub does: one new commit on master, the branch's own stay off it."""
        _git(self.repo, "merge", "-q", "--squash", branch)
        _git(self.repo, "commit", "-q", "-m", f"{branch} (#1)")
        if push:
            _git(self.repo, "push", "-q", "origin", "master")
        head, merge = _git(self.repo, "rev-parse", branch), _git(self.repo, "rev-parse", "master")
        self.prs[branch] = [{"number": 1, "headRefOid": head, "mergeCommit": {"oid": merge}}]

    def _merged_worktree(self, branch="feat"):
        path = self._worktree(branch)
        self._squash_merge(branch)
        return path

    def _prune(self, apply=True, expected_code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = prune_merged.prune(self.repo, apply)
        self.assertEqual(code, expected_code)
        return out.getvalue()

    def _branches(self):
        return _git(self.repo, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split()

    def _assert_kept(self, path, reason, branch="feat"):
        out = self._prune()
        self.assertIn(reason, out)
        self.assertIn(branch, self._branches())
        self.assertTrue(path.is_dir())

    def test_dry_run_lists_but_removes_nothing(self):
        path = self._merged_worktree()
        out = self._prune(apply=False)
        self.assertIn(f"Would remove feat (PR #1) and {path}", out)
        self.assertIn("Dry run", out)
        self.assertIn("feat", self._branches())
        self.assertTrue(path.is_dir())

    def test_apply_removes_a_squash_merged_worktree_and_its_branch(self):
        path = self._merged_worktree()
        self.assertIn("Removed feat (PR #1)", self._prune())
        self.assertEqual(self._branches(), ["master"])
        self.assertFalse(path.exists())

    def test_removes_a_merged_branch_without_a_worktree(self):
        path = self._merged_worktree()
        _git(self.repo, "worktree", "remove", str(path))
        self._prune()
        self.assertEqual(self._branches(), ["master"])

    def test_keeps_a_branch_without_a_merged_pr(self):
        self._assert_kept(self._worktree("feat"), "no merged PR")

    def test_keeps_commits_made_after_the_merge(self):
        path = self._merged_worktree()
        self._commit(path, "later.txt")
        self._assert_kept(path, "commits that are not in merged PR #1")

    def test_keeps_a_branch_whose_pr_head_is_unknown_here(self):
        path = self._merged_worktree()
        self.prs["feat"][0]["headRefOid"] = "1" * 40
        self._assert_kept(path, "the last commit of merged PR #1 is not here")

    def test_a_branch_behind_its_pr_has_landed(self):
        # The PR got more commits from elsewhere; everything here is still part of it.
        path = self._worktree("feat")
        self._commit(path, "second.txt")
        self._squash_merge("feat")
        _git(path, "reset", "-q", "--hard", "HEAD~1")
        self._prune()
        self.assertEqual(self._branches(), ["master"])

    def test_keeps_a_branch_whose_merge_is_not_on_origin_master(self):
        path = self._worktree("feat")
        self._squash_merge("feat", push=False)
        self._assert_kept(path, "is not on origin/master")

    def test_keeps_modified_files(self):
        path = self._merged_worktree()
        (path / "feat.txt").write_text("changed")
        self._assert_kept(path, "uncommitted files")

    def test_keeps_untracked_files(self):
        path = self._merged_worktree()
        (path / "new.txt").write_text("new")
        self._assert_kept(path, "uncommitted files")

    def test_keeps_a_worktree_with_edits_hidden_from_git_status(self):
        for flag in ["skip-worktree", "assume-unchanged"]:
            with self.subTest(flag):
                path = self._merged_worktree(flag)
                _git(path, "update-index", f"--{flag}", f"{flag}.txt")
                (path / f"{flag}.txt").write_text("hidden edit")
                self.assertEqual(_git(path, "status", "--porcelain"), "")
                self._assert_kept(path, "can hide edits", branch=flag)

    @unittest.skipIf(os.geteuid() == 0, "root can list any directory")
    def test_keeps_an_ignored_folder_it_cannot_read(self):
        path = self._merged_worktree()
        (path / "notes").mkdir()
        (path / "notes" / "todo.md").write_text("remember")
        ignored = path / "notes" / "sub"
        ignored.mkdir()
        ignored.chmod(0)
        self.addCleanup(ignored.chmod, 0o700)
        self.assertTrue(prune_merged._has_content(ignored))
        self._assert_kept(path, "ignored files in its worktree: notes/")

    def test_keeps_ignored_files_that_git_would_delete_silently(self):
        path = self._merged_worktree()
        (path / "notes").mkdir()
        (path / "notes" / "todo.md").write_text("remember")
        self._assert_kept(path, "ignored files in its worktree: notes/")

    def test_caches_and_empty_leftovers_dont_keep_a_worktree_and_databases_are_named(self):
        path = self._merged_worktree()
        (path / "__pycache__").mkdir()
        (path / "__pycache__" / "x.pyc").write_text("x")
        (path / "notes").mkdir()
        (path / "notes" / "empty").touch()
        (path / "ongabot-ongadev2.db").write_text("data")
        self.assertIn(f"{path}, ongabot-ongadev2.db\n", self._prune())
        self.assertFalse(path.exists())

    def test_keeps_a_locked_worktree(self):
        path = self._merged_worktree()
        _git(self.repo, "worktree", "lock", "--reason", "mine", str(path))
        self._assert_kept(path, "locked: mine")

    def test_keeps_the_worktree_of_a_running_claude_session(self):
        path = self._merged_worktree()
        reason = f"claude session feat (pid {os.getpid()} start {_start_time(os.getpid())})"
        _git(self.repo, "worktree", "lock", "--reason", reason, str(path))
        self._assert_kept(path, "locked: claude session")

    def test_a_lock_left_by_an_ended_claude_session_doesnt_count(self):
        # Same pid, other start time: the pid now belongs to another process.
        path = self._merged_worktree()
        _git(self.repo, "worktree", "lock", "--reason", f"claude session feat (pid {os.getpid()} start 1)", str(path))
        self._prune()
        self.assertFalse(path.exists())

    def test_keeps_a_worktree_a_process_runs_in(self):
        path = self._merged_worktree()
        with subprocess.Popen(["sleep", "60"], cwd=path) as process:
            try:
                self._assert_kept(path, f"in use by pid {process.pid}")
            finally:
                process.kill()

    def test_keeps_a_detached_worktree_but_not_a_landed_branch_it_left(self):
        path = self._merged_worktree()
        _git(path, "switch", "-q", "--detach")
        self._commit(path, "detached.txt")
        out = self._prune()
        self.assertIn(f"Keep {path}: on no branch", out)
        self.assertEqual(self._branches(), ["master"])
        self.assertTrue((path / "detached.txt").exists())

    def test_a_refusal_by_git_is_reported_and_the_rest_still_runs(self):
        # Mid-rebase the worktree is detached, but git won't delete the branch being rebased.
        path = self._merged_worktree("a-rebasing")
        other = self._merged_worktree("b-done")
        with self.assertRaises(subprocess.CalledProcessError):
            _git(path, "rebase", "--force-rebase", "--exec", "false", "HEAD~1")
        out = self._prune(expected_code=1)
        self.assertIn("Could not remove a-rebasing", out)
        self.assertEqual(self._branches(), ["a-rebasing", "master"])
        self.assertTrue(path.is_dir())
        self.assertFalse(other.exists())

    def test_keeps_the_branch_the_main_checkout_is_on(self):
        path = self._merged_worktree()
        _git(self.repo, "worktree", "remove", str(path))
        _git(self.repo, "switch", "-q", "feat")
        self.assertIn("Keep feat: checked out in the main checkout", self._prune())
        self.assertIn("feat", self._branches())

    @unittest.skipIf(os.geteuid() == 0, "root can write anywhere")
    def test_apply_refuses_when_git_metadata_is_read_only(self):
        path = self._merged_worktree()
        metadata = self.repo / ".git" / "worktrees"
        metadata.chmod(0o500)
        self.addCleanup(metadata.chmod, 0o700)
        with self.assertRaisesRegex(prune_merged.PruneError, "outside the sandbox"):
            prune_merged.prune(self.repo, True)
        self.assertTrue(path.is_dir())


class CliTest(unittest.TestCase):
    def test_a_missing_tool_is_a_plain_error(self):
        with self.assertRaisesRegex(prune_merged.PruneError, "Cannot run no-such-tool"):
            prune_merged._run(Path.cwd(), "no-such-tool")

    def test_removing_needs_the_apply_flag(self):
        with patch.object(prune_merged, "prune", return_value=0) as prune:
            prune_merged.main([])
            prune_merged.main(["--apply"])
        self.assertEqual([call.args[1] for call in prune.call_args_list], [False, True])


if __name__ == "__main__":
    unittest.main()
