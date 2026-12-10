#!/usr/bin/env bash
# Usage: branch_report.sh [deploy-branch]   (run from the repo root)
# Lists every remote branch with the commits the deploy branch lacks and the coredesk files they touch.
set -u
base="${1:-claude/coredesk-dashboard}"
git fetch -q origin "$base" || { echo "kan $base niet ophalen"; exit 1; }
basesha=$(git rev-parse FETCH_HEAD)
echo "deploy-branch: $base @ ${basesha:0:7}"
for b in $(git ls-remote --heads origin | awk '{print $2}' | sed 's#refs/heads/##'); do
  [ "$b" = "$base" ] && continue
  git fetch -q origin "$b" 2>/dev/null || { echo "$b: niet op te halen"; continue; }
  sha=$(git rev-parse FETCH_HEAD)
  ahead=$(git rev-list --count "$basesha..$sha")
  [ "$ahead" = 0 ] && { echo "$b: niets nieuws"; continue; }
  files=$(git diff --name-only "$basesha...$sha" -- coredesk/ | tr '\n' ' ')
  echo "$b: $ahead commit(s) niet in $base; coredesk: ${files:-geen}"
  git log --format='    %h %ad %s' --date=format:'%d-%m %H:%M' "$basesha..$sha" | head -10
done
