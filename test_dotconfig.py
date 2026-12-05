# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: PT009, PT027

"""Unit tests for dotconfig paths, installer logic, and privacy invariants."""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import re
import tempfile
import unittest
from unittest import mock

import repository
import settings


class TestRepositoryPaths(unittest.TestCase):
    """Tests for cross-platform path resolution and category definitions."""

    def test_all_repository_sources_exist(self) -> None:
        """Every declared repository location should exist on disk."""
        for category in repository.Category:
            for location in category.locations:
                src = location.inside_repository()
                self.assertTrue(
                    src.exists(),
                    f"Missing repository path for {category.name}: {src}",
                )

    def test_darwin_paths(self) -> None:
        """Darwin paths should target Application Support and home dotfiles."""
        home = pathlib.Path.home()
        vscode_user, vscode_argv = repository.Category.VSCODE.locations
        self.assertEqual(
            vscode_user.outside_repository(repository.Platform.DARWIN),
            home / "Library/Application Support/Code/User",
        )
        self.assertEqual(
            vscode_argv.outside_repository(repository.Platform.DARWIN),
            home / ".vscode/argv.json",
        )
        (go_mode,) = repository.Category.GO.locations
        self.assertEqual(
            go_mode.outside_repository(repository.Platform.DARWIN),
            home / "Library/Application Support/go/telemetry/mode",
        )
        (ruff_cfg,) = repository.Category.RUFF.locations
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(
                ruff_cfg.outside_repository(repository.Platform.DARWIN),
                home / ".config/ruff/ruff.toml",
            )
        custom_xdg = home / ".custom-xdg"
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(custom_xdg)}):
            self.assertEqual(
                ruff_cfg.outside_repository(repository.Platform.DARWIN),
                custom_xdg / "ruff/ruff.toml",
            )

    def test_linux_xdg_config_home(self) -> None:
        """Linux config paths should honor absolute XDG_CONFIG_HOME dynamically."""
        home = pathlib.Path.home()
        vscode_user, vscode_argv = repository.Category.VSCODE.locations
        (go_mode,) = repository.Category.GO.locations
        (ruff_cfg,) = repository.Category.RUFF.locations

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(
                vscode_user.outside_repository(repository.Platform.LINUX),
                home / ".config/Code/User",
            )
            self.assertEqual(
                go_mode.outside_repository(repository.Platform.LINUX),
                home / ".config/go/telemetry/mode",
            )
            self.assertEqual(
                ruff_cfg.outside_repository(repository.Platform.LINUX),
                home / ".config/ruff/ruff.toml",
            )

        custom_xdg = home / ".custom-xdg"
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(custom_xdg)}):
            self.assertEqual(
                vscode_user.outside_repository(repository.Platform.LINUX),
                custom_xdg / "Code/User",
            )
            self.assertEqual(
                go_mode.outside_repository(repository.Platform.LINUX),
                custom_xdg / "go/telemetry/mode",
            )
            self.assertEqual(
                ruff_cfg.outside_repository(repository.Platform.LINUX),
                custom_xdg / "ruff/ruff.toml",
            )
            self.assertEqual(
                vscode_argv.outside_repository(repository.Platform.LINUX),
                home / ".vscode/argv.json",
            )

        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative/path"}):
            self.assertEqual(
                vscode_user.outside_repository(repository.Platform.LINUX),
                home / ".config/Code/User",
            )

    def test_windows_path_templates_and_platform_guards(self) -> None:
        """Windows templates should avoid $HOME and disable Unix-only categories."""
        self.assertTrue(repository.Category.BREW.is_disabled(repository.Platform.LINUX))
        self.assertTrue(
            repository.Category.BREW.is_disabled(repository.Platform.WINDOWS),
        )
        self.assertTrue(
            repository.Category.ZSH.is_disabled(repository.Platform.WINDOWS),
        )
        self.assertFalse(
            repository.Category.REDHAT.is_disabled(repository.Platform.WINDOWS),
        )
        self.assertFalse(
            repository.Category.VIM.is_disabled(repository.Platform.WINDOWS),
        )

        vscode_user, vscode_argv = repository.Category.VSCODE.locations
        self.assertEqual(
            vscode_user.path_for(repository.Platform.WINDOWS),
            "%APPDATA%/Code/User/",
        )
        self.assertEqual(
            vscode_argv.path_for(repository.Platform.WINDOWS),
            "~/.vscode/argv.json",
        )
        (go_mode,) = repository.Category.GO.locations
        self.assertEqual(
            go_mode.path_for(repository.Platform.WINDOWS),
            "%APPDATA%/go/telemetry/mode",
        )
        (ruff_cfg,) = repository.Category.RUFF.locations
        self.assertEqual(
            ruff_cfg.path_for(repository.Platform.WINDOWS),
            "%APPDATA%/ruff/ruff.toml",
        )

        for category in repository.Category:
            for location in category.locations:
                win_path = location.path_for(repository.Platform.WINDOWS)
                if win_path is not None:
                    self.assertNotIn("$HOME", win_path)

    def test_unknown_platform_returns_none(self) -> None:
        """Unsupported platforms should resolve cleanly without AttributeError."""
        with mock.patch("platform.system", return_value="FreeBSD"):
            self.assertIsNone(repository.Platform.current())
            self.assertTrue(repository.Category.GIT.is_disabled())

    def test_curl_commands_enforce_https_and_fail(self) -> None:
        """Download hooks must fail on HTTP errors and enforce HTTPS TLS 1.2+."""
        for category in (repository.Category.VIM, repository.Category.ZSH):
            for command in category.before_install:
                self.assertEqual(command.args[0], "curl")
                self.assertIn("--fail", command.args)
                self.assertIn("--location", command.args)
                self.assertIn("--proto", command.args)
                self.assertIn("=https", command.args)
                self.assertIn("--tlsv1.2", command.args)

    def test_validation_errors(self) -> None:
        """Empty repo paths and commands should raise dedicated error types."""
        with self.assertRaises(repository.EmptyRepoPathError):
            repository.Location(repo="")
        with self.assertRaises(repository.EmptyCommandError):
            repository.Command(args=())


