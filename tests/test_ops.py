# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: PT009, PT027

"""Unit tests for filesystem operations, diff computation, and hook execution."""

from __future__ import annotations

import io
import os
import pathlib
import stat
import tempfile
import unittest
from unittest import mock

import catalog
from dotconfig import console as console_mod
from dotconfig import model, ops


def _plain_console() -> tuple[console_mod.Console, io.StringIO]:
    stream = io.StringIO()
    return (
        console_mod.Console(
            stream=stream,
            style=console_mod.Style(enabled=False),
            glyphs=console_mod.UNICODE_GLYPHS,
        ),
        stream,
    )


class TestOperations(unittest.TestCase):
    """Tests for directory walks, atomic installs, diffs, and external commands."""

    def test_iter_location_paths_sorts_and_prunes_clutter(self) -> None:
        """Directory walks should skip .DS_Store and cache dirs in sorted order."""
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src"
            dst = pathlib.Path(tmp) / "dst"
            src.mkdir()
            (src / ".DS_Store").write_bytes(b"\x00\x01\x02")
            (src / "b.json").write_text("{}\n", encoding="utf-8")
            (src / "a.json").write_text("{}\n", encoding="utf-8")
            (src / "z_dir").mkdir()
            (src / "z_dir" / "z.txt").write_text("z\n", encoding="utf-8")
            (src / "a_dir").mkdir()
            (src / "a_dir" / "a.txt").write_text("a\n", encoding="utf-8")
            (src / ".ruff_cache").mkdir()
            (src / ".ruff_cache" / "cached").write_text("x\n", encoding="utf-8")
            (src / "__pycache__").mkdir()
            (src / "__pycache__" / "mod.pyc").write_bytes(b"\x00")

            mappings = list(ops.iter_location_paths(src, dst))
            self.assertEqual(
                mappings,
                [
                    ops.FileMapping(src / "a.json", dst / "a.json"),
                    ops.FileMapping(src / "b.json", dst / "b.json"),
                    ops.FileMapping(
                        src / "a_dir" / "a.txt",
                        dst / "a_dir" / "a.txt",
                    ),
                    ops.FileMapping(
                        src / "z_dir" / "z.txt",
                        dst / "z_dir" / "z.txt",
                    ),
                ],
            )

            missing = src / "does-not-exist"
            with self.assertRaises(FileNotFoundError):
                list(ops.iter_location_paths(missing, dst / "missing"))
            self.assertEqual(
                list(
                    ops.iter_location_paths(
                        missing,
                        dst / "missing",
                        allow_missing=True,
                    ),
                ),
                [ops.FileMapping(missing, dst / "missing")],
            )

    def test_open_or_empty_handles_missing_and_non_utf8(self) -> None:
        """Diff reading should handle missing targets and invalid UTF-8 bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            missing = pathlib.Path(tmp) / "missing.txt"
            with ops.open_or_empty(missing) as handle:
                self.assertEqual(handle.read(), "")

            binary = pathlib.Path(tmp) / "bad.bin"
            binary.write_bytes(b"ok\xff\xfe\n")
            with ops.open_or_empty(binary) as handle:
                self.assertIn("ok", handle.read())

    def test_mkparents_creates_nested_dirs_with_0700(self) -> None:
        """Missing parent directories should be created with 0o700 mode."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / "alpha" / "beta" / "config.toml"
            ops.mkparents(target)

            self.assertTrue((root / "alpha").is_dir())
            self.assertTrue((root / "alpha" / "beta").is_dir())
            self.assertEqual(stat.S_IMODE((root / "alpha").stat().st_mode), 0o700)
            self.assertEqual(
                stat.S_IMODE((root / "alpha" / "beta").stat().st_mode),
                0o700,
            )

    def test_symlink_force_and_cp_force_atomic_replace(self) -> None:
        """InstallMode should atomically replace in dst.parent and clean up."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src_dir = root / "repo"
            dst_dir = root / "live"
            src_dir.mkdir()
            dst_dir.mkdir()
            src = src_dir / "sample.cfg"
            src.write_text("managed\n", encoding="utf-8")
            dst = dst_dir / "live.cfg"
            mapping = ops.FileMapping(src=src, dst=dst)

            # Fresh symlink
            ops.InstallMode.SYMLINK.apply(mapping)
            self.assertTrue(dst.is_symlink())
            self.assertEqual(dst.resolve(), src.resolve())
            self.assertEqual(list(dst_dir.glob(".dotconfig-*")), [])

            # Replace symlink with copy (must not modify src)
            ops.InstallMode.COPY.apply(mapping)
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Replace existing regular file with symlink
            dst.write_text("stale\n", encoding="utf-8")
            ops.InstallMode.SYMLINK.apply(mapping)
            self.assertTrue(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Replace broken symlink with copy
            dst.unlink()
            dst.symlink_to(root / "does-not-exist")
            ops.InstallMode.COPY.apply(mapping)
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Copy follows a symlinked source rather than copying a symlink
            src_link = src_dir / "link.cfg"
            src_link.symlink_to(src)
            ops.InstallMode.COPY.apply(ops.FileMapping(src=src_link, dst=dst))
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Failed replace cleans up temporary staging directory in dst.parent
            blocking_dir = dst_dir / "as-dir"
            blocking_dir.mkdir()
            with self.assertRaises(IsADirectoryError):
                ops.InstallMode.COPY.apply(
                    ops.FileMapping(src=src, dst=blocking_dir),
                )
            self.assertEqual(list(dst_dir.glob(".dotconfig-*")), [])

    def test_run_commands_concise_and_verbose(self) -> None:
        """Hook commands should render concisely by default and verbatim with -v."""
        cmd = model.Command.of("echo", "hello")
        curl_cmd = model.curl_https(
            "https://example.com/defaults.vim",
            model.RepoPath("vim/vimrc"),
        )
        console, stdout = _plain_console()

        with mock.patch("subprocess.run") as mock_run:
            count = ops.run_commands(
                (cmd, curl_cmd),
                catalog.REPOSITORY,
                dry_run=True,
                console=console,
            )
            self.assertEqual(count, 2)
            mock_run.assert_not_called()

            count = ops.run_commands(
                (cmd,),
                catalog.REPOSITORY,
                dry_run=False,
                console=console,
                verbose=True,
            )
            self.assertEqual(count, 1)
            mock_run.assert_called_once_with(
                cmd.resolve(catalog.REPOSITORY),
                check=True,
            )

        rendered = stdout.getvalue()
        self.assertIn("  run   echo hello", rendered)
        self.assertIn(
            "  run   curl https://example.com/defaults.vim  →  repository/vim/vimrc",
            rendered,
        )
        self.assertNotIn("--tlsv1.2", rendered)

        verbose_console, verbose_out = _plain_console()
        with mock.patch("subprocess.run"):
            ops.run_commands(
                (curl_cmd,),
                catalog.REPOSITORY,
                dry_run=True,
                console=verbose_console,
                verbose=True,
            )
        self.assertIn("--tlsv1.2", verbose_out.getvalue())
        self.assertIn(str(catalog.REPOSITORY / "vim/vimrc"), verbose_out.getvalue())

    def test_compute_file_diff(self) -> None:
        """compute_file_diff should omit headers, include context, and track dst."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            repo_root = root / "repository"
            repo_root.mkdir()
            src = repo_root / "sample.txt"
            dst = root / "live.txt"
            missing_dst = root / "missing.txt"
            src.write_text("ctx\nline1\n", encoding="utf-8")
            dst.write_text("ctx\nline1\n", encoding="utf-8")

            mapping = ops.FileMapping(src=src, dst=dst)
            self.assertIsNone(ops.compute_file_diff(mapping, repo_root))

            dst.write_text("ctx\nline2\n", encoding="utf-8")
            file_diff = ops.compute_file_diff(mapping, repo_root)
            if file_diff is None:
                self.fail("Expected a unified diff for modified destination")
            self.assertTrue(file_diff.dst_exists)
            self.assertEqual(file_diff.added, 1)
            self.assertEqual(file_diff.removed, 1)
            self.assertFalse(
                any(line.startswith(("--- ", "+++ ")) for line in file_diff.lines),
            )
            self.assertTrue(any(" ctx" in line for line in file_diff.lines))
            self.assertTrue(any("-line1" in line for line in file_diff.lines))
            self.assertTrue(any("+line2" in line for line in file_diff.lines))

            missing_diff = ops.compute_file_diff(
                ops.FileMapping(src=src, dst=missing_dst),
                repo_root,
            )
            if missing_diff is None:
                self.fail("Expected a diff for uninstalled destination")
            self.assertFalse(missing_diff.dst_exists)
            self.assertEqual(missing_diff.added, 0)
            self.assertEqual(missing_diff.removed, 2)

    def test_fresh_clone_generated_paths_handling(self) -> None:
        """Unfetched generated files should preview in dry-run and skip in diff."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fake_repo = root / "repository"
            fake_home = root / "home"
            (fake_repo / "vim").mkdir(parents=True)
            fake_home.mkdir()
            (fake_repo / "vim/ideavimrc").write_text("set hlsearch\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
                dry_mappings = list(
                    ops.iter_category_paths(
                        catalog.VIM,
                        fake_repo,
                        model.Platform.DARWIN,
                        allow_missing_generated=True,
                    ),
                )
                self.assertEqual(
                    [mapping.src for mapping in dry_mappings],
                    [fake_repo / "vim/vimrc", fake_repo / "vim/ideavimrc"],
                )

                with self.assertRaises(FileNotFoundError):
                    list(
                        ops.iter_category_paths(
                            catalog.VIM,
                            fake_repo,
                            model.Platform.DARWIN,
                            allow_missing_generated=False,
                        ),
                    )

                diffs = ops.compute_category_diffs(
                    catalog.VIM,
                    fake_repo,
                    model.Platform.DARWIN,
                )
                self.assertEqual(
                    [mapping.src for mapping in diffs.skipped],
                    [fake_repo / "vim/vimrc"],
                )


if __name__ == "__main__":
    unittest.main()
