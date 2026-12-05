# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Cross-platform dotfile repository definitions and path mappings."""

from __future__ import annotations

import dataclasses
import enum
import graphlib
import os
import pathlib
import platform
import shutil

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
REPOSITORY = SCRIPT_DIR.joinpath("repository")

XDG_CONFIG_HOME_PLACEHOLDER = "$XDG_CONFIG_HOME"


class EmptyRepoPathError(ValueError):
    """Raised when a Location is constructed with an empty repository path."""

    def __init__(self) -> None:
        """Initialize the error message."""
        super().__init__("Location.repo must not be empty")


class EmptyCommandError(ValueError):
    """Raised when a Command is constructed without any arguments."""

    def __init__(self) -> None:
        """Initialize the error message."""
        super().__init__("Command.args must not be empty")


class UnknownPrerequisiteError(ValueError):
    """Raised when a Category references an undefined prerequisite."""

    def __init__(self, category: str, prerequisite: str) -> None:
        """Initialize the error message with category and prerequisite names."""
        super().__init__(
            f"{category} references unknown prerequisite {prerequisite!r}",
        )


class Platform(str, enum.Enum):
    """Supported host operating systems."""

    LINUX = "linux"
    DARWIN = "darwin"
    WINDOWS = "windows"

    @classmethod
    def current(cls) -> Platform | None:
        """Return the current host platform, or None if unsupported."""
        try:
            return cls(platform.system().lower())
        except ValueError:
            return None


def _expand_path(raw: str) -> pathlib.Path:
    if XDG_CONFIG_HOME_PLACEHOLDER in raw:
        xdg = os.environ.get("XDG_CONFIG_HOME", "")
        xdg_base = xdg if pathlib.Path(xdg).is_absolute() else "~/.config"
        raw = raw.replace(XDG_CONFIG_HOME_PLACEHOLDER, xdg_base)
    return pathlib.Path(os.path.expandvars(raw)).expanduser()


@dataclasses.dataclass(frozen=True)
class Location:
    """Mapping from a repository path to per-OS destination paths."""

    repo: str
    linux: str | None = None
    darwin: str | None = None
    windows: str | None = None

    def __post_init__(self) -> None:
        """Validate that the repository path is non-empty."""
        if not self.repo:
            raise EmptyRepoPathError

    def path_for(self, target_platform: Platform) -> str | None:
        """Return the raw destination path template for the given platform."""
        if target_platform is Platform.LINUX:
            return self.linux
        if target_platform is Platform.DARWIN:
            return self.darwin
        return self.windows

    def inside_repository(self) -> pathlib.Path:
        """Return the absolute path to this location inside the repository."""
        return REPOSITORY.joinpath(self.repo)

    def outside_repository(
        self,
        target_platform: Platform | None = None,
    ) -> pathlib.Path | None:
        """Resolve the destination path for the active or specified platform."""
        active_platform = (
            Platform.current() if target_platform is None else target_platform
        )
        if active_platform is None:
            return None
        raw = self.path_for(active_platform)
        return None if raw is None else _expand_path(raw)


@dataclasses.dataclass(frozen=True)
class Command:
    """External command executed before or after installing a category."""

    args: tuple[str, ...]

    def __post_init__(self) -> None:
        """Validate that at least the executable argument is provided."""
        if not self.args:
            raise EmptyCommandError

    @classmethod
    def of(cls, *args: str | os.PathLike[str]) -> Command:
        """Build a Command from string or PathLike arguments."""
        return cls(tuple(os.fspath(arg) for arg in args))

    def on_current_platform(self) -> tuple[str, ...]:
        """Resolve the executable on PATH, falling back to its raw name."""
        executable = shutil.which(self.args[0]) or self.args[0]
        return (executable, *self.args[1:])


def curl_https(url: str, output: pathlib.Path) -> Command:
    """Build a hardened HTTPS-only curl command that fails on HTTP errors."""
    return Command.of(
        "curl",
        "--fail",
        "--location",
        "--proto",
        "=https",
        "--tlsv1.2",
        "--silent",
        "--show-error",
        url,
        "--output",
        output,
    )


@dataclasses.dataclass(frozen=True)
class CategoryDescription:
    """Metadata describing a dotfile category and its hooks."""

    prerequisites: tuple[str, ...] = ()
    before_install: tuple[Command, ...] = ()
    locations: tuple[Location, ...] = ()
    after_install: tuple[Command, ...] = ()


