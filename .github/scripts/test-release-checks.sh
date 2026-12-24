#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Self-test for release-checksums.sh, release-gate.sh and release-notes.sh (XEN-478).
# The forced-mismatch cases are the "dry run" the ticket asks for: each must exit
# non-zero, which is what leaves the release a draft.

set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
pass=0; failn=0

expect() { # expect <ok|fail> <name> <cmd...>
	local want="$1" name="$2"; shift 2
	if "$@" >"$tmp/out" 2>&1; then got=ok; else got=fail; fi
	if [ "$got" = "$want" ]; then echo "PASS $name"; pass=$((pass+1))
	else echo "FAIL $name (wanted $want, got $got)"; sed 's/^/    /' "$tmp/out"; failn=$((failn+1)); fi
}

mkdir "$tmp/dist"
printf 'mac' > "$tmp/dist/Xenia-Files-v26.12.1-macos-arm64-signed.dmg"
cp "$tmp/dist/Xenia-Files-v26.12.1-macos-arm64-signed.dmg" "$tmp/dist/Xenia.Files-macos-arm64.dmg"
printf 'win' > "$tmp/dist/Xenia-Files-v26.12.1-windows-x64-unsigned.msi"
"$here/release-checksums.sh" generate "$tmp/dist" >/dev/null
macsha=$(sha256sum "$tmp/dist/Xenia.Files-macos-arm64.dmg" | cut -d' ' -f1)

mkrelease() { # mkrelease <out> <mac-digest> [win-digest]
	local winsha; winsha=$(sha256sum "$tmp/dist/Xenia-Files-v26.12.1-windows-x64-unsigned.msi" | cut -d' ' -f1)
	jq -n --arg m "$2" --arg w "${3:-$winsha}" '{assets:[
	 {name:"Xenia-Files-v26.12.1-macos-arm64-signed.dmg",digest:("sha256:"+$m)},
	 {name:"Xenia.Files-macos-arm64.dmg",digest:("sha256:"+$m)},
	 {name:"Xenia-Files-v26.12.1-windows-x64-unsigned.msi",digest:("sha256:"+$w)},
	 {name:"SHA256SUMS",digest:"sha256:x"}]}' > "$1"
}
mkrelease "$tmp/good.json" "$macsha"
mkrelease "$tmp/badmac.json" "$(printf 'x%.0s' {1..64})"
mkrelease "$tmp/badwin.json" "$macsha" "$(printf '0%.0s' {1..64})"

C="$here/release-checksums.sh"; G="$here/release-gate.sh"
expect ok   "checksums: good release verifies"            "$C" verify-published "$tmp/dist/SHA256SUMS" "$tmp/dist/SHA256SUMS" "$tmp/good.json"
expect fail "checksums: forced digest mismatch"           "$C" verify-published "$tmp/dist/SHA256SUMS" "$tmp/dist/SHA256SUMS" "$tmp/badwin.json"
cp "$tmp/dist/SHA256SUMS" "$tmp/pub"; echo "deadbeef  extra" >> "$tmp/pub"
expect fail "checksums: published SHA256SUMS differs"     "$C" verify-published "$tmp/dist/SHA256SUMS" "$tmp/pub" "$tmp/good.json"
grep -v msi "$tmp/dist/SHA256SUMS" > "$tmp/short"
expect fail "checksums: asset without a line"             "$C" verify-published "$tmp/short" "$tmp/short" "$tmp/good.json"

expect ok   "gate: signed, stapled, digest equal"         "$G" macos true true "$macsha" "$tmp/good.json"
expect fail "gate: macOS unsigned"                        "$G" macos false true "$macsha" "$tmp/good.json"
expect fail "gate: stapler validate not reported"         "$G" macos true "" "$macsha" "$tmp/good.json"
expect fail "gate: malformed dmg digest (not hex)"       "$G" macos true true "zzzz" "$tmp/good.json"
expect fail "gate: malformed dmg digest (too short)"      "$G" macos true true "${macsha:0:63}" "$tmp/good.json"
expect fail "gate: malformed dmg digest (uppercase)"      "$G" macos true true "$(printf '%s' "$macsha" | tr a-f A-F | tr 0-9 A-F | head -c 64)" "$tmp/good.json"
expect fail "gate: no dmg digest exported"                "$G" macos true true "" "$tmp/good.json"
expect fail "gate: stored DMG differs from validated DMG" "$G" macos true true "$macsha" "$tmp/badmac.json"
jq '.assets|=map(select(.name|endswith(".dmg")|not))|.' "$tmp/good.json" > "$tmp/nodmg.json"
expect fail "gate: no dmg on the release"                 "$G" macos true true "$macsha" "$tmp/nodmg.json"

