#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 XeniaCloud
# SPDX-License-Identifier: GPL-2.0-or-later
#
# XEN-404 (from talk-desktop XEN-391): tests the "Verify the source run" step of xenia-windows-smoke.yml. The
# step's own PowerShell is pulled out of the workflow and run under pwsh with
# Invoke-RestMethod replaced by a function that serves fixtures, so what is tested
# is the shipped text, not a copy. Needs pwsh (preinstalled on ubuntu-latest).

set -uo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
pwsh_bin=${PWSH:-pwsh}

python3 - "$root/.github/workflows/xenia-windows-smoke.yml" "$tmp/step.ps1" <<'PY'
import sys, yaml
wf = yaml.safe_load(open(sys.argv[1]))
steps = [s for j in wf['jobs'].values() for s in j['steps']
         if s.get('name', '').startswith('Verify the source run')]
assert len(steps) == 1, 'step not found'
open(sys.argv[2], 'w').write(steps[0]['run'])
PY
[ $? -eq 0 ] || { echo "FAIL could not extract the step"; exit 1; }

cat > "$tmp/prelude.ps1" <<'PS'
function Invoke-RestMethod {
  param([hashtable]$Headers, [string]$Uri)
  if ($Uri -like '*/actions/runs/*') { return (Get-Content -Raw $env:FIX_RUN | ConvertFrom-Json) }
  if ($Uri -like '*/git/ref/tags/*') {
    if ($env:FIX_REF -eq 'MISSING') { throw 'Not Found' }
    return (Get-Content -Raw $env:FIX_REF | ConvertFrom-Json)
  }
  throw "unexpected $Uri"
}
PS
cat "$tmp/prelude.ps1" "$tmp/step.ps1" > "$tmp/all.ps1"

pass=0; failn=0
mkrun() { # name path head_branch event conclusion repo [head_sha]
	jq -n --arg n "$1" --arg p "$2" --arg b "$3" --arg e "$4" --arg c "$5" --arg r "$6" --arg s "${7:-abc123}" \
	 '{name:$n,path:$p,head_branch:$b,event:$e,conclusion:$c,head_sha:$s,repository:{full_name:$r},head_repository:{full_name:$r}}' > "$tmp/run.json"
}
mkref() { jq -n --arg r "$1" --arg t "$2" --arg s "$3" '{ref:$r,object:{type:$t,sha:$s}}' > "$tmp/ref.json"; }
check() { # check <ok|fail> <name> <run_id>
	local want="$1" name="$2" rid="${3:-42}"
	: > "$tmp/genv"
	if RUN_ID="$rid" GITHUB_REPOSITORY=Krateos-BV/files-desktop GH_TOKEN=x GITHUB_ENV="$tmp/genv" \
	   FIX_RUN="$tmp/run.json" FIX_REF="${FIX_REF_OVERRIDE:-$tmp/ref.json}" \
	   "$pwsh_bin" -NoProfile -NonInteractive -File "$tmp/all.ps1" >"$tmp/out" 2>&1; then got=ok; else got=fail; fi
	if [ "$got" = "$want" ]; then echo "PASS $name"; pass=$((pass+1))
	else echo "FAIL $name (wanted $want, got $got)"; sed 's/^/    /' "$tmp/out"; failn=$((failn+1)); fi
}

R=Krateos-BV/files-desktop
CI=.github/workflows/xenia-ci.yml; REL=.github/workflows/xenia-release.yml
CIN='Xenia Files CI (unsigned)'; RELN='Xenia Files Release'
mkref refs/tags/v26.12.1 commit abc123

mkrun "$CIN" $CI main workflow_dispatch success $R
check ok   "CI dispatch on main is accepted"
grep -q '^CANDIDATE_TAG=$' "$tmp/genv" && { echo "PASS CI run has no candidate tag"; pass=$((pass+1)); } || { echo "FAIL CI candidate tag"; failn=$((failn+1)); }
mkrun "$CIN" "$CI@refs/heads/main" main workflow_dispatch success $R
check ok   "run.path with an @ref suffix is accepted"
mkrun "$RELN" $REL v26.12.1 push success $R
check ok   "release run of a real tag is accepted"
grep -q '^CANDIDATE_TAG=v26.12.1$' "$tmp/genv" && { echo "PASS release run sets the candidate tag"; pass=$((pass+1)); } || { echo "FAIL release candidate tag"; failn=$((failn+1)); }
mkrun "$RELN" $REL v26.12.1.2 push success $R
mkref refs/tags/v26.12.1.2 commit abc123
check ok   "four-part CalVer tag is accepted"
mkref refs/tags/v26.12.1 commit abc123

