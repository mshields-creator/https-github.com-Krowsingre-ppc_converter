"""Command-line interface for PPCs."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from ppcs.converter import copy_raw_files, copy_static_content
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
    subparsers = parser.add_subparsers(dest="command", required=True)
    convert_parser = subparsers.add_parser(
        "convert",
        help="Convert a Blackboard export into a Populi cartridge.",
    )
    convert_parser.add_argument(
        "input_path",
        help="Path to a Blackboard .imscc export file or extracted folder.",
    )
    convert_parser.add_argument(
        "output_dir",
        help="Destination directory for the Populi cartridge structure.",
    )
    return parser


class _WarningCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.WARNING:
            self.records.append(record)


def _run_convert(input_path: Path, output_dir: Path) -> int:
    logger = logging.getLogger("ppcs.convert")
    logger.info("Starting PPCs converter")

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

    warning_handler = _WarningCaptureHandler()
    logger.addHandler(warning_handler)

    try:
        ingested = ingest_blackboard(input_path)
        input_type = "imscc_file" if input_path.is_file() else "extracted_folder"
        create_populi_structure(output_dir)

        try:
            raw_copies = copy_raw_files(ingested, output_dir, logger)
            report = copy_static_content(ingested, output_dir, logger)
        finally:
            ingested.cleanup()
    finally:
        logger.removeHandler(warning_handler)

    summary = {
        "input_path": str(input_path),
        "input_type": input_type,
        "output_dir": str(output_dir),
        "files_discovered": len(ingested.file_index),
        "raw_copied": len(raw_copies),
        "manifest_copied": len(report.copied_files),
        "skipped_resources": len(report.skipped_resources),
        "warnings": len(warning_handler.records),
    }

    print("Conversion summary:")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    configure_logging(args.verbose)

    if args.command == "convert":
        return _run_convert(Path(args.input_path), Path(args.output_dir))

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
