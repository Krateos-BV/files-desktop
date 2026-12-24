#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Publish gate for a Xenia Files release (XEN-478).
#
#   release-gate.sh macos <macos-sign> <stapled> <dmg-sha256> <release.json>
#       Passes only if the macOS DMG on the release is signed and notarised AND is
#       the very file that passed `xcrun stapler validate` in the macOS job:
#         1. macos-sign is "true" (the secrets-report job found all APPLE_* secrets);
#         2. stapled is "true" (the macOS job exports it only after stapler validate
#            and spctl succeeded on the DMG);
#         3. dmg-sha256 is a 64-hex digest taken from that validated DMG;
#         4. every .dmg asset on the release (versioned and fixed-name copy) has a
#            GitHub-computed digest equal to it, and there is at least one.
#       stapler needs macOS, so it runs in the macOS job; tying the digest here is
#       what makes the Linux release job's decision about those same bytes.
#
#   release-gate.sh notes-prev <tag> [<git-dir> [<published-tags-file>]]
#       Prints the previous Xenia CalVer tag before <tag> (empty if none). When the
#       published list is not empty, tags without a published release are skipped.
#
#   release-gate.sh published-tags
#       Reads GitHub release objects (JSON, one after another) on stdin and prints
#       the tags of the published stable ones. Drafts and prereleases are left out:
#       a release marked prerelease is held back from users.
#
# Any failure exits non-zero and the release stays a draft.

set -euo pipefail

die() { echo "::error::$*" >&2; exit 1; }

gate_macos() {
	local sign="$1" stapled="$2" want="$3" release_json="$4"
	[ -f "$release_json" ] || die "Missing release JSON: $release_json"
	[ "$sign" = "true" ] || die "macOS is not signed (macos-sign='$sign'); not publishing"
	[ "$stapled" = "true" ] || die "macOS job did not report a validated stapled DMG (stapled='$stapled'); not publishing"
	printf '%s' "$want" | grep -Eq '^[0-9a-f]{64}$' || die "macOS job did not export a valid DMG sha256 ('$want'); not publishing"

	local dmgs
	dmgs=$(jq -r '.assets[] | select(.name | endswith(".dmg")) | [.name, (.digest // "")] | @tsv' "$release_json")
	[ -n "$dmgs" ] || die "No .dmg asset on the release; not publishing"

	local name digest fail=0
	while IFS=$'\t' read -r name digest; do
		if [ "${digest#sha256:}" = "$want" ]; then
			echo "OK  $name  stored digest equals the stapler-validated DMG ($want)"
		else
			echo "::error::$name: stored digest '$digest' != validated DMG sha256:$want"
			fail=1
		fi
	done <<< "$dmgs"
	[ "$fail" -eq 0 ] || exit 1
	echo "OK: macOS gate passed"
}

notes_prev() {
	local tag="$1" dir="${2:-.}" published="${3:-}" t c ts ver key best="" bestkey=""
	# Newest CalVer tag reachable from the parent of this tag's commit. The glob keeps
	# upstream tags (v34.*, v2.6.*) out; the grep enforces the full pattern. Newest
	# means the committer date of the commit the tag points at. <published> is a file
	# with one published tag name per line; when it is not empty, other tags (failed
	# or cancelled runs) do not count. Two tags on one commit tie on the higher
	# version.
	while read -r t; do
		[ "$t" = "$tag" ] && continue
		printf '%s' "$t" | grep -Eq '^v2[6-9]\.[0-9]+\.[0-9]+(\.[0-9]+)?$' || continue
		c=$(git -C "$dir" rev-list -n1 "$t")
		ts=$(git -C "$dir" log -1 --format=%ct "$c")
		if [ -n "$published" ] && [ -s "$published" ]; then grep -qxF -- "$t" "$published" || continue; fi
		# key: commit time, then version order (zero-padded fields)
		ver=$(printf '%s' "${t#v}" | awk -F. '{printf "%05d%05d%05d%05d", $1,$2,$3,($4==""?0:$4+1)}')
		key=$(printf '%012d-%s' "$ts" "$ver")
		if [ -z "$bestkey" ] || [[ "$key" > "$bestkey" ]]; then best="$t"; bestkey="$key"; fi
	done < <(git -C "$dir" tag --merged "${tag}^" --list 'v2[6-9].*')
	[ -z "$best" ] || echo "$best"
	return 0
}

published_tags() {
	jq -r 'select(.draft == false and .prerelease == false) | .tag_name'
}

case "${1:-}" in
	published-tags)
		published_tags
		;;
	macos)
		[ $# -eq 5 ] || die "usage: $0 macos <macos-sign> <stapled> <dmg-sha256> <release.json>"
		gate_macos "$2" "$3" "$4" "$5"
		;;
	notes-prev)
		[ $# -ge 2 ] || die "usage: $0 notes-prev <tag> [<git-dir> [<published-tags-file>]]"
		notes_prev "$2" "${3:-.}" "${4:-}"
		;;
	*)
		die "usage: $0 {macos ... | notes-prev ... | published-tags}"
		;;
esac
