# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Command-line interface and subcommand rendering for dotconfig."""

from __future__ import annotations

import argparse
import dataclasses
import subprocess
import sys
from typing import TYPE_CHECKING

from dotconfig import console as console_mod
from dotconfig import model, ops

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Sequence

MIN_PYTHON = (3, 9)
SIGINT_EXIT_CODE = 130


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

    categories: tuple[model.Category, ...]
    dry_run: bool
    mode: ops.InstallMode
    verbose: bool = False


@dataclasses.dataclass(frozen=True)
class DiffOptions:
    """Parsed arguments for the diff subcommand."""

    categories: tuple[model.Category, ...]
    verbose: bool = False


def install(
    catalog: model.Catalog,
    options: InstallOptions,
    *,
    target_platform: model.Platform | None = None,
    console: console_mod.Console | None = None,
) -> None:
    """Install selected categories via symlinks or copies."""
    active_platform = (
        model.Platform.current() if target_platform is None else target_platform
    )
    out = console_mod.Console.default() if console is None else console
    badges: list[str] = []
    if options.dry_run:
        badges.append("DRY-RUN")
    if options.mode is ops.InstallMode.COPY:
        badges.append("COPY")
    if options.verbose:
        badges.append("VERBOSE")
    out.banner("dotconfig install", badges)

    category_count = 0
    file_count = 0
    command_count = 0

    for category in catalog.iter_active(options.categories, active_platform):
        category_count += 1
        out.category_header(category)
        command_count += ops.run_commands(
            category.before_install,
            catalog.repo_root,
            dry_run=options.dry_run,
            console=out,
            verbose=options.verbose,
        )

        mappings = tuple(
            ops.iter_category_paths(
                category,
                catalog.repo_root,
                active_platform,
                allow_missing_generated=options.dry_run,
            ),
        )
        src_width = max(
            (
                len(m.format_src(catalog.repo_root, verbose=options.verbose))
                for m in mappings
            ),
            default=0,
        )

        for mapping in mappings:
            file_count += 1
            out.mapping_action(
                options.mode.value,
                mapping.format_src(catalog.repo_root, verbose=options.verbose),
                mapping.format_dst(verbose=options.verbose),
                src_width=src_width,
            )

            if options.dry_run:
                continue

            ops.mkparents(mapping.dst)
            options.mode.apply(mapping)

        command_count += ops.run_commands(
            category.after_install,
            catalog.repo_root,
            dry_run=options.dry_run,
            console=out,
            verbose=options.verbose,
        )

    headline = "Dry-run" if options.dry_run else "Done"
    icon_color = out.style.bold_cyan if options.dry_run else out.style.bold_green
    out.line()
    out.status(
        out.glyphs.ok,
        headline,
        console_mod.pluralize(category_count, "category", "categories"),
        console_mod.pluralize(file_count, "file"),
        console_mod.pluralize(command_count, "command"),
        icon_color=icon_color,
    )


def _render_file_diff(
    file_diff: ops.FileDiff,
    repo_root: pathlib.Path,
    *,
    src_width: int,
    verbose: bool,
    console: console_mod.Console,
) -> None:
    src = file_diff.mapping.format_src(repo_root, verbose=verbose)
    dst = file_diff.mapping.format_dst(verbose=verbose)
    if not file_diff.dst_exists and not verbose:
        console.mapping_action(
            "diff",
            src,
            dst,
            src_width=src_width,
            suffix="(not installed)",
        )
        return

    stat = console_mod.format_diff_stat(
        file_diff.added,
        file_diff.removed,
        console.style,
    )
    suffix = stat if file_diff.dst_exists else f"{stat} (not installed)".strip()
    console.mapping_action("diff", src, dst, src_width=src_width, suffix=suffix)
    rail = console.style.dim(console.glyphs.rail)
    for delta in file_diff.lines:
        console.line(
            f"    {rail} {console_mod.format_diff_line(delta, console.style)}",
        )


def _render_category_diffs(
    category: model.Category,
    result: ops.CategoryDiffs,
    repo_root: pathlib.Path,
    *,
    verbose: bool,
    console: console_mod.Console,
) -> None:
    shown_unchanged = result.unchanged if verbose else ()
    all_mappings = (
        *result.skipped,
        *shown_unchanged,
        *(file_diff.mapping for file_diff in result.diffs),
    )
    src_width = max(
        (len(m.format_src(repo_root, verbose=verbose)) for m in all_mappings),
        default=0,
    )
    console.category_header(category)
    for mapping in result.skipped:
        src = mapping.format_src(repo_root, verbose=verbose).ljust(src_width)
        console.verb_line("skip", f"{src}  (not fetched yet)")
    for mapping in shown_unchanged:
        console.mapping_action(
            "ok",
            mapping.format_src(repo_root, verbose=verbose),
            mapping.format_dst(verbose=verbose),
            src_width=src_width,
        )
    for file_diff in result.diffs:
        _render_file_diff(
            file_diff,
            repo_root,
            src_width=src_width,
            verbose=verbose,
            console=console,
        )


