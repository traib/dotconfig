# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: PT009

"""Unit tests for repository privacy, security, and shell config invariants."""

from __future__ import annotations

import json
import re
import unittest

import catalog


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
        }
        for key, expected in expected_settings.items():
            with self.subTest(key=key):
                if isinstance(expected, bool):
                    self.assertIs(data[key], expected)
                else:
                    self.assertEqual(data[key], expected)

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
        self.assertIn("GIT_PREFIX", git_config)


if __name__ == "__main__":
    unittest.main()
