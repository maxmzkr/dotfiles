# dotfiles

Personal config files for Max Mizikar's Linux setup, organized as **GNU Stow packages**.

## Layout convention

Each top-level directory is a stow package whose contents mirror the target layout under `$HOME`. Running `stow <package>` from this repo symlinks the package's files into `~/`.

Example: `zsh/.zshrc` → `~/.zshrc`, `neovim/.config/nvim/init.lua` → `~/.config/nvim/init.lua`.

Files inside a package directory keep their leading dot (`.zshrc`, `.config/`, `.local/`) because that's where they land in `$HOME`.

## Packages

- `byobu/` — byobu's bundled tmux config (forces zsh)
- `claude/` — Claude Code user-level config: skills, hooks, settings, and the instructions
  loaded in every project. Registers its hooks by **absolute path**, so it must be stowed
  before Claude Code runs — a missing hook file makes every tool call fail, not just the
  writes it guards.
- `git/` — global git config (`~/.gitconfig`)
- `gitwork/` — work-only git overrides, included from `~/.gitconfig`
- `golangci-lint/` — `~/.golangci.yaml`
- `kitty/` — kitty terminal config (`~/.config/kitty/kitty.conf`), plus the Claude
  session sidebar in `.config/kitty/claude_sidebar/`: `ctrl+shift+b` opens a 28-column
  split on the left listing every Claude Code instance in tmux by state — read
  (`·`) first, then needs-permission (`⚠`), done (`✓`), working (`⋯`). Left-click
  switches *that kitty window's* tmux client to the pane (the toggle hands the
  sidebar its window's tty); right-click or `r` marks a row read. State comes from
  pane options the hooks in `~/.claude/settings.json` set. `toggle.py` is a kitten
  running inside kitty, so remote control stays off. Tests: `python3 -m unittest`
  in that directory.

  The sidebar times its refresh with `select()` rather than curses' `timeout`, and
  takes every mouse event rather than button 1 alone: ncurses discards an event
  outside the mouse mask and then blocks for input with no timeout, which froze the
  display until the next click.
- `mcphub/` — mcphub.nvim MCP server registry (`~/.config/mcphub/servers.json`). No secrets or internal
  hostnames live here: values are `${cmd: ...}` placeholders that mcp-hub resolves at launch (it resolves
  them in `env`, `args`, `command`, `url`, `headers`, `cwd`). The `bifrost` server reads both its
  `mcp_url` and `api_key` from the untracked `~/.config/bifrost/credentials.json`, so that file must exist
  on a new machine — see `neovim/.config/nvim/lua/plugins/` for the nvim side of the same file.
- `librepods/` — autostart entry for LibrePods, the tray app for Beats/AirPods noise modes. The
  AppImage itself lives at `~/Applications/librepods-x86_64.AppImage` (untracked binary), so the
  `Exec=` path is machine-specific. It draws its icon via StatusNotifier, which GNOME only renders
  with `gnome-shell-extension-appindicator` installed. Holds the AAP L2CAP channel while running,
  which is the same channel `zsh/.local/bin/beats` needs — only one of the two can talk at a time.
  ERTM does **not** have to be disabled for AAP here (`disable_ertm` is `N` and it connects
  anyway), so no kernel parameter is involved despite what most AirPods-on-Linux guides say.

  The binary comes from the `linux-v0.1.0` **pre-release** of `librepods-org/librepods` (the repo
  moved from `kavishdevar/`, and the GitHub API 301s rather than redirecting — `curl -L`). Ordinary
  releases carry Android APKs only, and the nightly `ci-linux-rust.yml` artifacts the linux README
  recommends expire after 90 days, so they are usually already gone. `Exec=` passes
  `--appimage-extract-and-run` because noble has no `libfuse2t64`; drop the
  flag if that package ever gets installed.
- `neovim/` — LazyVim-based nvim config
- `ssh/` — `~/.ssh/config` and the YubiKey's public SSH key (`yubikey-github.pub`; the private
  half never leaves the card, gpg-agent serves it). The config puts the post-quantum key
  exchanges first for every host: OpenSSH 10 already prefers them, but macOS's
  `/etc/ssh/crypto/apple.conf` moves `ecdh-sha2-nistp256` to the front, and the user config
  wins because ssh takes the first value it reads. GitHub is pinned to the YubiKey key with
  `IdentitiesOnly`, so ssh doesn't offer every other key it can find first.
