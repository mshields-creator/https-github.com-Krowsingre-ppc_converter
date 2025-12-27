# cli.py
from __future__ import annotations

from pathlib import Path
import argparse

from engine.convert_core import convert_bbraw_with_poptem


def _cartridge_root_from_input(bb_imscc: Path) -> Path:
    """
    Cartridge root = parent of the folder containing the input .imscc.

    Example:
      cartridges/bb_cart/input.imscc  -> cartridges/
    """
    return bb_imscc.parent.parent.resolve()


def _resolve_output_path(bb_imscc: Path, user_value: str | None) -> Path:
    """
    Rules:
      - Default: <cartridge_root>/converted.imscc
      - If user_value is empty/None: default
      - If user_value is a filename only: <cartridge_root>/<user_value>
      - If user_value is a directory: <that_dir>/converted.imscc
      - If user_value is a path to a file: use it as given
    """
    root = _cartridge_root_from_input(bb_imscc)
    default = (root / "converted.imscc").resolve()

    if user_value is None:
        return default

    s = user_value.strip()
    if not s:
        return default

    p = Path(s)

    # If they typed an existing directory, put converted.imscc in it
    if p.exists() and p.is_dir():
        return (p / "converted.imscc").resolve()

    # If they typed a trailing slash, treat as directory intent
    if s.endswith(("/", "\\")):
        return (p / "converted.imscc").resolve()

    # If it's just a bare filename, save it in the cartridge root
    if p.parent == Path("."):
        return (root / p.name).resolve()

    # Otherwise treat as explicit file path
    return p.resolve()


def main() -> None:
    ap = argparse.ArgumentParser(description="PPCs legacy template-based converter")
    ap.add_argument("bb_imscc", help="Path to Blackboard .imscc export")
    ap.add_argument("pop_template_imscc", help="Path to Populi template .imscc")
    ap.add_argument("out_imscc", nargs="?", default=None, help="(Optional) Output .imscc path")
    args = ap.parse_args()

    bb_path = Path(args.bb_imscc).resolve()
    template_path = Path(args.pop_template_imscc).resolve()

    # Prompt only if they didn't provide out_imscc
    if args.out_imscc is None:
        default_out = (_cartridge_root_from_input(bb_path) / "converted.imscc").resolve()
        entered = input(
            f"Output file [{default_out.name}] (default saves to: {default_out.parent}): "
        ).strip()
        out_path = _resolve_output_path(bb_path, entered)
    else:
        out_path = _resolve_output_path(bb_path, args.out_imscc)

    convert_bbraw_with_poptem(
        bb_imscc=bb_path,
        pop_template_imscc=template_path,
        out_imscc=out_path,
    )


if __name__ == "__main__":
    main()
