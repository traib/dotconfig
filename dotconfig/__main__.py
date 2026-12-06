# Copyright (C) 2026 traib
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Module entrypoint for `python3 -m dotconfig`."""

from __future__ import annotations

import catalog
from dotconfig import cli

if __name__ == "__main__":
    cli.main(catalog.CATALOG)