mkrun "$CIN" $CI main workflow_dispatch success $R
check fail "run_id with a trailing newline" $'42\n'
check fail "run_id not numeric" 4x2
mkrun "$CIN" $CI claude/project-thread-x workflow_dispatch success $R
check fail "CI dispatch on a pull request branch"
mkrun "$CIN" $CI main push success $R
check fail "CI run with event push (files CI is dispatch only)"
mkrun "$CIN" $CI main pull_request success $R
check fail "CI run from a pull_request event"
mkrun 'xenia files ci (unsigned)' $CI main workflow_dispatch success $R
check fail "workflow name in the wrong case"
mkrun "$CIN" $CI Main workflow_dispatch success $R
check fail "branch Main (case) is not main"
mkrun "$CIN" .github/workflows/other.yml main workflow_dispatch success $R
check fail "right name, wrong workflow file"
mkrun "$CIN" .github/workflows/XENIA-CI.yml main workflow_dispatch success $R
check fail "workflow file in the wrong case"
mkrun "$CIN" $CI main workflow_dispatch failure $R
check fail "run did not succeed"
mkrun "$CIN" $CI main workflow_dispatch success Someone/fork
check fail "built from another repository"
mkrun "$RELN" $REL v26.12.1 workflow_dispatch success $R
check fail "release run that was not a push"
mkrun "$RELN" $REL v26.12.1 push success $R
FIX_REF_OVERRIDE=MISSING check fail "head_branch is not a tag (refs API 404)"
mkref refs/tags/v26.12.1 commit deadbeef
check fail "tag points at a different commit than the run"
mkref refs/tags/v26.12.1 tag deadbeef
check ok   "annotated tag: object is the tag, commit comparison skipped"
mkref refs/tags/v26.12.1 commit abc123
mkrun "$RELN" $REL V26.12.1 push success $R
check fail "tag name V... (case) is not v..."
mkrun "$RELN" $REL v34.0.3 push success $R
check fail "upstream tag v34.0.3 is not a CalVer tag"
mkrun "$RELN" $REL v1 push success $R
check fail "branch posing as a tag (v1)"
mkrun "$RELN" $CI v26.12.1 push success $R
check fail "release name on the CI workflow file"


# download-artifact with a pattern that matches nothing still succeeds, so the two
# candidate downloads are chosen by the kind of source run, not by each other's outcome.
if python3 - "$root/.github/workflows/xenia-windows-smoke.yml" <<'PY'
import sys, yaml
wf = yaml.safe_load(open(sys.argv[1]))
steps = {s.get('name'): s for s in wf['jobs']['smoke']['steps']}
ci = steps['Download candidate (CI artifact)']
rel = steps['Download candidate (release artifact)']
bad = []
if ci.get('if') != "env.CANDIDATE_TAG == ''": bad.append("CI download: if=%r" % ci.get('if'))
if rel.get('if') != "env.CANDIDATE_TAG != ''": bad.append("release download: if=%r" % rel.get('if'))
if ci.get('continue-on-error'): bad.append("CI download swallows its errors")
if rel['with'].get('name') != 'release-windows': bad.append("release download does not name release-windows")
if bad: sys.exit('; '.join(bad))
PY
then echo "PASS candidate download follows the kind of source run"; pass=$((pass+1))
else echo "FAIL candidate download selection"; failn=$((failn+1)); fi

# Syntax: every PowerShell step of the workflow, and the in-sandbox script embedded in
# the "Write the in-sandbox test script" step, must parse (a typo there would only show
# up on the Dell, inside a sandbox).
python3 - "$root/.github/workflows/xenia-windows-smoke.yml" "$tmp" <<'PY'
import sys, yaml, re
wf = yaml.safe_load(open(sys.argv[1])); out = sys.argv[2]
n = 0
for st in wf['jobs']['smoke']['steps']:
    run = st.get('run')
    if not run: continue
    n += 1
    open(f"{out}/syn{n}.ps1", 'w').write(run)
    m = re.search(r"@'\n(.*?)\n\s*'@", run, re.S)
    if m:
        n += 1
        open(f"{out}/syn{n}.ps1", 'w').write(m.group(1))
PY
synfail=0
for f in "$tmp"/syn*.ps1; do
	if ! "$pwsh_bin" -NoProfile -NonInteractive -Command "\$e=\$null; [void][System.Management.Automation.Language.Parser]::ParseFile('$f',[ref]\$null,[ref]\$e); if (\$e) { \$e | ForEach-Object { Write-Output \$_.ToString() }; exit 1 }" >"$tmp/syn.out" 2>&1; then
		echo "FAIL syntax of $(basename "$f")"; sed 's/^/    /' "$tmp/syn.out"; synfail=1
	fi
done
if [ "$synfail" -eq 0 ]; then echo "PASS every PowerShell block in the workflow parses"; pass=$((pass+1)); else failn=$((failn+1)); fi

echo "$pass passed, $failn failed"; [ "$failn" -eq 0 ]