class TestSettingsLogic(unittest.TestCase):
    """Tests for sorting, directory walking, file reading, and CLI parsing."""

    def test_topological_sort_places_prerequisites_first(self) -> None:
        """SH must precede dependent shell categories BASH and ZSH."""
        order = settings.topological_sort(
            [repository.Category.BASH, repository.Category.ZSH],
        )
        self.assertLess(
            order.index(repository.Category.SH),
            order.index(repository.Category.BASH),
        )
        self.assertLess(
            order.index(repository.Category.SH),
            order.index(repository.Category.ZSH),
        )

    def test_iter_location_paths_ignores_ds_store(self) -> None:
        """Directory walks should skip .DS_Store and yield sorted paths."""
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src"
            dst = pathlib.Path(tmp) / "dst"
            src.mkdir()
            (src / ".DS_Store").write_bytes(b"\x00\x01\x02")
            (src / "b.json").write_text("{}\n", encoding="utf-8")
            (src / "a.json").write_text("{}\n", encoding="utf-8")

            pairs = list(settings.iter_location_paths(src, dst))
            self.assertEqual(
                pairs,
                [
                    (src / "a.json", dst / "a.json"),
                    (src / "b.json", dst / "b.json"),
                ],
            )

    def test_open_or_empty_handles_missing_and_non_utf8(self) -> None:
        """Diff reading should handle missing targets and invalid UTF-8 bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            missing = pathlib.Path(tmp) / "missing.txt"
            with settings.open_or_empty(missing) as handle:
                self.assertEqual(handle.read(), "")

            binary = pathlib.Path(tmp) / "bad.bin"
            binary.write_bytes(b"ok\xff\xfe\n")
            with settings.open_or_empty(binary) as handle:
                self.assertIn("ok", handle.read())

    def test_parse_args(self) -> None:
        """CLI parser should return typed option objects and reject bad names."""
        install_all = settings.parse_args(["install", "--dry-run"])
        self.assertEqual(
            install_all,
            settings.InstallOptions(categories=(), dry_run=True, copy=False),
        )

        install_subset = settings.parse_args(["install", "--cp", "vscode", "go"])
        self.assertEqual(
            install_subset,
            settings.InstallOptions(
                categories=(repository.Category.VSCODE, repository.Category.GO),
                dry_run=False,
                copy=True,
            ),
        )

        diff_opts = settings.parse_args(["diff"])
        self.assertEqual(diff_opts, settings.DiffOptions(categories=()))

        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                settings.parse_args(["install", ""])
            with self.assertRaises(SystemExit):
                settings.parse_args(["diff", "nonexistent"])


class TestConfigInvariants(unittest.TestCase):
    """Tests for privacy, security, and Brewfile/VS Code symmetry."""

    def test_vscode_settings_privacy_and_brewfile_symmetry(self) -> None:
        """VS Code settings must stay strict and match Brewfile extensions."""
        settings_path = repository.REPOSITORY / "vscode/User/settings.json"
        data = json.loads(settings_path.read_text(encoding="utf-8"))

        expected_settings: dict[str, object] = {
            "telemetry.telemetryLevel": "off",
            "telemetry.feedback.enabled": False,
            "telemetry.editStats.enabled": False,
            "chat.disableAIFeatures": True,
            "chat.agent.enabled": False,
            "chat.mcp.access": "none",
            "chat.plugins.enabled": False,
            "chat.useHooks": False,
            "chat.agent.sandbox.network.allowNetwork": False,
            "security.workspace.trust.enabled": True,
            "extensions.verifySignature": True,
            "git.openRepositoryInParentFolders": "never",
            "github.gitAuthentication": False,
            "python.analysis.typeCheckingMode": "strict",
            "python.languageServer": "Pylance",
            "ruff.configurationPreference": "filesystemFirst",
        }
        for key, expected in expected_settings.items():
            with self.subTest(key=key):
                if isinstance(expected, bool):
                    self.assertIs(data[key], expected)
                else:
                    self.assertEqual(data[key], expected)

        brewfile_text = (repository.REPOSITORY / "brew/Brewfile").read_text(
            encoding="utf-8",
        )
        brewfile_extensions = set(
            re.findall(r'^vscode\s+"([^"]+)"', brewfile_text, flags=re.MULTILINE),
        )
        allowed_extensions = set(data["extensions.allowed"].keys())
        self.assertEqual(allowed_extensions, brewfile_extensions)
        self.assertTrue(
            all(val == "stable" for val in data["extensions.allowed"].values()),
        )

    def test_argv_go_and_quarkus_telemetry_configs(self) -> None:
        """Crashpad, Go, and Quarkus opt-out files should remain valid and off."""
        argv = json.loads(
            (repository.REPOSITORY / "vscode/argv.json").read_text(encoding="utf-8"),
        )
        self.assertIs(argv["enable-crash-reporter"], expr2=False)

        go_mode = (repository.REPOSITORY / "go/telemetry/mode").read_text(
            encoding="utf-8",
        )
        self.assertEqual(go_mode.strip(), "off")

        quarkus = json.loads(
            (
                repository.REPOSITORY / "redhat/io.quarkus.analytics.localconfig"
            ).read_text(encoding="utf-8"),
        )
        self.assertIs(quarkus["disabled"], expr2=True)


if __name__ == "__main__":
    unittest.main()
