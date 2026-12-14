# neovim

Stow package for nvim. Symlinks `~/.config/nvim/` into `$HOME`.

Built on **LazyVim** (the distro). All the heavy lifting — keymaps, LSP, completion, formatting, debugging — comes from upstream LazyVim + its `extras` modules. This package only adds **overrides** on top.

`init.lua` is a one-liner: `require("config.lazy")`. Everything else is in `lua/`.

## External binaries

- **fzf must be newer than Ubuntu's.** noble ships 0.44.1, which lacks the `transform` action.
  trouble.nvim's fzf-lua integration puts `transform(...)` in the `<c-t>` binding
  unconditionally, so with 0.44.1 *every* fzf-lua picker dies at launch with
  `fzf error 2: unknown action: transform(...)`. Current fzf comes from the personal apt repo
  (`raw.githubusercontent.com/maxmzkr/packages`), so a fresh machine needs that source added
  before `apt install fzf` — the archive version is too old.

## nvim-mem-watch

`.local/bin/nvim-mem-watch`, run every 5 min by the `nvim-mem-watch.timer` systemd user unit,
appends every nvim server's RSS to `~/.cache/nvim-mem/rss.csv` and, for any over 1.5 GB
(`NVIM_MEM_THRESH_KB`), writes `snap-<pid>-<time>.txt` at most hourly: malloc stats, Lua heap
after GC, timers, registry callbacks by source, and Lua heap attributed to modules, gathered
over the nvim's RPC socket by the probes in `.local/share/nvim-mem-watch/`. It exists because
a sidekick nvim reached 8.3 GB and was OOM-killed on 2026-12-08 with nothing left to diagnose
it from; the other bloated one held 1.5 GB that LuaJIT kept from a past heap peak (a
3,025-file diffview), not a steady leak, so the CSV is what tells spikes from growth.

The package root's `CLAUDE.md` collides with `claude/`'s, so stow it with
`stow --ignore='^CLAUDE\.md$' neovim`. Enable with
`systemctl --user enable --now nvim-mem-watch.timer`.
