#!/usr/bin/env python3
"""Compatibility entry point for the original prototype."""

import sys

from mcp_output_probe.cli import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["probe"]))
