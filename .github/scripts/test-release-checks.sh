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
expect fail "gate: no dmg digest exported"                "$G" macos true true "" "$tmp/good.json"
expect fail "gate: stored DMG differs from validated DMG" "$G" macos true true "$macsha" "$tmp/badmac.json"
jq '.assets|=map(select(.name|endswith(".dmg")|not))|.' "$tmp/good.json" > "$tmp/nodmg.json"
expect fail "gate: no dmg on the release"                 "$G" macos true true "$macsha" "$tmp/nodmg.json"

# notes: tiny repo with a tag, an upstream sync merge, a normal merge and a second tag.
r="$tmp/repo"; git init -q -b main "$r"; g() { git -C "$r" -c user.name=t -c user.email=t@t "$@"; }
echo a > "$r/f"; g add f; g commit -qm "base"; g tag v26.11.1
g checkout -q -b sync/upstream-x; echo u1 > "$r/u"; g add u; g commit -qm "upstream: fix thing"
echo u2 >> "$r/u"; g commit -qam "upstream: other thing"; g checkout -q main
g merge -q --no-ff sync/upstream-x -m "Merge pull request #1 from Krateos-BV/sync/upstream-x"
g checkout -q -b feat; echo x > "$r/x"; g add x; g commit -qm "feat: ours (XEN-1)"; g checkout -q main
g merge -q --no-ff feat -m "Merge pull request #2 from Krateos-BV/feat"
g tag v34.0.3; g tag v26.12.1
[ "$("$G" notes-prev v26.12.1 "$r")" = "v26.11.1" ] && { echo "PASS notes-prev skips upstream tag"; pass=$((pass+1)); } || { echo "FAIL notes-prev"; failn=$((failn+1)); }
out=$("$here/release-notes.sh" upstream v26.11.1 v26.12.1 "$r")
if grep -q "upstream: fix thing" <<<"$out" && grep -q "upstream: other thing" <<<"$out" && ! grep -q "ours" <<<"$out"; then
	echo "PASS notes list only upstream commits"; pass=$((pass+1)); else echo "FAIL notes upstream list"; echo "$out"; failn=$((failn+1)); fi
[ -z "$("$here/release-notes.sh" upstream "" v26.12.1 "$r")" ] && { echo "PASS notes empty without previous tag"; pass=$((pass+1)); } || { echo "FAIL notes empty"; failn=$((failn+1)); }

echo "$pass passed, $failn failed"
[ "$failn" -eq 0 ]
