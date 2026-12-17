"""FitSend CLI. All file handling lives in the same core used by Explorer."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from . import __version__, core, windows


def parse_mb(text: str) -> int:
    """Convert decimal MB to an exact positive byte count, never rounding up."""
    text = text.strip()
    if not re.fullmatch(r"(?:[0-9]{1,4}(?:\.[0-9]{1,6})?|\.[0-9]{1,6})", text):
        raise argparse.ArgumentTypeError("Enter MB as a number, for example 25 or 7.5.")
    result = int(Decimal(text) * 1_000_000)
    if not core.MIN_LIMIT_BYTES <= result <= core.MAX_LIMIT_BYTES:
        raise argparse.ArgumentTypeError("The limit must be between 0.000001 and 1000 MB.")
    return result


def mb(size: int) -> str:
    """Exact decimal megabytes; avoid displaying tiny files as zero."""
    return f"{size / 1_000_000:.6f}".rstrip("0").rstrip(".") + " MB"


def count_text(count: int, singular: str) -> str:
    return f"{count} {singular}{'' if count == 1 else 's'}"


def as_json(batch: core.Batch) -> dict:
    return {
        "folder": str(batch.folder.absolute()),
        "limit_bytes": batch.limit_bytes,
        "original_bytes": batch.original_bytes,
        "total_bytes": batch.total_bytes,
        "groups": [
            {
                "folder": str(group.folder.absolute()),
                "total_bytes": group.total_bytes,
                "files": [
                    {
                        "source": str(item.source.absolute()),
                        "path": str(item.path.absolute()),
                        "original_bytes": item.original_bytes,
                        "size_bytes": item.size_bytes,
                        "quality": item.quality,
                        "width": item.width,
                        "height": item.height,
                    }
                    for item in group.files
                ],
            }
            for group in batch.groups
        ],
    }


def file_detail(item: core.Prepared) -> str:
    dims = f"{item.width} x {item.height} px, " if item.width and item.height else ""
    mode = "unchanged" if item.quality is None else f"JPEG quality {item.quality}"
    return f"{item.path.name!r}: {item.size_bytes:,} bytes, {dims}{mode}"


def describe(batch: core.Batch) -> str:
    lines = [
        (
            f"{mb(batch.original_bytes)} in, {mb(batch.total_bytes)} out. "
            f"Limit: {mb(batch.limit_bytes)} per group."
        ),
        f"Prepared {count_text(len(batch.groups), 'group')} in {batch.folder.absolute()}",
    ]
    for group in batch.groups:
        changed = sum(item.quality is not None for item in group.files)
        lines.append(
            f"  {group.folder.name}: {count_text(len(group.files), 'file')}, "
            f"{mb(group.total_bytes)}, {changed} converted to JPEG"
        )
        lines.extend(f"    {file_detail(item)}" for item in group.files)
    if any(item.quality is None for group in batch.groups for item in group.files):
        lines.append("Unchanged copies retain metadata. Check for private details before sharing.")
    lines.append("Attach one group per message. Originals unchanged. Nothing sent.")
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fitsend",
        description="Prepare attachment copies locally. Never modifies originals or sends mail.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"FitSend {__version__}")
    parser.add_argument("files", nargs="*", type=Path, help="JPEG, PNG, single-frame WebP or PDF")
    parser.add_argument(
        "--limit-mb",
        type=parse_mb,
        metavar="MB",
        help="combined attachment limit per group in decimal MB (default: 25)",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        help="parent for a new result folder (default: ~/FitSend)",
    )
    parser.add_argument(
        "--no-split",
        action="store_true",
        help="fail if more than one group would be needed",
    )
    parser.add_argument("--json", action="store_true", help="print a JSON report on success")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--install-sendto",
        action="store_true",
        help="add this user's Windows Send To shortcut",
    )
    modes.add_argument(
        "--remove-sendto",
        action="store_true",
        help="remove this installation's shortcut",
    )
    modes.add_argument("--explorer", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.install_sendto or args.remove_sendto:
            if args.files or args.limit_mb or args.no_split or args.output or args.json:
                parser.error("Use a shortcut command on its own, without files or other options.")
            windows.shortcut(remove=args.remove_sendto)
            if args.remove_sendto:
                print("Removed FitSend from Send To. Your prepared files are unchanged.")
            else:
                print("Ready. Right-click files in Explorer, then choose Send to > FitSend.")
            return 0
        if args.explorer:
            if sys.platform != "win32":
                raise windows.ShellError("Explorer integration requires Windows.")
            if args.limit_mb or args.no_split or args.output or args.json:
                parser.error("Explorer accepts only the files selected in Windows.")
            from .gui import launch

            return launch(args.files)
        if not args.files:
            parser.error("Select at least one file. Example: fitsend photo.jpg receipt.pdf")
        batch = core.prepare(
            args.files,
            args.output if args.output is not None else Path.home() / "FitSend",
            limit_bytes=args.limit_mb or core.DEFAULT_LIMIT_BYTES,
            allow_split=not args.no_split,
        )
        print(json.dumps(as_json(batch)) if args.json else describe(batch))
        return 0
    except (core.FitSendError, windows.ShellError, OSError) as exc:
        print(f"FitSend: {exc}", file=sys.stderr)
        return 1
