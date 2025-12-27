"""Command-line interface for PPCs."""

from __future__ import annotations

import argparse
import logging
import sys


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
        "input",
        nargs="?",
        help="Path to a Blackboard .imscc export.",
    )
    parser.add_argument(
        "output",
        nargs="?",
        help="Output path for the Populi-compatible cartridge.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    configure_logging(args.verbose)

    logger = logging.getLogger("ppcs")
    logger.info("Starting PPCs converter")

    if not args.input or not args.output:
        logger.warning("Input and output paths are required to run a conversion.")
        parser.print_help(sys.stderr)
        return 2

    logger.error("Conversion logic not implemented yet.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
