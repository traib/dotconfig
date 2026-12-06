# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""CLI for installing and diffing managed dotfile categories."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import difflib
import enum
import errno
import graphlib
import io
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING, TextIO

import repository

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

MIN_PYTHON = (3, 9)
IGNORED_FILENAMES = frozenset({".DS_Store"})
IGNORED_DIRNAMES = frozenset({"__pycache__", ".ruff_cache"})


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


class InstallMode(str, enum.Enum):
    """Strategy used to install repository files at destination paths."""

    SYMLINK = "link"
    COPY = "copy"

    def apply(self, mapping: FileMapping) -> None:
        """Install mapping.src at mapping.dst using this mode."""
        operations: dict[
            InstallMode,
            Callable[[pathlib.Path, pathlib.Path], None],
        ] = {
            InstallMode.SYMLINK: symlink_force,
            InstallMode.COPY: cp_force,
        }
        operations[self](mapping.src, mapping.dst)


@dataclasses.dataclass(frozen=True)
class FileMapping:
    """Pair of repository source file and live destination path."""

    src: pathlib.Path
    dst: pathlib.Path

    @property
    def repo_label(self) -> str:
        """Return the source path shortened relative to repository.REPOSITORY."""
        return format_repo_path(self.src)

    @property
    def dst_label(self) -> str:
        """Return the destination path shortened with '~' under home."""
        return format_dst_path(self.dst)


@dataclasses.dataclass(frozen=True)
class FileDiff:
    """Unified diff lines between a repository file and its destination."""

    mapping: FileMapping
    lines: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class CategoryDiffs:
    """Computed diffs and unfetched generated mappings for a category."""

    diffs: tuple[FileDiff, ...] = ()
    skipped: tuple[FileMapping, ...] = ()


@dataclasses.dataclass(frozen=True)
class InstallOptions:
    """Parsed arguments for the install subcommand."""

    categories: tuple[repository.Category, ...]
    dry_run: bool
    mode: InstallMode


@dataclasses.dataclass(frozen=True)
class DiffOptions:
    """Parsed arguments for the diff subcommand."""

    categories: tuple[repository.Category, ...]


