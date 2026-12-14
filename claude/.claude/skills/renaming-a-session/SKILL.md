---
name: renaming-a-session
description: Use when asked to rename this session, name this Claude, relabel it, or change what it shows as in the kitty Claude sidebar ("rename this one", "call this session X", "give this a better name").
---

# Renaming a session

The kitty Claude sidebar (`~/.config/kitty/claude_sidebar/sidebar.py`) labels each row with the pane option `@claude_label`, falling back to the tmux session name. Several Claudes usually share one tmux session, so the name belongs on **this pane**.

```bash
p="${CLAUDE_TMUX_PANE:-$TMUX_PANE}"
tmux set -p -t "$p" @claude_label <name>
tmux display -p -t "$p" '#{@claude_label}'   # verify
```

- `CLAUDE_TMUX_PANE` comes first: sessions launched from nvim have `TMUX_PANE` cleared.
- Pick a short kebab-case name for what the session is about (`avro-b2-savings`), unless the user gave one. The sidebar truncates long names.
- To clear it: `tmux set -p -u -t "$p" @claude_label`.

`tmux rename-session` is the wrong tool: it relabels every pane in the session, including the other Claudes. Pane titles (`select-pane -T`) are overwritten by Claude Code and the sidebar doesn't read them.

If the sidebar still shows the old name, it is running code from before `@claude_label` support; toggling it (`ctrl+shift+b` twice) restarts it.
