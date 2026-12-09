#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
"""Self-test for xenia_resolve.py (XEN-475).

Synthetic cases run in throwaway repositories. The replay case re-runs the real
XEN-324 upstream merge (f3cf003, 18 conflicted files, README.md the only one a
rule covers) and checks that the covered file comes out exactly as the human
resolution committed it, and that nothing else is touched. It needs the full
history (a shallow clone has no merge base and yields different conflicts) and
is skipped, loudly, when that is missing (set XENIA_RESOLVE_REQUIRE_REPLAY=1 to
make that a failure, as CI does).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # no __pycache__ next to the script
HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "xenia_resolve.py")
RULES = os.path.join(HERE, "resolve-rules.json")
sys.path.insert(0, HERE)
import xenia_resolve  # noqa: E402

REPLAY_MERGE = "f3cf00372d4daefc0562fc17ae9bff6523ef78fc"
MARKER = "<" * 7 + " "


def run(cwd, *args, check=True):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=check)


class Repo:
    def __init__(self):
        self.path = tempfile.mkdtemp(prefix="xenia-resolve-")
        run(self.path, "git", "init", "-q", "-b", "main")
        run(self.path, "git", "config", "user.name", "test")
        run(self.path, "git", "config", "user.email", "test@example.invalid")
        run(self.path, "git", "config", "commit.gpgsign", "false")

    def write(self, rel, content):
        full = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(content if isinstance(content, bytes) else content.encode())

    def read(self, rel):
        with open(os.path.join(self.path, rel), "rb") as fh:
            return fh.read().decode()

    def commit(self, msg):
        run(self.path, "git", "add", "-A")
        run(self.path, "git", "commit", "-q", "-m", msg)

    def remove(self, rel):
        run(self.path, "git", "rm", "-q", rel)

    def resolve(self, rules=None):
        args = [sys.executable, SCRIPT]
        if rules is not None:
            rules_file = os.path.join(self.path, ".git", "rules.json")
            with open(rules_file, "w") as fh:
                json.dump({"rules": rules}, fh)
            args += ["--rules", rules_file]
        return run(self.path, *args, check=False)

    def unmerged(self):
        return sorted(set(run(self.path, "git", "diff", "--name-only", "--diff-filter=U").stdout.split()))

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


def conflicted_repo(files_base, files_ours, files_theirs, delete_ours=(), delete_theirs=()):
    """Build base -> main (ours) and base -> upstream (theirs), then merge upstream into main."""
    repo = Repo()
    for rel, content in files_base.items():
        repo.write(rel, content)
    repo.commit("base")
    run(repo.path, "git", "branch", "upstream")
    for rel, content in files_ours.items():
        repo.write(rel, content)
    for rel in delete_ours:
        repo.remove(rel)
    repo.commit("ours")
    run(repo.path, "git", "checkout", "-q", "upstream")
    for rel, content in files_theirs.items():
        repo.write(rel, content)
    for rel in delete_theirs:
        repo.remove(rel)
    repo.commit("theirs")
    run(repo.path, "git", "checkout", "-q", "main")
    merged = run(repo.path, "git", "merge", "--no-commit", "--no-ff", "upstream", check=False)
    assert merged.returncode != 0, "fixture should conflict"
    return repo


CMAKE_BASE = 'set( APPLICATION_NAME "Nextcloud" )\nset( A 1 )\n\n\n\nset( B 1 )\n'
CMAKE_OURS = 'set( APPLICATION_NAME "Xenia Files" )\nset( A 1 )\n\n\n\nset( B 1 )\n'
CMAKE_THEIRS = 'set( APPLICATION_NAME "Nextcloud Desktop" )\nset( A 1 )\n\n\n\nset( B 2 )\n'


class SyntheticTests(unittest.TestCase):
    def setUp(self):
        self.repo = conflicted_repo(
            {"README.md": "upstream readme\n", "NEXTCLOUD.cmake": CMAKE_BASE,
             "theme/colored/icon.svg": "<svg>nc</svg>\n", "translations/client_de.ts": "de v1\n",
             "src/main.cpp": "int main() { return 0; }\n"},
            {"README.md": "Xenia readme\n", "NEXTCLOUD.cmake": CMAKE_OURS,
             "theme/colored/icon.svg": "<svg>xenia</svg>\n", "translations/client_de.ts": "de fork\n",
             "src/main.cpp": "int main() { return 1; }\n"},
            {"README.md": "upstream readme v2\n", "NEXTCLOUD.cmake": CMAKE_THEIRS,
             "theme/colored/icon.svg": "<svg>nc v2</svg>\n", "translations/client_de.ts": "de v2\n",
             "src/main.cpp": "int main() { return 2; }\n"},
        )

    def tearDown(self):
        self.repo.cleanup()

    def test_real_rules_resolve_covered_files_and_leave_the_rest(self):
        result = self.repo.resolve()
        self.assertEqual(result.returncode, xenia_resolve.EXIT_LEFT_FOR_HUMAN, result.stderr)
        self.assertEqual(self.repo.unmerged(), ["src/main.cpp"])
        self.assertEqual(self.repo.read("README.md"), "Xenia readme\n")
        self.assertEqual(self.repo.read("theme/colored/icon.svg"), "<svg>xenia</svg>\n")
        self.assertEqual(self.repo.read("translations/client_de.ts"), "de v2\n")
        # ours-hunks: our branding line wins its conflict, upstream's B=2 still lands.
        self.assertEqual(self.repo.read("NEXTCLOUD.cmake"),
                         'set( APPLICATION_NAME "Xenia Files" )\nset( A 1 )\n\n\n\nset( B 2 )\n')
        self.assertIn(MARKER, self.repo.read("src/main.cpp"))
        self.assertIn("needs-human", result.stdout)
        self.assertIn("src/main.cpp  (no rule matches)", result.stdout)

    def test_exit_zero_when_every_conflict_has_a_rule(self):
        result = self.repo.resolve([{"paths": ["**"], "take": "theirs"}])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.repo.unmerged(), [])
        self.assertEqual(self.repo.read("src/main.cpp"), "int main() { return 2; }\n")

    def test_first_matching_rule_wins(self):
        self.repo.resolve([{"paths": ["README.md"], "take": "theirs"}, {"paths": ["*.md"], "take": "ours"}])
        self.assertEqual(self.repo.read("README.md"), "upstream readme v2\n")


class DeleteAndBinaryTests(unittest.TestCase):
    def test_delete_modify_follows_the_chosen_side(self):
        repo = conflicted_repo(
            {"translations/a.ts": "a\n", "translations/b.ts": "b\n", "README.md": "r\n"},
            {"translations/a.ts": "a fork\n", "README.md": "r fork\n"},
            {"translations/b.ts": "b v2\n"},
            delete_ours=["translations/b.ts"], delete_theirs=["translations/a.ts", "README.md"])
        try:
            result = repo.resolve()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(os.path.exists(os.path.join(repo.path, "translations/a.ts")))  # upstream deleted it
            self.assertEqual(repo.read("translations/b.ts"), "b v2\n")                      # upstream changed it
            self.assertEqual(repo.read("README.md"), "r fork\n")                            # ours kept
        finally:
            repo.cleanup()

    def test_ours_hunks_leaves_binary_and_deleted_files_for_a_human(self):
        repo = conflicted_repo(
            {"x.bin": b"\0base", "gone.cmake": "g\n"},
            {"x.bin": b"\0ours", "gone.cmake": "g fork\n"},
            {"x.bin": b"\0theirs"},
            delete_theirs=["gone.cmake"])
        try:
            result = repo.resolve([{"paths": ["x.bin", "gone.cmake"], "take": "ours-hunks"}])
            self.assertEqual(result.returncode, xenia_resolve.EXIT_LEFT_FOR_HUMAN)
            self.assertEqual(repo.unmerged(), ["gone.cmake", "x.bin"])
            self.assertIn("binary file", result.stdout)
            self.assertIn("one side deleted the file", result.stdout)
        finally:
            repo.cleanup()


WORKFLOW = os.path.join(HERE, os.pardir, "workflows", "upstream-sync.yml")


def discard_upstream_workflows(repo):
    """What upstream-sync.yml does before the resolver runs: main's .github/workflows/ wins."""
    run(repo.path, "git", "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", ".github/workflows/")
    shutil.rmtree(os.path.join(repo.path, ".github", "workflows"), ignore_errors=True)
    run(repo.path, "git", "checkout", "HEAD", "--", ".github/workflows/")


