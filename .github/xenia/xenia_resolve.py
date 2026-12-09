#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rule-based conflict resolver for the upstream sync (XEN-475).

Run inside a merge that stopped with conflicts (``git merge --no-commit``).
Every unmerged path that a rule in the rules file matches is resolved and
staged; every other unmerged path is left exactly as git left it, markers and
all, for a human. Nothing is guessed: a rule that cannot be applied to a path
(a binary file for ``ours-hunks``, a submodule) leaves that path to a human too.

Exit status: 0 when the resolver settled at least one unmerged path and none is
left, 3 when some are left, 4 when there was no unmerged path to begin with (so
nothing was resolved, and the caller must not credit the resolver; XEN-497), 2
on a usage or rules-file error. A markdown report of what was done is written to
``--report`` when given, and always printed.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

STRATEGIES = ("ours", "theirs", "ours-hunks")
EXIT_ALL_RESOLVED = 0
EXIT_USAGE = 2
EXIT_LEFT_FOR_HUMAN = 3
EXIT_NOTHING_UNMERGED = 4
GITLINK_MODE = "160000"


class RulesError(Exception):
    pass


def glob_to_regex(pattern):
    """Translate a path glob: ** spans segments, * and ? stay within one."""
    out = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out) + r"\Z")


def load_rules(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise RulesError(f"cannot read rules file {path}: {exc}") from exc
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list) or not rules:
        raise RulesError(f"{path}: 'rules' must be a non-empty list")
    compiled = []
    for n, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            raise RulesError(f"{path}: rule {n} is not an object")
        take = rule.get("take")
        paths = rule.get("paths")
        if take not in STRATEGIES:
            raise RulesError(f"{path}: rule {n} has take={take!r}; expected one of {', '.join(STRATEGIES)}")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise RulesError(f"{path}: rule {n} needs a non-empty 'paths' list of strings")
        compiled.append({
            "paths": paths,
            "regexes": [glob_to_regex(p) for p in paths],
            "take": take,
            "why": rule.get("why", ""),
        })
    return compiled


def match_rule(rules, path):
    for rule in rules:
        for pattern, regex in zip(rule["paths"], rule["regexes"]):
            if regex.match(path):
                return rule, pattern
    return None, None


def git(*args, input_bytes=None, check=True):
    proc = subprocess.run(["git", *args], input=input_bytes, capture_output=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.decode(errors='replace').strip()}")
    return proc


def unmerged_entries():
    """Map each unmerged path to {stage: (mode, sha)}."""
    out = git("ls-files", "-u", "-z").stdout.decode("utf-8", errors="surrogateescape")
    entries = {}
    for record in out.split("\0"):
        if not record:
            continue
        meta, path = record.split("\t", 1)
        mode, sha, stage = meta.split()
        entries.setdefault(path, {})[int(stage)] = (mode, sha)
    return entries


def take_side(path, stages, stage):
    """Resolve to one side's whole file; a side that deleted the path deletes it."""
    if stage in stages:
        git("checkout", "--theirs" if stage == 3 else "--ours", "--", path)
        git("add", "--", path)
        return "kept" if stage == 2 else "took upstream's"
    git("rm", "-q", "--cached", "--", path)
    if os.path.lexists(path):
        os.remove(path)
    return "deleted, as " + ("this fork" if stage == 2 else "upstream") + " did"


def blob(sha):
    return git("cat-file", "blob", sha).stdout


def take_ours_hunks(path, stages):
    """git merge-file --ours on the three stages. Returns None if not applicable."""
    if 2 not in stages or 3 not in stages:
        return None, "one side deleted the file; ours-hunks needs both sides"
    if stages[2][0] != stages[3][0]:
        return None, f"file mode differs ({stages[2][0]} vs {stages[3][0]})"
    if stages[2][0] not in ("100644", "100755"):
        return None, f"not a regular file (mode {stages[2][0]})"
    ours = blob(stages[2][1])
    theirs = blob(stages[3][1])
    base = blob(stages[1][1]) if 1 in stages else b""
    if b"\0" in ours or b"\0" in theirs or b"\0" in base:
        return None, "binary file; ours-hunks is for text"
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for name, content in (("ours", ours), ("base", base), ("theirs", theirs)):
            p = os.path.join(tmp, name)
            with open(p, "wb") as fh:
                fh.write(content)
            files.append(p)
        merged = git("merge-file", "-p", "--ours", *files, check=False)
        if merged.returncode < 0 or merged.returncode > 127:
            return None, f"git merge-file failed: {merged.stderr.decode(errors='replace').strip()}"
    with open(path, "wb") as fh:
        fh.write(merged.stdout)
    os.chmod(path, 0o755 if stages[2][0] == "100755" else 0o644)
    git("add", "--", path)
    return "merged; conflicting hunks kept this fork's side", None


def resolve(rules):
    resolved, left = [], []
    for path, stages in sorted(unmerged_entries().items()):
        rule, pattern = match_rule(rules, path)
        if rule is None:
            left.append((path, "no rule matches"))
            continue
        if any(mode == GITLINK_MODE for mode, _ in stages.values()):
            left.append((path, f"submodule; rule '{pattern}' not applied"))
            continue
        take = rule["take"]
        if take == "ours":
            outcome = take_side(path, stages, 2)
        elif take == "theirs":
            outcome = take_side(path, stages, 3)
        else:
            outcome, reason = take_ours_hunks(path, stages)
            if outcome is None:
                left.append((path, f"rule '{pattern}' ({take}) not applied: {reason}"))
                continue
        resolved.append((path, take, pattern, outcome))
    return resolved, left


def report_markdown(resolved, left, rules_path):
    lines = ["## Conflict resolver (XEN-475)", ""]
    if not resolved and not left:
        lines.append(f"Rules: `{rules_path}`. No unmerged file was left when the resolver ran, "
                     "so it resolved nothing.")
        return "\n".join(lines) + "\n"
    lines.append(f"Rules: `{rules_path}`. {len(resolved)} conflicted file(s) resolved by rule, "
                 f"{len(left)} left for a human.")
    fence = "````"
    if resolved:
        lines += ["", "### Resolved by rule", "", fence + "text"]
        lines += [f"{path}  [{take}, rule {pattern}]  {outcome}" for path, take, pattern, outcome in resolved]
        lines.append(fence)
    if left:
        lines += ["", "### needs-human", "",
                  "These still carry conflict markers (or a delete/modify conflict). Resolve them on the sync branch.",
                  "", fence + "text"]
        lines += [f"{path}  ({reason})" for path, reason in left]
        lines.append(fence)
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rules", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "resolve-rules.json"))
    parser.add_argument("--report", help="also write the markdown report to this file")
    parser.add_argument("--check-rules", action="store_true", help="only validate the rules file")
    args = parser.parse_args(argv)
    try:
        rules = load_rules(args.rules)
    except RulesError as exc:
        print(f"xenia_resolve: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.check_rules:
        print(f"xenia_resolve: {len(rules)} rule(s) OK in {args.rules}")
        return EXIT_ALL_RESOLVED
    rules_path = os.path.abspath(args.rules)
    report_path = os.path.abspath(args.report) if args.report else None
    os.chdir(git("rev-parse", "--show-toplevel").stdout.decode().strip())
    resolved, left = resolve(rules)
    report = report_markdown(resolved, left, os.path.relpath(rules_path))
    print(report)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(report)
    if left:
        return EXIT_LEFT_FOR_HUMAN
    return EXIT_ALL_RESOLVED if resolved else EXIT_NOTHING_UNMERGED


if __name__ == "__main__":
    sys.exit(main())
