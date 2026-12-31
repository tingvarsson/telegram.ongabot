#!/usr/bin/env python3
"""Remove worktrees and local branches whose pull request is merged.

A dry run unless `--apply` is given: it lists what would go, and why the rest stays.

PRs are squash-merged, so a merged branch's own commits never appear on master. A branch
counts as landed when a merged PR of that name
  - contains the branch's last commit, so there are no local commits the PR never had, and
  - has its merge commit on origin/master, so its content really is there.

A worktree also has to be unused and hold nothing that git can't give back. It stays when it
  - has uncommitted or untracked files, or files flagged so that git status skips their edits
  - has ignored files other than caches and dev databases, which `git worktree remove` deletes
    without asking
  - is locked, unless the lock is left over from a Claude session that has ended
  - is the working directory of any process: a session, a dev bot, or this script

Run it outside the Bash sandbox, which hides other processes and blocks the removal.

Usage:
    python scripts/prune_merged.py [--apply]
"""

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

BASE = "master"
REMOTE_BASE = f"origin/{BASE}"
CACHES = ["__pycache__", ".mypy_cache", ".pytest_cache", ".coverage", ".coverage.*", "*.pyc", "*.heartbeat"]
# Test data from `make run`; goes with its worktree, but is named in the output.
DEV_DATABASE = "ongabot-*.db"
CLAUDE_LOCK = re.compile(r"^claude session .*\(pid (\d+) start (\d+)\)")


class PruneError(Exception):
    """Nothing can be decided or removed; the message is shown to the user."""


@dataclass(frozen=True)
class Worktree:
    """One entry of `git worktree list`."""

    path: Path
    branch: str | None  # None when detached, e.g. in the middle of a rebase
    lock: str | None  # the lock reason, "" when locked without one


def _run(cwd: Path, *command: str) -> str:
    try:
        return subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True).stdout
    except subprocess.CalledProcessError as e:
        raise PruneError(f"{' '.join(command)} failed: {e.stderr.strip()}") from e
    except OSError as e:
        raise PruneError(f"Cannot run {command[0]}: {e.strerror}") from e


def list_worktrees(cwd: Path) -> list[Worktree]:
    """Return every worktree; git always lists the main checkout first."""
    worktrees = []
    for block in _run(cwd, "git", "worktree", "list", "--porcelain").strip().split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        branch = fields["branch"].removeprefix("refs/heads/") if "branch" in fields else None
        worktrees.append(Worktree(Path(fields["worktree"]), branch, fields.get("locked")))
    return worktrees


def merged_prs(main: Path, branch: str) -> list[dict]:
    """Ask GitHub for the merged PRs that had `branch` as their head."""
    fields = "number,headRefOid,mergeCommit"
    command = ["gh", "pr", "list", "--state", "merged", "--base", BASE, "--head", branch, "--json", fields]
    return json.loads(_run(main, *command))


def _contains(main: Path, descendant: str, commit: str) -> bool:
    """True if `commit` is `descendant` or an ancestor of it; False when git doesn't know either one."""
    command = ["git", "merge-base", "--is-ancestor", commit, descendant]
    return subprocess.run(command, cwd=main, check=False, capture_output=True).returncode == 0


def landed_pr(main: Path, branch: str) -> tuple[int | None, str]:
    """Return the PR that put all of `branch` on master, or None and why there isn't one."""
    prs = merged_prs(main, branch)
    if not prs:
        return None, "no merged PR"
    for pr in prs:
        if not _contains(main, pr["headRefOid"], f"refs/heads/{branch}"):
            continue
        merge_commit = (pr["mergeCommit"] or {}).get("oid")
        if merge_commit and _contains(main, REMOTE_BASE, merge_commit):
            return pr["number"], ""
        return None, f"the merge of PR #{pr['number']} is not on {REMOTE_BASE}"
    for pr in prs:
        # Commits pushed to the PR from elsewhere may never have been fetched, so there is nothing to compare with.
        if not _contains(main, pr["headRefOid"], pr["headRefOid"]):
            number = pr["number"]
            return None, f"the last commit of merged PR #{number} is not here (`git fetch origin pull/{number}/head`)"
    return None, f"has commits that are not in merged PR #{prs[0]['number']}"


def _has_content(path: Path) -> bool:
    """True if a non-empty regular file is at or below `path`.

    The sandbox leaves empty files, empty folders and device nodes behind at ignored paths.
    """
    if path.is_symlink():
        return True
    if path.is_dir():
        try:
            return any(_has_content(child) for child in path.iterdir())
        except PermissionError:
            return True  # can't tell, so assume there is something to lose
    return path.is_file() and path.stat().st_size > 0


def ignored_files(worktree: Path) -> list[str]:
    """Return the ignored files and folders in `worktree` that aren't caches or empty."""
    command = ["git", "status", "--porcelain", "-z", "--ignored", "--untracked-files=normal"]
    entries = [entry[3:] for entry in _run(worktree, *command).split("\0") if entry.startswith("!! ")]
    return [
        entry
        for entry in entries
        if not any(fnmatch(Path(entry).name, pattern) for pattern in CACHES) and _has_content(worktree / entry)
    ]


