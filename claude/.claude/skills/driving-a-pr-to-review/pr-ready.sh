#!/bin/sh
# Stages 1-3 as one gate: CI green, out of draft, reviewers verified.
#
# Usage: pr-ready.sh <pr> [login[,login...]]
#
# Run this INSTEAD of `gh pr edit --add-reviewer` and `gh pr ready`. It refuses at the
# first unmet condition and exits nonzero, so the Slack ask in stage 4 cannot go out
# ahead of the thing it is asking people to look at. With no logins it only reports.
#
# It exists because the failure is not forgetting the stages -- it is being handed the
# last two ("request sam, post this in #channel") and doing exactly those.
set -e

pr=$1
logins=$2
[ -n "$pr" ] || { echo "usage: pr-ready.sh <pr> [login,...]" >&2; exit 2; }

checks=$(gh pr checks "$pr" --json name,bucket,link 2>/dev/null || true)
if [ -z "$checks" ]; then
    # Empty is an API hiccup or a PR with no checks yet -- never success.
    echo "gate:    BLOCKED -- no check data for #$pr (API hiccup, or checks not registered yet)"
    exit 1
fi

head=$(gh api graphql -F owner="$(gh repo view --json owner -q .owner.login)" \
    -F name="$(gh repo view --json name -q .name)" -F pr="$pr" -f query='
  query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
    headRefOid commits(last:1){nodes{commit{oid statusCheckRollup{state}}}}}}}' \
  --jq '.data.repository.pullRequest as $p | $p.commits.nodes[0].commit
    | "\($p.headRefOid[0:10]) \(if .oid == $p.headRefOid then (.statusCheckRollup.state // "NONE") else "STALE" end)"')
echo "head:    $head"
case "$head" in
  *" SUCCESS") ;;
  *)
    # gh pr checks answers for the previous head until the new runs register.
    echo "gate:    BLOCKED -- head commit's checks are not green yet (rollup ${head#* }); watch them"
    exit 1 ;;
esac

echo "checks:  $(printf '%s' "$checks" | jq -r '[group_by(.bucket)[] | "\(.[0].bucket)=\(length)"] | join(" ")')"

pending=$(printf '%s' "$checks" | jq -r '[.[] | select(.bucket=="pending")] | length')
bad=$(printf '%s' "$checks" | jq -r '.[] | select(.bucket=="fail" or .bucket=="cancel") | "  \(.bucket)\t\(.name)\t\(.link)"')

if [ "$pending" -ne 0 ]; then
    printf '%s' "$checks" | jq -r '.[] | select(.bucket=="pending") | "  pending\t\(.name)"'
    echo "gate:    BLOCKED -- $pending check(s) still running; watch them, do not ask for review yet"
    exit 1
fi
if [ -n "$bad" ]; then
    echo "$bad"
    echo "gate:    BLOCKED -- read the log and classify before rerunning (SKILL.md stage 2)"
    exit 1
fi

# Green checks say nothing about a conflict: they ran against the last head that merged,
# and a conflicting PR is one nobody can approve into main. GitHub computes this lazily,
# so UNKNOWN right after a push means "ask again", never "fine".
for _ in 1 2 3 4 5 6; do
    mergeable=$(gh pr view "$pr" --json mergeable -q .mergeable)
    [ "$mergeable" = "UNKNOWN" ] || break
    sleep 5
done
echo "merge:   $mergeable"
case "$mergeable" in
  MERGEABLE) ;;
  CONFLICTING)
    echo "gate:    BLOCKED -- #$pr conflicts with its base; rebase, resolve, push, then watch CI again (SKILL.md stage 2)"
    exit 1 ;;
  *)
    echo "gate:    BLOCKED -- GitHub hasn't computed mergeability for #$pr yet; rerun"
    exit 1 ;;
esac

