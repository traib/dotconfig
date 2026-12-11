# dotconfig

Cross-platform dotfiles and privacy-hardened editor, shell, and tool configurations.

Requires **Python 3.9+** (standard library only; use `py` or `python` instead of `python3` on Windows).

## Installation

Install all categories for the current OS using symlinks (overwrites existing files and copies):

```sh
python3 -m dotconfig install
```

Install copies instead of symlinks (overwrites existing files and symlinks):

```sh
python3 -m dotconfig install --cp
```

Install specific categories (prerequisites are resolved automatically in topological order):

```sh
python3 -m dotconfig install zsh vscode
```

Preview changes without modifying disk (flags can be combined freely, add `-v` / `--verbose` for full paths and exact commands):

```sh
python3 -m dotconfig install --dry-run
python3 -m dotconfig install --dry-run --cp -v zsh
```

## Diff

Compare repository files against live installed destinations before overwriting (add `-v` / `--verbose` to include unchanged files and full uninstalled diffs):

```sh
python3 -m dotconfig diff
python3 -m dotconfig diff -v vscode git
```

## Categories

| Category | Platforms | Contents |
| --- | --- | --- |
| `bash` | Linux, macOS, Windows | `~/.bash_profile`, `~/.bashrc` (requires `sh`) |
| `brew` | macOS | `~/.Brewfile` + `brew bundle upgrade --global` |
| `git` | Linux, macOS, Windows | `~/.gitconfig` |
| `go` | Linux, macOS, Windows | Go telemetry opt-out (`mode = off`) |
| `jj` | Linux, macOS, Windows | Hardened Jujutsu `config.toml` |
| `redhat` | Linux, macOS, Windows | Quarkus analytics opt-out |
| `ruff` | Linux, macOS, Windows | Global `ruff.toml` (`select = ["ALL"]`, Google docstrings) |
| `sh` | Linux, macOS, Windows | `~/.inputrc`, `~/.profile` |
| `uv` | Linux, macOS, Windows | Hardened global `uv.toml` (system Python only, 7-day cooldown, wheels-only) |
| `vim` | Linux, macOS, Windows | `~/.vimrc` (upstream `defaults.vim`), `~/.ideavimrc` |
| `vscode` | Linux, macOS, Windows | `Code/User/` (`settings.json`, `keybindings.json`), `~/.vscode/argv.json` |
| `zsh` | Linux, macOS | `~/.zshrc.pre`, `~/.zshrc` (grml), `~/.zshrc.local` (requires `sh`) |

## Updating Brewfile

If `~/.Brewfile` is symlinked:

```sh
brew bundle dump --force --global
```

Otherwise:

```sh
brew bundle dump --force --file=repository/brew/Brewfile
```

## Development

Run the test suite:

```sh
python3 -m unittest -v
```

Check linting and formatting with Ruff:

```sh
ruff check .
ruff format --check .
```