def _write_diff_summary(
    changed_files: int,
    changed_categories: int,
    skipped_files: int,
    *,
    console: console_mod.Console,
) -> None:
    extra = (
        (f"{console_mod.pluralize(skipped_files, 'unfetched file')} skipped",)
        if skipped_files
        else ()
    )
    if changed_files == 0:
        console.status(
            console.glyphs.ok,
            "No differences found",
            *extra,
            icon_color=console.style.bold_green,
        )
        return
    console.status(
        console.glyphs.warn,
        (
            f"Differences in {console_mod.pluralize(changed_files, 'file')} across "
            f"{console_mod.pluralize(changed_categories, 'category', 'categories')}"
        ),
        *extra,
        icon_color=console.style.bold_yellow,
    )


def diff(
    catalog: model.Catalog,
    options: DiffOptions,
    *,
    target_platform: model.Platform | None = None,
    console: console_mod.Console | None = None,
) -> None:
    """Write unified diffs between repository files and live destinations."""
    active_platform = (
        model.Platform.current() if target_platform is None else target_platform
    )
    out = console_mod.Console.default() if console is None else console
    badges = ("VERBOSE",) if options.verbose else ()
    out.banner("dotconfig diff", badges)

    changed_categories = 0
    changed_files = 0
    skipped_files = 0

    for category in catalog.iter_active(options.categories, active_platform):
        result = ops.compute_category_diffs(
            category,
            catalog.repo_root,
            active_platform,
        )
        has_output = bool(
            result.diffs or result.skipped or (options.verbose and result.unchanged),
        )
        if not has_output:
            continue

        if result.diffs:
            changed_categories += 1
        changed_files += len(result.diffs)
        skipped_files += len(result.skipped)
        _render_category_diffs(
            category,
            result,
            catalog.repo_root,
            verbose=options.verbose,
            console=out,
        )

    out.line()
    _write_diff_summary(
        changed_files,
        changed_categories,
        skipped_files,
        console=out,
    )


def _add_common_arguments(
    parser: argparse.ArgumentParser,
    catalog: model.Catalog,
    metavar: str,
) -> None:
    def _parse_category(name: str) -> model.Category:
        try:
            return catalog.get(name)
        except KeyError:
            raise InvalidCategoryError(name, catalog.names()) from None

    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show full paths, exact commands, and unchanged or missing diffs.",
    )
    parser.add_argument(
        "categories",
        nargs="*",
        type=_parse_category,
        metavar=metavar,
    )


class _ParsedArgs(argparse.Namespace):
    """Typed namespace populated by argparse for dotconfig subcommands."""

    subcommand: str
    categories: list[model.Category]
    dry_run: bool = False
    cp: bool = False
    verbose: bool = False


def build_parser(catalog: model.Catalog) -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser for catalog."""
    category_metavar = "{" + ",".join(catalog.names()) + "}"

    parser = argparse.ArgumentParser(
        prog="python3 -m dotconfig",
        description="Install and diff cross-platform dotfiles.",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    install_parser = subparsers.add_parser(
        "install",
        help="Install managed categories via symlinks or copies.",
    )
    install_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview actions without running hooks or modifying files.",
    )
    install_parser.add_argument(
        "--cp",
        action="store_true",
        help="Copy files instead of creating symlinks.",
    )
    _add_common_arguments(install_parser, catalog, category_metavar)

    diff_parser = subparsers.add_parser(
        "diff",
        help="Show unified diffs between repository and installed files.",
    )
    _add_common_arguments(diff_parser, catalog, category_metavar)

    return parser


def parse_args(
    catalog: model.Catalog,
    argv: Sequence[str] | None = None,
) -> InstallOptions | DiffOptions:
    """Parse CLI arguments into a typed InstallOptions or DiffOptions object."""
    parsed = build_parser(catalog).parse_args(argv, namespace=_ParsedArgs())
    categories = tuple(parsed.categories)
    if parsed.subcommand == "install":
        mode = ops.InstallMode.COPY if parsed.cp else ops.InstallMode.SYMLINK
        return InstallOptions(
            categories=categories,
            dry_run=parsed.dry_run,
            mode=mode,
            verbose=parsed.verbose,
        )
    return DiffOptions(categories=categories, verbose=parsed.verbose)


def main(
    catalog: model.Catalog,
    argv: Sequence[str] | None = None,
    *,
    console: console_mod.Console | None = None,
    err_console: console_mod.Console | None = None,
) -> None:
    """Run the dotconfig CLI entrypoint."""
    if sys.version_info < MIN_PYTHON:
        raise UnsupportedPythonError(MIN_PYTHON)

    options = parse_args(catalog, argv)
    err = (
        console_mod.Console.for_stream(sys.stderr)
        if err_console is None
        else err_console
    )
    try:
        if isinstance(options, InstallOptions):
            install(catalog, options, console=console)
        else:
            diff(catalog, options, console=console)
    except subprocess.CalledProcessError as exc:
        err.line()
        err.status(
            err.glyphs.error,
            "Failed",
            console_mod.format_subprocess_error(exc),
            icon_color=err.style.bold_red,
        )
        raise SystemExit(exc.returncode or 1) from None
    except (model.UnsupportedPlatformError, OSError) as exc:
        err.line()
        err.status(
            err.glyphs.error,
            "Failed",
            str(exc),
            icon_color=err.style.bold_red,
        )
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        err.line()
        err.status(
            err.glyphs.error,
            "Interrupted",
            icon_color=err.style.bold_red,
        )
        raise SystemExit(SIGINT_EXIT_CODE) from None