# notes: real-shaped history. upstream/master has its own commits; a PR branch merges
# it (subject carries no "sync" hint), the PR is merged into main; a separate PR of
# ours has "weekly upstream sync" in its subject and merges main into its branch.
r="$tmp/repo"; git init -q -b main "$r"; g() { git -C "$r" -c user.name=t -c user.email=t@t "$@"; }
echo a > "$r/f"; g add f; g commit -qm "base"; g tag v26.11.1
g checkout -q -b upstream-master; echo u1 > "$r/u"; g add u; g commit -qm "upstream: fix thing" --author="Nc <nc@x>"
echo u2 >> "$r/u"; g commit -qam "upstream: other thing" --author="Nc <nc@x>"
g checkout -q main; echo m > "$r/m"; g add m; g commit -qm "main: own work"
g checkout -q -b pr-sync; echo r > "$r/r"; g add r; g commit -qm "ci: resolver tweak (XEN-2)"
g merge -q --no-ff upstream-master -m "merge nextcloud/desktop master into the branch"
g checkout -q main; g merge -q --no-ff pr-sync -m "Merge pull request #70: merge nextcloud/desktop master into main"
g checkout -q -b pr-alarm main~1; echo d > "$r/d"; g add d; g commit -qm "ci(sync): add a drift alarm to the weekly upstream sync (XEN-387)"
g merge -q --no-ff main -m "Merge main into pr-alarm"
g checkout -q main; g merge -q --no-ff pr-alarm -m "Merge pull request #74: drift alarm in the weekly upstream sync"
g tag v34.0.3; g tag v26.12.1.1; g tag v26.12.1.2; echo n > "$r/n"; g add n; g commit -qm "next"; g tag v26.12.2
printf 'v26.12.1.1\n' > "$tmp/pub"
[ "$("$G" notes-prev v26.12.2 "$r" "$tmp/pub")" = "v26.12.1.1" ] && { echo "PASS notes-prev prefers the published tag on a shared commit"; pass=$((pass+1)); } || { echo "FAIL notes-prev published"; failn=$((failn+1)); }
printf 'v26.12.1.2\n' > "$tmp/pub"
[ "$("$G" notes-prev v26.12.2 "$r" "$tmp/pub")" = "v26.12.1.2" ] && { echo "PASS notes-prev follows the published list"; pass=$((pass+1)); } || { echo "FAIL notes-prev published b"; failn=$((failn+1)); }
: > "$tmp/pub"
[ "$("$G" notes-prev v26.12.2 "$r" "$tmp/pub")" = "v26.12.1.2" ] && { echo "PASS notes-prev tie-break is deterministic (higher version)"; pass=$((pass+1)); } || { echo "FAIL notes-prev tie"; failn=$((failn+1)); }
[ "$("$G" notes-prev v26.12.1.1 "$r")" = "v26.11.1" ] && { echo "PASS notes-prev skips upstream tag"; pass=$((pass+1)); } || { echo "FAIL notes-prev skip"; failn=$((failn+1)); }
out=$("$here/release-notes.sh" upstream v26.11.1 v26.12.2 "$r")
if grep -q "upstream: fix thing" <<<"$out" && grep -q "upstream: other thing" <<<"$out" \
   && ! grep -q "drift alarm\|main: own work\|resolver tweak" <<<"$out"; then
	echo "PASS notes list the upstream commits only"; pass=$((pass+1)); else echo "FAIL notes upstream list"; echo "$out"; failn=$((failn+1)); fi
[ -z "$("$here/release-notes.sh" upstream "" v26.12.2 "$r")" ] && { echo "PASS notes empty without previous tag"; pass=$((pass+1)); } || { echo "FAIL notes empty"; failn=$((failn+1)); }

# XEN-550: a notice file added since the previous release is in the notes once, and
# drops out of the following release by itself.
mkdir -p "$r/.github/release-notes"
printf '### Rename warning\n' > "$r/.github/release-notes/rename.md"; g add .github; g commit -qm "notice"; g tag v26.12.3
echo z > "$r/z"; g add z; g commit -qm "later"; g tag v26.12.4
[ "$("$here/release-notes.sh" notices v26.12.2 v26.12.3 "$r")" = "### Rename warning" ] && { echo "PASS notice added since previous release is included"; pass=$((pass+1)); } || { echo "FAIL notice included"; failn=$((failn+1)); }
n=$("$here/release-notes.sh" notices v26.12.3 v26.12.4 "$r") && [ -z "$n" ] && { echo "PASS notice not repeated in the next release"; pass=$((pass+1)); } || { echo "FAIL notice repeated"; failn=$((failn+1)); }
n=$("$here/release-notes.sh" notices "" v26.12.3 "$r") && [ -z "$n" ] && { echo "PASS no notices without previous tag"; pass=$((pass+1)); } || { echo "FAIL notices without previous tag"; failn=$((failn+1)); }
# A tag without a published release (failed or cancelled run) must not become the
# previous release, or its notices and changes drop out of the next notes.
printf 'v26.12.2\n' > "$tmp/pub"
[ "$("$G" notes-prev v26.12.4 "$r" "$tmp/pub")" = "v26.12.2" ] && { echo "PASS notes-prev skips an unpublished tag in between"; pass=$((pass+1)); } || { echo "FAIL notes-prev unpublished"; failn=$((failn+1)); }
# XEN-550: a release marked prerelease is held back, so it is not the previous release.
rel='{"tag_name":"v26.12.1","draft":false,"prerelease":false}
{"tag_name":"v26.12.2","draft":false,"prerelease":true}
{"tag_name":"v26.12.3","draft":true,"prerelease":false}'
[ "$("$G" published-tags <<<"$rel")" = "v26.12.1" ] && { echo "PASS published-tags leaves out drafts and prereleases"; pass=$((pass+1)); } || { echo "FAIL published-tags"; failn=$((failn+1)); }

echo "$pass passed, $failn failed"
[ "$failn" -eq 0 ]
