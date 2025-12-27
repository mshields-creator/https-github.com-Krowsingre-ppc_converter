# cli.py
from pathlib import Path
import argparse

from engine.convert_core import convert_bbraw_with_poptem


def main() -> None:
    p = argparse.ArgumentParser(description="PPCs legacy template-based converter")
    p.add_argument("bb_imscc", help="Path to Blackboard .imscc export")
    p.add_argument("pop_template_imscc", help="Path to Populi template .imscc")
    p.add_argument("out_imscc", help="Path to output .imscc")
    args = p.parse_args()

    convert_bbraw_with_poptem(
        bb_imscc=Path(args.bb_imscc),
        pop_template_imscc=Path(args.pop_template_imscc),
        out_imscc=Path(args.out_imscc),
    )


if __name__ == "__main__":
    main()
