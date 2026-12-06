# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Core domain types, path validation, and dependency catalog."""

from __future__ import annotations

import collections
import dataclasses
import enum
import graphlib
import os
import pathlib
import platform
import shutil
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

XDG_CONFIG_HOME_PLACEHOLDER = "$XDG_CONFIG_HOME"


class UnhandledEnumError(TypeError):
    """Raised if exhaustive enum dispatch receives an unexpected value."""

    def __init__(self, value: object) -> None:
        """Initialize the error message with the unexpected enum value."""
        super().__init__(f"Unhandled enum value: {value!r}")


def assert_never(value: NoReturn) -> NoReturn:
    """Enforce static exhaustiveness on enum branches under strict type checkers."""
    raise UnhandledEnumError(value)


class UnsupportedPlatformError(RuntimeError):
    """Raised when running on an unsupported host operating system."""

    def __init__(self, system: str) -> None:
        """Initialize the error message with the unrecognized OS name."""
        super().__init__(f"Unsupported platform: {system or 'unknown'}")


class InvalidRepoPathError(ValueError):
    """Raised when a RepoPath is empty, absolute, non-canonical, or traverses up."""

    def __init__(self, value: str) -> None:
        """Initialize the error message with the rejected path."""
        super().__init__(f"Invalid repository path: {value!r}")


class EmptyCommandError(ValueError):
    """Raised when a Command is constructed without any arguments."""

    def __init__(self) -> None:
        """Initialize the error message."""
        super().__init__("Command.args must not be empty")


class InvalidCategoryNameError(ValueError):
    """Raised when a Category name is empty or not normalized lowercase."""

    def __init__(self, name: str) -> None:
        """Initialize the error message with the invalid name."""
        super().__init__(f"Invalid category name: {name!r}")


class DuplicateCategoryError(ValueError):
    """Raised when a Catalog defines two categories with the same name."""

    def __init__(self, name: str) -> None:
        """Initialize the error message with the duplicate name."""
        super().__init__(f"Duplicate category in catalog: {name!r}")


class UnregisteredPrerequisiteError(ValueError):
    """Raised when a category prerequisite is not registered in the Catalog."""

    def __init__(self, category: str, prerequisite: str) -> None:
        """Initialize the error message naming category and missing prerequisite."""
        super().__init__(
            f"Category {category!r} references unregistered prerequisite "
            f"{prerequisite!r}",
        )


class UnknownGeneratedPathError(ValueError):
    """Raised when a before_install output is not mapped by any category Location."""

    def __init__(self, category: str, output: RepoPath) -> None:
        """Initialize the error message naming category and unmapped output."""
        super().__init__(
            f"Category {category!r} generates unmapped path {output.relative!r}",
        )


class Platform(str, enum.Enum):
    """Supported host operating systems."""

    LINUX = "linux"
    DARWIN = "darwin"
    WINDOWS = "windows"

    @classmethod
    def current(cls) -> Platform:
        """Return the active host Platform, or raise UnsupportedPlatformError."""
        system = platform.system()
        try:
            return cls(system.lower())
        except ValueError:
            raise UnsupportedPlatformError(system) from None


@dataclasses.dataclass(frozen=True)
class RepoPath:
    """Validated canonical POSIX path relative to the dotfile repository root."""

    relative: str

    def __post_init__(self) -> None:
        """Reject empty, absolute, backslash, traversal, or non-canonical paths."""
        if not self.relative or "\\" in self.relative:
            raise InvalidRepoPathError(self.relative)
        pure = pathlib.PurePosixPath(self.relative)
        if (
            pure.is_absolute()
            or pure == pathlib.PurePosixPath(".")
            or ".." in pure.parts
            or pure.as_posix() != self.relative
        ):
            raise InvalidRepoPathError(self.relative)

    def resolve(self, repo_root: pathlib.Path) -> pathlib.Path:
        """Resolve this path beneath repo_root."""
        return repo_root.joinpath(self.relative)

    def display(self, repo_root: pathlib.Path) -> str:
        """Format this path prefixed with repo_root's directory name."""
        return f"{repo_root.name}/{self.relative}"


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
    """Mapping from a repository path to explicit per-OS destination paths."""

    repo: RepoPath
    linux: str | None
    darwin: str | None
    windows: str | None

    def path_for(self, target_platform: Platform) -> str | None:
        """Return the raw destination path template for target_platform."""
        if target_platform is Platform.LINUX:
            return self.linux
        if target_platform is Platform.DARWIN:
            return self.darwin
        if target_platform is Platform.WINDOWS:
            return self.windows
        assert_never(target_platform)

    def resolve_source(self, repo_root: pathlib.Path) -> pathlib.Path:
        """Return the absolute path to this location inside repo_root."""
        return self.repo.resolve(repo_root)

    def resolve_destination(self, target_platform: Platform) -> pathlib.Path | None:
        """Resolve the destination path for target_platform, or None if disabled."""
        raw = self.path_for(target_platform)
        return None if raw is None else _expand_path(raw)


