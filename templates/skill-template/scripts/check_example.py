#!/usr/bin/env python3
"""Minimal standard-library CLI skeleton for skill helper scripts."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path


def inspect_target(target: Path) -> bool:
    """Return True when `target` exists on disk."""
    return target.exists()


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Example skill diagnostic helper.")
    parser.add_argument("--target", type=Path, default=Path("."), help="Target path to inspect.")
    args = parser.parse_args(argv)

    resolved = args.target.resolve()
    if not inspect_target(resolved):
        print(f"[FAIL] Target path does not exist: {resolved}")
        return 1

    print(f"[PASS] Target path exists: {resolved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
