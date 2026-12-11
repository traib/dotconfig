# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Declarative dotfile catalog mapping repository files to OS destinations."""

from __future__ import annotations

import pathlib

from dotconfig.model import Catalog, Category, Command, Location, RepoPath, curl_https

REPOSITORY = pathlib.Path(__file__).resolve().parent.joinpath("repository")

VIMRC = RepoPath("vim/vimrc")
ZSHRC = RepoPath("zsh/zshrc")

SH = Category(
    name="sh",
    locations=(
        Location(
            repo=RepoPath("sh/inputrc"),
            linux="~/.inputrc",
            darwin="~/.inputrc",
            windows="~/.inputrc",
        ),
        Location(
            repo=RepoPath("sh/profile"),
            linux="~/.profile",
            darwin="~/.profile",
            windows="~/.profile",
        ),
    ),
)

BASH = Category(
    name="bash",
    prerequisites=(SH,),
    locations=(
        Location(
            repo=RepoPath("bash/bash_profile"),
            linux="~/.bash_profile",
            darwin="~/.bash_profile",
            windows="~/.bash_profile",
        ),
        Location(
            repo=RepoPath("bash/bashrc"),
            linux="~/.bashrc",
            darwin="~/.bashrc",
            windows="~/.bashrc",
        ),
    ),
)

BREW = Category(
    name="brew",
    locations=(
        # https://docs.brew.sh/Manpage#bundle-subcommand
        # brew update && brew upgrade --greedy
        # brew autoremove && brew cleanup
        # brew bundle dump --global --force
        Location(
            repo=RepoPath("brew/Brewfile"),
            linux=None,
            darwin="~/.Brewfile",
            windows=None,
        ),
    ),
    after_install=(Command.of("brew", "bundle", "upgrade", "--global"),),
)

GIT = Category(
    name="git",
    locations=(
        Location(
            repo=RepoPath("git/config"),
            linux="~/.gitconfig",
            darwin="~/.gitconfig",
            windows="~/.gitconfig",
        ),
    ),
)

GO = Category(
    name="go",
    locations=(
        # https://go.dev/doc/telemetry
        Location(
            repo=RepoPath("go/telemetry/mode"),
            linux="$XDG_CONFIG_HOME/go/telemetry/mode",
            darwin="~/Library/Application Support/go/telemetry/mode",
            windows="%APPDATA%/go/telemetry/mode",
        ),
    ),
)

JJ = Category(
    name="jj",
    locations=(
        # https://docs.jj-vcs.dev/latest/config/#user-config-files
        Location(
            repo=RepoPath("jj/config.toml"),
            linux="$XDG_CONFIG_HOME/jj/config.toml",
            darwin="$XDG_CONFIG_HOME/jj/config.toml",
            windows="%APPDATA%/jj/config.toml",
        ),
    ),
)

REDHAT = Category(
    name="redhat",
    locations=(
        Location(
            repo=RepoPath("redhat/io.quarkus.analytics.localconfig"),
            linux="~/.redhat/io.quarkus.analytics.localconfig",
            darwin="~/.redhat/io.quarkus.analytics.localconfig",
            windows="~/.redhat/io.quarkus.analytics.localconfig",
        ),
    ),
)

RUFF = Category(
    name="ruff",
    locations=(
        # https://docs.astral.sh/ruff/configuration/#config-file-discovery
        Location(
            repo=RepoPath("ruff/ruff.toml"),
            linux="$XDG_CONFIG_HOME/ruff/ruff.toml",
            darwin="$XDG_CONFIG_HOME/ruff/ruff.toml",
            windows="%APPDATA%/ruff/ruff.toml",
        ),
    ),
)

UV = Category(
    name="uv",
    locations=(
        # https://docs.astral.sh/uv/concepts/configuration-files/
        Location(
            repo=RepoPath("uv/uv.toml"),
            linux="$XDG_CONFIG_HOME/uv/uv.toml",
            darwin="$XDG_CONFIG_HOME/uv/uv.toml",
            windows="%APPDATA%/uv/uv.toml",
        ),
    ),
)

VIM = Category(
    name="vim",
    before_install=(
        curl_https(
            url="https://raw.githubusercontent.com/vim/vim/refs/heads/master/runtime/defaults.vim",
            output=VIMRC,
        ),
    ),
    locations=(
        Location(
            repo=VIMRC,
            linux="~/.vimrc",
            darwin="~/.vimrc",
            windows="~/.vimrc",
        ),
        Location(
            repo=RepoPath("vim/ideavimrc"),
            linux="~/.ideavimrc",
            darwin="~/.ideavimrc",
            windows="~/.ideavimrc",
        ),
    ),
)

VSCODE = Category(
    name="vscode",
    locations=(
        # https://code.visualstudio.com/docs/configure/settings#_settings-file-locations
        Location(
            repo=RepoPath("vscode/User"),
            linux="$XDG_CONFIG_HOME/Code/User",
            darwin="~/Library/Application Support/Code/User",
            windows="%APPDATA%/Code/User",
        ),
        Location(
            repo=RepoPath("vscode/argv.json"),
            linux="~/.vscode/argv.json",
            darwin="~/.vscode/argv.json",
            windows="~/.vscode/argv.json",
        ),
    ),
)

ZSH = Category(
    name="zsh",
    prerequisites=(SH,),
    before_install=(
        curl_https(
            url="https://raw.githubusercontent.com/grml/grml-etc-core/master/etc/zsh/zshrc",
            output=ZSHRC,
        ),
    ),
    locations=(
        # https://wiki.archlinux.org/index.php/zsh#Startup/Shutdown_files
        Location(
            repo=RepoPath("zsh/zshrc.pre"),
            linux="~/.zshrc.pre",
            darwin="~/.zshrc.pre",
            windows=None,
        ),
        Location(
            repo=ZSHRC,
            linux="~/.zshrc",
            darwin="~/.zshrc",
            windows=None,
        ),
        Location(
            repo=RepoPath("zsh/zshrc.local"),
            linux="~/.zshrc.local",
            darwin="~/.zshrc.local",
            windows=None,
        ),
    ),
)

CATALOG = Catalog(
    repo_root=REPOSITORY,
    categories=(BASH, BREW, GIT, GO, JJ, REDHAT, RUFF, SH, UV, VIM, VSCODE, ZSH),
)
