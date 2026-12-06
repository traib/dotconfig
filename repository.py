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
import types
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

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


class MissingCategoryDescriptionError(ValueError):
    """Raised when a Category member has no entry in CATEGORY_DESCRIPTIONS."""

    def __init__(self, category: Category) -> None:
        """Initialize the error message with the undocumented category."""
        super().__init__(f"Missing CategoryDescription for {category.name}")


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
    if raw.startswith(XDG_CONFIG_HOME_PLACEHOLDER):
        xdg = os.environ.get("XDG_CONFIG_HOME", "")
        base = (
            pathlib.Path(xdg)
            if pathlib.Path(xdg).is_absolute()
            else pathlib.Path("~/.config").expanduser()
        )
        suffix = raw.removeprefix(XDG_CONFIG_HOME_PLACEHOLDER).lstrip("/\\")
        expanded_suffix = os.path.expandvars(suffix)
        return base.joinpath(expanded_suffix) if expanded_suffix else base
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

    @classmethod
    def all_platforms(cls, repo: str, dst: str) -> Location:
        """Map repo to the same destination template on Linux, Darwin, and Windows."""
        return cls(repo=repo, linux=dst, darwin=dst, windows=dst)

    @classmethod
    def unix(cls, repo: str, dst: str) -> Location:
        """Map repo to the same destination template on Linux and Darwin."""
        return cls(repo=repo, linux=dst, darwin=dst)

    def path_for(self, target_platform: Platform) -> str | None:
        """Return the raw destination path template for the given platform."""
        platform_paths: dict[Platform, str | None] = {
            Platform.LINUX: self.linux,
            Platform.DARWIN: self.darwin,
            Platform.WINDOWS: self.windows,
        }
        return platform_paths[target_platform]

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
    outputs: tuple[pathlib.Path, ...] = ()

    def __post_init__(self) -> None:
        """Validate that at least the executable argument is provided."""
        if not self.args:
            raise EmptyCommandError

    @classmethod
    def of(
        cls,
        *args: str | os.PathLike[str],
        outputs: tuple[pathlib.Path, ...] = (),
    ) -> Command:
        """Build a Command from string or PathLike arguments."""
        return cls(tuple(os.fspath(arg) for arg in args), outputs=outputs)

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
        "--proto-redir",
        "=https",
        "--tlsv1.2",
        "--silent",
        "--show-error",
        url,
        "--output",
        output,
        outputs=(output,),
    )


class Category(str, enum.Enum):
    """Managed dotfile categories."""

    BASH = "bash"
    BREW = "brew"
    GIT = "git"
    GO = "go"
    REDHAT = "redhat"
    RUFF = "ruff"
    SH = "sh"
    VIM = "vim"
    VSCODE = "vscode"
    ZSH = "zsh"

    @property
    def cli_name(self) -> str:
        """Return the lowercase CLI identifier for this category."""
        return self.value

    @classmethod
    def cli_names(cls) -> tuple[str, ...]:
        """Return all lowercase CLI category names in declaration order."""
        return tuple(category.cli_name for category in cls)

    @classmethod
    def from_cli_name(cls, name: str) -> Category:
        """Resolve a CLI category name (case-insensitive) to a Category."""
        return cls(name.lower())

    @property
    def description(self) -> CategoryDescription:
        """Return the declarative specification for this category."""
        return CATEGORY_DESCRIPTIONS[self]

    @property
    def prerequisites(self) -> tuple[Category, ...]:
        """Return prerequisite categories that must run before this category."""
        return self.description.prerequisites

    @property
    def before_install(self) -> tuple[Command, ...]:
        """Return commands to execute before linking or copying files."""
        return self.description.before_install

    @property
    def locations(self) -> tuple[Location, ...]:
        """Return all repository-to-destination file mappings."""
        return self.description.locations

    @property
    def after_install(self) -> tuple[Command, ...]:
        """Return commands to execute after linking or copying files."""
        return self.description.after_install

    @property
    def generated_paths(self) -> frozenset[pathlib.Path]:
        """Return repository paths produced by before_install hooks."""
        return frozenset(
            output for command in self.before_install for output in command.outputs
        )

    def is_disabled(self, target_platform: Platform | None = None) -> bool:
        """Return True if no locations apply to the active or given platform."""
        return all(
            location.outside_repository(target_platform) is None
            for location in self.locations
        )