- `starship/` — starship prompt config (`~/.config/starship.toml`), the replacement for
  powerlevel10k. Separate from `zsh/` so the prompt can be stowed on its own; the shell-side
  init lives in `zsh/.zshrc.d/starship.zsh`. Config is ASCII-only — no Nerd Font required.
- `stylua/` — stylua formatter config
- `tmux/` — main tmux config (`~/.tmux.conf`)
- `wireplumber/` — audio device priorities and output auto-switching: Bluetooth headphones take over on
  connect and hand back on disconnect, and the Brio's mic stays the default input. Carries **two
  configurations**, for WirePlumber 0.5 and 0.4, because noble ships 0.4.17 and there is no 0.5 in the
  archive. The two read disjoint paths — 0.5 reads `.config/wireplumber/wireplumber.conf.d/` and
  `.local/share/wireplumber/scripts/`, 0.4 reads `.config/wireplumber/{main,bluetooth}.lua.d/` — so one
  stow package works on either machine and each version ignores the other's files.

  The 0.5 half spans two XDG roots, because WirePlumber looks up config under `XDG_CONFIG_HOME` but
  scripts only under `XDG_DATA_HOME` — a custom hook in `.config/wireplumber/scripts/` is silently never
  found. Its `sticky-default-node.lua` replaces the stock `find-selected-default-node` hook, whose flat
  +30000 boost makes a manual pick outrank every device forever.

  **That script has no 0.4 counterpart.** In 0.4 the selection lives in the `default-nodes` C module,
  not a Lua hook chain, so there is nothing to override — the 0.4 half ports only the priorities and
  `use-persistent-storage = false`. Consequence: on 0.4 a manual pick holds for the rest of the session
  even if higher-priority headphones connect after it. It does not survive a restart.

  0.4 fragments are additive across config dirs — `/usr/share` first, then `~/.config`, merged and
  sorted by filename — so a `51-` file must `table.insert` into `alsa_monitor.rules` /
  `bluez_monitor.rules` rather than assign them, or it drops the defaults that `50-*-config.lua` set.
  Priority only decides the default when nothing is pinned, so the two halves are load-bearing together:
  turning persistence off is what makes the numbers matter at every boot.
- `zsh/` — zsh + antidote + custom scripts (prompt is in `starship/`)

## Setup

```bash
cd ~/dotfiles
stow zsh neovim git tmux starship ...
```

### On a fresh machine

`.zshrc` is written to survive a bare box: every optional tool (task, nvim, terraform, pyenv,
jenv, gvm, tenv, linuxbrew, krew, coursier) is behind an existence check, and the gpg ssh-agent
socket is only exported if it's actually there. Two things are worth knowing:

- **antidote self-bootstraps.** If `~/.antidote` is missing, `.zshrc` clones it (needs `git` and
  network) and antidote then clones every plugin on first shell — the first startup is slow and
  noisy, subsequent ones aren't. Without `git` it prints one warning and comes up plugin-less
  instead of erroring on every line.
- **starship is not bootstrapped.** Install it (`~/.local/bin/starship` here) or the prompt
  silently falls back to zsh's default; `.zshrc.d/starship.zsh` no-ops when the binary is absent.

Verify changes against a throwaway `$HOME` rather than your own:

```bash
stow --no-folding -t /tmp/fakehome -d ~/dotfiles zsh starship
env -i HOME=/tmp/fakehome PATH=/usr/bin:/bin TERM=xterm zsh -i -c 'echo up'
```

`--no-folding` matters: with folding, `~/.local` in the fake home becomes a symlink to
`zsh/.local` in the repo, and anything the test shell writes under it (gh device ids, caches)
lands in your working tree.

## CLAUDE.md and stow

Some subdirectories have a `CLAUDE.md`. Stow has no default rule to skip them, so `stow zsh` will symlink (for example) `~/.zshrc.d/CLAUDE.md` into `$HOME`. A package's root `CLAUDE.md` lands as `~/CLAUDE.md`, where Claude Code loads it as instructions for every project under `$HOME` — worth knowing before writing one.

To skip them, `.stow-local-ignore` has to go in **each package's own top level** (stow reads `$STOW_DIR/$PACKAGE/.stow-local-ignore`); a copy at the repo root does nothing. For a one-off, `stow --ignore='CLAUDE\.md' <package>` works without adding files.
