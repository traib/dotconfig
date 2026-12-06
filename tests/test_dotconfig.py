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
import stat
import tempfile
import unittest
from unittest import mock

import repository
import settings


class _FakeTTY(io.StringIO):
    """In-memory text stream reporting itself as an interactive TTY."""

    def isatty(self) -> bool:
        """Report that this fake stream is attached to a TTY."""
        return True


def _plain_console() -> tuple[settings.Console, io.StringIO]:
    stdout = io.StringIO()
    console = settings.Console(
        stdout=stdout,
        style=settings.Style(enabled=False),
    )
    return (console, stdout)


class TestRepositoryPaths(unittest.TestCase):
    """Tests for cross-platform path resolution and category definitions."""

    def test_all_repository_sources_exist(self) -> None:
        """Every tracked repository location should exist on disk."""
        for category in repository.Category:
            self.assertIn(category, repository.CATEGORY_DESCRIPTIONS)
            generated = category.generated_paths
            location_paths = {
                location.inside_repository() for location in category.locations
            }
            self.assertTrue(
                generated.issubset(location_paths),
                f"Generated paths not in locations for {category.name}: {generated}",
            )
            for location in category.locations:
                src = location.inside_repository()
                if src in generated:
                    continue
                self.assertTrue(
                    src.exists(),
                    f"Missing repository path for {category.name}: {src}",
                )

    def test_location_factories_and_exhaustive_platforms(self) -> None:
        """Location factories and path_for should handle every Platform."""
        every = repository.Location.all_platforms("git/config", "~/.gitconfig")
        for target_platform in repository.Platform:
            self.assertEqual(every.path_for(target_platform), "~/.gitconfig")

        unix_only = repository.Location.unix("zsh/zshrc", "~/.zshrc")
        self.assertEqual(
            unix_only.path_for(repository.Platform.LINUX),
            "~/.zshrc",
        )
        self.assertEqual(
            unix_only.path_for(repository.Platform.DARWIN),
            "~/.zshrc",
        )
        self.assertIsNone(unix_only.path_for(repository.Platform.WINDOWS))

    def test_category_cli_name_symmetry(self) -> None:
        """Category.cli_name and from_cli_name should round-trip cleanly."""
        self.assertEqual(
            len(repository.Category.cli_names()),
            len(repository.Category),
        )
        for category in repository.Category:
            self.assertEqual(
                repository.Category.from_cli_name(category.cli_name),
                category,
            )
            self.assertEqual(
                repository.Category.from_cli_name(category.name),
                category,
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

        literal_dollar_xdg = str(home / "$LITERAL_VAR")
        with mock.patch.dict(
            os.environ,
            {"XDG_CONFIG_HOME": literal_dollar_xdg, "LITERAL_VAR": "expanded"},
        ):
            self.assertEqual(
                ruff_cfg.outside_repository(repository.Platform.LINUX),
                pathlib.Path(literal_dollar_xdg) / "ruff/ruff.toml",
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
        """Download hooks must fail on HTTP errors and enforce HTTPS redirects."""
        for category in (repository.Category.VIM, repository.Category.ZSH):
            for command in category.before_install:
                args = command.args
                adjacent_pairs = list(zip(args, args[1:]))
                self.assertEqual(args[0], "curl")
                self.assertIn("--fail", args)
                self.assertIn("--location", args)
                self.assertIn("--tlsv1.2", args)
                self.assertIn(("--proto", "=https"), adjacent_pairs)
                self.assertIn(("--proto-redir", "=https"), adjacent_pairs)

    def test_validation_errors(self) -> None:
        """Empty repo paths and commands should raise dedicated error types."""
        with self.assertRaises(repository.EmptyRepoPathError):
            repository.Location(repo="")
        with self.assertRaises(repository.EmptyCommandError):
            repository.Command(args=())


class TestSettingsLogic(unittest.TestCase):
    """Tests for sorting, filesystem ops, diffing, formatting, and CLI parsing."""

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

            mappings = list(settings.iter_location_paths(src, dst))
            self.assertEqual(
                mappings,
                [
                    settings.FileMapping(src / "a.json", dst / "a.json"),
                    settings.FileMapping(src / "b.json", dst / "b.json"),
                    settings.FileMapping(
                        src / "a_dir" / "a.txt",
                        dst / "a_dir" / "a.txt",
                    ),
                    settings.FileMapping(
                        src / "z_dir" / "z.txt",
                        dst / "z_dir" / "z.txt",
                    ),
                ],
            )

            missing = src / "does-not-exist"
            with self.assertRaises(FileNotFoundError):
                list(settings.iter_location_paths(missing, dst / "missing"))
            self.assertEqual(
                list(
                    settings.iter_location_paths(
                        missing,
                        dst / "missing",
                        allow_missing=True,
                    ),
                ),
                [settings.FileMapping(missing, dst / "missing")],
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

    def test_mkparents_creates_nested_dirs_with_0700(self) -> None:
        """Missing parent directories should be created with 0o700 mode."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / "alpha" / "beta" / "config.toml"
            settings.mkparents(target)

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
            mapping = settings.FileMapping(src=src, dst=dst)

            # Fresh symlink
            settings.InstallMode.SYMLINK.apply(mapping)
            self.assertTrue(dst.is_symlink())
            self.assertEqual(dst.resolve(), src.resolve())
            self.assertEqual(list(dst_dir.glob(".dotconfig-*")), [])

            # Replace symlink with copy (must not modify src)
            settings.InstallMode.COPY.apply(mapping)
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Replace existing regular file with symlink
            dst.write_text("stale\n", encoding="utf-8")
            settings.InstallMode.SYMLINK.apply(mapping)
            self.assertTrue(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Replace broken symlink with copy
            dst.unlink()
            dst.symlink_to(root / "does-not-exist")
            settings.InstallMode.COPY.apply(mapping)
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Copy follows a symlinked source rather than copying a symlink
            src_link = src_dir / "link.cfg"
            src_link.symlink_to(src)
            settings.InstallMode.COPY.apply(settings.FileMapping(src=src_link, dst=dst))
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_text(encoding="utf-8"), "managed\n")

            # Failed replace cleans up temporary staging directory in dst.parent
            blocking_dir = dst_dir / "as-dir"
            blocking_dir.mkdir()
            with self.assertRaises(IsADirectoryError):
                settings.InstallMode.COPY.apply(
                    settings.FileMapping(src=src, dst=blocking_dir),
                )
            self.assertEqual(list(dst_dir.glob(".dotconfig-*")), [])

    def test_run_commands_invokes_subprocess_run(self) -> None:
        """Hook commands should run via subprocess.run unless dry_run is True."""
        cmd = repository.Command.of("echo", "hello")
        console, stdout = _plain_console()

        with mock.patch("subprocess.run") as mock_run:
            count = settings.run_commands((cmd,), dry_run=True, console=console)
            self.assertEqual(count, 1)
            mock_run.assert_not_called()

            count = settings.run_commands((cmd,), dry_run=False, console=console)
            self.assertEqual(count, 1)
            mock_run.assert_called_once_with(cmd.on_current_platform(), check=True)
        self.assertIn("run ", stdout.getvalue())

    def test_compute_file_diff_and_diff_rendering(self) -> None:
        """Diff computation and CLI rendering should handle clean, changed, and skip."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "src.txt"
            dst = root / "dst.txt"
            src.write_text("line1\n", encoding="utf-8")
            dst.write_text("line1\n", encoding="utf-8")

            mapping = settings.FileMapping(src=src, dst=dst)
            self.assertIsNone(settings.compute_file_diff(mapping))

            dst.write_text("line2\n", encoding="utf-8")
            file_diff = settings.compute_file_diff(mapping)
            if file_diff is None:
                self.fail("Expected a unified diff for modified destination")
            self.assertTrue(any("-line1" in line for line in file_diff.lines))
            self.assertTrue(any("+line2" in line for line in file_diff.lines))

            clean_console, clean_out = _plain_console()
            with mock.patch.object(
                settings,
                "compute_category_diffs",
                return_value=settings.CategoryDiffs(),
            ):
                settings.diff(
                    settings.DiffOptions(categories=(repository.Category.GIT,)),
                    console=clean_console,
                )
            self.assertIn("No differences found.", clean_out.getvalue())

            skipped_mapping = settings.FileMapping(
                src=repository.REPOSITORY / "vim/vimrc",
                dst=pathlib.Path.home() / ".vimrc",
            )
            changed_console, changed_out = _plain_console()
            with mock.patch.object(
                settings,
                "compute_category_diffs",
                return_value=settings.CategoryDiffs(
                    diffs=(file_diff,),
                    skipped=(skipped_mapping,),
                ),
            ):
                settings.diff(
                    settings.DiffOptions(categories=(repository.Category.VIM,)),
                    console=changed_console,
                )
            rendered = changed_out.getvalue()
            self.assertIn("==> vim", rendered)
            self.assertIn("skip  vim/vimrc (not fetched yet)", rendered)
            self.assertIn("diff  ", rendered)
            self.assertIn("-line1", rendered)
            self.assertIn("+line2", rendered)
            self.assertIn(
                "Found differences in 1 file across 1 category "
                "(1 unfetched file skipped).",
                rendered,
            )

    def test_fresh_clone_generated_paths_handling(self) -> None:
        """Unfetched generated files should preview in dry-run and skip in diff."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fake_repo = root / "repo"
            fake_home = root / "home"
            (fake_repo / "vim").mkdir(parents=True)
            fake_home.mkdir()
            (fake_repo / "vim/ideavimrc").write_text("set hlsearch\n", encoding="utf-8")
            fake_cmd = repository.curl_https(
                "https://example.com/defaults.vim",
                fake_repo / "vim/vimrc",
            )
            fake_desc = repository.CategoryDescription(
                before_install=(fake_cmd,),
                locations=repository.Category.VIM.locations,
            )

            with contextlib.ExitStack() as stack:
                stack.enter_context(
                    mock.patch.dict(os.environ, {"HOME": str(fake_home)}),
                )
                stack.enter_context(
                    mock.patch.object(repository, "REPOSITORY", fake_repo),
                )
                stack.enter_context(
                    mock.patch.object(
                        repository.Category,
                        "description",
                        new_callable=mock.PropertyMock,
                        return_value=fake_desc,
                    ),
                )
                dry_mappings = list(
                    settings.iter_category_paths(
                        repository.Category.VIM,
                        allow_missing_generated=True,
                    ),
                )
                self.assertEqual(
                    [mapping.src for mapping in dry_mappings],
                    [fake_repo / "vim/vimrc", fake_repo / "vim/ideavimrc"],
                )

                with self.assertRaises(FileNotFoundError):
                    list(
                        settings.iter_category_paths(
                            repository.Category.VIM,
                            allow_missing_generated=False,
                        ),
                    )

                diffs = settings.compute_category_diffs(repository.Category.VIM)
                self.assertEqual(
                    [mapping.src for mapping in diffs.skipped],
                    [fake_repo / "vim/vimrc"],
                )

    def test_parse_args(self) -> None:
        """CLI parser should return typed option objects and reject bad names."""
        install_all = settings.parse_args(["install", "--dry-run"])
        self.assertEqual(
            install_all,
            settings.InstallOptions(
                categories=(),
                dry_run=True,
                mode=settings.InstallMode.SYMLINK,
            ),
        )

        install_subset = settings.parse_args(["install", "--cp", "vscode", "go"])
        self.assertEqual(
            install_subset,
            settings.InstallOptions(
                categories=(repository.Category.VSCODE, repository.Category.GO),
                dry_run=False,
                mode=settings.InstallMode.COPY,
            ),
        )

        diff_opts = settings.parse_args(["diff"])
        self.assertEqual(diff_opts, settings.DiffOptions(categories=()))

        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                settings.parse_args(["install", ""])
            with self.assertRaises(SystemExit):
                settings.parse_args(["diff", "nonexistent"])

    def test_output_formatting_and_tty_style(self) -> None:
        """Formatting helpers should shorten paths and honor TTY + NO_COLOR."""
        repo_file = repository.REPOSITORY / "git" / "config"
        self.assertEqual(settings.format_repo_path(repo_file), "git/config")

        home_file = pathlib.Path.home() / ".gitconfig"
        self.assertEqual(settings.format_dst_path(home_file), "~/.gitconfig")

        self.assertEqual(settings.pluralize(1, "file"), "1 file")
        self.assertEqual(settings.pluralize(2, "file"), "2 files")
        self.assertEqual(settings.pluralize(1, "category", "categories"), "1 category")
        self.assertEqual(
            settings.pluralize(2, "category", "categories"),
            "2 categories",
        )

        plain = settings.Style(enabled=False)
        colored = settings.Style(enabled=True)
        self.assertEqual(settings.format_diff_line("+added\n", plain), "+added")
        self.assertEqual(
            settings.format_diff_line("+added\n", colored),
            "\x1b[32m+added\x1b[0m",
        )
        self.assertEqual(
            settings.format_diff_line("-removed\n", colored),
            "\x1b[31m-removed\x1b[0m",
        )

        fake_tty = _FakeTTY()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NO_COLOR", None)
            self.assertTrue(settings.Style.for_stream(fake_tty).enabled)
            self.assertFalse(settings.Style.for_stream(io.StringIO()).enabled)

        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(settings.Style.for_stream(fake_tty).enabled)

        console, stdout = _plain_console()
        settings.install(
            settings.InstallOptions(
                categories=(repository.Category.GIT,),
                dry_run=True,
                mode=settings.InstallMode.SYMLINK,
            ),
            console=console,
        )
        rendered = stdout.getvalue()
        self.assertIn("dotconfig install [dry-run]", rendered)
        self.assertIn("==> git", rendered)
        self.assertIn("link  git/config -> ~/.gitconfig", rendered)
        self.assertIn("Done (dry-run): 1 category, 1 file, 0 commands", rendered)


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

    def test_shell_and_git_regression_invariants(self) -> None:
        """Shell and Git configs should preserve key bug-fix invariants."""
        zshrc_pre = (repository.REPOSITORY / "zsh/zshrc.pre").read_text(
            encoding="utf-8",
        )
        self.assertIn("GRMLPROMPT=1", zshrc_pre)
        self.assertIn("NOPATHHELPER=1", zshrc_pre)

        zshrc_local = (repository.REPOSITORY / "zsh/zshrc.local").read_text(
            encoding="utf-8",
        )
        self.assertNotIn("zle-line-init", zshrc_local)
        self.assertNotIn("zle-keymap-select", zshrc_local)
        self.assertIn("up-line-or-beginning-search", zshrc_local)
        self.assertIn("down-line-or-beginning-search", zshrc_local)

        inputrc = (repository.REPOSITORY / "sh/inputrc").read_text(encoding="utf-8")
        self.assertNotIn("show-mode-in-prompt", inputrc)
        self.assertIn(r'"\e[A": history-search-backward', inputrc)
        self.assertIn(r'"\eOA": history-search-backward', inputrc)

        bashrc = (repository.REPOSITORY / "bash/bashrc").read_text(encoding="utf-8")
        self.assertIn("\nHISTSIZE=\n", bashrc)
        self.assertIn("\nHISTFILESIZE=\n", bashrc)

        git_config = (repository.REPOSITORY / "git/config").read_text(encoding="utf-8")
        self.assertIn("GIT_PREFIX", git_config)


if __name__ == "__main__":
    unittest.main()
