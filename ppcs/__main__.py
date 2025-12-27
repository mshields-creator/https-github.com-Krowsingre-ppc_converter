"""Command-line interface for PPCs."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from ppcs.converter import copy_static_content
from ppcs.ingest import ingest_blackboard
from ppcs.populi import create_populi_structure

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(verbosity: int) -> None:
    level = logging.WARNING
    if verbosity == 1:
        level = logging.INFO
    elif verbosity >= 2:
        level = logging.DEBUG

    logging.basicConfig(level=level, format=LOG_FORMAT)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ppcs",
        description="Convert Blackboard IMSCC exports to Populi-compatible cartridges.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="ppcs 0.1.0",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase verbosity (-v for info, -vv for debug).",
    )
    parser.add_argument(
        "input_path",
        help="Path to a Blackboard .imscc export file or extracted folder.",
    )
    parser.add_argument(
        "output_dir",
        help="Destination directory for the Populi cartridge structure.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    configure_logging(args.verbose)

    logger = logging.getLogger("ppcs")
    logger.info("Starting PPCs converter")

    input_path = Path(args.input_path)
    if not input_path.exists():
        logger.error("Input path does not exist: %s", input_path)
        print(f"error: input path does not exist: {input_path}", file=sys.stderr)
        return 2

    if input_path.is_file() and input_path.suffix.lower() != ".imscc":
        logger.error("Input file must be a .imscc export: %s", input_path)
        print(f"error: input file must be a .imscc export: {input_path}", file=sys.stderr)
        return 2

    if not input_path.is_file() and not input_path.is_dir():
        logger.error("Input path must be a file or directory: %s", input_path)
        print(
            f"error: input path must be a file or directory: {input_path}",
            file=sys.stderr,
        )
        return 2

    output_dir = Path(args.output_dir)
    ingested = ingest_blackboard(input_path)

    input_type = "imscc_file" if input_path.is_file() else "extracted_folder"
    create_populi_structure(output_dir)

    try:
        report = copy_static_content(ingested, output_dir, logger)
    finally:
        ingested.cleanup()

    summary = {
        "input": {
            "path": str(input_path),
            "absolute_path": str(input_path.resolve()),
            "type": input_type,
        },
        "output": {
            "path": str(output_dir),
            "absolute_path": str(output_dir.resolve()),
        },
        "ingestion": {
            "root_dir": str(ingested.root_dir),
            "file_count": len(ingested.file_index),
            "files": sorted(ingested.file_index.keys()),
        },
        "conversion": {
            "copied_count": len(report.copied_files),
            "copied_files": [str(path) for path in report.copied_files],
            "skipped_resources": list(report.skipped_resources),
        },
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
