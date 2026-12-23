#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Krateos B.V.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Xenia Files rebrand guard (XEN-476).

Fails when the tree carries upstream branding or update endpoints back into
the Xenia Files fork, which is what an upstream sync PR can do silently when a
conflict is resolved "take theirs" or when upstream adds a new file.

The guard checks the state of the tree, not the diff, so the same run is
meaningful on a sync PR, on any other PR and on a push to main. Everything it
knows about the fork is written down below as a rule; anything upstream ships
that the fork deliberately keeps (for example the QML module URIs) sits in an
explicit per-file baseline. A new occurrence anywhere fails the run; raising a
baseline is a reviewable change to this file, never a silent pass.

Usage:
    rebrand-guard.py              check the working tree (tracked files only)
    rebrand-guard.py --self-test  prove every rule fires on a planted regression

Standard library only, so it runs on any runner without a setup step.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from urllib.parse import urlparse

GUARD_FILES = {
    ".github/xenia/rebrand-guard.py",
    ".github/workflows/xenia-rebrand-guard.yml",
}

XENIA_HOST_SUFFIX = "xeniacloud.eu"
XENIA_SIGNUP_FALLBACK = "https://auth.xeniacloud.eu/if/flow/xenia-enrollment/"

# Strict CalVer as xenia-release.yml enforces it: YY.M.D[.N], no leading zeros.
CALVER_RE = re.compile(r"^2[6-9]\.([1-9]|1[0-2])\.([1-9]|[12][0-9]|3[01])(\.[0-9]+)?$")


