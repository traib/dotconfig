# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: PT009, PT027

"""Unit tests for domain model types, validation, and catalog.py definitions."""

from __future__ import annotations

import contextlib
import os
import pathlib
import unittest
from unittest import mock

import catalog
from dotconfig import model


class TestModelAndCatalog(unittest.TestCase):
    """Tests for Platform, RepoPath, Location, Command, Category, and Catalog."""

    def test_repo_path_validation_and_formatting(self) -> None:
        """RepoPath should accept canonical relative POSIX paths and reject bad ones."""
        valid = model.RepoPath("vim/vimrc")
        repo_root = pathlib.Path("/tmp/workspace/repository")  # noqa: S108
        self.assertEqual(valid.resolve(repo_root), repo_root / "vim/vimrc")
        self.assertEqual(valid.display(repo_root), "repository/vim/vimrc")

        invalid_paths = (
            "",
            ".",
            "/etc/passwd",
            "../secret",
            "a/../b",
            "./git/config",
            "git//config",
            "vscode/User/",
            r"git\config",
        )
        for bad in invalid_paths:
            with self.subTest(bad=bad), self.assertRaises(model.InvalidRepoPathError):
                model.RepoPath(bad)

    def test_platform_current_and_unsupported_error(self) -> None:
        """Platform.current should resolve known OSes and raise on unsupported ones."""
        with mock.patch("platform.system", return_value="Darwin"):
            self.assertEqual(model.Platform.current(), model.Platform.DARWIN)
        with mock.patch("platform.system", return_value="Linux"):
            self.assertEqual(model.Platform.current(), model.Platform.LINUX)
        with mock.patch("platform.system", return_value="Windows"):
            self.assertEqual(model.Platform.current(), model.Platform.WINDOWS)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch("platform.system", return_value="FreeBSD"))
            stack.enter_context(self.assertRaises(model.UnsupportedPlatformError))
            model.Platform.current()

    def test_command_validation_and_resolution(self) -> None:
        """Command should reject empty args and resolve RepoPath against repo_root."""
        with self.assertRaises(model.EmptyCommandError):
            model.Command(args=())

        out_rel = model.RepoPath("vim/vimrc")
        cmd = model.curl_https("https://example.com/defaults.vim", out_rel)
        repo_root = pathlib.Path("/tmp/fake/repository")  # noqa: S108

        resolved = cmd.resolve(repo_root)
        self.assertEqual(resolved[-2], "--output")
        self.assertEqual(resolved[-1], str(repo_root / "vim/vimrc"))
        self.assertEqual(cmd.display_argv(repo_root)[-1], "repository/vim/vimrc")

    def test_catalog_validation_errors(self) -> None:
        """Category and Catalog should reject bad names, duplicates, and bad graphs."""
        with self.assertRaises(model.InvalidCategoryNameError):
            model.Category(name="")
        with self.assertRaises(model.InvalidCategoryNameError):
            model.Category(name="Git")

        loc = model.Location(
            repo=model.RepoPath("git/config"),
            linux="~/.gitconfig",
            darwin="~/.gitconfig",
            windows="~/.gitconfig",
        )
        cat_a = model.Category(name="git", locations=(loc,))
        cat_dup = model.Category(name="git", locations=(loc,))
        with self.assertRaises(model.DuplicateCategoryError):
            model.Catalog(repo_root=catalog.REPOSITORY, categories=(cat_a, cat_dup))

        unregistered = model.Category(name="sh")
        cat_missing_prereq = model.Category(
            name="bash",
            prerequisites=(unregistered,),
            locations=(loc,),
        )
        with self.assertRaises(model.UnregisteredPrerequisiteError):
            model.Catalog(
                repo_root=catalog.REPOSITORY,
                categories=(cat_missing_prereq,),
            )

        orphan_output = model.RepoPath("vim/other")
        cat_unmapped = model.Category(
            name="vim",
            before_install=(model.curl_https("https://example.com/x", orphan_output),),
            locations=(loc,),
        )
        with self.assertRaises(model.UnknownGeneratedPathError):
            model.Catalog(repo_root=catalog.REPOSITORY, categories=(cat_unmapped,))

    def test_catalog_lookup_and_topological_sort(self) -> None:
        """Catalog should resolve names case-insensitively and sort prerequisites."""
        self.assertEqual(len(catalog.CATALOG.names()), len(catalog.CATALOG.categories))
        for category in catalog.CATALOG.categories:
            self.assertEqual(catalog.CATALOG.get(category.name), category)
            self.assertEqual(catalog.CATALOG.get(category.name.upper()), category)

        with self.assertRaises(KeyError):
            catalog.CATALOG.get("nonexistent")

        order = catalog.CATALOG.topological_sort([catalog.BASH, catalog.ZSH])
        self.assertEqual(order, (catalog.SH, catalog.BASH, catalog.ZSH))

        custom = catalog.CATALOG.topological_sort([catalog.VSCODE, catalog.GIT])
        self.assertEqual(custom, (catalog.VSCODE, catalog.GIT))

        default_order = catalog.CATALOG.topological_sort()
        self.assertEqual(default_order[0], catalog.SH)
        self.assertLess(
            default_order.index(catalog.BREW),
            default_order.index(catalog.GIT),
        )
        self.assertLess(
            default_order.index(catalog.GIT),
            default_order.index(catalog.VSCODE),
        )

    def test_all_repository_sources_exist(self) -> None:
        """Every tracked repository location in catalog.CATALOG should exist."""
        for category in catalog.CATALOG.categories:
            generated = category.generated_paths
            for location in category.locations:
                if location.repo in generated:
                    continue
                src = location.resolve_source(catalog.REPOSITORY)
                self.assertTrue(
                    src.exists(),
                    f"Missing repository path for {category.name}: {src}",
                )

    def test_curl_commands_enforce_https_and_fail(self) -> None:
        """Download hooks must fail on HTTP errors and enforce HTTPS redirects."""
        for category in (catalog.VIM, catalog.ZSH):
            for command in category.before_install:
                args = command.args
                adjacent_pairs = list(zip(args, args[1:]))
                self.assertEqual(args[0], "curl")
                self.assertIn("--fail", args)
                self.assertIn("--location", args)
                self.assertIn("--tlsv1.2", args)
                self.assertIn(("--proto", "=https"), adjacent_pairs)
                self.assertIn(("--proto-redir", "=https"), adjacent_pairs)

    def test_darwin_paths(self) -> None:
        """Darwin paths should target Application Support and home dotfiles."""
        home = pathlib.Path.home()
        vscode_user, vscode_argv = catalog.VSCODE.locations
        self.assertEqual(
            vscode_user.resolve_destination(model.Platform.DARWIN),
            home / "Library/Application Support/Code/User",
        )
        self.assertEqual(
            vscode_argv.resolve_destination(model.Platform.DARWIN),
            home / ".vscode/argv.json",
        )
        (go_mode,) = catalog.GO.locations
        self.assertEqual(
            go_mode.resolve_destination(model.Platform.DARWIN),
            home / "Library/Application Support/go/telemetry/mode",
        )
        (jj_cfg,) = catalog.JJ.locations
        (ruff_cfg,) = catalog.RUFF.locations
        (uv_cfg,) = catalog.UV.locations
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(
                jj_cfg.resolve_destination(model.Platform.DARWIN),
                home / ".config/jj/config.toml",
            )
            self.assertEqual(
                ruff_cfg.resolve_destination(model.Platform.DARWIN),
                home / ".config/ruff/ruff.toml",
            )
            self.assertEqual(
                uv_cfg.resolve_destination(model.Platform.DARWIN),
                home / ".config/uv/uv.toml",
            )
        custom_xdg = home / ".custom-xdg"
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(custom_xdg)}):
            self.assertEqual(
                jj_cfg.resolve_destination(model.Platform.DARWIN),
                custom_xdg / "jj/config.toml",
            )
            self.assertEqual(
                ruff_cfg.resolve_destination(model.Platform.DARWIN),
                custom_xdg / "ruff/ruff.toml",
            )
            self.assertEqual(
                uv_cfg.resolve_destination(model.Platform.DARWIN),
                custom_xdg / "uv/uv.toml",
            )

    def test_linux_xdg_config_home(self) -> None:
        """Linux config paths should honor absolute XDG_CONFIG_HOME dynamically."""
        home = pathlib.Path.home()
        vscode_user, vscode_argv = catalog.VSCODE.locations
        (go_mode,) = catalog.GO.locations
        (jj_cfg,) = catalog.JJ.locations
        (ruff_cfg,) = catalog.RUFF.locations
        (uv_cfg,) = catalog.UV.locations

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(
                vscode_user.resolve_destination(model.Platform.LINUX),
                home / ".config/Code/User",
            )
            self.assertEqual(
                go_mode.resolve_destination(model.Platform.LINUX),
                home / ".config/go/telemetry/mode",
            )
            self.assertEqual(
                jj_cfg.resolve_destination(model.Platform.LINUX),
                home / ".config/jj/config.toml",
            )
            self.assertEqual(
                ruff_cfg.resolve_destination(model.Platform.LINUX),
                home / ".config/ruff/ruff.toml",
            )
            self.assertEqual(
                uv_cfg.resolve_destination(model.Platform.LINUX),
                home / ".config/uv/uv.toml",
            )

        custom_xdg = home / ".custom-xdg"
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(custom_xdg)}):
            self.assertEqual(
                vscode_user.resolve_destination(model.Platform.LINUX),
                custom_xdg / "Code/User",
            )
            self.assertEqual(
                go_mode.resolve_destination(model.Platform.LINUX),
                custom_xdg / "go/telemetry/mode",
            )
            self.assertEqual(
                jj_cfg.resolve_destination(model.Platform.LINUX),
                custom_xdg / "jj/config.toml",
            )
            self.assertEqual(
                ruff_cfg.resolve_destination(model.Platform.LINUX),
                custom_xdg / "ruff/ruff.toml",
            )
            self.assertEqual(
                uv_cfg.resolve_destination(model.Platform.LINUX),
                custom_xdg / "uv/uv.toml",
            )
            self.assertEqual(
                vscode_argv.resolve_destination(model.Platform.LINUX),
                home / ".vscode/argv.json",
            )

        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative/path"}):
            self.assertEqual(
                vscode_user.resolve_destination(model.Platform.LINUX),
                home / ".config/Code/User",
            )

        literal_dollar_xdg = str(home / "$LITERAL_VAR")
        with mock.patch.dict(
            os.environ,
            {"XDG_CONFIG_HOME": literal_dollar_xdg, "LITERAL_VAR": "expanded"},
        ):
            self.assertEqual(
                ruff_cfg.resolve_destination(model.Platform.LINUX),
                pathlib.Path(literal_dollar_xdg) / "ruff/ruff.toml",
            )

    def test_windows_path_templates_and_platform_guards(self) -> None:
        """Windows templates should avoid $HOME and disable Unix-only categories."""
        self.assertTrue(catalog.BREW.is_disabled(model.Platform.LINUX))
        self.assertTrue(catalog.BREW.is_disabled(model.Platform.WINDOWS))
        self.assertTrue(catalog.ZSH.is_disabled(model.Platform.WINDOWS))
        self.assertFalse(catalog.JJ.is_disabled(model.Platform.WINDOWS))
        self.assertFalse(catalog.REDHAT.is_disabled(model.Platform.WINDOWS))
        self.assertFalse(catalog.UV.is_disabled(model.Platform.WINDOWS))
        self.assertFalse(catalog.VIM.is_disabled(model.Platform.WINDOWS))

        vscode_user, vscode_argv = catalog.VSCODE.locations
        self.assertEqual(
            vscode_user.path_for(model.Platform.WINDOWS),
            "%APPDATA%/Code/User",
        )
        self.assertEqual(
            vscode_argv.path_for(model.Platform.WINDOWS),
            "~/.vscode/argv.json",
        )
        (go_mode,) = catalog.GO.locations
        self.assertEqual(
            go_mode.path_for(model.Platform.WINDOWS),
            "%APPDATA%/go/telemetry/mode",
        )
        (jj_cfg,) = catalog.JJ.locations
        self.assertEqual(
            jj_cfg.path_for(model.Platform.WINDOWS),
            "%APPDATA%/jj/config.toml",
        )
        (ruff_cfg,) = catalog.RUFF.locations
        self.assertEqual(
            ruff_cfg.path_for(model.Platform.WINDOWS),
            "%APPDATA%/ruff/ruff.toml",
        )
        (uv_cfg,) = catalog.UV.locations
        self.assertEqual(
            uv_cfg.path_for(model.Platform.WINDOWS),
            "%APPDATA%/uv/uv.toml",
        )

        for category in catalog.CATALOG.categories:
            for location in category.locations:
                win_path = location.path_for(model.Platform.WINDOWS)
                if win_path is not None:
                    self.assertNotIn("$HOME", win_path)


if __name__ == "__main__":
    unittest.main()
