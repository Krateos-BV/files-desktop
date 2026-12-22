#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Generated sections of the Xenia Files release notes (XEN-478, XEN-550).
#
#   release-notes.sh upstream <prev-tag> <tag> [<git-dir>]
#
# Lists the upstream (Nextcloud) commits that came in between <prev-tag> and <tag>.
# Detection is structural, not by subject or branch name. For every first-parent
# merge M in the range, look at the merge commits X inside the merged side
# (M^1..M^2). X is an upstream merge when its second parent is not already in main's
# history (not an ancestor of M^1): that excludes "merge main into the branch"
# merges. The upstream commits are the non-merge commits of X^2 that X^1 did not
# have, minus anything already in M^1. Capped at 150 lines. Prints nothing when
# there are none or when <prev-tag> is empty (the PR list from GitHub's generated
# notes covers that case).
#
#   release-notes.sh notices <prev-tag> <tag> [<git-dir>]
#
# Prints the hand-written warnings for users: every .github/release-notes/*.md file
# added between <prev-tag> and <tag>, as committed at <tag>. A notice therefore
# appears in one published release only. To warn about a change, add a new file
# there in the pull request that makes it; editing an old file has no effect.
# Prints nothing when <prev-tag> is empty.

upstream() {
	local prev="$1" tag="$2" dir="${3:-.}" m x all total cap=150
	[ -n "$prev" ] || return 0
	all=$(mktemp); trap 'rm -f "$all"' RETURN
	while read -r m; do
		while read -r x; do
			if git -C "$dir" merge-base --is-ancestor "${x}^2" "${m}^1"; then continue; fi
			git -C "$dir" log --no-merges --format='%h %s' "${x}^2" --not "${x}^1" "${m}^1" >> "$all"
		done < <(git -C "$dir" rev-list --merges "${m}^1..${m}^2")
	done < <(git -C "$dir" rev-list --first-parent --merges "${prev}..${tag}")
	awk '!seen[$1]++' "$all" > "$all.u"; mv "$all.u" "$all"
	total=$(wc -l < "$all")
	[ "$total" -gt 0 ] || return 0
	echo "### Upstream changes included"
	echo
	head -n "$cap" "$all" | sed 's/^/- /'
	if [ "$total" -gt "$cap" ]; then
		echo "- ... and $((total - cap)) more upstream commits."
	fi
}

notices() {
	local prev="$1" tag="$2" dir="${3:-.}" files f
	[ -n "$prev" ] || return 0
	files=$(git -C "$dir" diff --no-renames --diff-filter=A --name-only "$prev" "$tag" -- '.github/release-notes/*.md') || return 1
	for f in $files; do
		git -C "$dir" show "${tag}:${f}" || return 1
		echo
	done
}

case "${1:-}" in
	upstream)
		[ $# -ge 3 ] || { echo "usage: $0 upstream <prev-tag> <tag> [<git-dir>]" >&2; exit 1; }
		upstream "$2" "$3" "${4:-.}"
		;;
	notices)
		[ $# -ge 3 ] || { echo "usage: $0 notices <prev-tag> <tag> [<git-dir>]" >&2; exit 1; }
		notices "$2" "$3" "${4:-.}"
		;;
	*)
		echo "usage: $0 upstream|notices <prev-tag> <tag> [<git-dir>]" >&2
		exit 1
		;;
esac