@dataclasses.dataclass(frozen=True)
class Style:
    """ANSI text styling disabled automatically when not writing to a TTY."""

    enabled: bool

    @classmethod
    def for_stream(cls, stream: TextIO) -> Style:
        """Enable ANSI color on interactive TTYs unless NO_COLOR is set."""
        no_color = bool(os.environ.get("NO_COLOR"))
        is_tty = hasattr(stream, "isatty") and stream.isatty()
        return cls(enabled=is_tty and not no_color)

    def _wrap(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text

    def bold(self, text: str) -> str:
        """Format text in bold."""
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        """Format text dimmed."""
        return self._wrap("2", text)

    def cyan(self, text: str) -> str:
        """Format text in cyan."""
        return self._wrap("36", text)

    def bold_cyan(self, text: str) -> str:
        """Format text in bold cyan."""
        return self._wrap("1;36", text)

    def green(self, text: str) -> str:
        """Format text in green."""
        return self._wrap("32", text)

    def red(self, text: str) -> str:
        """Format text in red."""
        return self._wrap("31", text)

    def yellow(self, text: str) -> str:
        """Format text in yellow."""
        return self._wrap("33", text)


@dataclasses.dataclass(frozen=True)
class Console:
    """Terminal output writer combining output stream and ANSI styling."""

    stdout: TextIO
    style: Style

    @classmethod
    def default(cls) -> Console:
        """Create a Console bound to stdout with auto-detected TTY styling."""
        return cls(
            stdout=sys.stdout,
            style=Style.for_stream(sys.stdout),
        )

    def line(self, text: str = "") -> None:
        """Write a line to stdout."""
        self.stdout.write(f"{text}\n")

    def category_header(self, category: repository.Category) -> None:
        """Write a formatted section header for the given category."""
        self.line()
        self.line(
            f"{self.style.bold_cyan('==>')} {self.style.bold(category.cli_name)}",
        )

    def mapping_action(
        self,
        label: str,
        mapping: FileMapping,
        *,
        color: Callable[[str], str],
    ) -> None:
        """Write an aligned action line for a file mapping."""
        self.line(
            f"  {color(label)}  "
            f"{mapping.repo_label} {self.style.dim('->')} {mapping.dst_label}",
        )


def pluralize(count: int, singular: str, plural: str | None = None) -> str:
    """Format count with singular or plural noun."""
    noun = singular if count == 1 else (f"{singular}s" if plural is None else plural)
    return f"{count} {noun}"


def format_repo_path(path: pathlib.Path) -> str:
    """Return path relative to repository.REPOSITORY when possible."""
    try:
        return path.relative_to(repository.REPOSITORY).as_posix()
    except ValueError:
        return str(path)


def format_dst_path(path: pathlib.Path) -> str:
    """Shorten paths under the current user's home directory with '~'."""
    home = pathlib.Path.home()
    try:
        rel = path.relative_to(home)
    except ValueError:
        return str(path)
    return "~" if rel == pathlib.Path() else f"~/{rel.as_posix()}"


def format_diff_line(line: str, style: Style) -> str:
    """Apply git-style ANSI coloring to a single unified diff line."""
    text = line.rstrip("\r\n")
    if text.startswith(("--- ", "+++ ")):
        return style.bold(text)
    if text.startswith("@@ "):
        return style.cyan(text)
    if text.startswith("-"):
        return style.red(text)
    if text.startswith("+"):
        return style.green(text)
    return text


def topological_sort(
    categories: Sequence[repository.Category],
) -> tuple[repository.Category, ...]:
    """Return selected categories and their prerequisites in dependency order."""
    selected = list(categories) if categories else list(repository.Category)
    visited: set[repository.Category] = set()
    sorter: graphlib.TopologicalSorter[repository.Category] = (
        graphlib.TopologicalSorter()
    )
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


def iter_active_categories(
    categories: Sequence[repository.Category],
    target_platform: repository.Platform | None = None,
) -> Iterator[repository.Category]:
    """Yield enabled categories in topological order for the target platform."""
    for category in topological_sort(categories):
        if not category.is_disabled(target_platform):
            yield category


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
    *,
    allow_missing: bool = False,
) -> Iterator[FileMapping]:
    """Yield sorted FileMapping pairs, skipping macOS clutter and caches."""
    if src.is_file():
        yield FileMapping(src=src, dst=dst)
        return
    if src.is_dir():
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = sorted(
                dirname for dirname in dirnames if dirname not in IGNORED_DIRNAMES
            )
            dir_path = pathlib.PurePath(dirpath)
            for filename in sorted(filenames):
                if filename in IGNORED_FILENAMES:
                    continue
                rel = dir_path.relative_to(src).joinpath(filename)
                yield FileMapping(src=src.joinpath(rel), dst=dst.joinpath(rel))
        return
    if allow_missing:
        yield FileMapping(src=src, dst=dst)
        return
    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), os.fspath(src))


def iter_category_paths(
    category: repository.Category,
    target_platform: repository.Platform | None = None,
    *,
    allow_missing_generated: bool = False,
) -> Iterator[FileMapping]:
    """Yield all active FileMapping pairs for a category."""
    generated = category.generated_paths
    for location in category.locations:
        src = location.inside_repository()
        dst = location.outside_repository(target_platform)
        if dst is None:
            continue
        yield from iter_location_paths(
            src,
            dst,
            allow_missing=allow_missing_generated and src in generated,
        )


