# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Terminal output styling, glyph detection, and formatting helpers."""

from __future__ import annotations

import dataclasses
import os
import pathlib
import shlex
import sys
from typing import TYPE_CHECKING, TextIO

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Sequence

    from dotconfig import model

VERB_WIDTH = 4


@dataclasses.dataclass(frozen=True)
class Glyphs:
    """Section, gutter, and status symbols with automatic ASCII fallback."""

    section: str
    arrow: str
    rail: str
    sep: str
    ok: str
    warn: str
    error: str

    @classmethod
    def for_stream(cls, stream: TextIO) -> Glyphs:
        """Return Unicode glyphs when stream encoding supports them, else ASCII."""
        encoding = getattr(stream, "encoding", None) or "utf-8"
        try:
            "".join(dataclasses.astuple(UNICODE_GLYPHS)).encode(encoding)
        except (LookupError, UnicodeEncodeError):
            return ASCII_GLYPHS
        return UNICODE_GLYPHS


UNICODE_GLYPHS = Glyphs(
    section="▸",
    arrow="→",
    rail="│",
    sep="·",
    ok="✓",
    warn="!",
    error="✗",
)
ASCII_GLYPHS = Glyphs(
    section=">",
    arrow="->",
    rail="|",
    sep="|",
    ok="ok",
    warn="!",
    error="err",
)


@dataclasses.dataclass(frozen=True)
class Style:
    """Adaptive 16-color ANSI styling disabled on non-TTYs or with NO_COLOR."""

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
        """Format structural chrome as dimmed."""
        return self._wrap("2", text)

    def badge(self, text: str) -> str:
        """Format a mode flag as reverse-video bold on TTYs, else bracketed."""
        return self._wrap("1;7", f" {text} ") if self.enabled else f"[{text}]"

    def cyan(self, text: str) -> str:
        """Format text in cyan."""
        return self._wrap("36", text)

    def bold_cyan(self, text: str) -> str:
        """Format text in bold cyan."""
        return self._wrap("1;36", text)

    def green(self, text: str) -> str:
        """Format text in green."""
        return self._wrap("32", text)

    def bold_green(self, text: str) -> str:
        """Format text in bold green."""
        return self._wrap("1;32", text)

    def red(self, text: str) -> str:
        """Format text in red."""
        return self._wrap("31", text)

    def bold_red(self, text: str) -> str:
        """Format text in bold red."""
        return self._wrap("1;31", text)

    def bold_yellow(self, text: str) -> str:
        """Format text in bold yellow."""
        return self._wrap("1;33", text)


@dataclasses.dataclass(frozen=True)
class Console:
    """Terminal output writer combining stream, ANSI styling, and glyphs."""

    stream: TextIO
    style: Style
    glyphs: Glyphs = UNICODE_GLYPHS

    @classmethod
    def for_stream(cls, stream: TextIO) -> Console:
        """Create a Console with auto-detected TTY styling and glyph support."""
        return cls(
            stream=stream,
            style=Style.for_stream(stream),
            glyphs=Glyphs.for_stream(stream),
        )

    @classmethod
    def default(cls) -> Console:
        """Create a Console bound to stdout."""
        return cls.for_stream(sys.stdout)

    def line(self, text: str = "") -> None:
        """Write a line to the output stream."""
        self.stream.write(f"{text}\n")

    def banner(self, title: str, badges: Sequence[str] = ()) -> None:
        """Write the command title followed by any active mode badges."""
        parts = [self.style.bold(title), *(self.style.badge(b) for b in badges)]
        self.line(" ".join(parts))

    def category_header(self, category: model.Category) -> None:
        """Write a formatted section header for the given category."""
        self.line()
        marker = self.style.bold_cyan(self.glyphs.section)
        self.line(f"{marker} {self.style.bold(category.name)}")

    def verb_line(self, verb: str, body: str) -> None:
        """Write an indented line prefixed with a bold fixed-width verb."""
        self.line(f"  {self.style.bold(verb.ljust(VERB_WIDTH))}  {body}")

    def mapping_action(
        self,
        verb: str,
        src: str,
        dst: str,
        *,
        src_width: int = 0,
        suffix: str = "",
    ) -> None:
        """Write an aligned source-to-destination action line."""
        arrow = self.style.dim(self.glyphs.arrow)
        tail = f"  {suffix}" if suffix else ""
        self.verb_line(verb, f"{src.ljust(src_width)}  {arrow}  {dst}{tail}")

    def status(
        self,
        icon: str,
        headline: str,
        *details: str,
        icon_color: Callable[[str], str],
    ) -> None:
        """Write a summary status line with colored icon and dimmed separators."""
        sep = f" {self.style.dim(self.glyphs.sep)} "
        summary = sep.join((self.style.bold(headline), *details))
        self.line(f"{icon_color(icon)} {summary}")


def pluralize(count: int, singular: str, plural: str | None = None) -> str:
    """Format count with singular or plural noun."""
    noun = singular if count == 1 else (f"{singular}s" if plural is None else plural)
    return f"{count} {noun}"


def format_repo_path(path: pathlib.Path, repo_root: pathlib.Path) -> str:
    """Return path prefixed with repo_root's directory name when inside it."""
    try:
        rel = path.relative_to(repo_root).as_posix()
    except ValueError:
        return str(path)
    return f"{repo_root.name}/{rel}"


def format_dst_path(path: pathlib.Path) -> str:
    """Shorten paths under the current user's home directory with '~'."""
    home = pathlib.Path.home()
    try:
        rel = path.relative_to(home)
    except ValueError:
        return str(path)
    return "~" if rel == pathlib.Path() else f"~/{rel.as_posix()}"


def format_command(
    command: model.Command,
    resolved: Sequence[str],
    repo_root: pathlib.Path,
    *,
    console: Console,
    verbose: bool = False,
) -> str:
    """Format a hook command concisely by default, or verbatim when verbose."""
    if verbose:
        return shlex.join(resolved)
    if command.label is not None:
        if len(command.outputs) == 1:
            arrow = console.style.dim(console.glyphs.arrow)
            target = command.outputs[0].display(repo_root)
            return f"{command.label}  {arrow}  {target}"
        return command.label
    return shlex.join(command.display_argv(repo_root))


def format_diff_line(line: str, style: Style) -> str:
    """Apply ANSI coloring to a single unified diff hunk line."""
    text = line.rstrip("\r\n")
    if text.startswith("@@ "):
        return style.cyan(text)
    if text.startswith("-"):
        return style.red(text)
    if text.startswith("+"):
        return style.green(text)
    return text


def format_diff_stat(added: int, removed: int, style: Style) -> str:
    """Format added/removed line counts with green/red ANSI styling."""
    parts: list[str] = []
    if added:
        parts.append(style.green(f"+{added}"))
    if removed:
        parts.append(style.red(f"-{removed}"))
    return " ".join(parts)


def format_subprocess_error(exc: subprocess.CalledProcessError) -> str:
    """Format a failed subprocess command and exit code concisely."""
    cmd = exc.cmd
    if isinstance(cmd, (list, tuple)) and cmd:
        name = pathlib.Path(str(cmd[0])).name
        args = shlex.join((name, *(str(part) for part in cmd[1:])))
    else:
        args = str(cmd)
    return f"{args} (exit {exc.returncode})"