class WorkflowOnlyConflictTests(unittest.TestCase):
    """XEN-497: conflicts only under .github/workflows/ are not the resolver's work."""

    def test_nothing_unmerged_exits_4_and_claims_nothing(self):
        repo = conflicted_repo(
            {".github/workflows/ci.yml": "on: push\n", "src/a.cpp": "a\n"},
            {".github/workflows/ci.yml": "on: push # fork\n"},
            {".github/workflows/ci.yml": "on: pull_request\n", "src/a.cpp": "a v2\n"})
        try:
            self.assertEqual(repo.unmerged(), [".github/workflows/ci.yml"])
            discard_upstream_workflows(repo)
            self.assertEqual(repo.unmerged(), [])
            result = repo.resolve()
            self.assertEqual(result.returncode, xenia_resolve.EXIT_NOTHING_UNMERGED, result.stdout + result.stderr)
            self.assertIn("resolved nothing", result.stdout)
            self.assertNotIn("resolved by rule", result.stdout)
            self.assertEqual(repo.read(".github/workflows/ci.yml"), "on: push # fork\n")
        finally:
            repo.cleanup()

    def test_workflow_and_covered_conflicts_credit_only_the_covered_file(self):
        repo = conflicted_repo(
            {".github/workflows/ci.yml": "on: push\n", "README.md": "r\n"},
            {".github/workflows/ci.yml": "on: push # fork\n", "README.md": "r fork\n"},
            {".github/workflows/ci.yml": "on: pull_request\n", "README.md": "r v2\n"})
        try:
            discard_upstream_workflows(repo)
            result = repo.resolve()
            self.assertEqual(result.returncode, xenia_resolve.EXIT_ALL_RESOLVED, result.stdout + result.stderr)
            self.assertIn("1 conflicted file(s) resolved by rule", result.stdout)
            self.assertNotIn(".github/workflows/ci.yml", result.stdout)
        finally:
            repo.cleanup()

    def test_sync_workflow_maps_exit_4_to_workflows_only(self):
        with open(WORKFLOW, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("4) STATUS=workflows-only ;;", text)
        self.assertIn("0) STATUS=resolved ;;", text)
        self.assertNotIn("all in files covered by", text)


class GlobAndRulesTests(unittest.TestCase):
    def test_globs(self):
        g = xenia_resolve.glob_to_regex
        self.assertTrue(g("theme/colored/**").match("theme/colored/a/b.svg"))
        self.assertFalse(g("theme/colored/**").match("theme/colored-old/a.svg"))
        self.assertTrue(g("translations/*.ts").match("translations/client_de.ts"))
        self.assertFalse(g("translations/*.ts").match("translations/sub/client_de.ts"))
        self.assertFalse(g("README.md").match("doc/README.md"))
        self.assertFalse(g("README.md").match("README.md.bak"))
        self.assertTrue(g("**/README.md").match("README.md"))
        self.assertTrue(g("**/README.md").match("doc/README.md"))

    def test_shipped_rules_file_is_valid(self):
        rules = xenia_resolve.load_rules(RULES)
        self.assertEqual([r["take"] for r in rules], ["ours", "ours-hunks", "ours", "theirs"])

    def test_bad_rules_are_rejected(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump({"rules": [{"paths": ["a"], "take": "guess"}]}, fh)
        try:
            with self.assertRaises(xenia_resolve.RulesError):
                xenia_resolve.load_rules(fh.name)
        finally:
            os.unlink(fh.name)


def repo_root():
    proc = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=HERE, capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def have_commit(root, rev):
    return subprocess.run(["git", "cat-file", "-e", rev + "^{commit}"], cwd=root, capture_output=True).returncode == 0


class ReplayXen324Test(unittest.TestCase):
    """Replays the real conflicted sync merge f3cf003 (XEN-324, 18 conflicted files)."""

    def test_replay(self):
        root = repo_root()
        present = root and all(have_commit(root, r) for r in (REPLAY_MERGE, REPLAY_MERGE + "^1", REPLAY_MERGE + "^2"))
        shallow = root and run(root, "git", "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        if not present or shallow:
            if os.environ.get("XENIA_RESOLVE_REQUIRE_REPLAY") == "1":
                self.fail(f"replay needs full history: commit {REPLAY_MERGE} and parents present, clone not shallow")
            self.skipTest(f"replay needs full history (commit {REPLAY_MERGE} and parents, not shallow)")
        work = tempfile.mkdtemp(prefix="xenia-replay-")
        try:
            run(root, "git", "worktree", "add", "-q", "--detach", work, REPLAY_MERGE + "^1")
            run(work, "git", "config", "user.name", "test")
            run(work, "git", "config", "user.email", "test@example.invalid")
            merged = run(work, "git", "merge", "--no-commit", "--no-ff", REPLAY_MERGE + "^2", check=False)
            self.assertNotEqual(merged.returncode, 0, "the replayed merge should conflict")
            before = set(run(work, "git", "diff", "--name-only", "--diff-filter=U").stdout.split("\n")) - {""}
            self.assertEqual(len(before), 18)

            result = run(work, sys.executable, SCRIPT, "--rules", RULES, check=False)
            self.assertEqual(result.returncode, xenia_resolve.EXIT_LEFT_FOR_HUMAN, result.stderr)
            after = set(run(work, "git", "diff", "--name-only", "--diff-filter=U").stdout.split("\n")) - {""}
            resolved = before - after

            rules = xenia_resolve.load_rules(RULES)
            covered = {p for p in before if xenia_resolve.match_rule(rules, p)[0] is not None}
            self.assertEqual(resolved, covered, "exactly the rule-covered paths are resolved")
            self.assertEqual(resolved, {"README.md"})
            self.assertEqual(len(after), 17)

            # Each resolved file matches what the human committed in f3cf003.
            for path in sorted(resolved):
                ours = run(work, "git", "hash-object", path).stdout.strip()
                human = run(root, "git", "rev-parse", f"{REPLAY_MERGE}:{path}").stdout.strip()
                self.assertEqual(ours, human, f"{path} differs from the human resolution")
        finally:
            run(root, "git", "worktree", "remove", "--force", work, check=False)
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