# An AI review that was asked for has to land, and each of its threads has to be
# answered (fixed, or replied to with the decision) and resolved, before people are.
repo=$(gh repo view --json nameWithOwner -q .nameWithOwner)
ai=$(gh api graphql -F owner="${repo%/*}" -F name="${repo#*/}" -F pr="$pr" -f query='
  query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
    reviewRequests(first:20){nodes{requestedReviewer{__typename ... on Bot{login}}}}
    reviewThreads(first:100){nodes{isResolved comments(first:1){nodes{author{__typename login} path line}}}}}}}' \
  --jq '.data.repository.pullRequest |
    (.reviewRequests.nodes[] | select(.requestedReviewer.__typename == "Bot")
      | "  requested\t\(.requestedReviewer.login)"),
    (.reviewThreads.nodes[] | select(.isResolved | not) | .comments.nodes[0]
      | select(.author.__typename == "Bot")
      | "  unresolved\t\(.author.login)\t\(.path):\(.line // "-")")')
if [ -n "$ai" ]; then
    echo "$ai"
    echo "gate:    BLOCKED -- AI review still pending or unanswered; address each thread and resolve it"
    exit 1
fi

# A bot that only reviews when a comment asks it to (references/comment-reviewers, one
# "<login><TAB><comment>" per line) has to have replied since the latest ask.
reviewers="$(dirname "$0")/references/comment-reviewers"
if [ -f "$reviewers" ]; then
    acts=$(gh api graphql -F owner="${repo%/*}" -F name="${repo#*/}" -F pr="$pr" -f query='
      query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
        comments(last:100){nodes{author{login} createdAt body}}
        reviews(last:100){nodes{author{login} submittedAt}}}}}' --jq '.data.repository.pullRequest')
    tab=$(printf '\t')
    waiting=$(grep -v '^#' "$reviewers" | grep . | while IFS="$tab" read -r bot ask; do
        printf '%s' "$acts" | jq -r --arg bot "$bot" --arg ask "$ask" '
          ([.comments.nodes[] | select((.body | gsub("^\\s+|\\s+$"; "")) == $ask) | .createdAt] | max) as $asked
          | if $asked == null then "  not asked\t\($bot)\tpost: \($ask)"
            elif ([(.comments.nodes[] | select(.author.login == $bot) | .createdAt),
                   (.reviews.nodes[] | select(.author.login == $bot) | .submittedAt)]
                  | map(select(. > $asked)) | length) == 0
            then "  waiting\t\($bot)\tasked \($asked)"
            else empty end'
    done)
    if [ -n "$waiting" ]; then
        echo "$waiting"
        echo "gate:    BLOCKED -- a comment-triggered AI review hasn't answered; ask it, then wait for its reply"
        exit 1
    fi
fi

# A draft PR cannot be reviewed, so this is the moment it flips -- after green.
if [ "$(gh pr view "$pr" --json isDraft -q .isDraft)" = "true" ]; then
    if [ -z "$logins" ]; then
        echo "gate:    BLOCKED -- CI is green but #$pr is still a draft; rerun with the reviewer logins"
        exit 1
    fi
    gh pr ready "$pr"
    echo "draft:   cleared"
else
    echo "draft:   already clear"
fi

if [ -n "$logins" ]; then
    gh pr edit "$pr" --add-reviewer "$logins" >/dev/null
fi

# gh exits 0 while silently dropping a login it does not recognize.
have=$(gh pr view "$pr" --json reviewRequests --jq '[.reviewRequests[] | .login // .slug] | join(",")')
echo "reviewers: ${have:-(none)}"
missing=
for want in $(printf '%s' "$logins" | tr ',' ' '); do
    case ",$have," in
      *",$want,"*) ;;
      *) missing="$missing $want" ;;
    esac
done
if [ -n "$missing" ]; then
    echo "gate:    BLOCKED -- gh dropped:$missing (wrong handle; fix references/directory.json, do not retry the same string)"
    exit 1
fi
if [ -z "$have" ]; then
    echo "gate:    BLOCKED -- no reviewers on #$pr; nothing to announce in Slack"
    exit 1
fi

echo "gate:    READY -- stage 4 (Slack) may go out now"
