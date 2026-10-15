#!/bin/sh
# Watch one PR for anything that happens to it, and exit on the first change.
#
# Usage: watch-pr.sh <pr> [state-file]
#
# Run it as a background job; the exit is the notification. Each output line is one
# event, prefixed with its kind (see SKILL.md for what to do with each):
#
#   check    <fail|cancel> <name> <link>   a check went red
#   ci       DONE pass=N fail=N ...        every check finished
#   thread   <bot|user> <login> <path>:<line> <text>   a new review thread
#   review   <bot|user> <login> <STATE>    a review was submitted
#   comment  <bot|user> <login> <text>     a new top-level comment
#   body     edited <time>                 the description changed
#   head     <sha>                         new commits were pushed
#   state    <MERGED|CLOSED>               the PR is done
#
# The state file carries the last snapshot between runs, so re-arming reports what
# changed while nothing was watching instead of silently re-baselining. The first
# run with no state file records a baseline and keeps waiting.
set -u

pr=$1
repo=$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null) || { echo "watch-pr: not in a GitHub repo" >&2; exit 2; }
state=${2:-${TMPDIR:-/tmp}/watch-pr-$(printf '%s' "$repo" | tr / -)-$pr.state}
owner=${repo%/*}
name=${repo#*/}

query='query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
  state headRefOid lastEditedAt
  reviews(last:100){nodes{author{__typename login} state submittedAt}}
  reviewThreads(first:100){nodes{id comments(first:1){nodes{author{__typename login} path line body}}}}
  comments(last:100){nodes{author{__typename login} createdAt body}}}}}'

snapshot() {
    g=$(gh api graphql -f query="$query" -F owner="$owner" -F name="$name" -F pr="$pr" 2>/dev/null) || return 1
    c=$(gh pr checks "$pr" --json name,bucket,link 2>/dev/null)
    # Empty check output is an API hiccup, never "all green".
    [ -n "$c" ] || return 1
    printf '%s' "$g" | jq -r '
      def who: (if .__typename == "Bot" then "bot" else "user" end) + " " + .login;
      def short: gsub("[\r\n]+"; " ") | .[0:160];
      .data.repository.pullRequest as $p
      | (if $p.state != "OPEN" then "state    \($p.state)" else empty end),
        "head     \($p.headRefOid)",
        (if $p.lastEditedAt then "body     edited \($p.lastEditedAt)" else empty end),
        ($p.reviewThreads.nodes[] | .id as $id | .comments.nodes[0]
          | "thread   \(.author | who) \(.path):\(.line // "-") \(.body | short) [\($id)]"),
        ($p.reviews.nodes[] | select(.state != "PENDING")
          | "review   \(.author | who) \(.state) \(.submittedAt)"),
        ($p.comments.nodes[] | "comment  \(.author | who) \(.body | short) \(.createdAt)")'
    printf '%s' "$c" | jq -r '
      (.[] | select(.bucket == "fail" or .bucket == "cancel") | "check    \(.bucket) \(.name) \(.link)"),
      (if all(.bucket != "pending") then
         "ci       DONE " + ([group_by(.bucket)[] | "\(.[0].bucket)=\(length)"] | join(" "))
       else empty end)'
}

while :; do
    cur=$(snapshot | sort) || { sleep 30; continue; }
    if [ -f "$state" ]; then
        new=$(printf '%s\n' "$cur" | comm -13 "$state" -)
        printf '%s\n' "$cur" > "$state"
        if [ -n "$new" ]; then
            printf '%s\n' "$new"
            exit 0
        fi
    else
        printf '%s\n' "$cur" > "$state"
    fi
    case "$cur" in *"state    "*) exit 0 ;; esac
    sleep 30
done