def compute_file_diff(mapping: FileMapping) -> FileDiff | None:
    """Compute a unified diff for mapping, or None when contents match."""
    with open_or_empty(mapping.src) as src, open_or_empty(mapping.dst) as dst:
        lines = tuple(
            difflib.unified_diff(
                src.readlines(),
                dst.readlines(),
                fromfile=mapping.repo_label,
                tofile=mapping.dst_label,
                n=0,
            ),
        )
    return FileDiff(mapping=mapping, lines=lines) if lines else None


def compute_category_diffs(
    category: repository.Category,
    target_platform: repository.Platform | None = None,
) -> CategoryDiffs:
    """Compute all non-empty file diffs and unfetched generated skips."""
    diffs: list[FileDiff] = []
    skipped: list[FileMapping] = []
    for mapping in iter_category_paths(
        category,
        target_platform,
        allow_missing_generated=True,
    ):
        if not mapping.src.exists():
            skipped.append(mapping)
            continue
        file_diff = compute_file_diff(mapping)
        if file_diff is not None:
            diffs.append(file_diff)
    return CategoryDiffs(diffs=tuple(diffs), skipped=tuple(skipped))


def _atomic_replace(
    dst: pathlib.Path,
    populate: Callable[[pathlib.Path], object],
) -> None:
    with tempfile.TemporaryDirectory(
        dir=dst.parent,
        prefix=".dotconfig-",
    ) as tmp_dir:
        staged = pathlib.Path(tmp_dir).joinpath("staged")
        populate(staged)
        staged.replace(dst)


