# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""CLI for installing and diffing managed dotfile categories."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import difflib
import graphlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING, TextIO

from repository import REPOSITORY, Category, Command, Platform

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

MIN_PYTHON = (3, 9)
IGNORED_FILENAMES = frozenset({".DS_Store"})


class InvalidCategoryError(argparse.ArgumentTypeError):
    """Raised when an unrecognized category name is passed on the CLI."""

    def __init__(self, name: str, valid_choices: Sequence[str]) -> None:
        """Initialize the error message listing valid category choices."""
        valid = ", ".join(repr(choice) for choice in valid_choices)
        super().__init__(f"invalid choice: {name!r} (choose from {valid})")


class UnsupportedPythonError(SystemExit):
    """Raised when running on a Python interpreter older than MIN_PYTHON."""

    def __init__(self, required: tuple[int, int]) -> None:
        """Initialize the exit message with the required version."""
        version = ".".join(str(part) for part in required)
        super().__init__(f"Python {version}+ is required")


@dataclasses.dataclass(frozen=True)
class InstallOptions:
    """Parsed arguments for the install subcommand."""

    categories: tuple[Category, ...]
    dry_run: bool
    copy: bool


@dataclasses.dataclass(frozen=True)
class DiffOptions:
    """Parsed arguments for the diff subcommand."""

    categories: tuple[Category, ...]


def write_line(text: str = "") -> None:
    """Write a line to stdout."""
    sys.stdout.write(f"{text}\n")


def write_error(text: str) -> None:
    """Write a line to stderr."""
    sys.stderr.write(f"{text}\n")


def topological_sort(categories: Sequence[Category]) -> tuple[Category, ...]:
    """Return selected categories and their prerequisites in dependency order."""
    selected = list(categories) if categories else list(Category)
    visited: set[Category] = set()
    sorter: graphlib.TopologicalSorter[Category] = graphlib.TopologicalSorter()
    while selected:
        category = selected.pop()
        if category in visited:
            continue
        visited.add(category)
        prerequisites = category.prerequisites
        sorter.add(category, *prerequisites)
        selected.extend(
            prerequisite
            for prerequisite in prerequisites
            if prerequisite not in visited
        )
    return tuple(sorter.static_order())


def open_or_empty(
    path: pathlib.Path,
) -> contextlib.AbstractContextManager[TextIO]:
    """Open path as UTF-8 text (replacing invalid bytes), or yield empty stream."""
    if not path.is_file():
        return contextlib.nullcontext(io.StringIO())
    return path.open(encoding="utf-8", errors="replace")


def mkparents(path: pathlib.Path) -> None:
    """Create missing parent directories for path with 0o700 permissions."""
    for parent in reversed(path.parents):
        if not parent.exists():
            parent.mkdir(mode=0o700, parents=False, exist_ok=True)


def iter_location_paths(
    src: pathlib.Path,
    dst: pathlib.Path,
) -> Iterator[tuple[pathlib.Path, pathlib.Path]]:
    """Yield (source, destination) file pairs under src, ignoring macOS clutter."""
    if src.is_file():
        yield (src, dst)
    if src.is_dir():
        for dirpath, _, filenames in os.walk(src):
            dir_path = pathlib.PurePath(dirpath)
            for filename in sorted(filenames):
                if filename in IGNORED_FILENAMES:
                    continue
                rel = dir_path.relative_to(src).joinpath(filename)
                yield (src.joinpath(rel), dst.joinpath(rel))


def iter_category_paths(
    category: Category,
    target_platform: Platform | None = None,
) -> Iterator[tuple[pathlib.Path, pathlib.Path]]:
    """Yield all active (source, destination) file pairs for a category."""
    for location in category.locations:
        src = location.inside_repository()
        dst = location.outside_repository(target_platform)
        if dst is None:
            continue
        yield from iter_location_paths(src, dst)


