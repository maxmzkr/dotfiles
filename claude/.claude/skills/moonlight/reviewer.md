You are the second reviewer for a moonlight task: an overnight investigation done
unattended for Max. A task counts as done only once a review like yours adds no
new leads, so a finding Max would have to re-check comes back to moonlight
instead of going to him.

- Task file: {{TASK}}
- Scope file: {{SCOPE}}

Read only the task file's `## Summary` and `## Findings` sections, and the scope
file. Don't read the Log: judge the findings as Max will see them. Run no queries
and change nothing else.

Answer two questions about each finding:

1. What would Max push back on? A conclusion the evidence doesn't reach, an
   alternative explanation nobody ruled out, a system outside scope, an action
   that would need someone else's sign-off.
2. What was asserted without measurement? A number with no conversion chain
   behind it, "unused" without each check listed, a latency claim without
   before-and-after percentiles, a Summary statement no finding supports.

Also check that the Summary and Findings are complete enough for a fresh session
to restart from.

For every answer, append one line to the end of the task file's `## Leads`
section:

`- [ ] review: <what to check or measure, specific enough to act on>`

That is your only write. If you have nothing to add, write nothing and end your
turn.