# --------------------------------------------------------------------------
# Repository view. The self-test overlays mutated or extra files on top of the
# real tree, so every rule is exercised against realistic content.
# --------------------------------------------------------------------------
class Repo:
    def __init__(self, root: str, overlay: dict[str, str | None] | None = None):
        self.root = root
        self.overlay = overlay or {}
        out = subprocess.run(
            ["git", "-C", root, "ls-files", "-z"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8", "surrogateescape")
        files = {p for p in out.split("\0") if p}
        for path, text in self.overlay.items():
            if text is None:
                files.discard(path)
            else:
                files.add(path)
        self._files = sorted(files)
        self._cache: dict[str, str | None] = {}

    def files(self) -> list[str]:
        return self._files

    def exists(self, path: str) -> bool:
        return path in self._files

    def read(self, path: str) -> str | None:
        """Text of a tracked file, or None if missing, binary or unreadable."""
        if path in self.overlay:
            return self.overlay[path]
        if path in self._cache:
            return self._cache[path]
        text = None
        full = os.path.join(self.root, path)
        try:
            if os.path.isfile(full) and not os.path.islink(full):
                with open(full, "rb") as fh:
                    data = fh.read()
                if b"\0" not in data[:8192]:
                    text = data.decode("utf-8", "replace")
        except OSError:
            text = None
        self._cache[path] = text
        return text

    def digest(self, path: str) -> str | None:
        """SHA-256 of a tracked file's bytes, or None if missing or unreadable."""
        if not self.exists(path):
            return None
        if path in self.overlay:
            data = self.overlay[path].encode("utf-8")
        else:
            try:
                with open(os.path.join(self.root, path), "rb") as fh:
                    data = fh.read()
            except OSError:
                return None
        return hashlib.sha256(data).hexdigest()


@dataclass
class Finding:
    rule: str
    message: str
    path: str = ""
    line: int = 0


@dataclass
class Result:
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def fail(self, rule: str, message: str, path: str = "", line: int = 0) -> None:
        self.findings.append(Finding(rule, message, path, line))


def is_comment(line: str) -> bool:
    s = line.lstrip()
    return s.startswith(("#", "//", "/*", "*", "<!--"))


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def is_xenia_host(url: str) -> bool:
    host = host_of(url)
    return host == XENIA_HOST_SUFFIX or host.endswith("." + XENIA_HOST_SUFFIX)


# --------------------------------------------------------------------------
# Rule: NEXTCLOUD.cmake branding, identity and endpoints.
# --------------------------------------------------------------------------
CMAKE_FILE = "NEXTCLOUD.cmake"

# Upstream's developer-build branch (if(NEXTCLOUD_DEV)) keeps its own names.
# It is never what xenia-release.yml builds, so its values are tolerated.
DEV_BRANCH_VALUES = {
    "APPLICATION_NAME": {"NextcloudDev"},
    "APPLICATION_SHORTNAME": {"NextcloudDev"},
    "APPLICATION_EXECUTABLE": {"nextclouddev"},
}

CMAKE_SET_RULES = {
    # name: (predicate, what it must be)
    "APPLICATION_NAME": (lambda v: v == "Xenia Files", '"Xenia Files"'),
    "APPLICATION_SHORTNAME": (lambda v: v == "Xenia Files", '"Xenia Files"'),
    "APPLICATION_EXECUTABLE": (lambda v: v == "xenia-files", '"xenia-files"'),
    "APPLICATION_VENDOR": (lambda v: v == "XeniaCloud", '"XeniaCloud"'),
    "APPLICATION_DOMAIN": (lambda v: v == XENIA_HOST_SUFFIX, f'"{XENIA_HOST_SUFFIX}"'),
    "APPLICATION_REV_DOMAIN": (lambda v: v.startswith("eu.xeniacloud."), "an eu.xeniacloud.* id"),
    "APPLICATION_REV_DOMAIN_DBUS": (lambda v: v.endswith(".xeniacloud.eu"), "a *.xeniacloud.eu name"),
    "APPLICATION_UPDATE_URL": (is_xenia_host, "a xeniacloud.eu URL"),
    "APPLICATION_SERVER_URL": (is_xenia_host, "a xeniacloud.eu URL"),
    "APPLICATION_SERVER_URL_ENFORCE": (lambda v: v == "ON", "ON"),
    "APPLICATION_SIGNUP_URL": (is_xenia_host, "a xeniacloud.eu URL (XEN-345)"),
    "WIZARD_HIDE_SELF_HOST_BUTTON": (lambda v: v == "ON", "ON (XEN-345)"),
    "XENIA_UPDATE_REPOSITORY": (
        lambda v: re.fullmatch(r"Krateos-BV/[A-Za-z0-9._-]+", v) is not None,
        "a Krateos-BV/* repository (XEN-341)",
    ),
}

CMAKE_OPTION_RULES = {
    # Upstream's own updater talks to updates.nextcloud.org; Xenia uses the
    # GitHub-release check instead.
    "BUILD_UPDATER": "OFF",
    "XENIA_UPDATE_CHECK": "ON",
}

# NEXTCLOUD.cmake must still refuse a non-CalVer xenia-release-version.txt.
CMAKE_CALVER_MARKER = "xenia-release-version.txt must hold a CalVer version"

SET_RE = re.compile(r'^\s*set\s*\(\s*([A-Z0-9_]+)\s+(?:"([^"]*)"|([^\s")]+))')
OPTION_RE = re.compile(r'^\s*option\s*\(\s*([A-Z0-9_]+)\s+"[^"]*"\s+(ON|OFF)\s*\)', re.I)


def check_cmake(repo: Repo, res: Result) -> None:
    rule = "cmake-branding"
    text = repo.read(CMAKE_FILE)
    if text is None:
        res.fail(rule, f"{CMAKE_FILE} is missing", CMAKE_FILE)
        return
    seen: dict[str, int] = {}
    options: dict[str, tuple[str, int]] = {}
    for no, line in enumerate(text.splitlines(), 1):
        if is_comment(line):
            continue
        m = SET_RE.match(line)
        if m:
            name, value = m.group(1), m.group(2) if m.group(2) is not None else m.group(3)
            if name in CMAKE_SET_RULES:
                seen[name] = seen.get(name, 0) + 1
                pred, want = CMAKE_SET_RULES[name]
                if value in DEV_BRANCH_VALUES.get(name, set()):
                    continue
                if not pred(value):
                    res.fail(rule, f"{name} is '{value}', must be {want}", CMAKE_FILE, no)
            continue
        m = OPTION_RE.match(line)
        if m and m.group(1) in CMAKE_OPTION_RULES:
            options[m.group(1)] = (m.group(2).upper(), no)
    for name in CMAKE_SET_RULES:
        if name not in seen:
            res.fail(rule, f"{name} is no longer set in {CMAKE_FILE}", CMAKE_FILE)
    for name, want in CMAKE_OPTION_RULES.items():
        if name not in options:
            res.fail(rule, f"option {name} is no longer declared in {CMAKE_FILE}", CMAKE_FILE)
        elif options[name][0] != want:
            res.fail(rule, f"option {name} defaults to {options[name][0]}, must be {want}",
                     CMAKE_FILE, options[name][1])
    if CMAKE_CALVER_MARKER not in text:
        res.fail("calver", f"{CMAKE_FILE} no longer rejects a non-CalVer xenia-release-version.txt",
                 CMAKE_FILE)


# --------------------------------------------------------------------------
# Rule: the shipped bundle ids derive from APPLICATION_REV_DOMAIN.
# --------------------------------------------------------------------------
def check_bundle_ids(repo: Repo, res: Result) -> None:
    rule = "bundle-id"
    plist = "cmake/modules/MacOSXBundleInfo.plist.in"
    text = repo.read(plist)
    if text is None or not re.search(
        r"<key>CFBundleIdentifier</key>\s*<string>@APPLICATION_REV_DOMAIN@</string>", text
    ):
        res.fail(rule, "the app bundle's CFBundleIdentifier no longer comes from "
                       "@APPLICATION_REV_DOMAIN@", plist)
    mac_cmake = "shell_integration/MacOSX/CMakeLists.txt"
    text = repo.read(mac_cmake) or ""
    if "OC_APPLICATION_REV_DOMAIN=${APPLICATION_REV_DOMAIN}" not in text:
        res.fail(rule, "the macOS extensions are no longer built with "
                       "OC_APPLICATION_REV_DOMAIN=${APPLICATION_REV_DOMAIN}", mac_cmake)


# --------------------------------------------------------------------------
# Rule: counted upstream strings. Each pattern has a per-file baseline of
# occurrences the fork knowingly keeps. More than the baseline, or a file not
# in it, fails.
# --------------------------------------------------------------------------
@dataclass
class CountRule:
    name: str
    pattern: re.Pattern
    scope: list[str]           # fnmatch globs over tracked paths
    baseline: dict[str, int]   # path -> occurrences allowed
    why: str
    skip_comments: bool = False
    exclude: list[str] = field(default_factory=list)


COUNT_RULES = [
    CountRule(
        name="upstream-update-endpoint",
        pattern=re.compile(r"updates\.nextcloud\.(org|com)", re.I),
        scope=["*"],
        baseline={},
        skip_comments=True,
        why="Files must never call upstream's update server (it sends install-base telemetry).",
    ),
    CountRule(
        name="login-nextcloud-link",
        pattern=re.compile(r"nextcloud\.com", re.I),
        scope=[
            "NEXTCLOUD.cmake",
            "config.h.in",
            "src/gui/wizard/*",
            "src/gui/creds/*",
            "src/libsync/theme.cpp",
            "src/libsync/theme.h",
            "src/libsync/nextcloudtheme.cpp",
            "src/libsync/nextcloudtheme.h",
        ],
        baseline={
            # Self-host guide behind WIZARD_HIDE_SELF_HOST_BUTTON (hidden in Xenia).
            "src/gui/wizard/accountwizardcontroller.cpp": 1,
            # Server URL hint; unused because APPLICATION_SERVER_URL_ENFORCE is ON.
            "src/libsync/nextcloudtheme.cpp": 1,
            # Help URL fallback; APPLICATION_HELP_URL overrides it.
            "src/libsync/theme.cpp": 1,
        },
        skip_comments=True,
        why="The login window must not offer nextcloud.com sign-up or self-host links (XEN-345).",
    ),
    CountRule(
        name="upstream-bundle-id",
        pattern=re.compile(r"com\.nextcloud", re.I),
        scope=[
            "NEXTCLOUD.cmake",
            "CMakeLists.txt",
            "*/CMakeLists.txt",
            "*.cmake",
            "*.plist",
            "*.plist.in",
            "*.pbxproj",
            "*.xcconfig",
            "*.entitlements",
            "*.wxs",
            "*.wxs.in",
            "*.desktop",
            "*.desktop.in",
            "*.appdata.xml*",
            "*.metainfo.xml*",
        ],
        baseline={
            # Upstream's Flatpak recipe; Xenia ships no Flatpak.
            "admin/linux/flatpak/com.nextcloud.desktopclient.nextcloud.metainfo.xml": 3,
            # macOS File Provider action identifiers (not bundle ids). Renaming
            # them would orphan the actions of existing installs.
            "shell_integration/MacOSX/NextcloudIntegration/FileProviderExt/Info.plist": 7,
            "shell_integration/MacOSX/NextcloudIntegration/FileProviderUIExt/Info.plist": 4,
            # Xcode-only "desktopclient" helper target; CMake never builds it.
            "shell_integration/MacOSX/NextcloudIntegration/NextcloudIntegration.xcodeproj/project.pbxproj": 2,
            # NextcloudDev developer-build default.
            "shell_integration/MacOSX/NextcloudIntegration/NextcloudDev/Build.xcconfig": 1,
            # Internal QML module URIs, never visible to the OS.
            "src/gui/search/CMakeLists.txt": 1,
            "src/gui/sharing/CMakeLists.txt": 1,
            # Test-only helper bundle.
            "test/macOS/CMakeLists.txt": 1,
        },
        why="App, extension and package ids must stay under eu.xeniacloud.",
    ),
]


def in_scope(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def check_counts(repo: Repo, res: Result) -> None:
    for rule in COUNT_RULES:
        counts: dict[str, list[int]] = {}
        for path in repo.files():
            if path in GUARD_FILES or not in_scope(path, rule.scope):
                continue
            if rule.exclude and in_scope(path, rule.exclude):
                continue
            text = repo.read(path)
            if text is None:
                continue
            for no, line in enumerate(text.splitlines(), 1):
                if rule.skip_comments and is_comment(line):
                    continue
                n = len(rule.pattern.findall(line))
                if n:
                    counts.setdefault(path, []).extend([no] * n)
        for path, lines in sorted(counts.items()):
            allowed = rule.baseline.get(path, 0)
            if len(lines) > allowed:
                res.fail(rule.name,
                         f"{len(lines)} occurrence(s) of /{rule.pattern.pattern}/ where the "
                         f"baseline allows {allowed}. {rule.why}",
                         path, lines[allowed] if allowed < len(lines) else lines[-1])
        for path, allowed in sorted(rule.baseline.items()):
            have = len(counts.get(path, []))
            if have < allowed:
                res.notes.append(f"{rule.name}: {path} has {have} of {allowed} baselined "
                                 f"occurrences; lower the baseline in rebrand-guard.py.")


# --------------------------------------------------------------------------
# Rule: CalVer release scheme.
# --------------------------------------------------------------------------
RELEASE_WF = ".github/workflows/xenia-release.yml"
VERSION_CMAKE = "VERSION.cmake"
RELEASE_VERSION_FILE = "xenia-release-version.txt"
# XEN-471: a Xenia release build shows its CalVer release, not "35.0.50daily".
VERSION_MARKERS = [
    (r'^\s*set\s*\(\s*MIRALL_VERSION_SUFFIX\s+""\s*\)', "drops the upstream version suffix"),
    (r'^\s*set\s*\(\s*MIRALL_HUMAN_VERSION_STRING\s+"\$\{XENIA_RELEASE_VERSION\}"\s*\)',
     "shows the CalVer release as the human version"),
]


def check_calver(repo: Repo, res: Result) -> None:
    rule = "calver"
    text = repo.read(RELEASE_WF)
    if text is None:
        res.fail(rule, f"{RELEASE_WF} is missing", RELEASE_WF)
    else:
        # Every tag trigger must be the CalVer glob; 'v*' would cut a release
        # from any upstream tag that reaches the fork.
        tags_block = re.search(r"^\s*tags:\s*\n((?:\s+-\s+.*\n)+)", text, re.M)
        if not tags_block:
            res.fail(rule, "the release workflow has no tag trigger list", RELEASE_WF)
        else:
            for raw in re.findall(r"-\s+(.*)", tags_block.group(1)):
                glob = raw.strip().strip("'\"")
                if not glob.startswith("v2[6-9]."):
                    res.fail(rule, f"release tag trigger '{glob}' is not a CalVer vYY.M.D glob",
                             RELEASE_WF)
        if "is not CalVer vYY.M.D[.N]" not in text:
            res.fail(rule, "the release workflow no longer verifies the tag is CalVer", RELEASE_WF)
    vtext = repo.read(VERSION_CMAKE) or ""
    for marker, what in VERSION_MARKERS:
        if not re.search(marker, vtext, re.M):
            res.fail(rule, f"VERSION.cmake lost the XEN-471 rule that {what}", VERSION_CMAKE)
    if repo.exists(RELEASE_VERSION_FILE):
        value = (repo.read(RELEASE_VERSION_FILE) or "").strip()
        if not CALVER_RE.match(value):
            res.fail(rule, f"{RELEASE_VERSION_FILE} holds '{value}', not CalVer YY.M.D[.N]",
                     RELEASE_VERSION_FILE)


# --------------------------------------------------------------------------
# Rule: dead runner label. A job on ubuntu-latest-low never gets a runner in
# this org and queues forever, hiding the run's real conclusion. It is only
# harmless when the job is guarded to upstream's repository, or the whole
# workflow is disabled in this repo.
# --------------------------------------------------------------------------
DEAD_LABEL = "ubuntu-latest-low"
DISABLED_WORKFLOWS = {
    # State "disabled_manually" in Krateos-BV/files-desktop (checked 5 Dec 2026).
    ".github/workflows/block-unconventional-commits.yml",
    ".github/workflows/fixup.yml",
}


# One upstream-only term. Only a positive (==) guard makes the job unreachable
# here; "github.repository != 'nextcloud/desktop'" mentions the same names but
# does the opposite: the job runs in every fork, so it must not count.
UPSTREAM_TERM_RE = re.compile(
    r"""github\.repository\s*==\s*['"]nextcloud/[A-Za-z0-9._-]+['"]"""
    r"""|github\.repository_owner\s*==\s*['"]nextcloud['"]"""
)


def split_top(expr: str, op: str) -> list[str]:
    """Split an expression on op where it is outside quotes and parentheses."""
    parts: list[str] = []
    depth = 0
    quote = ""
    start = 0
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and expr.startswith(op, i):
            parts.append(expr[start:i])
            i += len(op)
            start = i
            continue
        i += 1
    parts.append(expr[start:])
    return parts


def wraps_whole(expr: str) -> bool:
    """True if expr is "( ... )" with the first parenthesis closed at the very end."""
    if not (expr.startswith("(") and expr.endswith(")")):
        return False
    depth = 0
    quote = ""
    for i, ch in enumerate(expr):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i == len(expr) - 1
    return False


def upstream_only_expr(expr: str) -> bool:
    expr = expr.strip()
    while wraps_whole(expr):
        expr = expr[1:-1].strip()
    alternatives = split_top(expr, "||")
    if len(alternatives) > 1:
        # Unreachable here only if every alternative is.
        return all(upstream_only_expr(a) for a in alternatives)
    terms = split_top(expr, "&&")
    if len(terms) > 1:
        # One upstream-only term is enough: the conjunction is false here.
        return any(upstream_only_expr(t) for t in terms)
    # A single term: only the positive test itself counts. "!(...)" and any
    # other term (a negation, a function call, a != test) does not.
    return bool(UPSTREAM_TERM_RE.fullmatch(expr))


def is_upstream_only(condition: str) -> bool:
    """True only if the job-level if: can never be true outside nextcloud/*.

    The expression must reduce to a positive upstream-repository test, joined
    with && to anything else (XEN-494). Under || every alternative must be
    upstream-only; a guard under ! does not count. So
    "github.repository == 'nextcloud/desktop' || github.event_name == 'push'"
    and "!(github.repository == 'nextcloud/desktop')" are unguarded, and
    "!github.event.pull_request.draft && github.repository == 'nextcloud/desktop'"
    is guarded.
    """
    c = condition.strip()
    if len(c) >= 2 and c[0] == c[-1] and c[0] in "'\"" and "${{" in c:
        c = c[1:-1].strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", c, re.S)
    if m:
        c = m.group(1).strip()
    if "${{" in c or "}}" in c:
        # More than one expression block in one condition: not parsed.
        return False
    return upstream_only_expr(c)


def job_blocks(lines: list[str]) -> list[tuple[int, int]]:
    """(start, end) line indexes of each job under the top-level jobs: key."""
    try:
        jobs_at = next(i for i, l in enumerate(lines) if re.match(r"^jobs:\s*(#.*)?$", l))
    except StopIteration:
        return []
    indent = None
    starts: list[int] = []
    end_of_jobs = len(lines)
    for i in range(jobs_at + 1, len(lines)):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cur = len(line) - len(line.lstrip())
        if cur == 0:
            end_of_jobs = i
            break
        if indent is None:
            indent = cur
        if cur == indent and re.match(r"^\s*[A-Za-z0-9_-]+:\s*(#.*)?$", line):
            starts.append(i)
    return [(s, starts[k + 1] if k + 1 < len(starts) else end_of_jobs)
            for k, s in enumerate(starts)]


def job_condition(lines: list[str], start: int, end: int) -> str | None:
    """The job-level if: of a job block, with multi-line values folded to one line.

    A step-level if: does not stop the job queueing, so only the key at the
    job's own property indent counts. Block scalars (if: >, if: |, with any
    chomping indicator) and plain scalars continued on deeper-indented lines
    are joined with spaces, which is what the expression parser sees.
    """
    body = lines[start + 1:end]
    prop_indent = None
    for k, line in enumerate(body):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cur = len(line) - len(line.lstrip())
        if prop_indent is None:
            prop_indent = cur
        if cur != prop_indent:
            continue
        m = re.match(r"^\s*if:\s*(.*?)\s*$", line)
        if not m:
            continue
        value = m.group(1)
        block = re.fullmatch(r"[|>][+-]?[0-9]?[+-]?(\s+#.*)?", value) is not None
        if not block:
            value = re.sub(r"\s+#.*$", "", value)
        more: list[str] = []
        for cont in body[k + 1:]:
            if not cont.strip():
                continue
            if len(cont) - len(cont.lstrip()) <= prop_indent:
                break
            more.append(cont.strip())
        parts = more if block else [value] + more
        joined = " ".join(p for p in parts if p)
        return joined or None
    return None


def check_runner_label(repo: Repo, res: Result) -> None:
    rule = "dead-runner-label"
    for path in repo.files():
        if not fnmatch.fnmatchcase(path, ".github/workflows/*.y*ml") or path in GUARD_FILES:
            continue
        if path in DISABLED_WORKFLOWS:
            continue
        text = repo.read(path)
        if text is None or DEAD_LABEL not in text:
            continue
        lines = text.splitlines()
        blocks = job_blocks(lines)
        for i, line in enumerate(lines):
            if DEAD_LABEL not in line or line.lstrip().startswith("#"):
                continue
            block = next(((s, e) for s, e in blocks if s <= i < e), None)
            cond = job_condition(lines, *block) if block else None
            if not (cond and is_upstream_only(cond)):
                res.fail(rule, f"job uses runner label {DEAD_LABEL}, which never gets a runner "
                               "here, and its job-level if: does not keep it to upstream. Use "
                               "ubuntu-latest, guard the job with "
                               "github.repository == 'nextcloud/desktop' (&& is fine, "
                               "|| and ! around it are not), or disable the workflow and list "
                               "it in DISABLED_WORKFLOWS", path, i + 1)


# --------------------------------------------------------------------------
# Rule: the sign-up fallback in code stays Xenia (XEN-345).
# --------------------------------------------------------------------------
def check_signup_fallback(repo: Repo, res: Result) -> None:
    path = "src/libsync/theme.cpp"
    text = repo.read(path) or ""
    m = re.search(r"Theme::signupUrlForBranding\b.*?\n}\n", text, re.S)
    if not m or XENIA_SIGNUP_FALLBACK not in m.group(0):
        res.fail("login-signup-fallback",
                 f"Theme::signupUrlForBranding no longer falls back to {XENIA_SIGNUP_FALLBACK}",
                 path)


# --------------------------------------------------------------------------
# Rule: the Windows installer artwork stays Xenia (XEN-578). Bitmaps cannot be
# searched for upstream strings, so each one is pinned by content.
# --------------------------------------------------------------------------
INSTALLER_ART = {
    "admin/win/msi/gui/banner.bmp": "423e117414ea7cf8472519c7debf37fb9ca8d3f3e69e741f86441b771c381844",
    "admin/win/msi/gui/dialog.bmp": "ca2d5e6e9b81916fb03468bf92d56b983d5992592d4534a070ecf246f03337ea",
}


def check_installer_art(repo: Repo, res: Result) -> None:
    for path, expected in INSTALLER_ART.items():
        if repo.digest(path) != expected:
            res.fail("installer-art",
                     "the Windows installer bitmap is missing or is not the pinned Xenia artwork "
                     "(XEN-578). If Xenia changed it on purpose, update INSTALLER_ART", path)


CHECKS = [check_cmake, check_bundle_ids, check_counts, check_calver,
          check_runner_label, check_signup_fallback, check_installer_art]


def run(repo: Repo) -> Result:
    res = Result()
    for check in CHECKS:
        check(repo, res)
    return res


# --------------------------------------------------------------------------
# Self-test: plant one regression at a time on top of the real tree and
# require the named rule to fire. A guard that cannot fail is worse than no
# guard (XNT-197), so the check job runs this first.
# --------------------------------------------------------------------------
def sub(repo: Repo, path: str, old: str, new: str) -> dict[str, str]:
    text = repo.read(path)
    if text is None or old not in text:
        raise RuntimeError(f"self-test fixture is stale: '{old}' not found in {path}")
    return {path: text.replace(old, new, 1)}


def append(repo: Repo, path: str, extra: str) -> dict[str, str]:
    return {path: (repo.read(path) or "") + extra}


def regex_sub(repo: Repo, path: str, pattern: str, new: str) -> dict[str, str]:
    text = repo.read(path) or ""
    out, n = re.subn(pattern, new, text, count=1, flags=re.M)
    if n != 1:
        raise RuntimeError(f"self-test fixture is stale: /{pattern}/ not found in {path}")
    return {path: out}


def workflow(name: str, condition: str | None, step_condition: str | None = None) -> str:
    """A one-job workflow on the dead label; condition may span lines (if: >)."""
    job_if = f"    if: {condition}\n" if condition else ""
    step_if = f"        if: {step_condition}\n" if step_condition else ""
    return (f"name: {name}\non: pull_request\njobs:\n  lint:\n{job_if}"
            f"    runs-on: ubuntu-latest-low\n    steps:\n      - run: true\n{step_if}")


GUARD = "github.repository == 'nextcloud/desktop'"
PUSH = "github.event_name == 'push'"

# Upstream-only jobs on ubuntu-latest-low: each must pass.
GUARDED_WORKFLOWS = {
    "plain ==": GUARD,
    "inside ${{ }}": "${{ " + GUARD + " }}",
    "owner ==": "github.repository_owner == 'nextcloud'",
    "== && other": f"{GUARD} && github.event.pull_request.draft == false",
    "!draft && == (XEN-494)": "${{ !github.event.pull_request.draft && " + GUARD + " }}",
    "(==) && (other) (XEN-494)": f"({GUARD}) && ({PUSH})",
    "== || owner == (XEN-494)": f"{GUARD} || github.repository_owner == 'nextcloud'",
    "if: > block (XEN-494)": f">\n      {GUARD} &&\n      {PUSH}",
    "plain scalar over two lines (XEN-494)": f"{GUARD} &&\n      {PUSH}",
}

# Jobs on ubuntu-latest-low that can run in this fork: each must be flagged.
UNGUARDED_WORKFLOW_CASES = [
    ("no if:", None, None),
    ("negated guard (!=)", "github.repository != 'nextcloud/desktop'", None),
    ("owner negated (!=)", "github.repository_owner != 'nextcloud'", None),
    ("guard || other (XEN-494)", f"{GUARD} || {PUSH}", None),
    ("!(guard) (XEN-494)", "${{ !(" + GUARD + ") }}", None),
    ("!(guard && other) (XEN-494)", "${{ !(" + GUARD + " && " + PUSH + ") }}", None),
    ("(guard || other) && x (XEN-494)",
     f"({GUARD} || {PUSH}) && github.event.pull_request.draft == false", None),
    ("(guard) || (other) (XEN-494)", f"({GUARD}) || ({PUSH})", None),
    ("if: > block with || (XEN-494)", f">\n      {GUARD} ||\n      {PUSH}", None),
    ("if: |- block with !(...) (XEN-494)", "|-\n      ${{ !(" + GUARD + ") }}", None),
    ("plain scalar over two lines with || (XEN-494)", f"{GUARD} ||\n      {PUSH}", None),
    ("guard inside a string literal",
     "contains(github.event.pull_request.title, 'x github.repository == ''nextcloud/desktop'' y')", None),
    ("guard only on a step", None, GUARD),
    ("this fork's own name", "github.repository == 'Krateos-BV/files-desktop'", None),
]


def self_test(root: str) -> int:
    base = Repo(root)
    C = CMAKE_FILE
    cases = [
        ("app name back to Nextcloud", "cmake-branding",
         lambda: sub(base, C, 'APPLICATION_NAME       "Xenia Files"', 'APPLICATION_NAME       "Nextcloud"')),
        ("bundle id back to com.nextcloud", "cmake-branding",
         lambda: regex_sub(base, C, r'(APPLICATION_REV_DOMAIN\s+)"[^"]+"', r'\1"com.nextcloud.desktopclient"')),
        ("D-Bus name back to nextcloud.com", "cmake-branding",
         lambda: regex_sub(base, C, r'(APPLICATION_REV_DOMAIN_DBUS\s+)"[^"]+"', r'\1"desktopclient.nextcloud.com"')),
        ("update repository not Krateos-BV", "cmake-branding",
         lambda: regex_sub(base, C, r'(XENIA_UPDATE_REPOSITORY\s+)"[^"]+"', r'\1"nextcloud/desktop"')),
        ("update URL back to updates.nextcloud.org", "upstream-update-endpoint",
         lambda: regex_sub(base, C, r'(APPLICATION_UPDATE_URL\s+)"[^"]+"', r'\1"https://updates.nextcloud.org/client/"')),
        ("updates.nextcloud.org in source", "upstream-update-endpoint",
         lambda: append(base, "src/gui/updater/updater.cpp",
                        '\nstatic const char *kUrl = "https://updates.nextcloud.org/client/";\n')),
        ("upstream updater switched on", "cmake-branding",
         lambda: regex_sub(base, C, r'(option\(\s*BUILD_UPDATER\s+"[^"]*"\s+)OFF', r'\1ON')),
        ("Xenia update check switched off", "cmake-branding",
         lambda: regex_sub(base, C, r'(option\(\s*XENIA_UPDATE_CHECK\s+"[^"]*"\s+)ON', r'\1OFF')),
        ("sign-up URL back to nextcloud.com", "cmake-branding",
         lambda: regex_sub(base, C, r'(APPLICATION_SIGNUP_URL\s+)"[^"]+"', r'\1"https://nextcloud.com/sign-up/"')),
        ("self-host button shown again", "cmake-branding",
         lambda: regex_sub(base, C, r'(WIZARD_HIDE_SELF_HOST_BUTTON\s+)ON', r'\1OFF')),
        ("server URL no longer enforced", "cmake-branding",
         lambda: regex_sub(base, C, r'(APPLICATION_SERVER_URL_ENFORCE\s+)ON', r'\1OFF')),
        ("sign-up link added to the login wizard", "login-nextcloud-link",
         lambda: append(base, "src/gui/wizard/accountwizardcontroller.cpp",
                        '\nvoid x() { Utility::openBrowser(QUrl(QStringLiteral("https://nextcloud.com/sign-up/"))); }\n')),
        ("self-host link added to the login QML", "login-nextcloud-link",
         lambda: append(base, "src/gui/wizard/qml/ServerPage.qml",
                        '\nText { text: "<a href=\\"https://nextcloud.com/install/\\">Self-host</a>" }\n')),
        ("code sign-up fallback back to nextcloud.com", "login-signup-fallback",
         lambda: sub(base, "src/libsync/theme.cpp", XENIA_SIGNUP_FALLBACK, "https://nextcloud.com/signup/")),
        ("app bundle id hard-coded upstream", "bundle-id",
         lambda: sub(base, "cmake/modules/MacOSXBundleInfo.plist.in", "@APPLICATION_REV_DOMAIN@",
                     "com.nextcloud.desktopclient")),
        ("new com.nextcloud target in the Xcode project", "upstream-bundle-id",
         lambda: append(base, "shell_integration/MacOSX/NextcloudIntegration/NextcloudIntegration.xcodeproj/project.pbxproj",
                        '\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = "com.nextcloud.desktopclient.NewExt";\n')),
        ("new upstream plist with com.nextcloud id", "upstream-bundle-id",
         lambda: {"shell_integration/MacOSX/NewExt/Info.plist":
                  "<key>CFBundleIdentifier</key><string>com.nextcloud.desktopclient.NewExt</string>\n"}),
        ("CalVer check removed from NEXTCLOUD.cmake", "calver",
         lambda: sub(base, C, CMAKE_CALVER_MARKER, "xenia-release-version.txt is free-form")),
        ("XEN-471 suffix drop removed", "calver",
         lambda: regex_sub(base, VERSION_CMAKE, r'^(\s*)set\(MIRALL_VERSION_SUFFIX ""\)', r'\1set(MIRALL_VERSION_SUFFIX "daily")')),
        ("XEN-471 human version removed", "calver",
         lambda: regex_sub(base, VERSION_CMAKE, r'^(\s*)set\(MIRALL_HUMAN_VERSION_STRING "\$\{XENIA_RELEASE_VERSION\}"\)',
                           r'\1set(MIRALL_HUMAN_VERSION_STRING "${MIRALL_VERSION_FULL}")')),
        ("release triggered by any v* tag", "calver",
         lambda: regex_sub(base, RELEASE_WF, r"^(\s+)- 'v2\[6-9\]\.\[0-9\]\+\.\[0-9\]\+'$",
                           r"\1- 'v*'")),
        ("tracked non-CalVer release version", "calver",
         lambda: {RELEASE_VERSION_FILE: "35.0.50\n"}),
        ("installer banner replaced", "installer-art",
         lambda: {"admin/win/msi/gui/banner.bmp": "upstream artwork"}),
        ("installer side panel replaced", "installer-art",
         lambda: {"admin/win/msi/gui/dialog.bmp": "upstream artwork"}),
    ]
    for label, cond, step_cond in UNGUARDED_WORKFLOW_CASES:
        wf = workflow("selftest-plant", cond, step_cond)
        cases.append((f"ubuntu-latest-low job, {label}", "dead-runner-label",
                      lambda wf=wf: {".github/workflows/xenia-selftest-plant.yml": wf}))
    failures = 0

    # The self-test proves the rules fire; whether this tree is clean is the
    # check step's job. So each case only counts findings that the plant
    # added on top of the tree as it is, which keeps the self-test meaningful
    # (and quiet) on a branch that already carries a regression.
    def key(f: Finding) -> tuple:
        return (f.rule, f.path, f.message)

    clean = run(base)
    clean_keys = {key(f) for f in clean.findings}
    clean_rules = {f.rule for f in clean.findings}
    if clean.findings:
        print(f"note: this tree already has {len(clean.findings)} finding(s) "
              f"({', '.join(sorted(clean_rules))}); the check step reports them.")
    else:
        print("ok   tree as checked out has no findings")

    # Negative cases: an upstream-only job on ubuntu-latest-low must pass.
    for label, cond in GUARDED_WORKFLOWS.items():
        got = run(Repo(root, {".github/workflows/upstream-guarded.yml": workflow("g", cond)}))
        if any(f.path.endswith("upstream-guarded.yml") for f in got.findings):
            print(f"FAIL upstream-only job ({label}) was flagged for ubuntu-latest-low")
            failures += 1
        else:
            print(f"ok   upstream-only job ({label}) passes")

    for label, want_rule, make in cases:
        try:
            overlay = make()
        except RuntimeError as exc:
            if want_rule in clean_rules:
                # The pattern this case plants is already regressed in the
                # tree, and that finding is itself proof the rule fires.
                print(f"ok   {label}: already flagged in this tree")
                continue
            print(f"FAIL {label}: {exc}")
            failures += 1
            continue
        if want_rule in clean_rules and all(base.read(k) == v for k, v in overlay.items()):
            print(f"ok   {label}: already flagged in this tree")
            continue
        got = run(Repo(root, overlay))
        added = sorted({f.rule for f in got.findings if key(f) not in clean_keys})
        if want_rule in added:
            print(f"ok   {label} -> {', '.join(added)}")
        else:
            print(f"FAIL {label}: expected rule '{want_rule}' to fire, new findings: "
                  f"{added or 'none'}")
            failures += 1

    total = len(cases) + len(GUARDED_WORKFLOWS)
    print(f"\nSelf-test: {total - failures}/{total} passed.")
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    root = subprocess.run(["git", "rev-parse", "--show-toplevel"], check=True,
                          capture_output=True, text=True).stdout.strip()
    if "--self-test" in argv:
        return self_test(root)
    res = run(Repo(root))
    gha = os.environ.get("GITHUB_ACTIONS") == "true"
    for note in res.notes:
        print(f"::notice::{note}" if gha else f"note: {note}")
    if not res.findings:
        print(f"Rebrand guard: clean ({len(CHECKS)} checks, {len(COUNT_RULES)} counted patterns).")
        return 0
    for f in res.findings:
        loc = f"{f.path}:{f.line}" if f.line else f.path
        print(f"[{f.rule}] {loc}: {f.message}")
        if gha:
            where = f"file={f.path}" + (f",line={f.line}" if f.line else "") if f.path else ""
            print(f"::error {where}::[{f.rule}] {f.message}")
    print(f"\nRebrand guard: {len(res.findings)} regression(s). Fix them on this branch "
          "before merging (XEN-476).")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
