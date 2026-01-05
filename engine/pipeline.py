from __future__ import annotations

from pathlib import Path

from .convert_core import convert_bbraw_with_poptem, load_overrides_json
from .cartridge_reader import CartridgeModel


def convert_bb_to_populi(
    *,
    bb_cartridge: Path,
    pop_template: Path,
    out_imscc: Path,
    overrides_path: Path | None = None,
    logger=print,
) -> CartridgeModel:
    overrides = {}
    if overrides_path is not None and overrides_path.is_file():
        overrides = load_overrides_json(overrides_path)

    out_imscc = out_imscc.expanduser().resolve()
    out_imscc.parent.mkdir(parents=True, exist_ok=True)

    return convert_bbraw_with_poptem(
        bb_imscc=bb_cartridge,
        pop_template_imscc=pop_template,
        out_imscc=out_imscc,
        overrides=overrides,
        logger=logger,
    )
