# cli.py
from __future__ import annotations

from pathlib import Path
import argparse

from engine.pipeline import convert_bb_to_populi


def _resolve_out_path(bb_imscc: Path, raw_out: str | None) -> Path:
    """
    Output path rules:
    - Default: <bb_imscc.parent>/converted.imscc
    - If user provides only a filename: save it in <bb_imscc.parent>
    - If user provides a relative path with folders: treat it as relative to CWD
      (so power users can do ".\\somewhere\\out.imscc")
    - If user provides an absolute path: use it.
    """
    default_path = bb_imscc.resolve().parent / "converted.imscc"

    if raw_out is None:
        # Prompt the user
        entered = input(f"Output file [{default_path.name}]: ").strip()
        if not entered:
            return default_path

        p = Path(entered)

        # If they typed just a filename, keep it in cartridge folder
        if len(p.parts) == 1 and not p.is_absolute():
            return bb_imscc.resolve().parent / p.name

        # Otherwise respect what they typed (relative paths stay relative to CWD)
        return p.resolve() if p.is_absolute() else p

    # out_imscc provided on command line
    p = Path(raw_out)

    if len(p.parts) == 1 and not p.is_absolute():
        return bb_imscc.resolve().parent / p.name

    return p.resolve() if p.is_absolute() else p


def main() -> None:
    p = argparse.ArgumentParser(description="PPCs converter (CLI)")
    p.add_argument("bb_imscc", help="Path to Blackboard .imscc export")
    p.add_argument("pop_template_imscc", help="Path to Populi template .imscc")
    p.add_argument(
        "out_imscc",
        nargs="?",
        default=None,
        help="Optional output .imscc path. If omitted, you will be prompted.",
    )
    p.add_argument(
        "--overrides",
        default=None,
        help="Optional overrides JSON path. If omitted, uses the default sandbox overrides location if applicable.",
    )

    args = p.parse_args()

    bb_path = Path(args.bb_imscc)
    pop_path = Path(args.pop_template_imscc)

    out_path = _resolve_out_path(bb_path, args.out_imscc)

    overrides_path = Path(args.overrides) if args.overrides else None

    convert_bb_to_populi(
        bb_cartridge=bb_path,
        pop_template=pop_path,
        out_imscc=out_path,
        overrides_path=overrides_path,
        logger=print,
    )


if __name__ == "__main__":
    main()
