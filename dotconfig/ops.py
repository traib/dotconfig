# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Filesystem operations, diff computation, and hook command execution."""

from __future__ import annotations

import contextlib
import dataclasses
import difflib
import enum
import errno
import io
import os
import pathlib
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING, TextIO

from dotconfig import console as console_mod
from dotconfig import model

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

IGNORED_FILENAMES = frozenset({".DS_Store"})
IGNORED_DIRNAMES = frozenset({"__pycache__", ".ruff_cache"})
DIFF_CONTEXT_LINES = 3


class InstallMode(str, enum.Enum):
    """Strategy used to install repository files at destination paths."""

    SYMLINK = "link"
    COPY = "copy"

    def apply(self, mapping: FileMapping) -> None:
        """Install mapping.src at mapping.dst using this mode."""
        if self is InstallMode.SYMLINK:
            symlink_force(mapping.src, mapping.dst)
            return
        if self is InstallMode.COPY:
            cp_force(mapping.src, mapping.dst)
            return
        model.assert_never(self)


@dataclasses.dataclass(frozen=True)
class FileMapping:
    """Pair of repository source file and live destination path."""

    src: pathlib.Path
    dst: pathlib.Path

    def format_src(self, repo_root: pathlib.Path, *, verbose: bool = False) -> str:
        """Return absolute or repo-prefixed source path."""
        return (
            str(self.src)
            if verbose
            else console_mod.format_repo_path(self.src, repo_root)
        )

    def format_dst(self, *, verbose: bool = False) -> str:
        """Return absolute or '~'-shortened destination path."""
        return str(self.dst) if verbose else console_mod.format_dst_path(self.dst)


@dataclasses.dataclass(frozen=True)
class FileDiff:
    """Unified diff hunks between a repository file and its destination."""

    mapping: FileMapping
    lines: tuple[str, ...]
    dst_exists: bool = True

    @property
    def added(self) -> int:
        """Return the number of added lines in this diff."""
        return sum(1 for line in self.lines if line.startswith("+"))

    @property
    def removed(self) -> int:
        """Return the number of removed lines in this diff."""
        return sum(1 for line in self.lines if line.startswith("-"))


@dataclasses.dataclass(frozen=True)
class CategoryDiffs:
    """Computed diffs, unchanged files, and unfetched skips for a category."""

    diffs: tuple[FileDiff, ...] = ()
    unchanged: tuple[FileMapping, ...] = ()
    skipped: tuple[FileMapping, ...] = ()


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
    category: model.Category,
    repo_root: pathlib.Path,
    target_platform: model.Platform,
    *,
    allow_missing_generated: bool = False,
) -> Iterator[FileMapping]:
    """Yield all active FileMapping pairs for a category on target_platform."""
    generated = category.generated_paths
    for location in category.locations:
        dst = location.resolve_destination(target_platform)
        if dst is None:
            continue
        src = location.resolve_source(repo_root)
        yield from iter_location_paths(
            src,
            dst,
            allow_missing=allow_missing_generated and location.repo in generated,
        )


def compute_file_diff(
    mapping: FileMapping,
    repo_root: pathlib.Path,
) -> FileDiff | None:
    """Compute unified diff hunks for mapping, or None when contents match."""
    dst_exists = mapping.dst.is_file()
    with open_or_empty(mapping.src) as src, open_or_empty(mapping.dst) as dst:
        raw = tuple(
            difflib.unified_diff(
                src.readlines(),
                dst.readlines(),
                fromfile=mapping.format_src(repo_root),
                tofile=mapping.format_dst(),
                n=DIFF_CONTEXT_LINES,
            ),
        )
    if not raw:
        return None
    # Strip leading '---' / '+++' headers; CLI output already prints both paths.
    return FileDiff(mapping=mapping, lines=raw[2:], dst_exists=dst_exists)


def compute_category_diffs(
    category: model.Category,
    repo_root: pathlib.Path,
    target_platform: model.Platform,
) -> CategoryDiffs:
    """Compute file diffs, unchanged files, and unfetched skips for a category."""
    diffs: list[FileDiff] = []
    unchanged: list[FileMapping] = []
    skipped: list[FileMapping] = []
    for mapping in iter_category_paths(
        category,
        repo_root,
        target_platform,
        allow_missing_generated=True,
    ):
        if not mapping.src.exists():
            skipped.append(mapping)
            continue
        file_diff = compute_file_diff(mapping, repo_root)
        if file_diff is None:
            unchanged.append(mapping)
        else:
            diffs.append(file_diff)
    return CategoryDiffs(
        diffs=tuple(diffs),
        unchanged=tuple(unchanged),
        skipped=tuple(skipped),
    )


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
    commands: Sequence[model.Command],
    repo_root: pathlib.Path,
    *,
    dry_run: bool,
    console: console_mod.Console,
    verbose: bool = False,
) -> int:
    """Run external hook commands unless dry_run is enabled; return count."""
    for command in commands:
        resolved = command.resolve(repo_root)
        summary = console_mod.format_command(
            command,
            resolved,
            repo_root,
            console=console,
            verbose=verbose,
        )
        console.verb_line("run", summary)
        if not dry_run:
            subprocess.run(resolved, check=True)  # noqa: S603
    return len(commands)
