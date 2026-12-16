#!/usr/bin/env bash
# Copied from pinecone-io/sdk-styleguide at fbd5a33 (scripts/test_check_public.sh),
# with a case per built-in category and one for the skipped deny list.
# Tests for scripts/check_public.sh. Each case runs the scan in a throwaway git
# repo, so the result doesn't depend on this repo's own content.
set -uo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failures=0

# A fresh repo holding the scan, one committed file, and an author whose name
# holds regex metacharacters.
make_repo() {
  local repo=$1
  mkdir -p "$repo/scripts"
  cp "$root/scripts/check_public.sh" "$repo/scripts/"
  printf 'The client retries a failed request.\n' > "$repo/notes.md"
  git -C "$repo" init -q
  git -C "$repo" add -A
  git -C "$repo" -c user.name='Pat (QA) Example' -c user.email=pat@example.com \
    -c commit.gpgsign=false -c core.hooksPath=/dev/null commit -q -m init
}

# Each stand-in is split in two so this file passes the scan itself.
category() {
  local name=$1 label=$2 line=$3 repo="$tmp/cat$((++cases))"
  make_repo "$repo"
  printf '%s\n' "$line" >> "$repo/notes.md"
  expect "$name" nonzero "FAIL $label:" "$repo" 'zzqq-absent'
}
cases=0
pw="1Pass""word" nt="Not""ion"

# expect <name> <exit: 0 or nonzero> <text the output must contain> <repo> <deny-list lines>
expect() {
  local name=$1 want_exit=$2 want_text=$3 repo=$4 deny=$5 out rc ok=1
  printf '%s\n' "$deny" > "$tmp/deny"
  out=$(PUBLIC_SCAN_DENYLIST="$tmp/deny" "$repo/scripts/check_public.sh" 2>&1)
  rc=$?
  if [ "$want_exit" = 0 ]; then [ "$rc" -eq 0 ] || ok=0; else [ "$rc" -ne 0 ] || ok=0; fi
  grep -qF -- "$want_text" <<< "$out" || ok=0
  if [ "$ok" = 1 ]; then
    echo "ok: $name"
  else
    echo "FAIL $name: exit $rc, wanted $want_exit and output containing '$want_text':"
    sed 's/^/  /' <<< "$out"
    failures=$((failures + 1))
  fi
}

make_repo "$tmp/clean"
expect "a clean tree passes" 0 "ok: no deny-listed names (1 patterns)" "$tmp/clean" 'zzqq-absent'
expect "an invalid deny-list regex fails the scan" nonzero "grep exited 2" "$tmp/clean" 'unbalanced('
expect "one invalid pattern among valid ones fails the scan" nonzero "grep exited 2" "$tmp/clean" $'zzqq-absent\n[unclosed'
expect "a deny-listed name fails the scan" nonzero "notes.md:1:" "$tmp/clean" 'retr(y|ies)'

make_repo "$tmp/named"
printf 'Reviewed by Pat (QA) Example.\n' >> "$tmp/named/notes.md"
expect "a committer name with regex metacharacters is found" nonzero "FAIL committer names" "$tmp/named" 'zzqq-absent'

category "a repo name ending in -internal fails" "links to repos named *-internal" \
  "See github.com/acme/widgets-""internal for details."
category "a PR link fails" "PR or issue links" "Fixed in https://github.com/acme/widgets/""pull/12."
category "an issue link fails" "PR or issue links" "Tracked in https://github.com/acme/widgets/""issues/7."
category "a $pw reference fails" "$pw references" "The token lives at op:""//Shared/widgets/token."
category "a $nt link fails" "$nt references" "Spec: https://acme.notion"".so/Widget-spec."
category "a bare $nt mention fails" "$nt references" "The spec is in $nt."
category "a Slack link fails" "Slack or Google Docs links" "Thread: https://acme.""slack.com/archives/C0/p1."
category "a Google Docs link fails" "Slack or Google Docs links" "Draft: https://docs.""google.com/document/d/x."

out=$(env -u PUBLIC_SCAN_DENYLIST "$tmp/clean/scripts/check_public.sh" 2>&1)
rc=$?
if [ "$rc" -eq 0 ] && grep -qF "skipped: deny list" <<< "$out"; then
  echo "ok: without a deny list the scan passes and says the check was skipped"
else
  echo "FAIL without a deny list: exit $rc, wanted 0 and output containing 'skipped: deny list':"
  sed 's/^/  /' <<< "$out"
  failures=$((failures + 1))
fi

[ "$failures" -eq 0 ] && echo "all public-scan tests passed"
exit $((failures > 0))
