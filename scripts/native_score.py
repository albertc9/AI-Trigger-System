"""Native CNN score format, read from the RTL package that owns it."""
from pathlib import Path
import re

_PACKAGE = Path(__file__).resolve().parents[1] / "HDL" / "rtl" / "AI_TRIGGER_PKG.vhd"


def _constant(name: str) -> int:
    return int(re.search(rf"\b{name}\s*:\s*\w+\s*:=\s*(\d+)", _PACKAGE.read_text(encoding="utf-8")).group(1))


WIDTH = _constant("CNN_SCORE_WIDTH")
FRACTION_BITS = _constant("CNN_SCORE_FRAC_BITS")
SCALE = 1 << FRACTION_BITS
# Native score units in one step of the external threshold word.
THRESHOLD_STEP = 1 << (FRACTION_BITS - _constant("CNN_THRESH_FRAC_BITS"))


def native_code(word: "str | int") -> int:
    """Signed native score code from the zero-padded 32-bit output word."""
    value = (int(word, 16) if isinstance(word, str) else word) & ((1 << WIDTH) - 1)
    return value - (1 << WIDTH) if value >> (WIDTH - 1) else value