def symlink_force(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Atomically replace dst with a symlink pointing to src."""

    def _create_symlink(staged: pathlib.Path) -> None:
        staged.symlink_to(src)

    _atomic_replace(dst, _create_symlink)


def cp_force(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Atomically replace dst with a copy of src."""

    def _copy_file(staged: pathlib.Path) -> None:
        shutil.copyfile(src, staged)

    _atomic_replace(dst, _copy_file)


def run_commands(
    commands: Sequence[repository.Command],
    *,
    dry_run: bool,
    console: Console,
) -> int:
    """Run external hook commands unless dry_run is enabled; return count."""
    for command in commands:
        resolved = command.on_current_platform()
        console.line(f"  {console.style.yellow('run ')}  {shlex.join(resolved)}")
        if not dry_run:
            subprocess.run(resolved, check=True)  # noqa: S603
    return len(commands)


def install(options: InstallOptions, *, console: Console | None = None) -> None:
    """Install selected categories via symlinks or copies."""
    out = Console.default() if console is None else console
    flags: list[str] = []
    if options.mode is InstallMode.COPY:
        flags.append("--cp")
    if options.dry_run:
        flags.append("[dry-run]")
    flag_suffix = f" {' '.join(flags)}" if flags else ""
    out.line(
        f"{out.style.bold('dotconfig install')}{out.style.yellow(flag_suffix)}",
    )

    category_count = 0
    file_count = 0
    command_count = 0

    for category in iter_active_categories(options.categories):
        category_count += 1
        out.category_header(category)
        command_count += run_commands(
            category.before_install,
            dry_run=options.dry_run,
            console=out,
        )

        for mapping in iter_category_paths(
            category,
            allow_missing_generated=options.dry_run,
        ):
            file_count += 1
            out.mapping_action(
                options.mode.value,
                mapping,
                color=out.style.green,
            )

            if options.dry_run:
                continue

            mkparents(mapping.dst)
            options.mode.apply(mapping)

        command_count += run_commands(
            category.after_install,
            dry_run=options.dry_run,
            console=out,
        )

    prefix = "Done (dry-run)" if options.dry_run else "Done"
    summary = (
        f"{prefix}: "
        f"{pluralize(category_count, 'category', 'categories')}, "
        f"{pluralize(file_count, 'file')}, "
        f"{pluralize(command_count, 'command')}"
    )
    out.line()
    out.line(out.style.bold(summary))


def _format_diff_summary(
    changed_files: int,
    changed_categories: int,
    skipped_files: int,
    style: Style,
) -> str:
    skip_suffix = (
        f" ({pluralize(skipped_files, 'unfetched file')} skipped)"
        if skipped_files
        else ""
    )
    if changed_files == 0:
        return style.green(f"No differences found{skip_suffix}.")
    return style.yellow(
        f"Found differences in {pluralize(changed_files, 'file')} across "
        f"{pluralize(changed_categories, 'category', 'categories')}{skip_suffix}.",
    )


def diff(options: DiffOptions, *, console: Console | None = None) -> None:
    """Write unified diffs between repository files and live destinations."""
    out = Console.default() if console is None else console
    out.line(out.style.bold("dotconfig diff"))

    changed_categories = 0
    changed_files = 0
    skipped_files = 0

    for category in iter_active_categories(options.categories):
        result = compute_category_diffs(category)
        if not result.diffs and not result.skipped:
            continue

        if result.diffs:
            changed_categories += 1
        out.category_header(category)
        for mapping in result.skipped:
            skipped_files += 1
            out.line(
                f"  {out.style.dim('skip')}  "
                f"{mapping.repo_label} {out.style.dim('(not fetched yet)')}",
            )
        for file_diff in result.diffs:
            changed_files += 1
            out.mapping_action("diff", file_diff.mapping, color=out.style.yellow)
            for delta in file_diff.lines:
                out.line(f"    {format_diff_line(delta, out.style)}")

    out.line()
    out.line(
        _format_diff_summary(
            changed_files,
            changed_categories,
            skipped_files,
            out.style,
        ),
    )


def parse_category(name: str) -> repository.Category:
    """Parse a lowercase category name into its Category enum member."""
    try:
        return repository.Category.from_cli_name(name)
    except ValueError:
        raise InvalidCategoryError(name, repository.Category.cli_names()) from None


def _add_categories_argument(
    parser: argparse.ArgumentParser,
    metavar: str,
) -> None:
    parser.add_argument(
        "categories",
        nargs="*",
        type=parse_category,
        metavar=metavar,
    )


class _ParsedArgs(argparse.Namespace):
    """Typed namespace populated by argparse for dotconfig subcommands."""

    subcommand: str
    categories: list[repository.Category]
    dry_run: bool = False
    cp: bool = False


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    category_metavar = "{" + ",".join(repository.Category.cli_names()) + "}"

    parser = argparse.ArgumentParser(
        prog="settings.py",
        description="Install and diff cross-platform dotfiles.",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    install_parser = subparsers.add_parser(
        "install",
        help="Install managed categories via symlinks or copies.",
    )
    install_parser.add_argument("--dry-run", action="store_true")
    install_parser.add_argument("--cp", action="store_true")
    _add_categories_argument(install_parser, category_metavar)

    diff_parser = subparsers.add_parser(
        "diff",
        help="Show unified diffs between repository and installed files.",
    )
    _add_categories_argument(diff_parser, category_metavar)

    return parser


def parse_args(argv: Sequence[str] | None = None) -> InstallOptions | DiffOptions:
    """Parse CLI arguments into a typed InstallOptions or DiffOptions object."""
    parsed = build_parser().parse_args(argv, namespace=_ParsedArgs())
    categories = tuple(parsed.categories)
    if parsed.subcommand == "install":
        mode = InstallMode.COPY if parsed.cp else InstallMode.SYMLINK
        return InstallOptions(
            categories=categories,
            dry_run=parsed.dry_run,
            mode=mode,
        )
    return DiffOptions(categories=categories)


def main(argv: Sequence[str] | None = None) -> None:
    """Run the dotconfig CLI entrypoint."""
    if sys.version_info < MIN_PYTHON:
        raise UnsupportedPythonError(MIN_PYTHON)

    options = parse_args(argv)
    if isinstance(options, InstallOptions):
        install(options)
    else:
        diff(options)


if __name__ == "__main__":
    main()
