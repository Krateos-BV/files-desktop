#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Upstream section of the Xenia Files release notes (XEN-478).
#
#   release-notes.sh upstream <prev-tag> <tag> [<git-dir>]
#
# Lists the upstream (Nextcloud) commits that came in with the sync merges between
# <prev-tag> and <tag>: for every first-parent merge in the range whose subject says
# "Upstream sync" or whose branch is sync/upstream-*, the non-merge commits on the
# merged side (M^1..M^2). Capped at 150 lines. Prints nothing when there are none.
# An empty <prev-tag> means "no earlier release": prints nothing (the PR list from
# GitHub's generated notes covers that case).

set -euo pipefail

upstream() {
	local prev="$1" tag="$2" dir="${3:-.}" m n=0 total=0 cap=150 out=""
	[ -n "$prev" ] || return 0
	while read -r m; do
		local subj
		subj=$(git -C "$dir" log -1 --format=%s "$m")
		case "$subj" in
			*[Uu]pstream\ sync*|*sync/upstream-*) ;;
			*) continue ;;
		esac
		while read -r line; do
			[ -n "$line" ] || continue
			total=$((total + 1))
			if [ "$n" -lt "$cap" ]; then
				out+="- ${line}"$'\n'
				n=$((n + 1))
			fi
		done < <(git -C "$dir" log --no-merges --format='%h %s' "${m}^1..${m}^2")
	done < <(git -C "$dir" rev-list --first-parent --merges "${prev}..${tag}")
	[ "$total" -gt 0 ] || return 0
	echo "### Upstream changes included"
	echo
	printf '%s' "$out"
	if [ "$total" -gt "$cap" ]; then
		echo "- ... and $((total - cap)) more upstream commits."
	fi
}

case "${1:-}" in
	upstream)
		[ $# -ge 3 ] || { echo "usage: $0 upstream <prev-tag> <tag> [<git-dir>]" >&2; exit 1; }
		upstream "$2" "$3" "${4:-.}"
		;;
	*)
		echo "usage: $0 upstream <prev-tag> <tag> [<git-dir>]" >&2
		exit 1
		;;
esac
