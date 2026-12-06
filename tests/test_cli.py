# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: PT009, PT027

"""Unit tests for console formatting, CLI parsing, rendering, and error exits."""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

import catalog
from dotconfig import cli, model, ops
from dotconfig import console as console_mod


class _FakeTTY(io.StringIO):
    """In-memory text stream reporting itself as an interactive TTY."""

    def isatty(self) -> bool:
        """Report that this fake stream is attached to a TTY."""
        return True


class _FakeEncodedStream(io.StringIO):
    """In-memory text stream reporting a specific character encoding."""

    def __init__(self, stream_encoding: str) -> None:
        """Store the simulated stream encoding."""
        super().__init__()
        self._encoding = stream_encoding

    @property
    def encoding(self) -> str:
        """Return the simulated character encoding."""
        return self._encoding


def _plain_console(
    glyphs: console_mod.Glyphs = console_mod.UNICODE_GLYPHS,
) -> tuple[console_mod.Console, io.StringIO]:
    stream = io.StringIO()
    return (
        console_mod.Console(
            stream=stream,
            style=console_mod.Style(enabled=False),
            glyphs=glyphs,
        ),
        stream,
    )


class TestCLIAndConsole(unittest.TestCase):
    """Tests for console styling, glyph fallback, CLI parsing, and subcommands."""

    def test_parse_args(self) -> None:
        """CLI parser should return typed option objects and reject bad names."""
        install_all = cli.parse_args(catalog.CATALOG, ["install", "--dry-run"])
        self.assertEqual(
            install_all,
            cli.InstallOptions(
                categories=(),
                dry_run=True,
                mode=ops.InstallMode.SYMLINK,
                verbose=False,
            ),
        )

        install_subset = cli.parse_args(
            catalog.CATALOG,
            ["install", "--cp", "-v", "vscode", "go"],
        )
        self.assertEqual(
            install_subset,
            cli.InstallOptions(
                categories=(catalog.VSCODE, catalog.GO),
                dry_run=False,
                mode=ops.InstallMode.COPY,
                verbose=True,
            ),
        )

        diff_opts = cli.parse_args(catalog.CATALOG, ["diff", "--verbose"])
        self.assertEqual(diff_opts, cli.DiffOptions(categories=(), verbose=True))

        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.parse_args(catalog.CATALOG, ["install", ""])
            with self.assertRaises(SystemExit):
                cli.parse_args(catalog.CATALOG, ["diff", "nonexistent"])

    def test_formatting_helpers_style_and_glyphs(self) -> None:
        """Formatting helpers should shorten paths and honor TTY, NO_COLOR, encoding."""
        repo_file = catalog.REPOSITORY / "git" / "config"
        self.assertEqual(
            console_mod.format_repo_path(repo_file, catalog.REPOSITORY),
            "repository/git/config",
        )

        home_file = pathlib.Path.home() / ".gitconfig"
        self.assertEqual(console_mod.format_dst_path(home_file), "~/.gitconfig")

        self.assertEqual(console_mod.pluralize(1, "file"), "1 file")
        self.assertEqual(console_mod.pluralize(2, "file"), "2 files")
        self.assertEqual(
            console_mod.pluralize(1, "category", "categories"),
            "1 category",
        )
        self.assertEqual(
            console_mod.pluralize(2, "category", "categories"),
            "2 categories",
        )

        plain = console_mod.Style(enabled=False)
        colored = console_mod.Style(enabled=True)
        self.assertEqual(plain.badge("DRY-RUN"), "[DRY-RUN]")
        self.assertEqual(colored.badge("DRY-RUN"), "\x1b[1;7m DRY-RUN \x1b[0m")
        self.assertEqual(console_mod.format_diff_line("+added\n", plain), "+added")
        self.assertEqual(
            console_mod.format_diff_line("+added\n", colored),
            "\x1b[32m+added\x1b[0m",
        )
        self.assertEqual(
            console_mod.format_diff_line("-removed\n", colored),
            "\x1b[31m-removed\x1b[0m",
        )
        self.assertEqual(
            console_mod.format_diff_line("@@ -1 +1 @@\n", colored),
            "\x1b[36m@@ -1 +1 @@\x1b[0m",
        )
        self.assertEqual(
            console_mod.format_diff_stat(2, 1, colored),
            "\x1b[32m+2\x1b[0m \x1b[31m-1\x1b[0m",
        )

        self.assertEqual(
            console_mod.Glyphs.for_stream(_FakeEncodedStream("utf-8")),
            console_mod.UNICODE_GLYPHS,
        )
        self.assertEqual(
            console_mod.Glyphs.for_stream(_FakeEncodedStream("ascii")),
            console_mod.ASCII_GLYPHS,
        )
        self.assertEqual(
            console_mod.Glyphs.for_stream(_FakeEncodedStream("cp1252")),
            console_mod.ASCII_GLYPHS,
        )

        fake_tty = _FakeTTY()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NO_COLOR", None)
            self.assertTrue(console_mod.Style.for_stream(fake_tty).enabled)
            self.assertFalse(console_mod.Style.for_stream(io.StringIO()).enabled)

        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(console_mod.Style.for_stream(fake_tty).enabled)

    def test_install_rendering_unicode_and_ascii_verbose(self) -> None:
        """Install should render repo-prefixed paths by default and full paths on -v."""
        repo_file = catalog.REPOSITORY / "git" / "config"
        home_file = pathlib.Path.home() / ".gitconfig"

        console, stdout = _plain_console()
        cli.install(
            catalog.CATALOG,
            cli.InstallOptions(
                categories=(catalog.GIT,),
                dry_run=True,
                mode=ops.InstallMode.SYMLINK,
            ),
            target_platform=model.Platform.DARWIN,
            console=console,
        )
        rendered = stdout.getvalue()
        self.assertIn("dotconfig install [DRY-RUN]", rendered)
        self.assertIn("▸ git", rendered)
        self.assertIn("  link  repository/git/config  →  ~/.gitconfig", rendered)
        self.assertIn("✓ Dry-run · 1 category · 1 file · 0 commands", rendered)

        ascii_console, ascii_out = _plain_console(glyphs=console_mod.ASCII_GLYPHS)
        cli.install(
            catalog.CATALOG,
            cli.InstallOptions(
                categories=(catalog.GIT,),
                dry_run=True,
                mode=ops.InstallMode.COPY,
                verbose=True,
            ),
            target_platform=model.Platform.DARWIN,
            console=ascii_console,
        )
        ascii_rendered = ascii_out.getvalue()
        self.assertIn("dotconfig install [DRY-RUN] [COPY] [VERBOSE]", ascii_rendered)
        self.assertIn("> git", ascii_rendered)
        self.assertIn(f"  copy  {repo_file}  ->  {home_file}", ascii_rendered)
        self.assertIn(
            "ok Dry-run | 1 category | 1 file | 0 commands",
            ascii_rendered,
        )

    def test_diff_rendering_clean_changed_and_skip(self) -> None:
        """Diff should render clean summaries, framed hunks, and skipped entries."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            repo_root = root / "repository"
            repo_root.mkdir()
            src = repo_root / "src.txt"
            dst = root / "dst.txt"
            src.write_text("ctx\nline1\n", encoding="utf-8")
            dst.write_text("ctx\nline2\n", encoding="utf-8")

            mapping = ops.FileMapping(src=src, dst=dst)
            file_diff = ops.compute_file_diff(mapping, repo_root)
            if file_diff is None:
                self.fail("Expected a unified diff")

            clean_console, clean_out = _plain_console()
            with mock.patch.object(
                ops,
                "compute_category_diffs",
                return_value=ops.CategoryDiffs(unchanged=(mapping,)),
            ):
                cli.diff(
                    catalog.CATALOG,
                    cli.DiffOptions(categories=(catalog.GIT,)),
                    target_platform=model.Platform.DARWIN,
                    console=clean_console,
                )
            self.assertIn("✓ No differences found", clean_out.getvalue())
            self.assertNotIn("▸ git", clean_out.getvalue())

            skipped_mapping = ops.FileMapping(
                src=catalog.REPOSITORY / "vim/vimrc",
                dst=pathlib.Path.home() / ".vimrc",
            )
            changed_console, changed_out = _plain_console()
            with mock.patch.object(
                ops,
                "compute_category_diffs",
                return_value=ops.CategoryDiffs(
                    diffs=(file_diff,),
                    skipped=(skipped_mapping,),
                ),
            ):
                cli.diff(
                    catalog.CATALOG,
                    cli.DiffOptions(categories=(catalog.VIM,)),
                    target_platform=model.Platform.DARWIN,
                    console=changed_console,
                )
            rendered = changed_out.getvalue()
            self.assertIn("▸ vim", rendered)
            self.assertIn("  skip  repository/vim/vimrc", rendered)
            self.assertIn("(not fetched yet)", rendered)
            self.assertIn("  diff  ", rendered)
            self.assertIn("+1 -1", rendered)
            self.assertIn("    │ -line1", rendered)
            self.assertIn("    │ +line2", rendered)
            self.assertIn(
                "! Differences in 1 file across 1 category · 1 unfetched file skipped",
                rendered,
            )

    def test_diff_missing_destination_and_verbose_mode(self) -> None:
        """Missing targets should stay compact by default and expand with -v."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            repo_root = root / "repository"
            repo_root.mkdir()
            src = repo_root / "src.txt"
            same = root / "same.txt"
            missing_dst = root / "missing.txt"
            src.write_text("ctx\nline1\n", encoding="utf-8")
            same.write_text("ctx\nline1\n", encoding="utf-8")

            unchanged_mapping = ops.FileMapping(src=src, dst=same)
            missing_diff = ops.compute_file_diff(
                ops.FileMapping(src=src, dst=missing_dst),
                repo_root,
            )
            if missing_diff is None:
                self.fail("Expected a diff for uninstalled destination")

            compact_console, compact_out = _plain_console()
            with mock.patch.object(
                ops,
                "compute_category_diffs",
                return_value=ops.CategoryDiffs(
                    diffs=(missing_diff,),
                    unchanged=(unchanged_mapping,),
                ),
            ):
                cli.diff(
                    catalog.CATALOG,
                    cli.DiffOptions(categories=(catalog.VIM,)),
                    target_platform=model.Platform.DARWIN,
                    console=compact_console,
                )
            compact = compact_out.getvalue()
            self.assertIn(f"→  {missing_dst}  (not installed)", compact)
            self.assertNotIn("    │ -ctx", compact)
            self.assertNotIn("  ok  ", compact)

            verbose_console, verbose_out = _plain_console()
            with mock.patch.object(
                ops,
                "compute_category_diffs",
                return_value=ops.CategoryDiffs(
                    diffs=(missing_diff,),
                    unchanged=(unchanged_mapping,),
                ),
            ):
                cli.diff(
                    catalog.CATALOG,
                    cli.DiffOptions(categories=(catalog.VIM,), verbose=True),
                    target_platform=model.Platform.DARWIN,
                    console=verbose_console,
                )
            verbose = verbose_out.getvalue()
            self.assertIn("dotconfig diff [VERBOSE]", verbose)
            self.assertIn(f"  ok    {src}  →  {same}", verbose)
            self.assertIn("-2 (not installed)", verbose)
            self.assertIn("    │ -ctx", verbose)

    def test_main_formats_cli_errors(self) -> None:
        """CLI boundary should render clean error status lines and exit non-zero."""
        cmd_error = subprocess.CalledProcessError(
            returncode=2,
            cmd=("/opt/homebrew/bin/brew", "bundle", "upgrade", "--global"),
        )
        err_console, stderr = _plain_console()
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(cli, "install", side_effect=cmd_error),
            )
            cm = stack.enter_context(self.assertRaises(SystemExit))
            cli.main(catalog.CATALOG, ["install", "brew"], err_console=err_console)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(
            "✗ Failed · brew bundle upgrade --global (exit 2)",
            stderr.getvalue(),
        )

        err_console, stderr = _plain_console()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch("platform.system", return_value="FreeBSD"))
            cm = stack.enter_context(self.assertRaises(SystemExit))
            cli.main(catalog.CATALOG, ["install", "git"], err_console=err_console)
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("✗ Failed · Unsupported platform: FreeBSD", stderr.getvalue())

        err_console, stderr = _plain_console()
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(
                    cli,
                    "install",
                    side_effect=PermissionError("denied"),
                ),
            )
            cm = stack.enter_context(self.assertRaises(SystemExit))
            cli.main(catalog.CATALOG, ["install", "git"], err_console=err_console)
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("✗ Failed · denied", stderr.getvalue())

        err_console, stderr = _plain_console()
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(cli, "diff", side_effect=KeyboardInterrupt),
            )
            cm = stack.enter_context(self.assertRaises(SystemExit))
            cli.main(catalog.CATALOG, ["diff"], err_console=err_console)
        self.assertEqual(cm.exception.code, cli.SIGINT_EXIT_CODE)
        self.assertIn("✗ Interrupted", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