@dataclasses.dataclass(frozen=True)
class CategoryDescription:
    """Metadata describing a dotfile category and its hooks."""

    prerequisites: tuple[Category, ...] = ()
    before_install: tuple[Command, ...] = ()
    locations: tuple[Location, ...] = ()
    after_install: tuple[Command, ...] = ()


CATEGORY_DESCRIPTIONS: Mapping[Category, CategoryDescription] = types.MappingProxyType(
    {
        Category.BASH: CategoryDescription(
            prerequisites=(Category.SH,),
            locations=(
                Location.all_platforms("bash/bash_profile", "~/.bash_profile"),
                Location.all_platforms("bash/bashrc", "~/.bashrc"),
            ),
        ),
        Category.BREW: CategoryDescription(
            locations=(
                # https://docs.brew.sh/Manpage#bundle-subcommand
                # brew update && brew upgrade --greedy
                # brew autoremove && brew cleanup
                # brew bundle dump --global --force
                Location(repo="brew/Brewfile", darwin="~/.Brewfile"),
            ),
            after_install=(Command.of("brew", "bundle", "upgrade", "--global"),),
        ),
        Category.GIT: CategoryDescription(
            locations=(Location.all_platforms("git/config", "~/.gitconfig"),),
        ),
        Category.GO: CategoryDescription(
            locations=(
                # https://go.dev/doc/telemetry
                Location(
                    repo="go/telemetry/mode",
                    linux="$XDG_CONFIG_HOME/go/telemetry/mode",
                    darwin="~/Library/Application Support/go/telemetry/mode",
                    windows="%APPDATA%/go/telemetry/mode",
                ),
            ),
        ),
        Category.REDHAT: CategoryDescription(
            locations=(
                Location.all_platforms(
                    "redhat/io.quarkus.analytics.localconfig",
                    "~/.redhat/io.quarkus.analytics.localconfig",
                ),
            ),
        ),
        Category.RUFF: CategoryDescription(
            locations=(
                # https://docs.astral.sh/ruff/configuration/#config-file-discovery
                Location(
                    repo="ruff/ruff.toml",
                    linux="$XDG_CONFIG_HOME/ruff/ruff.toml",
                    darwin="$XDG_CONFIG_HOME/ruff/ruff.toml",
                    windows="%APPDATA%/ruff/ruff.toml",
                ),
            ),
        ),
        Category.SH: CategoryDescription(
            locations=(
                Location.all_platforms("sh/inputrc", "~/.inputrc"),
                Location.all_platforms("sh/profile", "~/.profile"),
            ),
        ),
        Category.VIM: CategoryDescription(
            before_install=(
                curl_https(
                    "https://raw.githubusercontent.com/vim/vim/refs/heads/master/runtime/defaults.vim",
                    REPOSITORY.joinpath("vim/vimrc"),
                ),
            ),
            locations=(
                Location.all_platforms("vim/vimrc", "~/.vimrc"),
                Location.all_platforms("vim/ideavimrc", "~/.ideavimrc"),
            ),
        ),
        Category.VSCODE: CategoryDescription(
            locations=(
                # https://code.visualstudio.com/docs/configure/settings#_settings-file-locations
                Location(
                    repo="vscode/User/",
                    linux="$XDG_CONFIG_HOME/Code/User/",
                    darwin="~/Library/Application Support/Code/User/",
                    windows="%APPDATA%/Code/User/",
                ),
                Location.all_platforms("vscode/argv.json", "~/.vscode/argv.json"),
            ),
        ),
        Category.ZSH: CategoryDescription(
            prerequisites=(Category.SH,),
            before_install=(
                curl_https(
                    "https://raw.githubusercontent.com/grml/grml-etc-core/master/etc/zsh/zshrc",
                    REPOSITORY.joinpath("zsh/zshrc"),
                ),
            ),
            locations=(
                # https://wiki.archlinux.org/index.php/zsh#Startup/Shutdown_files
                Location.unix("zsh/zshrc.pre", "~/.zshrc.pre"),
                Location.unix("zsh/zshrc", "~/.zshrc"),
                Location.unix("zsh/zshrc.local", "~/.zshrc.local"),
            ),
        ),
    },
)


def _validate_categories() -> None:
    sorter: graphlib.TopologicalSorter[Category] = graphlib.TopologicalSorter()
    for category in Category:
        if category not in CATEGORY_DESCRIPTIONS:
            raise MissingCategoryDescriptionError(category)
        sorter.add(category, *category.prerequisites)
    sorter.prepare()


_validate_categories()