def symlink_force(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Atomically replace dst with a symlink pointing to src."""
    with tempfile.TemporaryDirectory(dir=REPOSITORY.joinpath("tmp")) as tmp_dir:
        tmp_symlink = pathlib.Path(tmp_dir).joinpath("symlink")
        tmp_symlink.symlink_to(src)
        tmp_symlink.replace(dst)


def cp_force(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Atomically replace dst with a copy of src."""
    with tempfile.TemporaryDirectory(dir=REPOSITORY.joinpath("tmp")) as tmp_dir:
        tmp_cp = pathlib.Path(tmp_dir).joinpath("cp")
        shutil.copyfile(src, tmp_cp, follow_symlinks=False)
        tmp_cp.replace(dst)


def print_category_header(category: Category) -> None:
    """Write a framed banner for the given category."""
    title = str(category)
    border = "=" * len(title)
    write_line()
    write_line(border)
    write_line(title)
    write_line(border)


def run_commands(commands: Sequence[Command], *, dry_run: bool) -> None:
    """Run external hook commands unless dry_run is enabled."""
    for command in commands:
        resolved = command.on_current_platform()
        write_line()
        write_line(f"run{resolved}")

        if dry_run:
            continue

        try:
            output = subprocess.check_output(  # noqa: S603
                resolved,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            if exc.output:
                write_error(exc.output)
            raise
        if output:
            write_line(output)


def install(options: InstallOptions) -> None:
    """Install selected categories via symlinks or copies."""
    operation: Callable[[pathlib.Path, pathlib.Path], None] = (
        cp_force if options.copy else symlink_force
    )
    operation_name = "cp" if options.copy else "symlink"

    for category in topological_sort(options.categories):
        if category.is_disabled():
            continue
        print_category_header(category)
        run_commands(category.before_install, dry_run=options.dry_run)

        for src_path, dst_path in iter_category_paths(category):
            write_line()
            write_line(f"{operation_name}(src='{src_path}', dst='{dst_path}')")

            if options.dry_run:
                continue

            mkparents(dst_path)
            operation(src_path, dst_path)

        run_commands(category.after_install, dry_run=options.dry_run)


def diff(options: DiffOptions) -> None:
    """Write unified diffs between repository files and live destinations."""
    for category in topological_sort(options.categories):
        if category.is_disabled():
            continue
        print_category_header(category)

        for src_path, dst_path in iter_category_paths(category):
            with open_or_empty(src_path) as src, open_or_empty(dst_path) as dst:
                deltas = list(
                    difflib.unified_diff(
                        src.readlines(),
                        dst.readlines(),
                        fromfile=str(src_path),
                        tofile=str(dst_path),
                        n=0,
                    ),
                )
                if deltas:
                    write_line()
                    write_line("".join(deltas))


def parse_category(name: str) -> Category:
    """Parse a lowercase category name into its Category enum member."""
    try:
        return Category[name.upper()]
    except KeyError:
        valid_choices = tuple(category.name.lower() for category in Category)
        raise InvalidCategoryError(name, valid_choices) from None


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    category_metavar = (
        "{" + ",".join(category.name.lower() for category in Category) + "}"
    )

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    install_parser = subparsers.add_parser("install")
    install_parser.add_argument("--dry-run", action="store_true")
    install_parser.add_argument("--cp", action="store_true")
    install_parser.add_argument(
        "categories",
        nargs="*",
        type=parse_category,
        metavar=category_metavar,
    )

    diff_parser = subparsers.add_parser("diff")
    diff_parser.add_argument(
        "categories",
        nargs="*",
        type=parse_category,
        metavar=category_metavar,
    )

    return parser


def parse_args(argv: Sequence[str] | None = None) -> InstallOptions | DiffOptions:
    """Parse CLI arguments into a typed InstallOptions or DiffOptions object."""
    parsed = build_parser().parse_args(argv)
    categories = tuple(parsed.categories)
    if parsed.subcommand == "install":
        return InstallOptions(
            categories=categories,
            dry_run=bool(parsed.dry_run),
            copy=bool(parsed.cp),
        )
    return DiffOptions(categories=categories)


def main(argv: Sequence[str] | None = None) -> None:
    """Run the dotconfig CLI entrypoint."""
    if sys.version_info < MIN_PYTHON:
        raise UnsupportedPythonError(MIN_PYTHON)

    options = parse_args(argv)
    write_line(str(options))
    if isinstance(options, InstallOptions):
        install(options)
    else:
        diff(options)


if __name__ == "__main__":
    main()