class Category(enum.Enum):
    """Managed dotfile categories."""

    BASH = CategoryDescription(
        prerequisites=("SH",),
        locations=(
            Location(
                repo="bash/bash_profile",
                linux="~/.bash_profile",
                darwin="~/.bash_profile",
                windows="~/.bash_profile",
            ),
            Location(
                repo="bash/bashrc",
                linux="~/.bashrc",
                darwin="~/.bashrc",
                windows="~/.bashrc",
            ),
        ),
    )

    BREW = CategoryDescription(
        locations=(
            # https://docs.brew.sh/Manpage#bundle-subcommand
            # brew update && brew upgrade --greedy && brew autoremove && brew cleanup
            # brew bundle dump --global --force
            Location(
                repo="brew/Brewfile",
                darwin="~/.Brewfile",
            ),
        ),
        after_install=(Command.of("brew", "bundle", "upgrade", "--global"),),
    )

    GIT = CategoryDescription(
        locations=(
            Location(
                repo="git/config",
                linux="~/.gitconfig",
                darwin="~/.gitconfig",
                windows="~/.gitconfig",
            ),
        ),
    )

    GO = CategoryDescription(
        locations=(
            # https://go.dev/doc/telemetry
            Location(
                repo="go/telemetry/mode",
                linux="$XDG_CONFIG_HOME/go/telemetry/mode",
                darwin="~/Library/Application Support/go/telemetry/mode",
                windows="%APPDATA%/go/telemetry/mode",
            ),
        ),
    )

    REDHAT = CategoryDescription(
        locations=(
            Location(
                repo="redhat/io.quarkus.analytics.localconfig",
                linux="~/.redhat/io.quarkus.analytics.localconfig",
                darwin="~/.redhat/io.quarkus.analytics.localconfig",
                windows="~/.redhat/io.quarkus.analytics.localconfig",
            ),
        ),
    )

    RUFF = CategoryDescription(
        locations=(
            # https://docs.astral.sh/ruff/configuration/#config-file-discovery
            Location(
                repo="ruff/ruff.toml",
                linux="$XDG_CONFIG_HOME/ruff/ruff.toml",
                darwin="$XDG_CONFIG_HOME/ruff/ruff.toml",
                windows="%APPDATA%/ruff/ruff.toml",
            ),
        ),
    )

    SH = CategoryDescription(
        locations=(
            Location(
                repo="sh/inputrc",
                linux="~/.inputrc",
                darwin="~/.inputrc",
                windows="~/.inputrc",
            ),
            Location(
                repo="sh/profile",
                linux="~/.profile",
                darwin="~/.profile",
                windows="~/.profile",
            ),
        ),
    )

    VIM = CategoryDescription(
        before_install=(
            curl_https(
                "https://raw.githubusercontent.com/vim/vim/refs/heads/master/runtime/defaults.vim",
                REPOSITORY.joinpath("vim/vimrc"),
            ),
        ),
        locations=(
            Location(
                repo="vim/vimrc",
                linux="~/.vimrc",
                darwin="~/.vimrc",
                windows="~/.vimrc",
            ),
            Location(
                repo="vim/ideavimrc",
                linux="~/.ideavimrc",
                darwin="~/.ideavimrc",
                windows="~/.ideavimrc",
            ),
        ),
    )

    VSCODE = CategoryDescription(
        locations=(
            # https://code.visualstudio.com/docs/configure/settings#_settings-file-locations
            Location(
                repo="vscode/User/",
                linux="$XDG_CONFIG_HOME/Code/User/",
                darwin="~/Library/Application Support/Code/User/",
                windows="%APPDATA%/Code/User/",
            ),
            Location(
                repo="vscode/argv.json",
                linux="~/.vscode/argv.json",
                darwin="~/.vscode/argv.json",
                windows="~/.vscode/argv.json",
            ),
        ),
    )

    ZSH = CategoryDescription(
        prerequisites=("SH",),
        before_install=(
            curl_https(
                "https://raw.githubusercontent.com/grml/grml-etc-core/master/etc/zsh/zshrc",
                REPOSITORY.joinpath("zsh/zshrc"),
            ),
        ),
        locations=(
            # https://wiki.archlinux.org/index.php/zsh#Startup/Shutdown_files
            Location(
                repo="zsh/zshrc.pre",
                linux="~/.zshrc.pre",
                darwin="~/.zshrc.pre",
            ),
            Location(
                repo="zsh/zshrc",
                linux="~/.zshrc",
                darwin="~/.zshrc",
            ),
            Location(
                repo="zsh/zshrc.local",
                linux="~/.zshrc.local",
                darwin="~/.zshrc.local",
            ),
        ),
    )

    @property
    def prerequisites(self) -> tuple[Category, ...]:
        """Return prerequisite categories that must run before this category."""
        return tuple(Category[name] for name in self.value.prerequisites)

    @property
    def before_install(self) -> tuple[Command, ...]:
        """Return commands to execute before linking or copying files."""
        return self.value.before_install

    @property
    def locations(self) -> tuple[Location, ...]:
        """Return all repository-to-destination file mappings."""
        return self.value.locations

    @property
    def after_install(self) -> tuple[Command, ...]:
        """Return commands to execute after linking or copying files."""
        return self.value.after_install

    def is_disabled(self, target_platform: Platform | None = None) -> bool:
        """Return True if no locations apply to the active or given platform."""
        return all(
            location.outside_repository(target_platform) is None
            for location in self.locations
        )


def _validate_categories() -> None:
    sorter: graphlib.TopologicalSorter[Category] = graphlib.TopologicalSorter()
    for category in Category:
        for prereq_name in category.value.prerequisites:
            if prereq_name not in Category.__members__:
                raise UnknownPrerequisiteError(category.name, prereq_name)
        sorter.add(category, *category.prerequisites)
    sorter.prepare()


_validate_categories()