@dataclasses.dataclass(frozen=True)
class Command:
    """External command executed before or after installing a category."""

    args: tuple[str | RepoPath, ...]
    outputs: tuple[RepoPath, ...] = ()
    label: str | None = None

    def __post_init__(self) -> None:
        """Validate that at least the executable argument is provided."""
        if not self.args:
            raise EmptyCommandError

    @classmethod
    def of(
        cls,
        *args: str | RepoPath,
        outputs: tuple[RepoPath, ...] = (),
        label: str | None = None,
    ) -> Command:
        """Build a Command from strings and RepoPath arguments."""
        return cls(args, outputs=outputs, label=label)

    def resolve(self, repo_root: pathlib.Path) -> tuple[str, ...]:
        """Resolve the executable on PATH and any RepoPath args beneath repo_root."""
        first = self.args[0]
        head = (
            str(first.resolve(repo_root))
            if isinstance(first, RepoPath)
            else (shutil.which(first) or first)
        )
        tail = tuple(
            str(arg.resolve(repo_root)) if isinstance(arg, RepoPath) else arg
            for arg in self.args[1:]
        )
        return (head, *tail)

    def display_argv(self, repo_root: pathlib.Path) -> tuple[str, ...]:
        """Return unexpanded argv with RepoPath arguments formatted for display."""
        return tuple(
            arg.display(repo_root) if isinstance(arg, RepoPath) else arg
            for arg in self.args
        )


def curl_https(url: str, output: RepoPath) -> Command:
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
        label=f"curl {url}",
    )


@dataclasses.dataclass(frozen=True)
class Category:
    """Declarative specification for a managed dotfile category."""

    name: str
    prerequisites: tuple[Category, ...] = ()
    before_install: tuple[Command, ...] = ()
    locations: tuple[Location, ...] = ()
    after_install: tuple[Command, ...] = ()

    def __post_init__(self) -> None:
        """Validate that the category name is non-empty normalized lowercase."""
        if not self.name or self.name != self.name.strip().lower():
            raise InvalidCategoryNameError(self.name)

    @property
    def generated_paths(self) -> frozenset[RepoPath]:
        """Return repository paths produced by before_install hooks."""
        return frozenset(
            output for command in self.before_install for output in command.outputs
        )

    def is_disabled(self, target_platform: Platform) -> bool:
        """Return True if no locations apply to target_platform."""
        return all(
            location.path_for(target_platform) is None for location in self.locations
        )


@dataclasses.dataclass(frozen=True)
class Catalog:
    """Validated collection of dotfile categories rooted at a repository path."""

    repo_root: pathlib.Path
    categories: tuple[Category, ...]

    def __post_init__(self) -> None:
        """Validate unique names, registered prerequisites, outputs, and acyclicity."""
        seen_names: set[str] = set()
        registered = set(self.categories)
        sorter: graphlib.TopologicalSorter[Category] = graphlib.TopologicalSorter()

        for category in self.categories:
            if category.name in seen_names:
                raise DuplicateCategoryError(category.name)
            seen_names.add(category.name)

            for prerequisite in category.prerequisites:
                if prerequisite not in registered:
                    raise UnregisteredPrerequisiteError(
                        category.name,
                        prerequisite.name,
                    )

            mapped_paths = {location.repo for location in category.locations}
            for output in category.generated_paths:
                if output not in mapped_paths:
                    raise UnknownGeneratedPathError(category.name, output)

            sorter.add(category, *category.prerequisites)

        sorter.prepare()

    def names(self) -> tuple[str, ...]:
        """Return all category names in declaration order."""
        return tuple(category.name for category in self.categories)

    def get(self, name: str) -> Category:
        """Look up a category by name (case-insensitive) or raise KeyError."""
        normalized = name.lower()
        for category in self.categories:
            if category.name == normalized:
                return category
        raise KeyError(name)

    def topological_sort(
        self,
        selected: Sequence[Category] = (),
    ) -> tuple[Category, ...]:
        """Return selected categories and prerequisites in dependency order."""
        queue = collections.deque(selected or self.categories)
        visited: set[Category] = set()
        sorter: graphlib.TopologicalSorter[Category] = graphlib.TopologicalSorter()
        while queue:
            category = queue.popleft()
            if category in visited:
                continue
            visited.add(category)
            prerequisites = category.prerequisites
            sorter.add(category, *prerequisites)
            queue.extend(
                prerequisite
                for prerequisite in prerequisites
                if prerequisite not in visited
            )
        return tuple(sorter.static_order())

    def iter_active(
        self,
        selected: Sequence[Category],
        target_platform: Platform,
    ) -> Iterator[Category]:
        """Yield enabled categories in topological order for target_platform."""
        for category in self.topological_sort(selected):
            if not category.is_disabled(target_platform):
                yield category