def hides_edits(worktree: Path) -> bool:
    """True if a file is flagged skip-worktree (S) or assume-unchanged (lowercase): git status skips its edits."""
    tags = [line[0] for line in _run(worktree, "git", "ls-files", "-v").splitlines()]
    return any(tag == "S" or tag.islower() for tag in tags)


def session_ended(lock: str) -> bool:
    """True if `lock` was taken by a Claude session that no longer runs."""
    match = CLAUDE_LOCK.match(lock)
    if match is None:
        return False
    pid, start = match.groups()
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    # Field 22 is the start time, which tells the session from a later process with the same pid.
    # Field 2, the name, can hold spaces, so count from the ")" that ends it.
    return stat.rpartition(")")[2].split()[19] != start


def process_in(worktree: Path) -> int | None:
    """Return the pid of a process whose working directory is in `worktree`."""
    for link in Path("/proc").glob("[0-9]*/cwd"):
        try:
            cwd = Path(os.readlink(link))
        except OSError:
            continue  # it has exited, or belongs to another user
        if cwd.is_relative_to(worktree):
            return int(link.parent.name)
    return None


def worktree_in_the_way(worktree: Worktree) -> str | None:
    """Return why `worktree` must stay, or None if it can be removed."""
    if not worktree.path.is_dir():
        return "its worktree folder is missing (see `git worktree prune`)"
    if _run(worktree.path, "git", "status", "--porcelain", "--untracked-files=normal"):
        return "uncommitted files in its worktree"
    if hides_edits(worktree.path):
        return "its worktree has files flagged skip-worktree or assume-unchanged, which can hide edits"
    if kept := [name for name in ignored_files(worktree.path) if not fnmatch(name, DEV_DATABASE)]:
        return f"ignored files in its worktree: {', '.join(kept)}"
    if worktree.lock is not None and not session_ended(worktree.lock):
        return f"its worktree is locked: {worktree.lock or 'no reason given'}"
    if (pid := process_in(worktree.path)) is not None:
        return f"its worktree is in use by pid {pid}"
    return None


def remove(main: Path, branch: str, worktree: Worktree | None) -> None:
    if worktree is not None:
        if worktree.lock is not None:
            _run(main, "git", "worktree", "unlock", str(worktree.path))
        # Without --force, git itself also refuses a dirty worktree.
        _run(main, "git", "worktree", "remove", str(worktree.path))
    # -D because -d looks for the commits themselves, which a squash merge never puts on master.
    _run(main, "git", "branch", "-D", branch)


def prune(cwd: Path, apply: bool) -> int:
    main, *others = list_worktrees(cwd)
    # In the sandbox .git/worktrees is read-only, and /proc only shows the sandbox's own processes.
    metadata = main.path / ".git" / "worktrees"
    sandboxed = metadata.is_dir() and not os.access(metadata, os.W_OK)
    if sandboxed and apply:
        raise PruneError(f"{metadata} is read-only. Run this outside the sandbox.")
    if apply and not Path("/proc/self/cwd").exists():
        raise PruneError("No /proc here, so there is no telling which worktrees are in use.")

    _run(main.path, "git", "fetch", "--quiet", "origin")
    checked_out = {worktree.branch: worktree for worktree in others if worktree.branch is not None}
    branches = _run(main.path, "git", "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split()
    failed = False
    for branch in branches:
        if branch == BASE:
            continue
        if branch == main.branch:
            print(f"Keep {branch}: checked out in the main checkout")
            continue
        number, reason = landed_pr(main.path, branch)
        if number is None:
            print(f"Keep {branch}: {reason}")
            continue
        worktree = checked_out.get(branch)
        if worktree is not None and (in_the_way := worktree_in_the_way(worktree)):
            print(f"Keep {branch}: PR #{number} is merged, but {in_the_way}")
            continue

        what = f"{branch} (PR #{number})"
        if worktree is not None:
            what += ", ".join([f" and {worktree.path}", *ignored_files(worktree.path)])
        if not apply:
            print(f"Would remove {what}")
            continue
        try:
            remove(main.path, branch, worktree)
            print(f"Removed {what}")
        except PruneError as e:
            failed = True
            print(f"Could not remove {what}: {e}", file=sys.stderr)

    for worktree in others:
        if worktree.branch is None:
            print(f"Keep {worktree.path}: on no branch")
    if not apply:
        print("Dry run, nothing removed. `make prune APPLY=1` removes.")
    if sandboxed:
        print("Sandboxed: worktrees in use by other processes are not recognised.")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove worktrees and local branches whose PR is merged.")
    parser.add_argument("--apply", action="store_true", help="remove them; the default only lists them")
    args = parser.parse_args(argv)
    try:
        return prune(Path.cwd(), args.apply)
    except PruneError as e:
        print(f"prune: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
