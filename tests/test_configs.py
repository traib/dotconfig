# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: PT009

"""Unit tests for repository privacy, security, and shell config invariants."""

from __future__ import annotations

import json
import re
import sys
import unittest

import catalog

if sys.version_info >= (3, 11):
    import tomllib
else:
    tomllib = None


class TestConfigInvariants(unittest.TestCase):
    """Tests for privacy, security, and Brewfile/VS Code symmetry."""

    def test_vscode_settings_privacy_and_brewfile_symmetry(self) -> None:
        """VS Code settings must stay strict and match Brewfile extensions."""
        settings_path = catalog.REPOSITORY / "vscode/User/settings.json"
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
            "ruff.importStrategy": "useBundled",
        }
        for key, expected in expected_settings.items():
            with self.subTest(key=key):
                if isinstance(expected, bool):
                    self.assertIs(data[key], expected)
                else:
                    self.assertEqual(data[key], expected)

        self.assertIs(data["files.watcherExclude"]["**/.jj/**"], expr2=True)
        self.assertIs(data["search.exclude"]["**/.jj"], expr2=True)

        brewfile_text = (catalog.REPOSITORY / "brew/Brewfile").read_text(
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
            (catalog.REPOSITORY / "vscode/argv.json").read_text(encoding="utf-8"),
        )
        self.assertIs(argv["enable-crash-reporter"], expr2=False)

        go_mode = (catalog.REPOSITORY / "go/telemetry/mode").read_text(
            encoding="utf-8",
        )
        self.assertEqual(go_mode.strip(), "off")

        quarkus = json.loads(
            (catalog.REPOSITORY / "redhat/io.quarkus.analytics.localconfig").read_text(
                encoding="utf-8",
            ),
        )
        self.assertIs(quarkus["disabled"], expr2=True)

    def test_shell_and_git_regression_invariants(self) -> None:
        """Shell and Git configs should preserve key bug-fix invariants."""
        zshrc_pre = (catalog.REPOSITORY / "zsh/zshrc.pre").read_text(
            encoding="utf-8",
        )
        self.assertIn("GRMLPROMPT=1", zshrc_pre)
        self.assertIn("NOPATHHELPER=1", zshrc_pre)

        zshrc_local = (catalog.REPOSITORY / "zsh/zshrc.local").read_text(
            encoding="utf-8",
        )
        self.assertNotIn("zle-line-init", zshrc_local)
        self.assertNotIn("zle-keymap-select", zshrc_local)
        self.assertIn("up-line-or-beginning-search", zshrc_local)
        self.assertIn("down-line-or-beginning-search", zshrc_local)

        inputrc = (catalog.REPOSITORY / "sh/inputrc").read_text(encoding="utf-8")
        self.assertNotIn("show-mode-in-prompt", inputrc)
        self.assertIn(r'"\e[A": history-search-backward', inputrc)
        self.assertIn(r'"\eOA": history-search-backward', inputrc)

        bashrc = (catalog.REPOSITORY / "bash/bashrc").read_text(encoding="utf-8")
        self.assertIn("\nHISTSIZE=\n", bashrc)
        self.assertIn("\nHISTFILESIZE=\n", bashrc)

        git_config = (catalog.REPOSITORY / "git/config").read_text(encoding="utf-8")
        self.assertNotIn('= "!', git_config)
        for alias in (
            "b = branch",
            "ci = commit",
            "desc = commit --amend --only",
            "df = diff",
            "lg = log --graph --stat",
            "lgf = log --graph --stat --pretty=fuller",
            "lgr = log --pretty=reference",
            "rb = rebase",
            "rs = restore --patch",
            "sq = commit --amend",
            "st = status",
        ):
            with self.subTest(git_alias=alias):
                self.assertIn(alias, git_config)

    def test_jj_config_hardening_and_git_symmetry(self) -> None:
        """Jujutsu config must preserve privacy guardrails and Git alias symmetry."""
        jj_text = (catalog.REPOSITORY / "jj/config.toml").read_text(encoding="utf-8")
        self.assertNotIn("#:schema http", jj_text)
        self.assertNotIn('"util"', jj_text)
        self.assertIn('auto-track = "none()"', jj_text)
        self.assertIn('confirm-before-push = "always"', jj_text)
        self.assertIn('hostname = "localhost"', jj_text)
        self.assertIn('username = "traib"', jj_text)
        self.assertIn('eol-conversion = "input"', jj_text)

        if tomllib is None:
            return

        jj_data = tomllib.loads(jj_text)
        self.assertEqual(
            jj_data["user"],
            {"name": "traib", "email": "traib@users.noreply.github.com"},
        )
        self.assertEqual(
            jj_data["operation"],
            {"hostname": "localhost", "username": "traib"},
        )
        self.assertIs(jj_data["git"]["colocate"], expr2=True)
        self.assertEqual(jj_data["git"]["confirm-before-push"], "always")
        self.assertIs(jj_data["git"]["write-change-id-header"], expr2=True)
        self.assertIn("wip:*", jj_data["git"]["private-commits"])
        self.assertIn("private:*", jj_data["git"]["private-commits"])
        self.assertEqual(jj_data["signing"]["backend"], "none")
        self.assertEqual(jj_data["snapshot"]["auto-track"], "none()")
        self.assertEqual(jj_data["snapshot"]["max-new-file-size"], "1MiB")
        self.assertIs(jj_data["split"]["legacy-bookmark-behavior"], expr2=False)
        self.assertEqual(jj_data["working-copy"]["eol-conversion"], "input")
        self.assertEqual(jj_data["ui"]["conflict-marker-style"], "git")
        self.assertEqual(jj_data["ui"]["diff-formatter"], ":color-words")
        self.assertEqual(
            jj_data["ui"]["bookmark-list-sort-keys"],
            ["committer-date-"],
        )
        self.assertIs(jj_data["ui"]["show-cryptographic-signatures"], expr2=False)
        self.assertNotIn("editor", jj_data["ui"])
        self.assertEqual(
            jj_data["templates"]["draft_commit_description"],
            "builtin_draft_commit_description_with_diff",
        )
        self.assertIn(
            "%Y-%m-%d %H:%M:%S %z",
            jj_data["template-aliases"]["format_timestamp(timestamp)"],
        )
        self.assertEqual(
            jj_data["revsets"]["bookmark-advance-to"],
            "closest_pushable(@)",
        )
        self.assertIn("~mine()", jj_data["revset-aliases"]["immutable_heads()"])

        expected_aliases = {
            "clone",
            "df",
            "fetch",
            "init",
            "lg",
            "lgf",
            "lgr",
            "push",
            "rb",
            "rs",
            "sq",
            "track",
            "tug",
            "untrack",
        }
        self.assertEqual(set(jj_data["aliases"].keys()), expected_aliases)
        for name, spec in jj_data["aliases"].items():
            with self.subTest(jj_alias=name):
                self.assertTrue(spec["doc"])
                self.assertTrue(spec["definition"])
                self.assertNotEqual(spec["definition"][:2], ["util", "exec"])

    def test_uv_and_ruff_config_hardening(self) -> None:
        """Global uv and ruff configs must preserve supply-chain and safety guards."""
        uv_text = (catalog.REPOSITORY / "uv/uv.toml").read_text(encoding="utf-8")
        self.assertIn("allow-insecure-host = []", uv_text)
        self.assertIn('exclude-newer = "7 days"', uv_text)
        self.assertIn('index-strategy = "first-index"', uv_text)
        self.assertIn('keyring-provider = "disabled"', uv_text)
        self.assertIn("no-build = true", uv_text)
        self.assertIn('python-downloads = "never"', uv_text)
        self.assertIn('python-preference = "only-system"', uv_text)
        self.assertIn("system-certs = false", uv_text)
        self.assertIn('url = "https://pypi.org/simple"', uv_text)

        ruff_text = (catalog.REPOSITORY / "ruff/ruff.toml").read_text(encoding="utf-8")
        self.assertIn("unsafe-fixes = false", ruff_text)

        if tomllib is None:
            return

        uv_data = tomllib.loads(uv_text)
        self.assertEqual(uv_data["allow-insecure-host"], [])
        self.assertEqual(uv_data["exclude-newer"], "7 days")
        self.assertEqual(uv_data["index-strategy"], "first-index")
        self.assertEqual(uv_data["keyring-provider"], "disabled")
        self.assertIs(uv_data["no-build"], expr2=True)
        self.assertEqual(uv_data["python-downloads"], "never")
        self.assertEqual(uv_data["python-preference"], "only-system")
        self.assertIs(uv_data["system-certs"], expr2=False)
        self.assertEqual(
            uv_data["index"],
            [{"default": True, "url": "https://pypi.org/simple"}],
        )

        ruff_data = tomllib.loads(ruff_text)
        self.assertIs(ruff_data["unsafe-fixes"], expr2=False)
        self.assertEqual(ruff_data["lint"]["select"], ["ALL"])
        self.assertEqual(ruff_data["lint"]["pydocstyle"]["convention"], "google")


if __name__ == "__main__":
    unittest.main()
